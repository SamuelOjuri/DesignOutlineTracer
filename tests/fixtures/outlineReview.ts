import { createHash } from "node:crypto";
import { expect, type Page, type Request } from "@playwright/test";
import type { OutlineRequest, OutlineResponse } from "../../src/types/outline";
import type {
  OutlineReviewContinue, OutlineReviewIdentity, OutlineReviewNeedsEvidence, OutlineReviewResult, OutlineReviewStart,
} from "../../src/types/outlineReview";
import type { Point } from "../../src/types/roof";

// The large roof in createPenetrationPlanPdf has a real return on the right. The
// first pass also follows two false offsets along the continuous upper boundary.
export const reviewed = [{ x: 60, y: 120 }, { x: 260, y: 120 }, { x: 260, y: 200 },
  { x: 140, y: 200 }, { x: 140, y: 320 }, { x: 60, y: 320 }];
export const original = [reviewed[0], { x: 135, y: 120 }, { x: 135, y: 132 }, { x: 180, y: 132 },
  { x: 180, y: 112 }, { x: 220, y: 112 }, { x: 220, y: 120 }, ...reviewed.slice(1)];
const neighbour = [{ x: 390, y: 40 }, { x: 510, y: 40 }, { x: 510, y: 100 }, { x: 390, y: 100 }];
const edges = (ring: Point[]) => ring.map((_, index) => ({ index, support: 1, source: "vector" as const, ambiguous: false }));
const schema_version = "outline-review-2";
const upload_id = "outline-upload";
const part = (request: Request) => new Response(new Uint8Array(request.postDataBuffer()!), {
  headers: { "content-type": request.headers()["content-type"] },
}).formData();

function identity({ outline, request_id, calibration }: OutlineReviewStart): OutlineReviewIdentity {
  const fingerprint = createHash("sha256");
  if (calibration) {
    const { start, end, distance, tolerance_mm, unit } = calibration;
    fingerprint.update([outline.page_id, outline.source_image_hash, outline.roi.id, outline.roi.revision,
      outline.roi_revision, unit, ""].join("|"));
    const values = Buffer.alloc(48);
    [start.x, start.y, end.x, end.y, distance, tolerance_mm].forEach((value, i) => values.writeDoubleBE(value, i * 8));
    fingerprint.update(values);
  } else fingerprint.update("uncalibrated");
  return {
    review_id: request_id, base_request_id: outline.request_id, page_id: outline.page_id, upload_id,
    source_image_hash: outline.source_image_hash, roi_id: outline.roi.id, roi_annotation_revision: outline.roi.revision,
    roi_revision: outline.roi_revision, geometry_revision: outline.geometry_revision, boundary_policy: outline.boundary_policy,
    boundary_notes_hash: createHash("sha256").update(outline.boundary_notes).digest("hex"),
    calibration_hash: fingerprint.digest("hex"),
  };
}

function inspect(id: OutlineReviewIdentity, request_id: string, step: number): OutlineReviewNeedsEvidence {
  return {
    schema_version, identity: id, request_id, step, continuation_id: `inspect-${step}`, status: "needs_evidence",
    expires_at_ms: Date.now() + 90_000,
    tiles: [{ tile_id: `upper-${step}`, max_side_px: 512, max_strokes: 4000, max_png_bytes: 1_000_000,
      source_bounds: step === 1 ? { left: 75, top: 110, right: 240, bottom: 145 }
        : { left: 128, top: 112, right: 204, bottom: 152 } }],
  };
}

function decision(id: OutlineReviewIdentity, request_id: string, clean: boolean): OutlineReviewResult {
  const area = { added_px2: 540, removed_px2: 320 };
  const proposal_id = "perimeter";
  return {
    schema_version, identity: id, request_id, status: clean ? "unchanged" : "revised",
    reason_code: clean ? "no_risks" : "continuous_face",
    explanation: clean ? "All four sides follow the drawing." : "The upper line continues across both offsets.",
    proposals: clean ? [] : [{ id: proposal_id, points: reviewed, proposed_points: original, edges: edges(reviewed),
      warnings: [], inferred_edges: [0], area_vs_fitted: area, area_vs_proposed: area }],
    issues: clean ? [] : [
      { proposal_id, issue_id: "upper", decision: "select", start_edge: 1, end_edge: 5, reason_code: "continuous_face",
        explanation: "A continuous line joins the upper corners.", evidence_ids: ["upper-2"],
        comparison: [
          { original: true, joins: ["drawn", "partial"], continuous_px: 150, inferred_px: 0, turns: 6,
            face: "original", measurement: "unavailable" },
          { original: false, joins: ["drawn", "drawn"], continuous_px: 196, inferred_px: 4, turns: 0,
            face: "connected", measurement: "unavailable" },
        ] },
      { proposal_id, issue_id: "return", decision: "defer", start_edge: 9, end_edge: 9, reason_code: "ambiguous",
        explanation: "Check which face encloses the return.", evidence_ids: [] },
    ],
    omitted_sections: [], warnings: [],
    run: { duration_ms: 10, provider_attempts: clean ? 0 : 2, tool_actions: clean ? 0 : 2,
      initial_views: clean ? 0 : 1, additional_views: clean ? 0 : 1 },
  };
}

/** A clean neighbouring roof and a disputed roof requiring two real PDF.js crops. */
export async function mockOutlineReviews(page: Page, holdDecision = false) {
  const outlines: OutlineRequest[] = [];
  let resume: () => void, finished: () => void;
  const held = new Promise<void>(resolve => { resume = resolve; });
  const sent = new Promise<void>(resolve => { finished = resolve; });
  const api = {
    starts: [] as OutlineReviewStart[], batches: [] as OutlineReviewContinue[], cancellations: [] as string[],
    invalidIdentity: false,
    release: async () => { resume(); await sent; },
  };
  const headers = { "access-control-allow-origin": "*", "access-control-allow-headers": "authorization, content-type",
    "access-control-allow-methods": "POST, DELETE, OPTIONS" };
  await page.route("http://127.0.0.1:4199/api/roi/v1/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === "OPTIONS") return route.fulfill({ status: 204, headers });
    if (request.method() === "DELETE") {
      const start = api.starts.find(s => path.endsWith(`/pages/${s.outline.page_id}/outline-reviews/${s.request_id}`));
      expect(start).toBeDefined();
      api.cancellations.push(start!.request_id);
      return route.fulfill({ status: 204, headers });
    }
    expect(request.method()).toBe("POST");
    if (path.endsWith("/pages")) {
      const context = JSON.parse(String((await part(request)).get("context")));
      return route.fulfill({ headers, json: { page: context, upload_id, expires_in_seconds: 900 } });
    }
    if (path.endsWith("/outlines")) {
      const base = request.postDataJSON() as OutlineRequest;
      outlines.push(base);
      const points = base.roi.box_2d[1] > 500 ? neighbour : original;
      const response: OutlineResponse = {
        schema_version: "outline-1", page_id: base.page_id, request_id: base.request_id, source_image_hash: base.source_image_hash,
        roi_revision: base.roi_revision, geometry_revision: base.geometry_revision, roi_id: base.roi.id,
        roi_annotation_revision: base.roi.revision, boundary_policy: base.boundary_policy, status: "complete",
        proposals: [{ id: "perimeter", points, proposed_points: points, edges: edges(points), warnings: [] }], warnings: [],
        crop: { x: 0, y: 0, width: 600, height: 400, inference_width: 600, inference_height: 400 },
        run: { model: "synthetic", prompt_version: "roof-outline-v1", algorithm_version: "fit", settings: {},
          duration_ms: 1, cached: false, provider_attempts: 1 },
      };
      return route.fulfill({ headers, json: response });
    }
    if (path.endsWith("/outline-reviews")) {
      const start = request.postDataJSON() as OutlineReviewStart;
      expect(start.outline).toEqual(outlines.at(-1));
      expect(start.upload_id).toBe(upload_id);
      api.starts.push(start);
      expect(start.schema_version).toBe(schema_version);
      const id = identity(start);
      if (api.invalidIdentity) id.roi_revision++;
      return route.fulfill({ headers, json: start.outline.roi.box_2d[1] > 500
        ? decision(id, start.request_id, true) : inspect(id, start.request_id, 1) });
    }
    const start = api.starts.at(-1)!;
    expect(path).toBe(`/api/roi/v1/pages/${start.outline.page_id}/outline-reviews/${start.request_id}/continue`);
    const body = await part(request);
    const batch = JSON.parse(String(body.get("metadata"))) as OutlineReviewContinue;
    const id = identity(start);
    const step = api.batches.filter(previous => previous.identity.review_id === id.review_id).length + 1;
    expect(batch).toMatchObject({ identity: id, step, continuation_id: `inspect-${step}` });
    const [tile] = batch.evidence;
    const png = body.get(tile.tile_id) as File;
    expect(png.type).toBe("image/png");
    expect(tile).toMatchObject({ tile_id: `upper-${step}`, status: "available", vector_status: "complete",
      png_sha256: createHash("sha256").update(new Uint8Array(await png.arrayBuffer())).digest("hex"),
      png_bytes: png.size, width: 512, strokes: expect.arrayContaining([expect.objectContaining({ id: expect.any(String) })]) });
    api.batches.push(batch);
    if (step === 1) return route.fulfill({ headers, json: inspect(id, batch.request_id, 2) });
    if (holdDecision) await held;
    await route.fulfill({ headers, json: decision(id, batch.request_id, false) });
    finished();
  });
  return api;
}
