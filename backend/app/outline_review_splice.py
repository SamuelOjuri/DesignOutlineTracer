"""Compose directed edits on frozen fitted rings and verify the complete draft.

Only the review tools construct edits. In particular, inferred edges must already
have passed the separate evidence checks for obscured linework.
"""
from dataclasses import dataclass
from itertools import combinations
from math import isfinite
from typing import Sequence

from shapely.geometry import Polygon

from . import outline_geometry as g
from . import outline_verification as verification
from .outline_models import BoundaryPolicy, OutlineProposal
from .outline_review_geometry import Bounds, Point, measure_path, segment, window
from .outline_review_graph import StrokeIndex
from .outline_review_models import AreaDifference, ReviewedProposal, ReviewEdge, ReviewStroke


@dataclass(frozen=True)
class Edit:
    """Replace inclusive fitted edges in stored order, retaining both anchors."""

    proposal_id: str
    start_edge: int
    end_edge: int
    points: tuple[Point, ...]
    inferred_edges: tuple[int, ...] = ()  # Local to this open replacement path.


def _splice(fitted, edits):
    size = len(fitted)
    starts, covered = {}, set()
    for edit in edits:
        start, end = edit.start_edge, edit.end_edge
        if (not all(type(i) is int and 0 <= i < size for i in (start, end))
                or (end + 1) % size == start):
            raise ValueError("invalid_review_span")
        if not 2 <= len(edit.points) <= g.MAX_POINTS:
            raise ValueError("review_point_limit")
        if edit.points[0] != fitted[start] or edit.points[-1] != fitted[(end + 1) % size]:
            raise ValueError("review_anchor_mismatch")
        if (len(set(edit.inferred_edges)) != len(edit.inferred_edges)
                or any(type(i) is not int or not 0 <= i < len(edit.points) - 1 for i in edit.inferred_edges)):
            raise ValueError("invalid_inferred_edge")
        span = {(start + k) % size for k in range((end - start) % size + 1)}
        if covered & span:
            raise ValueError("overlapping_review_edits")
        starts[start] = edit
        covered.update(span)

    # Emit each outgoing edge's start once. If a wrapping edit removes vertex
    # zero, the first surviving original vertex becomes the new ring start.
    points, inferred = [], []
    for i, point in enumerate(fitted):
        if i in starts:
            edit = starts[i]
            inferred.extend(len(points) + j for j in sorted(edit.inferred_edges))
            points.extend(edit.points[:-1])
        elif i not in covered:
            points.append(point)
    return points, inferred


def _difference(candidate, baseline):
    return AreaDifference(added_px2=candidate.difference(baseline).area,
                          removed_px2=baseline.difference(candidate).area)


def _checked_polygon(ring, bounds):
    if not 3 <= len(ring) <= g.MAX_POINTS:
        raise ValueError("review_point_limit")
    if any(not isfinite(x) or not isfinite(y) for x, y in ring) or len(set(ring)) != len(ring):
        raise ValueError("invalid_review_ring")
    left, top, right, bottom = bounds
    if any(not (left <= x <= right and top <= y <= bottom) for x, y in ring):
        raise ValueError("review_outside_roi")
    polygon = Polygon(ring)
    if (not polygon.is_valid or abs(g._area(ring)) < 1
            or any(g._distance(a, b) < .1 for a, b in zip(ring, ring[1:] + ring[:1]))):
        raise ValueError("invalid_review_ring")
    return polygon


def _check_geometry(points, fitted, proposed, bounds):
    candidate, base, cleaned = (_checked_polygon(ring, bounds) for ring in (points, fitted, proposed))
    if g._area(points) * g._area(fitted) <= 0 or g._area(points) * g._area(proposed) <= 0:
        raise ValueError("review_winding_changed")

    # Retain v8's narrower continuity radius for changes of topology. Every
    # change, including previous first-pass movement, spends the same allowance.
    radius = (3 if len(points) != len(proposed) else 5) * g._max_shift(bounds)
    if points != fitted and not verification._safe(points, proposed, bounds, radius):
        if not g._valid_ring(points):
            raise ValueError("invalid_review_ring")
        if not .96 <= g._area(points) / g._area(proposed) <= 1.04:
            raise ValueError("review_area_limit")
        if candidate.symmetric_difference(cleaned).area > .04 * abs(g._area(proposed)):
            raise ValueError("review_symmetric_difference_limit")
        raise ValueError("review_displacement_limit")
    return candidate, base, cleaned


def _measure(a, b, index, raster, snap, winding, policy, warnings):
    evidence = measure_path((a, b), index)
    support, connected = evidence.support, evidence.continuous
    source = "vector" if support >= .55 else "unsupported"
    if not connected and raster is not None:
        # Check the raster independently. Ordinary fitting allows subpixel
        # vector gaps, which a new path must disclose or support with ink.
        raster_support = g._raster_support(a, b, *g._line(a, b)[1:], raster)
        connected = verification._verified(a, b, [], raster, snap)
        if connected or raster_support > support:
            support = raster_support
            source = "raster" if support >= .55 else "unsupported"
    segments = [segment(s) for s in index.query(window((a, b), snap))]
    candidates = g._vector_candidates(a, b, segments, snap)
    parallel = any(c["displacement"] > 2 and c["support"] >= .9 for c in candidates)
    if parallel:
        warnings.add("ambiguous_parallel_edges")
        if raster is not None and verification._contrary_face(a, b, segments, raster, winding, policy, snap):
            warnings.add("boundary_policy_unverified")
    if not connected:
        warnings.add("boundary_connections_unverified")
    return source, round(support, 4), connected, parallel


def _reviewed(proposal, points, inferred, polygons, bounds, index, raster, policy):
    fitted = [(p.x, p.y) for p in proposal.points]
    old = dict(zip(zip(fitted, fitted[1:] + fitted[:1]), proposal.edges))
    pairs = list(zip(points, points[1:] + points[:1]))
    changed = {i for i, pair in enumerate(pairs) if pair not in old} | set(inferred)
    affected = {(i + delta) % len(points) for i in changed for delta in (-1, 0, 1)}
    snap, winding = g._max_shift(bounds), 1 if g._area(points) > 0 else -1
    warnings = set(proposal.warnings)
    edges = []
    for i, (a, b) in enumerate(pairs):
        if i not in affected:
            edges.append(ReviewEdge(**{**old[a, b].model_dump(), "index": i}))
            continue
        source, support, connected, parallel = _measure(a, b, index, raster, snap, winding, policy, warnings)
        if not connected and i in changed and i not in inferred:
            raise ValueError("unsupported_review_edge")
        edges.append(ReviewEdge(index=i, source=source, support=support,
                                ambiguous=not connected or parallel or i in inferred))
    if inferred:
        warnings.add("inferred_boundary_segments")
    if changed:
        if any(e.source == "unsupported" for e in edges):
            warnings.add("unsupported_boundary_segments")
        else:
            warnings.discard("unsupported_boundary_segments")
        if not any(e.ambiguous for e in edges):
            warnings.difference_update({"boundary_connections_unverified", "ambiguous_parallel_edges"})
        if g._contacts_roi(points, bounds):
            warnings.add("roi_boundary_contact")
        else:
            warnings.discard("roi_boundary_contact")
    candidate, base, cleaned = polygons
    return ReviewedProposal(
        id=proposal.id, points=g._serialize(points, bounds),
        proposed_points=[p.model_copy() for p in proposal.proposed_points], edges=edges,
        inferred_edges=inferred, warnings=sorted(warnings),
        area_vs_fitted=_difference(candidate, base),
        area_vs_proposed=_difference(candidate, cleaned),
    )


def validate_edits(
    proposals: Sequence[OutlineProposal], edits: Sequence[Edit], bounds: Bounds,
    strokes: Sequence[ReviewStroke], source: g.SourceRaster | None = None,
    policy: BoundaryPolicy = "inner_parapet",
) -> list[ReviewedProposal]:
    """Validate the whole batch or raise a reason code without publishing partial edits."""
    by_component = {proposal.id: [] for proposal in proposals}
    if not 1 <= len(proposals) <= g.MAX_POLYGONS or len(by_component) != len(proposals):
        raise ValueError("invalid_review_components")
    for edit in edits:
        if edit.proposal_id not in by_component:
            raise ValueError("unknown_review_component")
        by_component[edit.proposal_id].append(edit)

    drafts, components = [], []
    for proposal in proposals:
        fitted = [(p.x, p.y) for p in proposal.points]
        proposed = [(p.x, p.y) for p in proposal.proposed_points]
        points, inferred = _splice(fitted, by_component[proposal.id])
        polygons = _check_geometry(points, fitted, proposed, bounds)
        drafts.append((proposal, points, inferred, polygons))
        components.append(polygons[0])
    # Distance is zero for touching, intersecting and nested exterior rings.
    if any(a.distance(b) <= g.EPS for a, b in combinations(components, 2)):
        raise ValueError("review_component_conflict")

    raster = None if source is None else (source.gray.load(), source.origin, *source.gray.size)
    index = StrokeIndex(strokes)
    return [_reviewed(*draft, bounds, index, raster, policy) for draft in drafts]
