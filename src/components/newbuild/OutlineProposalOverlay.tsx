import { useId } from "react";
import type { MeasuredAlternative, OutlineProposal } from "@/types/outline";
import type { Point } from "@/types/roof";
import { OUTLINE_APPEARANCE, OUTLINE_CHECKS } from "@/utils/outlineAppearance";
import { additionalOmittedSections, outlineCheckPoints, reviewSectionPoints, type OutlineComparison, type WallComparison } from "@/utils/outlineComparison";

const svgPoints = (points: Point[]) => points.map(p => `${p.x},${p.y}`).join(" ");
const ringPaths = (proposals: { points: Point[] }[]) => proposals.map(p => `M${svgPoints(p.points)}Z`).join(" ");

function ScopeDifferences({ original, reviewed, scale }: { original: string; reviewed: string; scale: number }) {
  const id = useId();
  return <>
    <defs>
      {/* Each proposal contains disjoint exteriors. Even-odd keeps exactly the area covered by one proposal. */}
      <clipPath id={id}><path d={`${original} ${reviewed}`} clipRule="evenodd" /></clipPath>
      <pattern id={`${id}-added`} patternUnits="userSpaceOnUse" width="8" height="8" patternTransform={`scale(${1 / scale})`}>
        <rect width="8" height="8" fill="#14b8a6" fillOpacity={0.32} />
        <path d="M-2 2L2 -2 M0 8L8 0 M6 10L10 6" stroke="#0f766e" strokeWidth={1.5} />
      </pattern>
      <pattern id={`${id}-removed`} patternUnits="userSpaceOnUse" width="8" height="8" patternTransform={`scale(${1 / scale})`}>
        <rect width="8" height="8" fill="#fb7185" fillOpacity={0.32} />
        <path d="M0 0L8 8 M0 8L8 0" stroke="#be123c" strokeWidth={1.25} />
      </pattern>
    </defs>
    <g clipPath={`url(#${id})`}>
      <path data-scope-difference="added" d={reviewed} fill={`url(#${id}-added)`}><title>Added scope</title></path>
      <path data-scope-difference="removed" d={original} fill={`url(#${id}-removed)`}><title>Removed scope</title></path>
    </g>
  </>;
}

function MeasuredJoins({ wall, scale }: { wall: MeasuredAlternative; scale: number }) {
  return <g stroke="#6d28d9" fill="none">
    {wall.projections.map(({ edge, vertex, length_px }) => {
      const a = wall.points[vertex], b = wall.points[vertex === edge ? (edge + 1) % 4 : edge];
      const ratio = length_px / Math.hypot(b.x - a.x, b.y - a.y);
      return <line key={`${edge}-${vertex}`} data-projected-length={length_px}
        x1={a.x} y1={a.y} x2={a.x + ratio * (b.x - a.x)} y2={a.y + ratio * (b.y - a.y)}
        strokeWidth={3} strokeDasharray="3 3" vectorEffect="non-scaling-stroke">
        <title>{length_px.toFixed(2)} px inferred</title>
      </line>;
    })}
    {[wall.wall_edge, (wall.wall_edge + 1) % 4].map(i =>
      <circle key={i} data-wall-join={i} cx={wall.points[i].x} cy={wall.points[i].y} r={5 / scale}
        vectorEffect="non-scaling-stroke" strokeWidth={2} />)}
  </g>;
}

function FittedChecks({ proposal, scale }: { proposal: OutlineProposal; scale: number }) {
  return proposal.checks.map((check, index) => {
    const [a, b] = outlineCheckPoints(proposal.points, check);
    const vertex = check.vertex === undefined ? undefined : proposal.points[check.vertex];
    const { color, dash, label } = OUTLINE_CHECKS[check.category];
    const line = { x1: a.x, y1: a.y, x2: b.x, y2: b.y, vectorEffect: "non-scaling-stroke" };
    return <g key={index} data-outline-check={check.code} data-check-edge={check.edge} data-check-category={check.category}
      stroke={color} fill="none">
      <title>{`${label}. ${check.reason} ${check.action}`}</title>
      <line {...line} stroke="white" strokeWidth={5} />
      <line {...line} strokeWidth={3} strokeDasharray={dash}
        strokeLinecap={check.category === "positioning" ? "round" : "butt"} />
      {vertex && <>
        <circle cx={vertex.x} cy={vertex.y} r={6 / scale} stroke="white" strokeWidth={5} vectorEffect="non-scaling-stroke" />
        <circle data-check-vertex={check.vertex} cx={vertex.x} cy={vertex.y} r={6 / scale}
          strokeWidth={2.5} vectorEffect="non-scaling-stroke" />
      </>}
    </g>;
  });
}

function ReviewSpans({ comparison: { original, result, selection }, scale, width, height }: {
  comparison: OutlineComparison; scale: number; width: number; height: number;
}) {
  // Decisions refer to fitted edges, even when a revised ring has lost or gained turns.
  const spans = [
    ...result.issues.flatMap((issue, i) => issue.decision === "defer" ? [{
      kind: "defer", label: `Check ${i + 1}`, points: reviewSectionPoints(original.proposals, issue),
    }] : []),
    ...additionalOmittedSections(result).map((section, i) => ({
      kind: "omitted", label: `Omitted ${i + 1}`, points: reviewSectionPoints(original.proposals, section),
    })),
    ...(selection === "reviewed" ? result.proposals.flatMap(p => p.inferred_edges.map(index => ({
      kind: "inferred", label: "Inferred", points: [p.points[index], p.points[(index + 1) % p.points.length]],
    }))) : []),
  ];
  const labels: Point[] = [];
  return spans.map(({ kind, label, points }, index) => {
    if (!points.length) return null;
    const inferred = kind === "inferred";
    const color = inferred ? "#6d28d9" : "#c2410c";
    const middle = (points.length - 1) / 2;
    const a = points[Math.floor(middle)], b = points[Math.ceil(middle)];
    const x = (a.x + b.x) / 2 * scale, y = (a.y + b.y) / 2 * scale;
    // Keep callouts legible in screen pixels, including sections near page edges.
    const positions = [[44, -12], [-44, -12], [44, 14], [-44, 14]].map(([dx, dy]) => ({
      x: Math.max(39, Math.min(width * scale - 39, x + dx)),
      y: Math.max(10, Math.min(height * scale - 10, y + dy)),
    }));
    const location = positions.find(p => !labels.some(q => Math.abs(p.x - q.x) < 78 && Math.abs(p.y - q.y) < 18)) ?? positions[0];
    labels.push(location);
    return <g key={index} data-review-span={kind}>
      <polyline points={svgPoints(points)} stroke="white" strokeWidth={5} fill="none" vectorEffect="non-scaling-stroke" />
      <polyline points={svgPoints(points)} stroke={color} strokeWidth={3} strokeDasharray={inferred ? "3 3" : "8 4"}
        fill="none" vectorEffect="non-scaling-stroke" />
      <text x={location.x / scale} y={location.y / scale} textAnchor="middle" dominantBaseline="middle"
        fontSize={12 / scale} fontWeight={700} fill={color} stroke="white" strokeWidth={3 / scale} paintOrder="stroke">
        {label}
      </text>
    </g>;
  });
}

export function OutlineProposalOverlay({ proposals, width, height, displayScale = 1, comparison, wallComparison }: {
  proposals: readonly OutlineProposal[]; width: number; height: number;
  displayScale?: number; comparison?: OutlineComparison; wallComparison?: WallComparison;
}) {
  const scale = Math.max(displayScale, 0.01);
  const wall = wallComparison?.original.measured_alternative;
  const measured = wallComparison?.selection === "measured";
  const label = wall ? `${measured ? "Measured" : "Original"} outline. Violet circles mark the joins and dashes show projected lengths.`
    : comparison ? `${comparison.selection === "reviewed" ? "Reviewed" : "Original"} proposal. `
    + "Orange dashes mark sections to check. Violet dashes mark inferred edges."
    + (comparison.result.status === "revised" ? " Diagonal stripes show added scope. Cross-hatching shows removed scope." : "")
    : proposals.some(p => p.checks?.length) ? "Suggested insulation outline. Orange marks construction questions, violet marks inferred spans and teal marks positioning checks."
    : "Suggested insulation outline; orange dashed edges need review";
  return <svg viewBox={`0 0 ${width} ${height}`} width="100%" height="100%"
    className="pointer-events-none" role="img" aria-label={label}
    data-testid="outline-proposal-overlay" data-review-selection={comparison?.selection}>
    {comparison?.result.status === "revised" && <ScopeDifferences original={ringPaths(comparison.original.proposals)}
      reviewed={ringPaths(comparison.result.proposals)} scale={scale} />}
    {wall && <>
      <ScopeDifferences original={ringPaths(wallComparison.original.proposals)} reviewed={ringPaths([wall])} scale={scale} />
      <path d={ringPaths(measured ? wallComparison.original.proposals : [wall])} fill="none"
        stroke="#475569" strokeWidth={1.5} strokeDasharray="2 3" vectorEffect="non-scaling-stroke" />
    </>}
    {proposals.map((proposal, polygonIndex) => <g key={proposal.id}>
      <polygon points={svgPoints(proposal.points)}
        fill={OUTLINE_APPEARANCE.stroke} fillOpacity={OUTLINE_APPEARANCE.proposedFillOpacity} stroke="none" />
      {proposal.points.map((point, index) => {
        const next = proposal.points[(index + 1) % proposal.points.length];
        const edge = proposal.edges.find(item => item.index === index);
        // The measured preview has its own projected spans and join circles.
        // Older proposals have only whole-edge evidence.
        const uncertain = !proposal.checks && !measured
          && (!edge || edge.ambiguous || edge.source === "unsupported" || edge.support < 0.55);
        return <line key={index} x1={point.x} y1={point.y} x2={next.x} y2={next.y}
          stroke={uncertain ? "#c2410c" : OUTLINE_APPEARANCE.stroke} strokeWidth={OUTLINE_APPEARANCE.strokeWidth} vectorEffect="non-scaling-stroke"
          strokeDasharray={uncertain ? "7 4" : undefined} data-outline-edge={index} data-uncertain={uncertain}>
          <title>{`Outline ${polygonIndex + 1}, edge ${index + 1}${uncertain ? ": review boundary placement" : ""}`}</title>
        </line>;
      })}
      {proposal.checks && <FittedChecks proposal={proposal} scale={scale} />}
    </g>)}
    {comparison && <ReviewSpans comparison={comparison} width={width} height={height} scale={scale} />}
    {wall && <MeasuredJoins wall={wall} scale={scale} />}
  </svg>;
}
