import { describe, expect, it } from "vitest";
import { outlineReviewResponseSchema } from "@/integrations/roi/outlineReviewContracts";
import { outlineRequest, outlineResponse } from "@/test/outline";
import { syntheticAnnotation, syntheticPage } from "@/test/roi";
import type { OutlineReviewApplication, OutlineReviewResult } from "@/types/outlineReview";
import type { PageSession } from "@/types/roi";
import valid from "../../tests/fixtures/outline-review-valid.json";
import { currentOutlineReviews } from "./outlineReviewHistory";
import { outlineReviewError, prepareOutlineApplication } from "./outlineSession";
import { initialRoiState, roiSessionReducer } from "./roiSession";

const page_id = "page-1";
const roi_id = "roof-1";
function setup() {
  const state = roiSessionReducer(initialRoiState, { type: "activate", source: syntheticPage(),
    scale: { paperSize: "A1", scaleRatio: 50 } });
  return roiSessionReducer(state, { type: "add", page_id,
    annotation: syntheticAnnotation(roi_id, { box_2d: [80, 80, 540, 700] }) });
}

function application(page: PageSession, selection: OutlineReviewApplication["selection"] = "reviewed",
  replace_outline_ids: string[] = []) {
  const result = outlineReviewResponseSchema.parse(valid.revised) as OutlineReviewResult;
  const original = outlineResponse({ ...outlineRequest(page), request_id: `base-${page.revision}` },
    result.proposals[0].proposed_points);
  original.proposals[0].id = result.proposals[0].id;
  result.identity = { ...result.identity, base_request_id: original.request_id, source_image_hash: original.source_image_hash,
    roi_revision: original.roi_revision, geometry_revision: original.geometry_revision };
  return { type: "apply_outline" as const, page_id, result: original, replace_outline_ids, review: { selection, result } };
}

describe("Step 3 whole-proposal review", () => {
  it("records the chosen geometry once, preserving both runs, and restores the previous decision with undo", () => {
    let state = setup();
    const revised = application(state.pages[page_id]);
    state = roiSessionReducer(state, revised);
    const before = state.pages[page_id];
    expect(before.drawing.outlines[0].points).toHaveLength(4);
    expect(before.outline_reviews).toHaveLength(1);
    expect(roiSessionReducer(state, revised)).toBe(state);
    revised.review.result.issues[0].explanation = "mutated";
    revised.result.proposals[0].points.pop();
    const [record] = currentOutlineReviews(before);
    expect(record.original.proposals[0].points).toHaveLength(8);
    expect(record.result.issues).toEqual(valid.revised.issues);
    expect(record.original.run.provider_attempts).toBe(1);
    expect(record.result.run.provider_attempts).toBe(2);
    expect(record.edges.filter(e => e.inferred)).toHaveLength(1);

    const original = application(before, "original");
    expect(roiSessionReducer(state, original)).toBe(state);
    original.replace_outline_ids.push(before.drawing.outlines[0].id);
    state = roiSessionReducer(state, original);
    const page = state.pages[page_id];
    expect(page.drawing.outlines[0].points).toHaveLength(8);
    expect(page.outline_reviews).toHaveLength(2);
    const live = currentOutlineReviews(page);
    expect(live.map(r => r.selection)).toEqual(["original"]);
    expect(live[0].edges.some(e => e.inferred)).toBe(false);
    expect(live[0].edges.filter(e => e.issue_ids.includes("issue-1"))).toHaveLength(5);
    state = roiSessionReducer(state, { type: "undo_outline", page_id });
    expect(state.pages[page_id].drawing).toEqual(before.drawing);
    expect(currentOutlineReviews(state.pages[page_id])).toEqual([record]);
    expect(roiSessionReducer(state, { type: "undo_outline", page_id })).toBe(state);
  });

  it("maps split exteriors, closing spans and omitted sections without attributing evidence to cut edges", () => {
    let state = setup();
    const drawing = state.pages[page_id].drawing;
    const other = { id: "other", page_id, roi_id: "other-roof",
      points: [{ x: 600, y: 100 }, { x: 700, y: 100 }, { x: 700, y: 200 }, { x: 600, y: 200 }] };
    const old = { id: "old", page_id, roi_id, points: valid.revised.proposals[0].points };
    const cutout = { id: "cut", page_id, roi_id,
      points: [{ x: 50, y: 180 }, { x: 350, y: 180 }, { x: 350, y: 220 }, { x: 50, y: 220 }] };
    state = roiSessionReducer(state, { type: "drawing", page_id, drawing: { ...drawing, outlines: [old, other], holes: [cutout],
      drainage_edges: [{ outline_id: old.id, edge_index: 2 }, { outline_id: other.id, edge_index: 1 }] } });
    for (const kind of ["penetration", "rainwater_outlet"] as const) {
      state = roiSessionReducer(state, { type: "add", page_id, annotation: syntheticAnnotation(kind, { kind, roi_id,
        outline_id: old.id, box_2d: [200, 200, 220, 220], anchor: { x: 160, y: 120 } }) });
    }
    const action = application(state.pages[page_id], "reviewed", [old.id]);
    const { result } = action.review;
    result.issues.push({ ...result.issues[0], issue_id: "wrap", start_edge: 7, end_edge: 0, decision: "defer" });
    result.omitted_sections.push({ proposal_id: "outline-1", start_edge: 6, end_edge: 6 });
    state = roiSessionReducer(state, action);
    const page = state.pages[page_id];
    expect(page.drawing.outlines).toHaveLength(3);
    expect(page.drawing.outlines[0]).toEqual(other);
    expect(page.drawing.drainage_edges).toEqual([{ outline_id: other.id, edge_index: 1 }]);
    expect(page.annotations.filter(a => a.kind !== "roof_roi").map(a => a.validity)).toEqual(["needs_review", "needs_review"]);
    const [{ edges, applied }] = currentOutlineReviews(page);
    expect(applied).toHaveLength(2);
    expect(edges).toHaveLength(6);
    expect(edges.filter(e => e.issue_ids.includes("wrap")).map(e => e.source_index).sort()).toEqual([0, 3, 3]);
    expect(edges.filter(e => e.omitted).map(e => e.source_index)).toEqual([2]);
    expect(edges.filter(e => e.inferred)).toHaveLength(2);
    for (const edge of edges.filter(e => e.inferred)) {
      const points = page.drawing.outlines.find(o => o.id === edge.outline_id)!.points;
      expect(points[edge.edge_index].x).toBe(300);
      expect(points[(edge.edge_index + 1) % points.length].x).toBe(300);
      expect(edge.issue_ids).toEqual([]);
    }
  });

  it("remaps a collinear handle and retires live warnings on meaningful edits while keeping history", () => {
    let state = setup();
    state = roiSessionReducer(state, application(state.pages[page_id]));
    const drawing = state.pages[page_id].drawing;
    const [outline] = drawing.outlines;
    const split = (x: number) => ({ ...drawing, outlines: [{ ...outline,
      points: [...outline.points.slice(0, 2), { x, y: 200 }, ...outline.points.slice(2)] }] });
    state = roiSessionReducer(state, { type: "drawing", page_id, drawing: split(300) });
    expect(currentOutlineReviews(state.pages[page_id])[0].edges.filter(e => e.inferred).map(e => e.edge_index)).toEqual([1, 2]);
    state = roiSessionReducer(state, { type: "drawing", page_id, drawing: split(301) });
    expect(currentOutlineReviews(state.pages[page_id])).toEqual([]);
    expect(state.pages[page_id].outline_reviews).toHaveLength(1);
  });

  it("keeps separate components associated by identity even after clipping reorders the exteriors", () => {
    let state = setup();
    const action = application(state.pages[page_id]);
    const points = [{ x: 400, y: 100 }, { x: 500, y: 100 }, { x: 500, y: 200 }, { x: 400, y: 200 }];
    const second = { ...outlineResponse(outlineRequest(state.pages[page_id]), points).proposals[0], id: "outline-2" };
    action.result.proposals.push(second);
    const zero = { added_px2: 0, removed_px2: 0 };
    action.review.result.proposals.unshift({ ...second, inferred_edges: [], area_vs_fitted: zero, area_vs_proposed: zero });
    // Keep every component and any part of a shared cutout on an unselected roof.
    const before = state.pages[page_id];
    const other = { id: "other", page_id, roi_id: "other-roof",
      points: [{ x: 320, y: 60 }, { x: 380, y: 60 }, { x: 380, y: 240 }, { x: 320, y: 240 }] };
    const blocked = { ...before, drawing: { ...before.drawing, outlines: [],
      holes: [{ id: "excluded", page_id, roi_id, points }] } };
    expect(prepareOutlineApplication(blocked, action.result, [], action.review).error).toContain("entire proposed roof component");
    const crossing = { ...before, drawing: { ...before.drawing, outlines: [other],
      holes: [{ id: "shared", page_id, roi_id: null,
        points: [{ x: 250, y: 120 }, { x: 450, y: 120 }, { x: 450, y: 180 }, { x: 250, y: 180 }] }] } };
    expect(prepareOutlineApplication(crossing, action.result, [], action.review).error).toContain("unselected roof");
    state = roiSessionReducer(state, action);
    const page = state.pages[page_id];
    expect(page.drawing.outlines).toHaveLength(2);
    const [{ edges }] = currentOutlineReviews(page);
    expect(edges).toHaveLength(8);
    const secondId = page.drawing.outlines.find(o => o.points[0].x === 400)!.id;
    expect(edges.filter(e => e.outline_id === secondId).map(e => e.proposal_id)).toEqual(Array(4).fill(second.id));
    state = roiSessionReducer(state, { type: "drawing", page_id,
      drawing: { ...page.drawing, outlines: page.drawing.outlines.filter(o => o.id === secondId) } });
    expect(currentOutlineReviews(state.pages[page_id])[0].edges.some(e => e.inferred)).toBe(false);
  });

  it.each(["unchanged", "inconclusive"] as const)("allows only Original for a %s review and retains the outcome", status => {
    const state = setup(), action = application(state.pages[page_id]);
    const result = outlineReviewResponseSchema.parse(valid[status]) as OutlineReviewResult;
    action.review.result = { ...result, identity: action.review.result.identity };
    expect(roiSessionReducer(state, action)).toBe(state);
    action.review.selection = "original";
    const applied = roiSessionReducer(state, action);
    const [review] = currentOutlineReviews(applied.pages[page_id]);
    expect(review.result.status).toEqual(status);
    expect(review.edges.filter(e => e.omitted)).toHaveLength(status === "inconclusive" ? 5 : 0);
    const changed = roiSessionReducer(applied,
      { type: "review", page_id, id: roi_id, patch: { label: "Edited roof" } });
    expect(currentOutlineReviews(changed.pages[page_id])).toEqual([]);
  });

  it("rejects stale reviews, invalid spans, missing components, changed proposal history and out-of-region edits", () => {
    const state = setup(), page = state.pages[page_id];
    for (const breakResult of [
      (r: OutlineReviewResult) => { r.identity.base_request_id = "earlier"; },
      (r: OutlineReviewResult) => { r.identity.boundary_policy = "roof_deck"; },
      (r: OutlineReviewResult) => { r.issues[0].end_edge = 8; },
      (r: OutlineReviewResult) => { r.omitted_sections.push({ proposal_id: "missing", start_edge: 0, end_edge: 0 }); },
      (r: OutlineReviewResult) => { r.proposals.pop(); },
      (r: OutlineReviewResult) => { r.proposals[0].proposed_points[0].x++; },
      (r: OutlineReviewResult) => { r.proposals[0].points[0].x = 10; },
    ]) {
      const action = application(page);
      breakResult(action.review.result);
      expect(outlineReviewError(page, action.result, action.review.result)).toBeTruthy();
      expect(roiSessionReducer(state, action)).toBe(state);
    }
  });

  it("checks other roofs against the selected scope, including added area", () => {
    const state = setup(), page = state.pages[page_id];
    const other = { id: "other", page_id, roi_id: "other-roof",
      points: [{ x: 297, y: 150 }, { x: 299, y: 150 }, { x: 299, y: 180 }, { x: 297, y: 180 }] };
    const changed = { ...page, drawing: { ...page.drawing, outlines: [other] } };
    const { result, review } = application(changed);
    expect(prepareOutlineApplication(changed, result, [], review).error).toContain("overlaps");
    expect(prepareOutlineApplication(changed, result, [other.id], review).error).toContain("this roof region");
    expect(prepareOutlineApplication(changed, result, [], { ...review, selection: "original" }).error).toBeNull();
  });
});
