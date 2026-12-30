import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import type { PageSession, RoiAnnotation } from "@/types/roi";
import type { OutlineBoundaryPolicy, OutlineProposal, OutlineResponse, WallChoice } from "@/types/outline";
import { OUTLINE_CHECKS } from "@/utils/outlineAppearance";
import { outlineCheckPoints } from "@/utils/outlineComparison";
import type { ReviewCalibration, ReviewSourceBounds } from "@/types/outlineReview";
import { OutlineCalibration } from "./OutlineCalibration";
import { Loader2, WandSparkles, Undo2 } from "lucide-react";
import { SERVICE_RESTART_MESSAGE, SERVICE_RESTART_RETRYING } from "@/integrations/roi/serviceRestart";
import { AppliedOutlineReviews, OutlineComparisonPanel, type OutlineReviewControls } from "./OutlineComparisonPanel";

const restartMessage = `${SERVICE_RESTART_MESSAGE} Your drawing is unchanged; try again in a minute.`;
const issueMessages: Record<string, string> = {
  storage_unavailable: restartMessage,
  storage_starting: restartMessage,
  provider_not_configured: "Outline generation is unavailable. Configure the annotation service or continue with the manual tools.",
  network_error: "Could not reach the annotation service. Your drawing is unchanged.",
  request_timeout: "Outline generation timed out. Your drawing is unchanged; you can try again.",
  provider_timeout: "Outline generation timed out. Your drawing is unchanged; you can try again.",
  malformed_output: "The model did not return a usable outline. Try again or continue manually.",
  truncated_output: "The model response was incomplete. Try again or continue manually.",
  invalid_response: "The service returned an invalid outline. Your drawing is unchanged.",
  invalid_contract: "The service returned an incompatible outline. Check that the frontend and backend are updated.",
  call_budget_exceeded: "The annotation service's configured call limit has been reached. Manual tools remain available.",
  page_not_found: "The uploaded page has expired. Generate again to upload a fresh copy.",
  review_context_mismatch: "The uploaded page or original proposal changed. Generate a new outline.",
  feature_disabled: "The server has not enabled this outline feature.",
  dimension_face_conflict: "The highlighted boundary differs from a dimensioned wall face. Check the witness marks.",
  dimension_continuation_unresolved: "Check where the dimensioned face ends before continuing the highlighted edge.",
  dimension_scale_conflict: "Dimensions suggest different scales. Check the units and the highlighted edges.",
  dimension_projection_limit: "The dimensioned face ends too far from the highlighted join to extend safely. Check the far wall in the detail.",
  drawn_return_retained: "The linework shows a return. Check that it displaces the insulation at board level.",
  junction_tie_in_unverified: "The lines do not establish a unique junction. Check the rounded corner, wall layer and tie-in detail.",
  junction_faces_compete: "Several overlapping faces could form this junction. Check which face meets the existing wall before changing the corner.",
  junction_end_conflict: "The wall ends at a nearby face. Check which layer meets the insulation at this corner.",
  wall_face_aligned: "A wall face was aligned using the drawn corners. Check the adjusted outline.",
  roi_too_tight: "The roof appears to extend beyond this region. Review the region before generating again.",
  unsupported_edges: "Some edges have little supporting linework. Review the orange dashed edges.",
  ambiguous_edges: "Some edges have more than one plausible position. Review the orange dashed edges.",
  ambiguous_parallel_edges: "Several nearby lines could define the boundary. Review the orange dashed edges against the selected boundary convention.",
  unsupported_boundary_segments: "Some edges have little supporting linework. Review the orange dashed edges.",
  inferred_boundary_segments: "The drawing does not show the full boundary. Check the inferred sections marked with violet dashes.",
  fitting_rejected: "The initial shape was retained where fitting would change the geometry too much. Check the perimeter before using it.",
  local_fitting_limited: "Some edges at a corner were retained because fitting would move that corner too far. Review those orange dashed edges; other supported edges were fitted separately.",
  corner_steps_straightened: "A small step traced at a corner was squared off. Check that corner against the drawing.",
  boundary_steps_straightened: "A small step between nearby boundary lines was aligned to a continuous drawn roof edge. Check the straightened side against the drawing.",
  boundary_edges_recovered: "An unsupported edge was aligned to a continuous drawn boundary joining both adjoining sides. Check the adjusted edge against the drawing.",
  boundary_alignment_corrected: "Boundary edges were aligned using connected drawing lines and the selected boundary convention. Review the adjusted perimeter before using it.",
  boundary_connections_unverified: "Some edges or corner connections could not be verified against the drawing. Review the orange dashed edges before using the outline.",
  boundary_position_unverified: "Check the exact line position and where the wall ends at the corner.",
  boundary_policy_unverified: "Some drawn edges may follow a different face from the selected boundary convention. Review the orange dashed edges against the insulation scope.",
  boundary_continuity_ambiguous: "A small step may switch between different boundary lines. Review the orange dashed edges at that junction against the drawing.",
  outline_repaired: "The model's perimeter crossed itself and was repaired. Check the repaired area against the drawing.",
  clipped_to_roi: "The perimeter overshot the roof region slightly and was trimmed to it. Check the trimmed edge.",
  thin_features_removed: "Thin spikes or slots in the model's perimeter were removed. Check the affected edges.",
  component_conflict: "Fitting would join separate roof components. Their initial shapes were retained for review.",
  roi_boundary_contact: "The perimeter touches the roof-region border. Check that the whole insulation scope is included.",
  scope_outside_roi: "The proposed roof extends outside the accepted region. Review the region before generating again.",
  invalid_outline_geometry: "The model's perimeter is not a valid polygon. Try again or continue with the manual tools.",
  outline_generation_failed: "The perimeter could not be generated. Your drawing is unchanged; try again or continue manually.",
  raster_fallback: "Review the suggested perimeter against the drawing before using it.",
  possible_truncation: "The model response may be incomplete. Check that every roof component is included.",
};

function describeIssue(issue: string) {
  return issueMessages[issue] ?? issue.replace(/_/g, " ");
}

const sources = { dimension: "Dimension", vector: "PDF lines", raster: "Page image", geometry: "Geometry" };

function FittedChecks({ proposals, zoom }: { proposals: OutlineProposal[]; zoom?: (bounds: ReviewSourceBounds) => void }) {
  return <ol aria-label="Fitted outline checks" className="max-h-72 divide-y overflow-y-auto rounded-md border text-xs">
    {proposals.flatMap(({ id, points, checks }, component) => checks?.map((check, index) => {
      const { label, color, dash } = OUTLINE_CHECKS[check.category];
      const location = (proposals.length > 1 ? `Outline ${component + 1}, ` : "")
        + (check.vertex === undefined ? `Edge ${check.edge + 1}` : `Corner ${check.vertex + 1}`);
      return <li key={`${id}-${index}`} className="space-y-1 p-2">
        <div className="flex items-center gap-1 font-semibold">
          <svg width="22" height="6" aria-hidden="true"><line x2="22" y1="3" y2="3" strokeWidth="3"
            stroke={color} strokeDasharray={dash} strokeLinecap={check.category === "positioning" ? "round" : "butt"} /></svg>
          {label}
        </div>
        <div className="flex items-center justify-between gap-2 text-muted-foreground">
          <span>{location} · {sources[check.source]}</span>
          {zoom && <Button variant="link" className="h-auto p-0 text-xs" aria-label={`Zoom to ${location}, ${label}`}
            onClick={() => {
              const [a, b] = outlineCheckPoints(points, check);
              zoom({ left: Math.min(a.x, b.x), top: Math.min(a.y, b.y), right: Math.max(a.x, b.x), bottom: Math.max(a.y, b.y) });
            }}>Zoom</Button>}
        </div>
        <p>{check.reason} {check.action}</p>
      </li>;
    }) ?? [])}
  </ol>;
}

export interface OutlineGenerationPanelProps {
  page: PageSession;
  regions: RoiAnnotation[];
  regionLabels: Record<string, string>;
  /** Accepted regions that already have an outline on the page. */
  outlinedIds: ReadonlySet<string>;
  roiId: string | null;
  onRoiChange: (id: string) => void;
  policy: OutlineBoundaryPolicy;
  onPolicyChange: (policy: OutlineBoundaryPolicy) => void;
  notes: string;
  onNotesChange: (notes: string) => void;
  result: OutlineResponse | null;
  reviewControls?: OutlineReviewControls;
  requestReview?: () => void;
  wallChoice?: WallChoice;
  chooseWall?: (choice: WallChoice) => void;
  zoomToWall?: (bounds: ReviewSourceBounds) => void;
  calibration?: ReviewCalibration;
  onCalibrationChange?: (value?: ReviewCalibration) => void;
  sourceCanvas?: HTMLCanvasElement;
  busy: boolean;
  /** A request is waiting for the annotation service to finish restarting. */
  restarting?: boolean;
  feedback: { status: string; error?: string } | null;
  generate: () => void;
  cancel: () => void;
  dismiss: () => void;
  apply: (replaceIds: string[]) => string | null;
  undo: () => void;
  canUndo: boolean;
  onReviewRegion: () => void;
}

export function OutlineGenerationPanel(props: OutlineGenerationPanelProps) {
  const { page, regions, regionLabels, outlinedIds, roiId, result, busy, feedback } = props;
  const targetLabel = roiId ? regionLabels[roiId] : null;
  const target = regions.find(region => region.id === roiId);
  const [replacements, setReplacements] = useState<string[]>([]);
  const [applyError, setApplyError] = useState<string | null>(null);
  const [applied, setApplied] = useState<{ id: string; label: string } | null>(null);
  const remaining = regions.filter(region => !outlinedIds.has(region.id));
  const advanced = applied && roiId && roiId !== applied.id && !outlinedIds.has(roiId);
  const available = page.drawing.outlines.filter(outline => !outline.roi_id || outline.roi_id === roiId);
  const review = props.reviewControls?.review;
  const wall = !review && result?.measured_alternative;
  const reviewed = review?.selection === "reviewed";
  const visible = reviewed ? review.result : result;
  const measured = wall && props.wallChoice === "measured";
  const localCodes = new Set(visible?.proposals.flatMap(p => p.checks?.map(c => c.code) ?? []));
  const warnings = [...new Set([...(visible?.warnings ?? []), ...(visible?.proposals.flatMap(p => p.warnings) ?? []),
    ...(review?.result?.warnings ?? [])])].filter(code => !localCodes.has(code));
  const awaitingChoice = Boolean((review && !review.selection) || (wall && !props.wallChoice));
  // Replacement consent and any application error belong to one proposal only.
  useEffect(() => { setReplacements([]); setApplyError(null); }, [result?.request_id, review?.selection, props.wallChoice]);
  const usable = Boolean(result?.proposals.length && result.status !== "roi_too_tight" && result.status !== "no_outline");
  const generate = () => { setApplyError(null); setApplied(null); props.generate(); };

  return <section aria-label="Automatic outline" className="mb-5 space-y-3 border-b border-border pb-5">
    <h3 className="text-base font-semibold">Automatic outline</h3>
    {regions.length === 0 ? <>
      <p className="text-sm text-muted-foreground">Accept a roof area to generate its insulation perimeter. Manual tools are also available.</p>
      <Button variant="outline" onClick={props.onReviewRegion}>Review roof areas</Button>
    </> : <>
      <label className="block text-sm font-medium">Select roof area to outline
        <select aria-label="Select roof area to outline" className="mt-1 block w-full rounded-md border border-input bg-background p-2"
          value={roiId ?? ""} onChange={event => { setReplacements([]); setApplied(null); setApplyError(null); props.onRoiChange(event.target.value); }}>
          {regions.map(region => {
            const label = regionLabels[region.id];
            const customLabel = region.label.trim();
            return <option key={region.id} value={region.id}>
              {label}{customLabel && customLabel.toLowerCase() !== "roof_roi" && customLabel !== label ? ` — ${customLabel}` : ""}
              {outlinedIds.has(region.id) ? " (outlined)" : ""}
            </option>;
          })}
        </select>
      </label>
      <p className="text-xs text-muted-foreground" data-testid="outline-progress">
        {regions.length - remaining.length} of {regions.length} roof area{regions.length === 1 ? "" : "s"} outlined
        {remaining.length ? `. Still to outline: ${remaining.map(region => regionLabels[region.id]).join(", ")}.` : "."}
      </p>
      <label className="block text-sm font-medium">Boundary to follow
        <select aria-label="Boundary to follow" className="mt-1 block w-full rounded-md border border-input bg-background p-2"
          value={props.policy} onChange={event => { setApplied(null); props.onPolicyChange(event.target.value as OutlineBoundaryPolicy); }}>
          <option value="inner_parapet">Insulation edge / inner parapet face</option>
          <option value="roof_deck">Roof deck edge</option>
          <option value="outer_roof">Outer roof edge</option>
        </select>
      </label>
      <p className="text-xs text-muted-foreground">Choose the edge that defines this job's insulation scope. Rooflights are reviewed separately.</p>
      <details>
        <summary className="cursor-pointer text-sm">Boundary guidance (optional)</summary>
        <label className="block mt-2 text-sm">Exceptions or edges to follow
          <textarea aria-label="Boundary guidance" value={props.notes} maxLength={1000} rows={3}
            onChange={event => { setApplied(null); props.onNotesChange(event.target.value); }}
            className="mt-1 w-full rounded-md border border-input bg-background p-2" />
        </label>
      </details>
      {props.reviewControls && props.onCalibrationChange && props.sourceCanvas && target &&
        <OutlineCalibration key={JSON.stringify([target.id, target.revision, page.roi_revision, page.source.source_image_hash])}
          page={page} region={target} source={props.sourceCanvas} calibration={props.calibration}
          onChange={props.onCalibrationChange} />}
      <p className="text-xs text-muted-foreground">Generation sends a detailed crop and a page overview to the annotation model.
        {import.meta.env.VITE_OUTLINE_V9_ENABLED === "true" && " V9 may also send selected wall lines and numeric dimensions."}
        {props.reviewControls && " Review may send additional close-ups of this roof area."}</p>
      <div className="flex flex-wrap gap-2">
        <Button onClick={generate} disabled={busy || Boolean(review?.progress) || !roiId} className="flex-1">
          {busy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <WandSparkles className="mr-2 h-4 w-4" />}
          {busy ? "Generating outline..." : targetLabel ? `Generate ${targetLabel} outline` : "Generate outline"}
        </Button>
        {busy && <Button variant="outline" onClick={props.cancel}>Cancel</Button>}
      </div>
      <div aria-live="polite" className="text-sm">
        {props.restarting && <p>{SERVICE_RESTART_RETRYING}</p>}
        {feedback?.status === "error" && <p role="alert" className="text-destructive">{describeIssue(feedback.error ?? "Outline generation failed.")}</p>}
        {feedback?.status === "cancelled" && <p>Generation cancelled. Your drawing is unchanged.</p>}
        {result?.status === "no_outline" && <p>No usable perimeter was found. Refine the boundary guidance or use the manual tools.</p>}
        {result?.status === "roi_too_tight" && <p>{issueMessages.roi_too_tight}</p>}
        {usable && <p>{wall ? "Two options for one outline." : `${result!.proposals.length} suggested outline${result!.proposals.length === 1 ? "" : "s"}.`}{" "}
          {measured || visible?.proposals.some(p => p.checks) ? "Blue shows the proposal."
            : "Blue shows the proposal, and orange dashed edges need review."}</p>}
        {applied && !result && <p>{applied.label} outline applied. {advanced
          ? `${targetLabel} is selected next.` : "Use the existing tools for any further adjustments."}</p>}
      </div>
      {wall && <fieldset className="space-y-2 rounded-md border border-border p-3 text-sm">
        <legend className="px-1 font-medium">Check both wall joins</legend>
        <p>Does the insulation continue through {result.proposals[0].points.length === 8 ? "both recesses" : "the disputed section"} at board level?</p>
        <p className="text-xs text-muted-foreground">
          The measured option follows {wall.dimensions.map(d => d.unit === "unknown" ? `${d.value} (unit unspecified)` : `${d.value} ${d.unit}`).join(" and ")}.
          {" "}Violet circles mark the joins. Green stripes show added scope and red cross-hatching shows removed scope.
        </p>
        {wall.projections.length > 0 && <p className="text-xs font-medium text-violet-800 dark:text-violet-300">
          Check the projected lengths in violet dashes ({wall.projections.map(p => p.length_px.toFixed(2)).join(", ")} px).
        </p>}
        {props.zoomToWall && <Button size="sm" variant="outline" onClick={() => {
          const points = [...wall.points, ...result.proposals[0].points];
          const xs = points.map(p => p.x), ys = points.map(p => p.y);
          props.zoomToWall({ left: Math.min(...xs), top: Math.min(...ys), right: Math.max(...xs), bottom: Math.max(...ys) });
        }}>Zoom to both options</Button>}
        {(["original", "measured"] as const).map(choice => <label key={choice} className="flex items-start gap-2">
          <input type="radio" name="wall-interpretation" checked={props.wallChoice === choice}
            onChange={() => props.chooseWall?.(choice)} />
          {choice === "original" ? "Keep original outline" : "Continue along measured wall"}
        </label>)}
        <p className="text-xs text-muted-foreground">{props.wallChoice === "measured" ? "Measured" : "Original"} outline shown.
          {" "}The grey dashed line shows the other option. Keep the original if the wall detail is unclear.</p>
      </fieldset>}
      {usable && props.requestReview && !review &&
        <Button variant="outline" onClick={props.requestReview}>Request AI review</Button>}
      {usable && review && <OutlineComparisonPanel {...props.reviewControls} />}
      {review && !review.progress && result?.measured_alternative &&
        <Button variant="outline" onClick={() => props.chooseWall?.("original")}>Return to wall comparison</Button>}
      {props.reviewControls && !result && !busy && <AppliedOutlineReviews page={page} roiId={roiId} />}
      {(warnings.length > 0 || (!measured && localCodes.size > 0)) && wall &&
        <p className="text-xs font-medium">Checks on the original outline</p>}
      {!measured && localCodes.size > 0 && <FittedChecks proposals={visible.proposals} zoom={props.zoomToWall} />}
      {warnings.length > 0 && <ul className="list-disc space-y-1 pl-4 text-xs text-muted-foreground">
        {warnings.map(warning => <li key={warning}>{describeIssue(warning)}</li>)}
      </ul>}
      {result?.status === "roi_too_tight" && <Button variant="outline" onClick={props.onReviewRegion}>Review roof areas</Button>}
      {usable && <>
        {available.length > 0 && <fieldset disabled={awaitingChoice} className="space-y-2 rounded-md border border-border p-2 text-sm">
          <legend className="px-1 font-medium">Existing outlines to replace</legend>
          <p className="text-xs text-muted-foreground">Leave unchecked to add a new outline. Other outlines are preserved.</p>
          {available.map(outline => <label key={outline.id} className="flex items-start gap-2">
            <input type="checkbox" checked={replacements.includes(outline.id)}
              onChange={event => setReplacements(previous => event.target.checked ? [...previous, outline.id] : previous.filter(id => id !== outline.id))} />
            <span>Outline {page.drawing.outlines.indexOf(outline) + 1}{outline.roi_id ? " (this roof area)" : " (manual)"}</span>
          </label>)}
        </fieldset>}
        <div className={`flex flex-wrap gap-2 ${review ? "sticky bottom-0 z-10 border-t bg-card py-2" : ""}`}>
          {applyError && <p role="alert" className="w-full text-sm text-destructive">{applyError}</p>}
          <Button size={review ? "sm" : "default"} onClick={() => {
            const appliedTo = roiId && targetLabel ? { id: roiId, label: targetLabel } : null;
            const error = props.apply(replacements.filter(id => available.some(outline => outline.id === id)));
            setApplyError(error); setApplied(error ? null : appliedTo);
            if (!error) setReplacements([]);
          }} disabled={busy || awaitingChoice}>Use outline</Button>
          <Button size={review ? "sm" : "default"} variant="outline" onClick={() => { props.dismiss(); setApplyError(null); }}>Discard proposal</Button>
        </div>
      </>}
    </>}
    {props.canUndo && <Button variant="outline" size="sm" onClick={() => { props.undo(); setApplied(null); setApplyError(null); }}>
      <Undo2 className="mr-2 h-4 w-4" />Undo generated outline
    </Button>}
  </section>;
}
