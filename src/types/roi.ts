import type { DrawingScale, Outlet, Point } from "./roof";
import type { OutlineUndo, VectorSegment } from "./outline";
import type { DimensionLabel, OutlineReviewRecord } from "./outlineReview";

export type Box2D = readonly [ymin: number, xmin: number, ymax: number, xmax: number];
export type AnnotationKind = "roof_roi" | "penetration" | "rainwater_outlet";
export type ReviewStatus = "suggested" | "accepted" | "rejected";
export type AnnotationValidity = "current" | "needs_review";
export const penetrationSubtypes = ["rooflight", "vent", "flue", "access_hatch", "riser", "lift_overrun", "other_upstand", "unknown"] as const;
export type PenetrationSubtype = typeof penetrationSubtypes[number];
export interface PenetrationScope {
  roi_id: string;
  outline_id: string;
  outer: Point[];
  holes: Point[][];
}

export interface PageContext {
  readonly document_id: string;
  readonly file_name: string;
  readonly page_id: string;
  readonly page_index: number;
  readonly source_image_hash: string;
  readonly source_width: number;
  readonly source_height: number;
  readonly render_scale: number;
  readonly render_rotation: number;
  readonly render_version: string;
  readonly pdf_view_box: readonly number[];
}

export interface RenderedPdfPage extends PageContext {
  readonly source_blob: Blob;
  readonly vector_segments?: readonly VectorSegment[];
  readonly dimension_labels?: readonly DimensionLabel[];
}

export interface AnnotationEdit {
  revision: number;
  action: "edit" | "review" | "invalidate" | "undo";
}

export interface RoiAnnotation {
  id: string;
  page_id: string;
  kind: AnnotationKind;
  label: string;
  subtype?: PenetrationSubtype | "internal_outlet" | "parapet_outlet" | "scupper";
  box_2d: Box2D;
  proposed_box_2d: Box2D;
  /** Unclosed opening rings in immutable source-page pixels. Boxes remain localization envelopes. */
  footprint?: Point[];
  proposed_footprint?: Point[];
  footprint_source?: "model" | "vector" | "raster" | "manual" | "legacy_box";
  roi_id: string | null;
  origin: "gemini" | "manual";
  review_status: ReviewStatus;
  validity: AnnotationValidity;
  revision: number;
  edits: AnnotationEdit[];
  evidence?: string;
  warnings: string[];
  editor_object_id?: string;
  /** Outlet anchors are immutable-page source pixels, not screen or physical units. */
  anchor?: Point;
  proposed_anchor?: Point;
  outline_id?: string;
  scope_signature?: string;
  diameter?: number;
  diameter_confirmed?: boolean;
  deleted?: boolean;
}

export interface DetectionRequest {
  page_id: string;
  request_id: string;
  task: AnnotationKind;
  source_image_hash: string;
  roi_revision: number | null;
  geometry_revision: number;
  scope_signature?: string;
}

export interface DetectionRun extends DetectionRequest {
  model: string;
  prompt_version: string;
  schema_version: string;
  settings: Readonly<Record<string, unknown>>;
  started_at: string;
  duration_ms: number;
  status: "complete" | "no_detections" | "partial";
  warnings: string[];
}

export interface PagePolygon {
  id: string;
  page_id: string;
  roi_id: string | null;
  points: Point[];
  /** All clipped pieces retain their penetration identity and owning roof component. */
  annotation_id?: string;
  outline_id?: string;
}

export interface PageOutlet extends Outlet {
  page_id: string;
  annotation_id?: string;
}

export interface PageDrawing {
  outlines: PagePolygon[];
  holes: PagePolygon[];
  outlets: PageOutlet[];
  drainage_edges: { outline_id: string; edge_index: number }[];
  drawing_scale: DrawingScale;
}

export interface PageSession {
  source: RenderedPdfPage;
  annotations: RoiAnnotation[];
  roi_revision: number;
  geometry_revision: number;
  revision: number;
  pending: Partial<Record<AnnotationKind, DetectionRequest>>;
  used_request_ids: string[];
  runs: DetectionRun[];
  history: { id: string; index: number; before: RoiAnnotation | null; roi_revision: number; geometry_revision: number }[];
  drawing: PageDrawing;
  outline_reviews?: OutlineReviewRecord[];
  outline_undo?: OutlineUndo;
  outlet_history?: { annotations: RoiAnnotation[]; outlets: PageOutlet[]; scope_signature: string }[];
  outlet_scope_revision?: number;
}

export interface RoiSessionState {
  active_page_id: string | null;
  pages: Record<string, PageSession>;
}
