import type { OutlineBoundaryPolicy, OutlineProposal, OutlineRequest, OutlineResponse, VectorSegment } from "./outline";

interface ReviewMessage {
  schema_version: "outline-review-1" | "outline-review-2";
  request_id: string;
}

export interface ReviewCalibration extends VectorSegment {
  page_id: string;
  source_image_hash: string;
  roi_id: string;
  roi_annotation_revision: number;
  roi_revision: number;
  unit: "mm" | "m";
  distance: number;
  tolerance_mm: number;
  confirmed_single_scale: true;
}

/** The start request ID becomes the review ID. The server resolves the fitted outline. */
export interface OutlineReviewStart extends ReviewMessage {
  upload_id: string;
  outline: OutlineRequest;
  calibration?: ReviewCalibration;
}

export interface OutlineReviewIdentity {
  review_id: string;
  base_request_id: string;
  page_id: string;
  upload_id: string;
  source_image_hash: string;
  roi_id: string;
  roi_annotation_revision: number;
  roi_revision: number;
  geometry_revision: number;
  boundary_policy: OutlineBoundaryPolicy;
  boundary_notes_hash: string;
  calibration_hash?: string;
}

interface ReviewStep extends ReviewMessage {
  identity: OutlineReviewIdentity;
  step: number;
  continuation_id: string;
}

/** Source-page pixels in the original rendered viewport, including fractional origins. */
export interface ReviewSourceBounds {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface ReviewTileRequest {
  tile_id: string;
  source_bounds: ReviewSourceBounds;
  max_side_px: number;
  max_png_bytes: number;
  max_strokes: number;
}

export interface OutlineReviewNeedsEvidence extends ReviewStep {
  status: "needs_evidence";
  expires_at_ms: number;
  tiles: ReviewTileRequest[];
}

/** Original PDF stroke endpoints may extend beyond the requested bounds. */
export interface ReviewStroke extends VectorSegment {
  id: string;
  start_clipped: boolean;
  end_clipped: boolean;
}

/** The segment is the text baseline in source-page pixels. */
export interface DimensionLabel extends VectorSegment {
  id: string;
  value: number;
  unit: "mm" | "m" | "unknown";
}

export type ReviewTransform = readonly [a: number, b: number, c: number, d: number, e: number, f: number];

export interface AvailableReviewTile {
  status: "available";
  tile_id: string;
  source_bounds: ReviewSourceBounds;
  width: number;
  height: number;
  source_to_tile: ReviewTransform;
  tile_to_source: ReviewTransform;
  png_sha256: string;
  png_bytes: number;
  vector_status: "complete" | "truncated" | "raster_only" | "unavailable" | "not_requested";
  strokes: ReviewStroke[];
  labels?: DimensionLabel[];
}

export interface UnavailableReviewTile {
  status: "unavailable";
  tile_id: string;
  reason: "file_unavailable" | "render_failed" | "limit_exceeded" | "unsupported";
}

/** Multipart metadata only. PNG bytes travel separately. */
export interface OutlineReviewContinue extends ReviewStep {
  evidence: (AvailableReviewTile | UnavailableReviewTile)[];
}

export interface ReviewAreaDifference {
  added_px2: number;
  removed_px2: number;
}

export interface ReviewedOutlineProposal extends OutlineProposal {
  inferred_edges: number[];
  area_vs_fitted: ReviewAreaDifference;
  area_vs_proposed: ReviewAreaDifference;
}

/** Directed span of the fitted original. It can wrap around the closing edge. */
export interface ReviewSection {
  proposal_id: string;
  start_edge: number;
  end_edge: number;
}

type JoinSupport = "drawn" | "raster" | "inferred" | "partial" | "missing";
export interface ReviewPathSummary {
  original: boolean;
  joins: [JoinSupport, JoinSupport];
  continuous_px: number;
  inferred_px: number;
  turns: number;
  face: "original" | "connected" | "interior" | "exterior" | "mixed";
  measurement: "verified" | "conflict" | "unverified" | "unavailable";
}

export interface ReviewIssue extends ReviewSection {
  issue_id: string;
  decision: "keep" | "select" | "defer";
  reason_code: string;
  explanation: string;
  evidence_ids: string[];
  comparison?: ReviewPathSummary[];
}

export interface OutlineReviewResult extends ReviewMessage {
  identity: OutlineReviewIdentity;
  status: "unchanged" | "revised" | "inconclusive";
  reason_code: string;
  explanation: string;
  /** Only a revised result carries replacement rings. */
  proposals: ReviewedOutlineProposal[];
  issues: ReviewIssue[];
  omitted_sections: ReviewSection[];
  warnings: string[];
  run: {
    duration_ms: number;
    provider_attempts: number;
    tool_actions: number;
    initial_views: number;
    additional_views: number;
  };
}

export type OutlineReviewResponse = OutlineReviewNeedsEvidence | OutlineReviewResult;

/** The designer chooses one complete set of rings. The first pass keeps its own run metadata. */
export interface OutlineReviewApplication {
  result: OutlineReviewResult;
  selection: "original" | "reviewed";
}

/** Page-session history only. Applied exteriors can differ from either proposal after cutouts. */
export interface OutlineReviewRecord extends OutlineReviewApplication {
  original: OutlineResponse;
  applied: { outline_id: string; geometry_fingerprint: string }[];
}
