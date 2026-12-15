import type { OutlineProposal, OutlineResponse } from "@/types/outline";
import type { OutlineReviewApplication, OutlineReviewRecord, ReviewSection } from "@/types/outlineReview";
import type { PagePolygon, PageSession } from "@/types/roi";
import type { Point } from "@/types/roof";
import { onSegment } from "./outlineSession";
import { withoutCollinearVertices } from "./scopeGeometry";

// Fingerprint each reconciled exterior independently. Editing a different roof or adding
// a handle on a straight line must not detach evidence from an unchanged perimeter.
function fingerprint(outline: PagePolygon): string {
  return JSON.stringify([outline.page_id, outline.roi_id, withoutCollinearVertices(outline.points).map(p => [p.x, p.y])]);
}

export function captureOutlineReview(original: OutlineResponse, review: OutlineReviewApplication,
  generated: PagePolygon[]): OutlineReviewRecord {
  return {
    ...structuredClone({ original, result: review.result, selection: review.selection }),
    applied: generated.map(outline => ({ outline_id: outline.id, geometry_fingerprint: fingerprint(outline) })),
  };
}

/** A cutout may shorten or reverse an edge. A new cut edge or merged span has no single source. */
function sourceEdge(proposals: OutlineProposal[], start: Point, end: Point) {
  let match: { proposal: OutlineProposal; index: number } | undefined;
  for (const proposal of proposals) {
    const { points } = proposal;
    for (let index = 0; index < points.length; index++) {
      const a = points[index], b = points[(index + 1) % points.length];
      if (!onSegment(a, b, start) || !onSegment(a, b, end)) continue;
      if (match) return undefined;
      match = { proposal, index };
    }
  }
  return match;
}

function mappedEdges(record: OutlineReviewRecord, outline: PagePolygon) {
  const { original, result, selection } = record;
  const reviewed = selection === "reviewed";
  const selected = reviewed ? result.proposals : original.proposals;
  return outline.points.flatMap((a, edge_index) => {
    const b = outline.points[(edge_index + 1) % outline.points.length];
    const source = sourceEdge(selected, a, b);
    if (!source) return [];
    const proposal_id = source.proposal.id;
    const revised = reviewed && result.proposals.find(p => p.id === proposal_id);
    // Inference belongs to the revised path. Issues belong to the fitted original, so
    // match them separately and never carry an old edge number across a changed path.
    const fitted = reviewed ? sourceEdge(original.proposals, a, b) : source;
    const covers = (s: ReviewSection) => fitted && fitted.proposal.id === proposal_id && s.proposal_id === proposal_id
      && (s.start_edge <= s.end_edge ? fitted.index >= s.start_edge && fitted.index <= s.end_edge
        : fitted.index >= s.start_edge || fitted.index <= s.end_edge);
    return [{ outline_id: outline.id, edge_index, proposal_id, source_index: source.index,
      inferred: Boolean(revised && revised.inferred_edges.includes(source.index)),
      issue_ids: result.issues.filter(covers).map(i => i.issue_id), omitted: result.omitted_sections.some(covers) }];
  });
}

/** Only expose live edge references for matching components. Keep all decisions in page history. */
export function currentOutlineReviews(page: PageSession) {
  const outlines = new Map(page.drawing.outlines.map(o => [o.id, o]));
  return (page.outline_reviews ?? []).flatMap(record => {
    const { original } = record;
    if (original.source_image_hash !== page.source.source_image_hash || !page.annotations.some(a =>
      a.id === original.roi_id && a.revision === original.roi_annotation_revision && a.kind === "roof_roi"
      && a.review_status === "accepted" && a.validity === "current")) return [];
    const current = record.applied.flatMap(component => {
      const outline = outlines.get(component.outline_id);
      return outline && fingerprint(outline) === component.geometry_fingerprint ? [outline] : [];
    });
    return current.length ? [{ ...record, edges: current.flatMap(o => mappedEdges(record, o)) }] : [];
  });
}
