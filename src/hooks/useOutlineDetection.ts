import { useCallback, useEffect, useRef, useState } from "react";
import { roiClient, RoiApiError } from "@/integrations/roi/client";
import type { OutlineBoundaryPolicy, OutlineRequest, OutlineResponse, VectorSegment, WallChoice } from "@/types/outline";
import type { OutlineReviewStart, ReviewCalibration } from "@/types/outlineReview";
import type { PageSession } from "@/types/roi";
import { measuredProposals, outlineResponseError, prepareOutlineApplication } from "@/utils/outlineSession";
import { useOutlineReview } from "./useOutlineReview";
import { outlineConstruction } from "@/utils/outlineConstruction";
import type { useRoiSession } from "./useRoiSession";
import { useServiceRestarting } from "./useServiceRestarting";

interface OutlineOptions {
  roiId: string | null;
  boundaryPolicy: OutlineBoundaryPolicy;
  boundaryNotes?: string;
  enabled?: boolean;
  reviewFile?: File;
  calibration?: ReviewCalibration;
}
interface Feedback { status: "uploading" | "generating" | "ready" | "error" | "cancelled"; error?: string }
function contextKey(page: PageSession | null, options: OutlineOptions): string {
  const roi = page?.annotations.find(a => a.id === options.roiId);
  return JSON.stringify([options.enabled !== false, page?.source.page_id, page?.source.source_image_hash,
    page?.roi_revision, page?.geometry_revision, roi?.id, roi?.revision, roi?.review_status, roi?.validity,
    options.boundaryPolicy, options.boundaryNotes ?? "", options.calibration]);
}
function vectorsForRegion(page: PageSession, box: readonly number[]): VectorSegment[] {
  const w = page.source.source_width, h = page.source.source_height;
  const left = box[1] * w / 1000, top = box[0] * h / 1000, right = box[3] * w / 1000, bottom = box[2] * h / 1000;
  const margin = Math.max(right - left, bottom - top) * 0.08;
  return (page.source.vector_segments ?? []).filter(({ start, end }) => Math.max(start.x, end.x) >= left - margin
    && Math.min(start.x, end.x) <= right + margin && Math.max(start.y, end.y) >= top - margin
    && Math.min(start.y, end.y) <= bottom + margin)
    .sort((a, b) => Math.hypot(b.end.x - b.start.x, b.end.y - b.start.y) - Math.hypot(a.end.x - a.start.x, a.end.y - a.start.y))
    .slice(0, 2000).map(segment => ({ start: { ...segment.start }, end: { ...segment.end } }));
}

export function useOutlineDetection(session: ReturnType<typeof useRoiSession>, options: OutlineOptions, client = roiClient) {
  const [state, setState] = useState<{ key: string; feedback: Feedback | null; result: OutlineResponse | null;
    requestReview?: () => void; wallChoice?: WallChoice }>(
    { key: "", feedback: null, result: null });
  const active = useRef<{ id: string; key: string; controller: AbortController } | null>(null);
  const latestOptions = useRef(options);
  latestOptions.current = options;
  const key = contextKey(session.activePage, options);
  const { review: pendingReview, begin, stop, reset, select } = useOutlineReview(key, client);
  const restarting = useServiceRestarting(client);
  useEffect(() => {
    const request = active.current;
    if (request && request.key !== key) { request.controller.abort(); active.current = null; }
    // Do not resurrect a settled result or a cancelled spinner when returning to an old context.
    setState(previous => previous.key && previous.key !== key ? { key, feedback: null, result: null } : previous);
  }, [key]);
  useEffect(() => () => { active.current?.controller.abort(); active.current = null; }, []);

  const cancel = useCallback(() => {
    stop();
    const request = active.current;
    if (!request) return;
    request.controller.abort();
    active.current = null;
    setState(previous => ({ ...previous, feedback: { status: "cancelled" } }));
  }, [stop]);
  const dismiss = useCallback(() => {
    cancel();
    reset();
    setState({ key: "", feedback: null, result: null });
  }, [cancel, reset]);

  const generate = async () => {
    const page = session.getActivePage();
    const chosen = latestOptions.current;
    const roi = page?.annotations.find(a => a.id === chosen.roiId && a.kind === "roof_roi"
      && a.review_status === "accepted" && a.validity === "current");
    if (!client.enabled || chosen.enabled === false || !page || !roi || active.current) return;
    reset();
    const requestKey = contextKey(page, chosen);
    if ((chosen.boundaryNotes ?? "").length > 1000) {
      setState({ key: requestKey, result: null, feedback: { status: "error", error: "Boundary notes must be at most 1,000 characters." } });
      return;
    }
    const request: OutlineRequest = { schema_version: "outline-1", page_id: page.source.page_id,
      request_id: crypto.randomUUID(), source_image_hash: page.source.source_image_hash,
      roi_revision: page.roi_revision, geometry_revision: page.geometry_revision,
      roi: { id: roi.id, revision: roi.revision, box_2d: [...roi.box_2d] }, boundary_policy: chosen.boundaryPolicy,
      boundary_notes: chosen.boundaryNotes ?? "", vector_segments: vectorsForRegion(page, roi.box_2d) };
    if (import.meta.env.VITE_OUTLINE_V9_ENABLED === "true") {
      request.construction = outlineConstruction(page.source.vector_segments ?? [], page.source.dimension_labels ?? [],
        page.source.source_width, page.source.source_height, roi.box_2d);
    }
    const controller = new AbortController();
    active.current = { id: request.request_id, key: requestKey, controller };
    const isCurrent = () => !controller.signal.aborted && active.current?.id === request.request_id
      && contextKey(session.getActivePage(), latestOptions.current) === requestKey;
    const update = (feedback: Feedback, result: OutlineResponse | null = null) => setState({ key: requestKey, feedback, result });
    update({ status: "uploading" });
    try {
      const receipt = await client.uploadPage(page.source, controller.signal);
      if (!isCurrent()) return;
      update({ status: "generating" });
      const result = await client.generateOutline(request, controller.signal);
      if (!isCurrent()) return;
      const current = session.getActivePage();
      const error = current ? outlineResponseError(current, result) : "The selected page changed.";
      if (error) throw new Error(error);
      update({ status: "ready" }, result);
      if (client.outlineReviewEnabled && result.proposals.length && (result.status === "complete" || result.status === "needs_review")) {
        const start: OutlineReviewStart = { schema_version: "outline-review-2", request_id: crypto.randomUUID(),
          ...(chosen.calibration && { calibration: chosen.calibration }),
          upload_id: receipt.upload_id, outline: request };
        const requestReview = () => void begin({ start, original: result, file: chosen.reviewFile, currentPage: () => {
          const current = session.getActivePage();
          return contextKey(current, latestOptions.current) === requestKey ? current : null;
        }, invalidate: () => update({ status: "error", error: "review_context_mismatch" }) });
        if (request.construction) {
          setState(previous => previous.result === result ? { ...previous, requestReview } : previous);
        } else {
          requestReview();
        }
      }
    } catch (error) {
      if (!isCurrent()) return;
      update({ status: "error", error: error instanceof RoiApiError ? error.code
        : error instanceof Error ? error.message : "Outline generation failed." });
    } finally {
      if (active.current?.id === request.request_id) active.current = null;
    }
  };

  const result = state.key === key ? state.result : null;
  const feedback = state.key === key ? state.feedback : null;
  const review = pendingReview?.original === result ? pendingReview : undefined;
  const comparison = review?.result ? { original: result, result: review.result, selection: review.selection ?? "original" } : undefined;
  const wallChoice = result?.measured_alternative ? state.wallChoice : undefined;
  const latest = useRef({ result, review, wallChoice });
  latest.current = { result, review, wallChoice };
  const chooseWall = (choice: WallChoice) => {
    if (!result?.measured_alternative || review?.progress || latest.current.result !== result || latest.current.review !== review) return;
    if (review) reset();
    setState(previous => previous.result === result ? { ...previous, wallChoice: choice } : previous);
  };
  const apply = (replacementIds: string[]): string | null => {
    const page = session.getActivePage();
    if (!page || !result || options.enabled === false || result !== latest.current.result || review !== latest.current.review
      || wallChoice !== latest.current.wallChoice || contextKey(page, latestOptions.current) !== state.key) {
      return "Generate and review an outline first.";
    }
    if (review?.progress) return "Finish or stop review before using an outline.";
    if (review && !review.selection) return "Choose Original or Reviewed before using an outline.";
    const prepared = prepareOutlineApplication(page, result, replacementIds, comparison, wallChoice);
    if (prepared.error) return prepared.error;
    session.dispatch({ type: "apply_outline", page_id: page.source.page_id, result, replace_outline_ids: replacementIds,
      review: comparison, wallChoice });
    if (session.getActivePage()?.geometry_revision !== page.geometry_revision + 1) return "The drawing changed. Generate a new outline.";
    dismiss();
    return null;
  };
  const canUndo = Boolean(session.activePage?.outline_undo && session.activePage.outline_undo.applied_revision === session.activePage.revision);
  const undo = () => {
    const page = session.getActivePage();
    if (page) session.dispatch({ type: "undo_outline", page_id: page.source.page_id });
    dismiss();
  };
  const busy = feedback?.status === "uploading" || feedback?.status === "generating";
  const wallComparison = result?.measured_alternative && !review ? { original: result, selection: wallChoice } : undefined;
  const proposals = wallComparison?.selection === "measured" ? measuredProposals(result)
    : comparison?.selection === "reviewed" ? comparison.result.proposals : result?.proposals;
  const requestReview = result && !review && state.requestReview && (!wallComparison || wallChoice === "original")
    ? () => {
      if (latest.current.result === result && !latest.current.review && latest.current.wallChoice === wallChoice) {
        state.requestReview();
      }
    } : undefined;
  return { generate, cancel, dismiss, result, review, comparison, proposals, select, stop, feedback, busy,
    wallComparison, chooseWall, requestReview,
    restarting: (busy || Boolean(review?.progress)) && restarting, apply, undo, canUndo };
}
