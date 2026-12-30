import { z } from "zod";
import type {
  OutlineReviewContinue, OutlineReviewIdentity, OutlineReviewResponse, OutlineReviewStart, ReviewCalibration, ReviewTileRequest,
} from "@/types/outlineReview";
import { sha256 } from "@/utils/roiSource";
import { hash, identifier } from "./contracts";
import { boundaryPolicySchema, outlineRequestSchema, outlineResponseSchema } from "./outlineContracts";

export const MAX_REVIEW_BYTES = 12 * 1024 * 1024;
export const MAX_REVIEW_PIXELS = 8_000_000;
export const MAX_REVIEW_LABELS = 64;
const count = z.number().int().nonnegative();
const finite = z.number().finite();
const pixel = finite.min(0).max(10_000_000);
const point = z.object({ x: pixel, y: pixel }).strict();
const segment = z.object({ start: point, end: point }).strict();
const nonzero = ({ start, end }: z.infer<typeof segment>) => start.x !== end.x || start.y !== end.y;
const unique = (values: unknown[]) => new Set(values).size === values.length;
// Pydantic limits text by Unicode code points, including characters outside the BMP.
const text = (maximum: number) => z.string().refine(value => Array.from(value).length <= maximum);
const explanation = text(500).refine(value => /\P{White_Space}/u.test(value));
const warnings = z.array(text(500).refine(value => value.length > 0)).max(50);

const distance = finite.positive().max(100_000_000);
const calibration = segment.extend({
  page_id: identifier, source_image_hash: hash, roi_id: identifier, roi_annotation_revision: count.positive(),
  roi_revision: count, unit: z.enum(["mm", "m"]), distance, tolerance_mm: distance,
  confirmed_single_scale: z.literal(true),
}).refine(c => Math.hypot(c.start.x - c.end.x, c.start.y - c.end.y) >= 1
  && c.tolerance_mm < c.distance * (c.unit === "m" ? 1000 : 1), "Invalid review calibration");
const message = z.object({ schema_version: z.enum(["outline-review-1", "outline-review-2"]), request_id: identifier }).strict();
const start = message.extend({
  upload_id: identifier,
  calibration: calibration.optional(),
  outline: outlineRequestSchema.extend({
    boundary_notes: text(1000).default(""),
    vector_segments: z.array(segment.refine(nonzero)).max(2000).default([]),
  }),
}).refine(value => value.request_id !== value.outline.request_id, "Review requires a new request ID")
  .refine(({ schema_version, calibration: c, outline }) => !c || (schema_version === "outline-review-2"
    && c.page_id === outline.page_id && c.source_image_hash === outline.source_image_hash
    && c.roi_id === outline.roi.id && c.roi_annotation_revision === outline.roi.revision
    && c.roi_revision === outline.roi_revision), "Stale review calibration");

const identity = z.object({
  review_id: identifier, base_request_id: identifier, page_id: identifier, upload_id: identifier,
  source_image_hash: hash, roi_id: identifier, roi_annotation_revision: count.positive(),
  roi_revision: count, geometry_revision: count, boundary_policy: boundaryPolicySchema, boundary_notes_hash: hash,
  calibration_hash: hash.optional(),
}).strict().refine(id => id.review_id !== id.base_request_id, "Review and base request IDs must differ");

const transition = message.extend({ identity });
const validVersion = (value: z.infer<typeof transition>) =>
  (value.schema_version === "outline-review-2") === Boolean(value.identity.calibration_hash);
const step = transition.extend({ step: count.min(1).max(5), continuation_id: identifier });
const bounds = z.object({ left: pixel, top: pixel, right: pixel, bottom: pixel }).strict()
  .refine(b => b.left < b.right && b.top < b.bottom, "Invalid source bounds");
const tileSide = count.min(1).max(1536);
const pngBytes = count.min(1).max(MAX_REVIEW_BYTES);
const tileRequest = z.object({
  tile_id: identifier, source_bounds: bounds, max_side_px: tileSide, max_png_bytes: pngBytes, max_strokes: count.max(4000),
}).strict();
const tileRequests = z.array(tileRequest).min(1).max(3)
  .refine(tiles => unique(tiles.map(t => t.tile_id)), "Duplicate tile ID");
const needsEvidence = step.extend({
  status: z.literal("needs_evidence"), expires_at_ms: count.positive().safe(),
  tiles: tileRequests,
}).refine(value => (value.step === 1) === (value.request_id === value.identity.review_id), "Invalid review step")
  .refine(value => value.step === 1 || value.tiles.length <= 2, "Invalid tile request batch");

const stroke = segment.extend({ id: identifier, start_clipped: z.boolean(), end_clipped: z.boolean() }).refine(nonzero);
const label = segment.extend({ id: z.string().regex(/^pdf_text_[0-9]{1,6}$/), value: distance,
  unit: z.enum(["mm", "m", "unknown"]) }).refine(nonzero);
// The source frame already includes PDF rotation. Rendering a tile only scales and translates it.
const transform = z.tuple([finite.positive(), z.literal(0), z.literal(0), finite.positive(), finite, finite]);
const near = (a: number, b: number) => Math.abs(a - b) <= 1e-6;
const available = z.object({
  status: z.literal("available"), tile_id: identifier, source_bounds: bounds, width: tileSide, height: tileSide,
  source_to_tile: transform, tile_to_source: transform, png_sha256: hash, png_bytes: pngBytes,
  vector_status: z.enum(["complete", "truncated", "raster_only", "unavailable", "not_requested"]),
  strokes: z.array(stroke).max(4000),
  labels: z.array(label).max(MAX_REVIEW_LABELS).optional(),
}).strict().refine(tile => {
  const { left, top, right, bottom } = tile.source_bounds;
  const [sx, , , sy, tx, ty] = tile.source_to_tile;
  const [ix, , , iy, ox, oy] = tile.tile_to_source;
  return near(left * sx + tx, 0) && near(top * sy + ty, 0)
    && near(right * sx + tx, tile.width) && near(bottom * sy + ty, tile.height)
    && near(ox, left) && near(oy, top)
    && near(tile.width * ix + ox, right) && near(tile.height * iy + oy, bottom);
}, "Tile transforms must map the exact source bounds in both directions")
  .refine(tile => tile.strokes.length === 0 || (["complete", "truncated"].includes(tile.vector_status)
    && unique(tile.strokes.map(s => s.id))), "Invalid stroke evidence")
  .refine(({ labels, strokes, vector_status, source_bounds: box }) => !labels || (vector_status === "complete"
    && unique([...labels, ...strokes].map(s => s.id))
    && labels.every(l => [l.start, l.end].every(p => p.x >= box.left && p.x <= box.right
      && p.y >= box.top && p.y <= box.bottom))), "Invalid dimension labels");
const unavailable = z.object({
  status: z.literal("unavailable"), tile_id: identifier,
  reason: z.enum(["file_unavailable", "render_failed", "limit_exceeded", "unsupported"]),
}).strict();
const continuation = step.extend({
  evidence: z.array(z.union([available, unavailable])).min(1).max(3),
}).refine(value => value.request_id !== value.identity.review_id && value.request_id !== value.identity.base_request_id,
  "Continuation requires a new request ID")
  .refine(value => validVersion(value) && (value.schema_version === "outline-review-2"
    || value.evidence.every(t => t.status !== "available" || !t.labels)), "Invalid review version")
  .refine(value => (value.step === 1 || value.evidence.length <= 2) && unique(value.evidence.map(t => t.tile_id)),
    "Invalid evidence batch")
  .refine(value => {
    let pixels = 0;
    let bytes = 0;
    for (const tile of value.evidence) {
      if (tile.status !== "available") continue;
      pixels += tile.width * tile.height;
      bytes += tile.png_bytes;
    }
    return pixels <= MAX_REVIEW_PIXELS && bytes <= MAX_REVIEW_BYTES;
  }, "Evidence exceeds continuation limits");

const edgeIndex = count.max(127);
const areaDifference = z.object({ added_px2: finite.nonnegative(), removed_px2: finite.nonnegative() }).strict();
const ring = z.array(point).min(3).max(128);
const proposal = outlineResponseSchema.innerType().shape.proposals.element.omit({ checks: true }).extend({
  points: ring.refine(points => unique(points.map(p => [p.x, p.y].join(","))), "Repeated vertex"),
  proposed_points: ring, warnings, inferred_edges: z.array(edgeIndex).max(128),
  area_vs_fitted: areaDifference, area_vs_proposed: areaDifference,
}).refine(p => p.points.length === p.edges.length && p.edges.every((edge, i) => edge.index === i)
  && unique(p.inferred_edges) && p.inferred_edges.every(i => i < p.edges.length), "Invalid edge mapping");
const section = z.object({ proposal_id: identifier, start_edge: edgeIndex, end_edge: edgeIndex }).strict();
const join = z.enum(["drawn", "raster", "inferred", "partial", "missing"]);
const summary = z.object({
  original: z.boolean(), joins: z.tuple([join, join]), continuous_px: finite.nonnegative(),
  inferred_px: finite.nonnegative(), turns: count.max(128),
  face: z.enum(["original", "connected", "interior", "exterior", "mixed"]),
  measurement: z.enum(["verified", "conflict", "unverified", "unavailable"]),
}).strict();
const issue = section.extend({
  issue_id: identifier, decision: z.enum(["keep", "select", "defer"]), reason_code: identifier,
  explanation, evidence_ids: z.array(identifier).max(32).refine(unique),
  comparison: z.array(summary).min(1).max(2).refine(items =>
    items.every((p, index) => p.original === (index === 0))).optional(),
}).refine(i => i.decision === "defer" || i.evidence_ids.length > 0, "Decision requires evidence");
const terminal = transition.extend({
  status: z.enum(["unchanged", "revised", "inconclusive"]), reason_code: identifier, explanation,
  proposals: z.array(proposal).max(8), issues: z.array(issue).max(128), omitted_sections: z.array(section).max(128),
  warnings, run: z.object({
    duration_ms: finite.nonnegative(), provider_attempts: count.max(2), tool_actions: count.max(8),
    initial_views: count.max(3), additional_views: count.max(2),
  }).strict(),
}).refine(result => {
  const revised = result.status === "revised";
  return revised === (result.proposals.length > 0) && revised === result.issues.some(i => i.decision === "select")
    && result.issues.every(i => !i.comparison || result.schema_version === "outline-review-2");
}, "Only revised results include proposals and selected paths")
  .refine(result => {
    const ids = new Set(result.proposals.map(p => p.id));
    return ids.size === result.proposals.length && unique(result.issues.map(i => i.issue_id))
      && (result.status !== "revised" || [...result.issues, ...result.omitted_sections].every(s => ids.has(s.proposal_id)));
  }, "Invalid proposal or issue identity");
const response = z.union([needsEvidence, terminal])
  .refine(validVersion, "Invalid review version")
  .refine(value => value.request_id !== value.identity.base_request_id, "Response cannot reuse the base request ID");

// With strictNullChecks off Zod infers optional keys and variadic tuples.
// All fields are present and all tuples are fixed length after validation.
type FixedTuple<T> = T extends [infer Head, ...infer Tail] ? [Head, ...FixedTuple<Tail>] : [];
type RequiredFields<T> = T extends [unknown, ...unknown[]] ? FixedTuple<T>
  : T extends object ? { [K in keyof T]-?: RequiredFields<T[K]> } : T;
function contract<S extends z.ZodTypeAny>(schema: S): z.ZodType<RequiredFields<z.output<S>>, z.ZodTypeDef, unknown> {
  return schema;
}
export const outlineReviewStartSchema: z.ZodType<OutlineReviewStart, z.ZodTypeDef, unknown> = contract(start);
export const reviewTileRequestsSchema: z.ZodType<ReviewTileRequest[], z.ZodTypeDef, unknown> = contract(tileRequests);
export const outlineReviewContinueSchema: z.ZodType<OutlineReviewContinue, z.ZodTypeDef, unknown> = contract(continuation);
export const outlineReviewResponseSchema: z.ZodType<OutlineReviewResponse, z.ZodTypeDef, unknown> = contract(response);

/** Fixed field order, ASCII IDs and big-endian doubles match ReviewCalibration.fingerprint. */
export async function calibrationFingerprint(c?: ReviewCalibration) {
  const encoder = new TextEncoder();
  if (!c) return sha256(encoder.encode("uncalibrated").buffer);
  const scope = encoder.encode([c.page_id, c.source_image_hash, c.roi_id, c.roi_annotation_revision,
    c.roi_revision, c.unit, ""].join("|"));
  const values = [c.start.x, c.start.y, c.end.x, c.end.y, c.distance, c.tolerance_mm];
  const bytes = new Uint8Array(scope.length + values.length * 8);
  bytes.set(scope);
  const view = new DataView(bytes.buffer, scope.length);
  values.forEach((value, i) => view.setFloat64(i * 8, value || 0));
  return sha256(bytes.buffer);
}

export async function outlineReviewIdentity(request: OutlineReviewStart): Promise<OutlineReviewIdentity> {
  return {
    review_id: request.request_id, base_request_id: request.outline.request_id,
    page_id: request.outline.page_id, upload_id: request.upload_id,
    source_image_hash: request.outline.source_image_hash, roi_id: request.outline.roi.id,
    roi_annotation_revision: request.outline.roi.revision, roi_revision: request.outline.roi_revision,
    geometry_revision: request.outline.geometry_revision, boundary_policy: request.outline.boundary_policy,
    boundary_notes_hash: await sha256(new TextEncoder().encode(request.outline.boundary_notes).buffer),
    ...(request.schema_version === "outline-review-2" && { calibration_hash: await calibrationFingerprint(request.calibration) }),
  };
}

/** Match a response to the exact start or continuation that produced it. */
export async function parseOutlineReviewResponse(request: OutlineReviewStart | OutlineReviewContinue, payload: unknown) {
  const expected = "identity" in request ? request.identity : await outlineReviewIdentity(request);
  return outlineReviewResponseSchema.refine(reply =>
    reply.request_id === request.request_id && reply.schema_version === request.schema_version
    && Object.entries(expected).every(([key, value]) => reply.identity[key] === value)
    && (reply.status !== "needs_evidence" || !("step" in request)
      || (reply.step === request.step + 1 && reply.continuation_id !== request.continuation_id)),
  "Review response does not match the request").parse(payload);
}
