import { z } from "zod";
import { box, hash, identifier } from "./contracts";

const point = z.object({ x: z.number().finite().nonnegative(), y: z.number().finite().nonnegative() }).strict();
const ring = z.array(point).min(3).max(128);
const warnings = z.array(z.string().max(500)).max(50);
const edgeIndex = z.number().int().min(0).max(127);
const fraction = z.number().finite().min(0).max(1);
const check = z.object({
  edge: edgeIndex, start: fraction, end: fraction, vertex: edgeIndex.optional(),
  category: z.enum(["construction", "continuation", "positioning"]),
  source: z.enum(["vector", "raster", "dimension", "geometry"]),
  code: z.string().regex(/^[a-z_]{1,64}$/), reason: z.string().min(1).max(500), action: z.string().min(1).max(500),
}).strict();
const edge = z.object({ index: edgeIndex, support: fraction,
  source: z.enum(["vector", "raster", "unsupported"]), ambiguous: z.boolean() }).strict();
const corner = z.number().int().min(0).max(3);
const measuredAlternative = z.object({
  points: z.array(point).length(4), edges: z.array(edge).length(4), wall_edge: corner,
  projections: z.array(z.object({
    edge: corner, vertex: corner, length_px: z.number().positive().max(48),
  }).strict()).max(8),
  dimensions: z.array(z.object({
    value: z.number().positive().max(100_000_000), unit: z.enum(["mm", "m", "unknown"]),
  }).strict()).length(2),
}).strict().superRefine(({ points, edges, wall_edge, projections }, context) => {
  if (edges.some((e, i) => e.index !== i) || !edges[wall_edge]?.ambiguous
    || new Set(projections.map(p => [p.edge, p.vertex].join(","))).size !== projections.length
    || projections.some(p => {
      const next = (p.edge + 1) % 4;
      const a = points[p.edge], b = points[next];
      return !a || !b || !edges[p.edge]?.ambiguous || (p.vertex !== p.edge && p.vertex !== next)
        || p.length_px >= Math.hypot(a.x - b.x, a.y - b.y);
    })) context.addIssue({ code: z.ZodIssueCode.custom, message: "Invalid measured wall evidence" });
});
export const boundaryPolicySchema = z.enum(["inner_parapet", "roof_deck", "outer_roof"]);
export const outlineRequestSchema = z.object({
  schema_version: z.literal("outline-1"), page_id: identifier, request_id: identifier, source_image_hash: hash,
  roi_revision: z.number().int().nonnegative(), geometry_revision: z.number().int().nonnegative(),
  roi: z.object({ id: identifier, revision: z.number().int().positive(), box_2d: box }).strict(),
  boundary_policy: boundaryPolicySchema, boundary_notes: z.string().max(1000),
  vector_segments: z.array(z.object({ start: point, end: point }).strict()).max(2000),
  construction: z.object({
    version: z.literal("v9"),
    labels: z.array(z.object({
      id: z.string().regex(/^pdf_text_[0-9]{1,6}$/), start: point, end: point,
      value: z.number().positive().max(100_000_000), unit: z.enum(["mm", "m", "unknown"]),
    }).strict()).max(64),
    strokes: z.array(z.object({ start: point, end: point }).strict()).max(800),
  }).strict().optional(),
}).strict();
export const outlineResponseSchema = z.object({
  schema_version: z.literal("outline-1"), page_id: identifier, request_id: identifier, source_image_hash: hash,
  roi_revision: z.number().int().nonnegative(), geometry_revision: z.number().int().nonnegative(),
  roi_id: identifier, roi_annotation_revision: z.number().int().positive(), boundary_policy: boundaryPolicySchema,
  status: z.enum(["complete", "needs_review", "no_outline", "roi_too_tight"]),
  proposals: z.array(z.object({
    id: identifier, points: ring, proposed_points: ring, warnings,
    edges: z.array(edge).min(3).max(128), checks: z.array(check).max(128 * 21).optional(),
  }).strict()).max(8), warnings,
  measured_alternative: measuredAlternative.optional(),
  crop: z.object({ x: z.number().finite().nonnegative(), y: z.number().finite().nonnegative(),
    width: z.number().finite().positive(), height: z.number().finite().positive(),
    inference_width: z.number().int().positive(), inference_height: z.number().int().positive() }).strict(),
  run: z.object({ model: z.string().min(1).max(100), prompt_version: z.string().min(1).max(100),
    algorithm_version: z.string().min(1).max(100), settings: z.record(z.unknown()), duration_ms: z.number().finite().nonnegative(),
    cached: z.boolean(), provider_attempts: z.number().int().min(0).max(2) }).strict(),
}).strict().superRefine((value, context) => {
  if ((value.status === "complete" || value.status === "needs_review") !== (value.proposals.length > 0)) {
    context.addIssue({ code: z.ZodIssueCode.custom, message: "Outline status does not match proposals" });
  }
  if (new Set(value.proposals.map(p => p.id)).size !== value.proposals.length) {
    context.addIssue({ code: z.ZodIssueCode.custom, message: "Duplicate proposal identity" });
  }
  if (value.measured_alternative && (value.status !== "needs_review" || value.proposals.length !== 1
    || value.boundary_policy !== "inner_parapet" || value.run.algorithm_version !== "source-supported-outline-v9")) {
    context.addIssue({ code: z.ZodIssueCode.custom, message: "Invalid measured wall context" });
  }
  for (const proposal of value.proposals) {
    if (proposal.edges.length !== proposal.points.length || proposal.edges.some((edge, index) => edge.index !== index)) {
      context.addIssue({ code: z.ZodIssueCode.custom, message: "Invalid edge evidence mapping" });
    }
    if (!proposal.checks && value.run.settings.fitting_revision === 11) {
      context.addIssue({ code: z.ZodIssueCode.custom, message: "Missing fitted outline checks" });
    }
    if (proposal.checks) {
      const flagged = new Set(proposal.checks.map(c => c.edge));
      if (value.run.algorithm_version !== "source-supported-outline-v9"
        || (flagged.size > 0 && value.status !== "needs_review")
        || proposal.checks.some(c => c.edge >= proposal.points.length || c.start >= c.end
          || !proposal.warnings.includes(c.code) || !value.warnings.includes(c.code)
          || (c.vertex !== undefined && !(c.vertex === c.edge && c.start === 0)
            && !(c.vertex === (c.edge + 1) % proposal.points.length && c.end === 1)))
        || proposal.edges.some(e => e.ambiguous !== flagged.has(e.index)
          || (!e.ambiguous && (e.source === "unsupported" || e.support < 0.55)))) {
        context.addIssue({ code: z.ZodIssueCode.custom, message: "Invalid fitted outline checks" });
      }
    }
  }
});
