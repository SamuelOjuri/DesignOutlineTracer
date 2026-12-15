import { useMemo } from "react";
import { Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { OutlineReviewState } from "@/hooks/useOutlineReview";
import type { OutlineReviewApplication, ReviewIssue, ReviewSourceBounds } from "@/types/outlineReview";
import type { PageSession } from "@/types/roi";
import { additionalOmittedSections, reviewSectionBounds } from "@/utils/outlineComparison";
import { currentOutlineReviews } from "@/utils/outlineReviewHistory";

export interface OutlineReviewControls {
  review?: OutlineReviewState;
  select: (selection: OutlineReviewApplication["selection"]) => void;
  stop: () => void;
  zoom: (bounds: ReviewSourceBounds) => void;
}

const fallbackMessage = {
  stopped: "Review stopped. Check the original before using it.",
  failed: "Review unavailable. Check the original before using it.",
  expired: "Review timed out. Check the original before using it.",
};

function area(value: number) {
  return value > 0 && value < 0.1 ? "<0.1" : value.toLocaleString("en-GB", { maximumFractionDigits: 1 });
}

function BoundaryEvidence({ issue }: { issue: ReviewIssue }) {
  if (!issue.comparison) return null;
  const face = { original: "Fitted path", connected: "Connected path", interior: "Towards the roof interior",
    exterior: "Towards the outside", mixed: "Changes face" };
  return <details className="rounded border bg-muted/30 p-1.5">
    <summary className="cursor-pointer font-medium">Boundary evidence</summary>
    {issue.comparison.map(path => <div key={String(path.original)} className="mt-2 space-y-0.5">
      <p className="font-medium">{path.original ? "Original" : issue.decision === "select" ? "Reviewed" : "Alternative"}
        {" · "}{face[path.face]}</p>
      <p>Start join {path.joins[0]} · End join {path.joins[1]}</p>
      <p>{area(path.continuous_px)} px drawn · {area(path.inferred_px)} px inferred
        {" · "}{path.turns} {path.turns === 1 ? "turn" : "turns"}</p>
      <p>Measurement {path.measurement}</p>
    </div>)}
    {issue.evidence_ids.length > 0 && <p className="mt-2 text-muted-foreground">
      Evidence IDs {issue.evidence_ids.join(", ")}
    </p>}
  </details>;
}

export function OutlineComparisonPanel({ review, select, stop, zoom }: OutlineReviewControls) {
  if (!review) return null;
  const { original, progress, fallback, result, selection } = review;
  const revised = result?.status === "revised";
  const zoomButton = (bounds: ReviewSourceBounds | null) => bounds &&
    <Button size="sm" variant="outline" className="h-7 gap-1.5 px-2 text-xs" onClick={() => zoom(bounds)}>
      <Search className="h-3.5 w-3.5" aria-hidden />Zoom to issue
    </Button>;

  return <section aria-label="Outline review" className="space-y-2 text-sm">
    <div aria-live="polite" className="space-y-1">
      <h4 className="font-semibold">{revised ? "Compare proposals" : "Original proposal"}</h4>
      {progress && <p>{progress}</p>}
      {fallback && <p>{fallbackMessage[fallback]}</p>}
      {result && <p>{result.explanation}</p>}
    </div>
    {progress && <Button size="sm" variant="outline" onClick={stop}>Stop review</Button>}
    {revised && <>
      <fieldset>
        <legend className="mb-1 text-xs">{selection ? "Choose one complete proposal." : "Showing Original. Choose one proposal to use."}</legend>
        <div className="grid grid-cols-2 gap-2">
          {(["original", "reviewed"] as const).map(option => {
            const proposals = option === "original" ? original.proposals : result.proposals;
            const label = option === "original" ? "Original" : "Reviewed";
            return <label key={option} className={`cursor-pointer rounded-md border p-2 ${selection === option
              ? "border-primary bg-primary/5" : "border-border"}`}>
              <span className="flex items-center gap-1.5 font-medium">
                <input type="radio" name="outline-version" aria-label={label} value={option}
                  checked={selection === option} onChange={() => select(option)} />
                {label}
              </span>
              <span className="ml-5 text-xs text-muted-foreground">
                {proposals.reduce((n, p) => n + p.points.length, 0)} vertices
              </span>
            </label>;
          })}
        </div>
      </fieldset>
      <div className="space-y-1 text-xs">
        <p className="font-medium">Change from Original to Reviewed</p>
        <p className="flex items-center gap-2">
          <span aria-hidden className="h-3 w-4 rounded-sm bg-teal-100"
            style={{ backgroundImage: "repeating-linear-gradient(135deg, #0f766e 0 1px, transparent 1px 5px)" }} />
          Added scope (stripes)
          <strong className="ml-auto">{area(result.proposals.reduce((n, p) => n + p.area_vs_fitted.added_px2, 0))} px²</strong>
        </p>
        <p className="flex items-center gap-2">
          <span aria-hidden className="h-3 w-4 rounded-sm bg-rose-100"
            style={{ backgroundImage: "repeating-linear-gradient(45deg, #be123c 0 1px, transparent 1px 5px), repeating-linear-gradient(135deg, #be123c 0 1px, transparent 1px 5px)" }} />
          Removed scope (cross-hatch)
          <strong className="ml-auto">{area(result.proposals.reduce((n, p) => n + p.area_vs_fitted.removed_px2, 0))} px²</strong>
        </p>
      </div>
    </>}
    {result && <div className="max-h-64 space-y-2 overflow-y-auto text-xs [overflow-wrap:anywhere]">
      {result.warnings.map((warning, i) => <p key={i} className="font-medium">{warning}</p>)}
      {result.issues.map((issue, index) => <div key={issue.issue_id} className="space-y-1 border-t pt-2">
        <p className="font-medium">{issue.decision === "defer" ? `Check ${index + 1} · Unresolved`
          : issue.decision === "select" ? "Proposed change" : "Original retained"}</p>
        <p>{issue.explanation}</p>
        <BoundaryEvidence issue={issue} />
        {zoomButton(reviewSectionBounds(original.proposals, issue))}
      </div>)}
      {additionalOmittedSections(result).map((section, index) => <div key={index} className="space-y-1 border-t pt-2">
        <p>Omitted {index + 1} · This section still needs a manual check.</p>
        {zoomButton(reviewSectionBounds(original.proposals, section))}
      </div>)}
      {result.proposals.flatMap(p => p.inferred_edges.map(edge =>
        <div key={`${p.id}-${edge}`} className="space-y-1 border-t pt-2">
          <p>Inferred edge {edge + 1} · Check the violet dashes on Reviewed against the drawing.</p>
          {zoomButton(reviewSectionBounds(result.proposals, { proposal_id: p.id, start_edge: edge, end_edge: edge }))}
        </div>))}
    </div>}
  </section>;
}

/** Show notes for the applied drawing only while that perimeter still matches its record. */
export function AppliedOutlineReviews({ page, roiId }: { page: PageSession; roiId: string | null }) {
  const reviews = useMemo(() => currentOutlineReviews(page).filter(record => record.original.roi_id === roiId), [page, roiId]);
  return reviews.map(({ result, selection, edges }) => {
    const unresolved = new Set(result.issues.filter(issue => issue.decision === "defer").map(issue => issue.issue_id));
    const checks = edges.filter(e => e.inferred || e.omitted || e.issue_ids.some(id => unresolved.has(id)));
    return <details key={result.identity.review_id} className="space-y-1 text-xs">
      <summary className="cursor-pointer font-medium">
        Applied {selection} proposal · Review notes{checks.length ? ` (${checks.length} edge${checks.length === 1 ? "" : "s"} to check)` : ""}
      </summary>
      <p>{result.explanation}</p>
      {checks.map(edge => <p key={`${edge.outline_id}-${edge.edge_index}`}>
        Outline {page.drawing.outlines.findIndex(o => o.id === edge.outline_id) + 1}, edge {edge.edge_index + 1}
        {edge.inferred ? " · Inferred" : " · Unresolved"}
      </p>)}
      {result.issues.map(issue => <p key={issue.issue_id}>{issue.explanation}</p>)}
      {result.warnings.map((warning, i) => <p key={i}>{warning}</p>)}
    </details>;
  });
}
