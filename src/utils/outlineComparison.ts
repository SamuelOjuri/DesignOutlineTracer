import type { OutlineCheck, OutlineProposal, OutlineResponse, WallChoice } from "@/types/outline";
import type { OutlineReviewApplication, OutlineReviewResult, ReviewSection, ReviewSourceBounds } from "@/types/outlineReview";
import type { Point } from "@/types/roof";

export interface OutlineComparison extends OutlineReviewApplication {
  original: OutlineResponse;
}

export interface WallComparison {
  original: OutlineResponse;
  selection?: WallChoice;
}

/** Use the same fitted positions for both the SVG marks and the zoom target. */
export function outlineCheckPoints(points: readonly Point[], check: OutlineCheck): [Point, Point] {
  const a = points[check.edge], b = points[(check.edge + 1) % points.length];
  const at = (t: number) => t === 0 ? a : t === 1 ? b : {
    x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t,
  };
  return [at(check.start), at(check.end)];
}

/** Pending issues normally appear both as deferred decisions and as omissions. */
export function additionalOmittedSections(result: OutlineReviewResult): ReviewSection[] {
  const key = (s: ReviewSection) => JSON.stringify([s.proposal_id, s.start_edge, s.end_edge]);
  const seen = new Set(result.issues.filter(issue => issue.decision === "defer").map(key));
  return result.omitted_sections.filter(section => {
    const id = key(section);
    if (seen.has(id)) return false;
    seen.add(id);
    return true;
  });
}

/** Edge indices are inclusive and may wrap across the closing edge. */
export function reviewSectionPoints(proposals: readonly OutlineProposal[], section: ReviewSection): Point[] {
  const points = proposals.find(p => p.id === section.proposal_id)?.points;
  const { start_edge: start, end_edge: end } = section;
  if (!points || !points[start] || !points[end]) return [];
  const edgeCount = (end - start + points.length) % points.length + 1;
  return Array.from({ length: edgeCount + 1 }, (_, offset) => points[(start + offset) % points.length]);
}

export function reviewSectionBounds(proposals: readonly OutlineProposal[], section: ReviewSection): ReviewSourceBounds | null {
  const points = reviewSectionPoints(proposals, section);
  if (!points.length) return null;
  const xs = points.map(p => p.x), ys = points.map(p => p.y);
  return { left: Math.min(...xs), top: Math.min(...ys), right: Math.max(...xs), bottom: Math.max(...ys) };
}
