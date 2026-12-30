import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createRoiClient, RoiApiError } from "@/integrations/roi/client";
import { syntheticAnnotation, syntheticPage } from "@/test/roi";
import { measuredResponse, outlineResponse } from "@/test/outline";
import type { OutlineBoundaryPolicy, OutlineResponse } from "@/types/outline";
import type { OutlineReviewResponse, OutlineReviewResult, OutlineReviewStart } from "@/types/outlineReview";
import { outlineReviewResponseSchema } from "@/integrations/roi/outlineReviewContracts";
import * as tiles from "@/utils/outlineReviewTiles";
import valid from "../../tests/fixtures/outline-review-valid.json";
import { useRoiSession } from "./useRoiSession";
import { useOutlineDetection } from "./useOutlineDetection";

function setup(enabled = true, reviewFile?: File) {
  const client = createRoiClient({ enabled });
  const upload = vi.spyOn(client, "uploadPage").mockResolvedValue({ page: {
    ...syntheticPage(), render_rotation: 0, pdf_view_box: [0, 0, 400, 300] }, upload_id: "upload", expires_in_seconds: 100 });
  const detect = vi.spyOn(client, "generateOutline").mockImplementation(async request => outlineResponse(request));
  const start = vi.spyOn(client, "startOutlineReview").mockImplementation(async input => terminal(input));
  const resume = vi.spyOn(client, "continueOutlineReview");
  const cancelReview = vi.spyOn(client, "cancelOutlineReview").mockResolvedValue(undefined);
  const hook = renderHook(({ boundaryPolicy, visible, notes }: { boundaryPolicy: OutlineBoundaryPolicy; visible: boolean; notes?: string }) => {
    const session = useRoiSession();
    return { session, outline: useOutlineDetection(session, { roiId: "roi-1", boundaryPolicy, boundaryNotes: notes, enabled: visible, reviewFile }, client) };
  }, { initialProps: { boundaryPolicy: "inner_parapet", visible: true } });
  act(() => {
    hook.result.current.session.dispatch({ type: "activate", source: syntheticPage(), scale: { paperSize: "A1", scaleRatio: 50 } });
    hook.result.current.session.dispatch({ type: "add", page_id: "page-1", annotation: syntheticAnnotation() });
  });
  return { ...hook, upload, detect, start, resume, cancelReview };
}

function terminal(start: OutlineReviewStart, status: OutlineReviewResult["status"] = "unchanged"): OutlineReviewResult {
  const base = outlineResponse(start.outline);
  const proposal = base.proposals[0];
  const revised = status === "revised";
  const difference = { added_px2: 0, removed_px2: 120 };
  return {
    ...valid.unchanged, schema_version: "outline-review-1", status, request_id: start.request_id,
    identity: { ...valid.unchanged.identity, review_id: start.request_id, upload_id: start.upload_id,
      base_request_id: base.request_id, page_id: base.page_id, source_image_hash: base.source_image_hash, roi_id: base.roi_id,
      boundary_policy: base.boundary_policy, roi_revision: base.roi_revision, geometry_revision: base.geometry_revision },
    proposals: revised ? [{ ...proposal, points: proposal.points.map((point, i) => i < 2 ? { ...point, y: 101 } : point),
      inferred_edges: [], area_vs_fitted: difference, area_vs_proposed: difference }] : [],
    issues: status === "unchanged" ? [] : [{ ...valid.revised.issues[0], proposal_id: proposal.id,
      decision: revised ? "select" : "defer", start_edge: 0, end_edge: 0 }],
  };
}

describe("explicit outline requests", () => {
  afterEach(() => { vi.useRealTimers(); vi.unstubAllEnvs(); vi.restoreAllMocks(); });

  it("previews one wall at a time, requires a current choice and undoes it without another call", async () => {
    vi.stubEnv("VITE_OUTLINE_V9_ENABLED", "true");
    vi.stubEnv("VITE_OUTLINE_REVIEW_ENABLED", "true");
    const hook = setup();
    hook.detect.mockImplementation(async request => measuredResponse(request));
    const current = () => hook.result.current.outline;
    await act(() => current().generate());
    const original = current().result;
    expect(current().proposals).toBe(original.proposals);
    expect(current().apply([])).toMatch(/Choose a wall/);
    act(() => current().chooseWall("original"));
    const stale = current().apply;
    const staleReview = current().requestReview;
    expect(staleReview).toBeDefined();
    act(() => current().chooseWall("measured"));
    expect(current().requestReview).toBeUndefined();
    act(() => staleReview());
    expect(stale([])).toMatch(/Generate/);
    expect(current().result).toBe(original);
    expect(current().proposals[0].points).toEqual(original.measured_alternative.points);
    const { session } = hook.result.current;
    expect(session.getActivePage().drawing.outlines).toHaveLength(0);
    act(() => expect(current().apply([])).toBeNull());
    expect(session.getActivePage().drawing.outlines[0].points).toEqual(original.measured_alternative.points);
    act(() => current().undo());
    expect(session.getActivePage().drawing.outlines).toHaveLength(0);
    expect(hook.detect).toHaveBeenCalledOnce();
    expect(hook.start).not.toHaveBeenCalled();
    await act(() => current().generate());
    expect(current().wallComparison.selection).toBeUndefined();
    act(() => current().chooseWall("original"));
    act(() => expect(current().apply([])).toBeNull());
    expect(session.getActivePage().drawing.outlines[0].points).toHaveLength(8);
  });

  it("checks the measured option against the accepted ROI before showing it", async () => {
    vi.stubEnv("VITE_OUTLINE_V9_ENABLED", "true");
    const hook = setup();
    hook.detect.mockImplementationOnce(async request => {
      const result = measuredResponse(request);
      result.measured_alternative.points[1].x = 799;
      return result;
    });
    await act(() => hook.result.current.outline.generate());
    expect(hook.result.current.outline.result).toBeNull();
    expect(hook.result.current.outline.feedback?.error).toMatch(/outside/);
    expect(hook.result.current.session.getActivePage().drawing.outlines).toHaveLength(0);
  });

  it("ignores a cancelled v9 comparison after a replacement has been applied and undone", async () => {
    vi.stubEnv("VITE_OUTLINE_V9_ENABLED", "true");
    vi.stubEnv("VITE_OUTLINE_REVIEW_ENABLED", "true");
    const hook = setup();
    const current = () => hook.result.current.outline;
    let finish!: () => void;
    hook.detect.mockImplementationOnce(request => new Promise(resolve => {
      finish = () => resolve(measuredResponse(request));
    })).mockImplementationOnce(async request => measuredResponse(request));
    let first!: Promise<void>;
    await act(async () => { first = current().generate(); });
    act(() => current().cancel());
    expect(hook.detect.mock.calls[0][1]?.aborted).toBe(true);
    await act(() => current().generate());
    expect(current().wallComparison?.selection).toBeUndefined();
    act(() => current().chooseWall("measured"));
    const staleApply = current().apply;
    const { session } = hook.result.current;
    expect(session.getActivePage().drawing.outlines).toHaveLength(0);
    act(() => expect(current().apply([])).toBeNull());
    expect(session.getActivePage().drawing.outlines[0].points).toHaveLength(4);
    act(() => current().undo());
    await act(async () => { finish(); await first; });
    expect(current().result).toBeNull();
    expect(current().wallComparison).toBeUndefined();
    expect(staleApply([])).toMatch(/Generate/);
    expect(session.getActivePage().drawing.outlines).toHaveLength(0);
    expect(hook.detect).toHaveBeenCalledTimes(2);
    expect(hook.start).not.toHaveBeenCalled();
  });

  it("only opens opted-in evidence on demand and cancels stale work when switching page", async () => {
    const file = new File(["original"], "roof.pdf");
    vi.stubEnv("VITE_OUTLINE_REVIEW_ENABLED", "true");
    const hook = setup(true, file);
    let resolve!: (value: OutlineReviewResponse) => void;
    hook.start.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    const render = vi.spyOn(tiles, "prepareReviewEvidence").mockImplementation((_source, _file, _start, _pending, signal) =>
      new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason))));
    await act(() => hook.result.current.outline.generate());
    const bridge = hook.result.current.outline.review!;
    expect(bridge.start).toMatchObject({ upload_id: "upload", outline: hook.detect.mock.calls[0][0] });
    expect(render).not.toHaveBeenCalled();
    expect(hook.start).toHaveBeenCalledOnce();
    const pending = outlineReviewResponseSchema.parse({ ...valid.needs_evidence, expires_at_ms: Date.now() + 30_000 });
    await act(async () => resolve(pending));
    expect(render).toHaveBeenCalledWith(hook.result.current.session.activePage!.source, file, bridge.start, pending, expect.any(AbortSignal));
    act(() => hook.result.current.session.dispatch({ type: "activate", source: syntheticPage("other"), scale: { paperSize: "A1", scaleRatio: 50 } }));
    expect(render.mock.calls[0][4].aborted).toBe(true);
    expect(hook.cancelReview).toHaveBeenCalledWith("page-1", bridge.start.request_id, expect.any(AbortSignal));
    expect(hook.cancelReview.mock.calls[0][2].aborted).toBe(false);
    expect(hook.resume).not.toHaveBeenCalled();
    expect(hook.result.current.outline.review).toBeUndefined();
  });

  it("only starts a second AI review on a designer request for v9", async () => {
    vi.stubEnv("VITE_OUTLINE_REVIEW_ENABLED", "true");
    vi.stubEnv("VITE_OUTLINE_V9_ENABLED", "true");
    const hook = setup();
    await act(() => hook.result.current.outline.generate());
    expect(hook.detect).toHaveBeenCalledOnce();
    expect(hook.detect.mock.calls[0][0].construction).toEqual({ version: "v9", labels: [], strokes: [] });
    expect(hook.start).not.toHaveBeenCalled();
    await act(async () => hook.result.current.outline.requestReview!());
    expect(hook.start).toHaveBeenCalledOnce();
    expect(hook.start.mock.calls[0][0].outline).toEqual(hook.detect.mock.calls[0][0]);
    expect(hook.result.current.outline.requestReview).toBeUndefined();
  });

  it("does no networking without the feature or a current accepted ROI", async () => {
    const disabled = setup(false);
    await act(() => disabled.result.current.outline.generate());
    expect(disabled.upload).not.toHaveBeenCalled();
    const current = setup();
    act(() => current.result.current.session.dispatch({ type: "review", page_id: "page-1", id: "roi-1", patch: { review_status: "rejected" } }));
    await act(() => current.result.current.outline.generate());
    expect(current.upload).not.toHaveBeenCalled();
  });

  it.each(["geometry", "roi", "policy", "page", "navigation", "cancel"] as const)("aborts and ignores a delayed response after %s changes", async reason => {
    const hook = setup();
    let resolve!: (value: OutlineResponse) => void;
    hook.detect.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    let pending!: Promise<void>;
    await act(async () => { pending = hook.result.current.outline.generate(); });
    const [request, signal] = hook.detect.mock.calls[0];
    expect(hook.result.current.outline.busy).toBe(true);
    act(() => {
      const { session, outline } = hook.result.current;
      if (reason === "geometry") session.dispatch({ type: "drawing", page_id: "page-1", drawing: {
        ...session.activePage!.drawing, outlines: [{ id: "manual", page_id: "page-1", roi_id: null,
          points: [{ x: 200, y: 100 }, { x: 300, y: 100 }, { x: 250, y: 200 }] }] } });
      else if (reason === "roi") session.dispatch({ type: "review", page_id: "page-1", id: "roi-1", patch: { box_2d: [100, 100, 600, 800] } });
      else if (reason === "page") session.dispatch({ type: "activate", source: syntheticPage("page-2"), scale: { paperSize: "A1", scaleRatio: 50 } });
      else if (reason === "policy") hook.rerender({ boundaryPolicy: "outer_roof", visible: true });
      else if (reason === "navigation") hook.rerender({ boundaryPolicy: "inner_parapet", visible: false });
      else outline.cancel();
    });
    expect(signal?.aborted).toBe(true);
    await act(async () => { resolve(outlineResponse(request)); await pending; });
    expect(hook.result.current.outline.result).toBeNull();
    expect(hook.result.current.outline.busy).toBe(false);
    if (reason === "policy" || reason === "navigation") {
      act(() => hook.rerender({ boundaryPolicy: "inner_parapet", visible: true }));
      expect(hook.result.current.outline.busy).toBe(false);
      expect(hook.result.current.outline.result).toBeNull();
    }
  });

  it("keeps detection separate from application and applies and undoes one geometry change", async () => {
    vi.stubEnv("VITE_OUTLINE_REVIEW_ENABLED", "false");
    const hook = setup();
    await act(() => hook.result.current.outline.generate());
    expect(hook.result.current.session.activePage!.drawing.outlines).toEqual([]);
    expect(hook.result.current.outline.result?.proposals).toHaveLength(1);
    expect(hook.result.current.outline.review).toBeUndefined();
    expect(hook.start).not.toHaveBeenCalled();
    act(() => expect(hook.result.current.outline.apply([])).toBeNull());
    expect(hook.result.current.session.activePage!.drawing.outlines).toHaveLength(1);
    expect(hook.result.current.outline.canUndo).toBe(true);
    act(() => hook.result.current.outline.undo());
    expect(hook.result.current.session.activePage!.drawing.outlines).toEqual([]);
    expect(hook.result.current.outline.canUndo).toBe(false);
  });

  it("discards a settled proposal when leaving the outline step", async () => {
    const hook = setup();
    await act(() => hook.result.current.outline.generate());
    act(() => hook.rerender({ boundaryPolicy: "inner_parapet", visible: false }));
    act(() => hook.rerender({ boundaryPolicy: "inner_parapet", visible: true }));
    expect(hook.result.current.outline.result).toBeNull();
  });
});

describe("Step 3 outline review", () => {
  function reviewedHook() {
    vi.stubEnv("VITE_OUTLINE_REVIEW_ENABLED", "true");
    return setup();
  }
  function heldReview() {
    const hook = reviewedHook();
    let finish: () => void;
    hook.start.mockImplementationOnce(start => new Promise(resolve => {
      finish = () => resolve(terminal(start, "revised"));
    }));
    return { ...hook, finish: () => finish() };
  }
  afterEach(() => { vi.useRealTimers(); vi.unstubAllEnvs(); vi.restoreAllMocks(); });

  it.each(["no_outline", "roi_too_tight"] as const)("skips review for %s", async status => {
    const hook = reviewedHook();
    hook.detect.mockImplementationOnce(async r => ({ ...outlineResponse(r), proposals: [], status }));
    await act(() => hook.result.current.outline.generate());
    expect(hook.start).not.toHaveBeenCalled();
    expect(hook.result.current.outline.result?.status).toBe(status);
  });

  it.each(["unchanged", "inconclusive"] as const)("keeps the original and records a %s review on acceptance", async status => {
    const hook = reviewedHook();
    hook.start.mockImplementationOnce(async start => terminal(start, status));
    await act(() => hook.result.current.outline.generate());
    const { outline, session } = hook.result.current;
    expect(outline.review?.selection).toBe("original");
    expect(outline.proposals).toBe(outline.result?.proposals);
    expect(session.activePage?.outline_reviews).toBeUndefined();
    act(() => expect(outline.apply([])).toBeNull());
    expect(session.getActivePage()?.outline_reviews?.[0]).toMatchObject({ selection: "original", result: { status } });
    expect(hook.cancelReview).not.toHaveBeenCalled();
  });

  it("requires an explicit whole-proposal choice and rejects an outdated apply callback", async () => {
    const hook = heldReview();
    await act(() => hook.result.current.outline.generate());
    const base = hook.result.current.outline.result;
    expect(hook.result.current.outline.apply([])).toMatch(/stop review/);
    await act(async () => hook.finish());
    expect(hook.result.current.outline.apply([])).toMatch(/Choose Original/);
    act(() => hook.result.current.outline.select("original"));
    const staleApply = hook.result.current.outline.apply;
    act(() => hook.result.current.outline.select("reviewed"));
    expect(staleApply([])).toMatch(/Generate/);
    expect(hook.result.current.outline.result).toBe(base);
    expect(hook.result.current.outline.proposals?.[0].points[0].y).toBe(101);
    expect(hook.result.current.session.activePage?.drawing.outlines).toHaveLength(0);
    act(() => expect(hook.result.current.outline.apply([])).toBeNull());
    expect(hook.result.current.session.activePage?.outline_reviews?.[0]).toMatchObject({ original: base, selection: "reviewed" });
    expect(hook.result.current.session.activePage?.geometry_revision).toBe(1);
    expect(hook.cancelReview).not.toHaveBeenCalled();
  });

  it.each(["policy", "notes", "region", "navigation", "discard", "unmount"] as const)(
    "cancels server work and ignores a late review after %s", async reason => {
      const hook = heldReview();
      await act(() => hook.result.current.outline.generate());
      const { session, outline } = hook.result.current;
      act(() => {
        if (reason === "region") session.dispatch({ type: "review", page_id: "page-1", id: "roi-1",
          patch: { box_2d: [100, 100, 600, 800] } });
        else if (reason === "discard") outline.dismiss();
        else if (reason === "unmount") hook.unmount();
        else hook.rerender({ boundaryPolicy: reason === "policy" ? "roof_deck" : "inner_parapet",
          visible: reason !== "navigation", notes: reason === "notes" ? "Above the parapet" : "" });
      });
      expect(hook.start.mock.calls[0][1]?.aborted).toBe(true);
      expect(hook.cancelReview).toHaveBeenCalledOnce();
      await act(async () => hook.finish());
      if (reason !== "unmount") {
        expect(hook.result.current.outline.result).toBeNull();
        expect(hook.result.current.outline.review).toBeUndefined();
      }
      expect(session.getActivePage()?.drawing.outlines).toHaveLength(0);
    });

  it("does not drop a review for a redundant point along an existing side", async () => {
    const hook = heldReview();
    const { session } = hook.result.current;
    const drawing = session.activePage!.drawing;
    const a = { x: 600, y: 100 }, b = { x: 700, y: 100 }, c = { x: 700, y: 200 };
    const draw = (points: typeof a[]) => session.dispatch({ type: "drawing", page_id: "page-1",
      drawing: { ...drawing, outlines: [{ id: "manual", page_id: "page-1", roi_id: null, points }] } });
    act(() => draw([a, b, c]));
    await act(() => hook.result.current.outline.generate());
    act(() => draw([a, { x: 650, y: 100 }, b, c]));
    await act(async () => hook.finish());
    expect(hook.result.current.outline.review?.result?.status).toBe("revised");
    expect(hook.cancelReview).not.toHaveBeenCalled();
  });

  it("expires a stalled review, keeps the original and ignores its reply after regeneration", async () => {
    vi.useFakeTimers();
    const hook = heldReview();
    await act(() => hook.result.current.outline.generate());
    act(() => vi.advanceTimersByTime(90_000));
    expect(hook.cancelReview).toHaveBeenCalledOnce();
    expect(hook.result.current.outline.review?.fallback).toBe("expired");
    expect(hook.result.current.outline.proposals).toHaveLength(1);
    await act(() => hook.result.current.outline.generate());
    const next = hook.result.current.outline.review;
    await act(async () => hook.finish());
    expect(hook.result.current.outline.review).toBe(next);
    expect(next?.result?.status).toBe("unchanged");
  });

  it("rejects a malformed revised geometry but permits the validated original", async () => {
    const hook = reviewedHook();
    hook.start.mockImplementationOnce(async start => {
      const result = terminal(start, "revised");
      result.proposals[0].points[0].x = 0;
      return result;
    });
    await act(() => hook.result.current.outline.generate());
    expect(hook.result.current.outline.review?.fallback).toBe("failed");
    expect(hook.result.current.outline.comparison).toBeUndefined();
    act(() => expect(hook.result.current.outline.apply([])).toBeNull());
    expect(hook.result.current.session.activePage?.drawing.outlines[0].points).toContainEqual({ x: 180, y: 100 });
  });

  it("invalidates both proposals if the service no longer recognises the original upload", async () => {
    const hook = reviewedHook();
    hook.start.mockRejectedValueOnce(new RoiApiError("review_context_mismatch", 409));
    await act(() => hook.result.current.outline.generate());
    expect(hook.result.current.outline.feedback?.error).toBe("review_context_mismatch");
    expect(hook.result.current.outline.result).toBeNull();
    expect(hook.result.current.outline.review).toBeUndefined();
  });
});
