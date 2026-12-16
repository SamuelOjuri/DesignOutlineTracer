"""Compare directed faces in the source frame. This module cannot move a point.

Geometry validity and evidence for selecting a particular interpretation are
independent. In particular, real ink on a return is a veto on straightening
it, even if another stroke also connects the two fixed corners.
"""
from dataclasses import dataclass
from itertools import pairwise
from math import dist

from shapely.geometry import LineString

from . import outline_geometry as g
from .outline_review_geometry import (
    Path, _coverage, _dot, identifier, matches_witness, measure_path,
)
from .outline_review_graph import segment


@dataclass(frozen=True)
class BoundaryAssessment:
    face: str
    joins: tuple[dict, ...]
    transitions: tuple[dict, ...]
    continuous_px: float
    inferred_px: float
    changed_turns: int
    measurement: str
    rejection: str | None
    required_ids: tuple[str, ...]

    def summary(self):
        return dict(face=self.face, joins=self.joins, transitions=self.transitions,
                    continuous_px=self.continuous_px, inferred_px=self.inferred_px,
                    changed_turns=self.changed_turns, measurement=self.measurement)


def _connectors(path, radius):
    """Transverse links between forward runs, including a single change of face."""
    axes = [g._line(a, b)[0] for a, b in pairwise(path)]
    for i in range(1, len(axes) - 1):
        if (dist(path[i], path[i+1]) <= radius and _dot(axes[i-1], axes[i+1]) > .99
                and max(abs(_dot(axes[i], axes[j])) for j in (i-1, i+1)) < .18):
            yield i


def _continues_past(a, corner, index):
    """A transverse link on a through-line can indicate an abutment.

    Require one incident stroke spanning the join, allowing the same half
    pixel of registration noise as the finite coverage test. A detached
    continuation or an unrelated crossing does not count.
    """
    axis = g._line(a, corner)[0]
    end = _dot(axis, corner)
    return any(hi - lo > .5 and max(_dot(axis, p) for p in segment(stroke)) > end + .5
               for lo, hi, stroke in _coverage(a, corner, index))


def _turns_at_anchor(original, path):
    """A parallel refit needs both joining turns inside the editable span."""
    for i, j in ((0, 1), (-1, -2)):
        before = g._line(original[i], original[j])[0]
        after = g._line(path[i], path[j])[0]
        if _dot(before, after) < .995:
            return True
    return False


def _offsets(original, path, winding, radius):
    """Compare overlapping legs, using the ring's inward normal in either winding."""
    for a, b in pairwise(original):
        axis, normal, offset = g._line(a, b)
        for p, q in pairwise(path):
            if _dot(axis, g._line(p, q)[0]) < .995:
                continue
            low, high = max(_dot(axis, a), _dot(axis, p)), min(_dot(axis, b), _dot(axis, q))
            if high - low < .45 * min(dist(a, b), dist(p, q)):
                continue
            shifts = [winding * (_dot(normal, v) - offset) for v in (p, q)]
            if .5 < min(map(abs, shifts)) and max(map(abs, shifts)) <= radius and abs(shifts[0]-shifts[1]) <= 1:
                yield 1 if sum(shifts) > 0 else -1


def _ink(a, b, index, raster):
    intervals = [(lo, hi) for lo, hi, s in _coverage(a, b, index)
                 if not s.start_clipped and not s.end_clipped]
    if g._union_length(intervals) >= dist(a, b) - g.EPS:
        return "drawn"
    if raster and g._raster_support(a, b, *g._line(a, b)[1:], raster) >= .9:
        return "raster"
    if intervals or measure_path((a, b), index).stroke_ids:
        return "partial"
    return "missing"


def assess_boundary(view, candidate_id, path: Path, evidence, inferred, original_evidence,
                    winding, policy, radius, source, witnesses):
    original = view.section.path
    unchanged = original == path
    raster = None if source is None else (source.gray.load(), source.origin, *source.gray.size)
    index = view.index
    required = [view.id]
    measurements = view.measurements
    verified = [m for m in measurements if m.status == "verified"]
    required.extend(m.evidence_id for m in verified)
    measured = "unverified" if measurements else "unavailable"
    if verified or witnesses:
        measured = "verified"
    rejection = None
    if view.truncated or view.coverage_missing:
        rejection = "incomplete_coverage"
    elif "unstable_anchors" in view.section.reasons:
        rejection = "unstable_anchors"
    if any(m.status == "conflict" for m in measurements):
        measured, rejection = "conflict", "conflicting_measurements"
    elif any(not any(matches_witness(a, b, w, radius) for a, b in pairwise(path)) for w in witnesses):
        measured, rejection = "conflict", "unresolved_dimension_conflict"

    # Characterise the actual changed joins, excluding unmodified lead-in
    # and lead-out context. Both are separately citable, even on one stroke.
    start, end = 0, len(path)-1
    if not unchanged:
        while start < min(len(original), len(path))-1 and original[start+1] == path[start+1]:
            start += 1
        while end > start+1 and len(path)-end < len(original) and original[end-len(path)-1] == path[end-1]:
            end -= 1
    joins = []
    for side, edge in (("start", start), ("end", end-1)):
        a, b = path[edge:edge+2]
        support = "inferred" if edge in inferred else _ink(a, b, index, raster)
        ref = identifier("join", candidate_id, side)
        joins.append(dict(side=side, edge=edge, support=support, evidence_id=ref))
        if not unchanged:
            required.append(ref)
            if support in ("partial", "missing"):
                rejection = rejection or "unsupported_join"

    transitions = []
    shape = LineString(path).buffer(g.EPS)
    for action, points in (("retain" if unchanged else "remove", original), ("add", path)):
        if unchanged and action == "add":
            continue
        for i in _connectors(points, radius):
            a, b = points[i:i+2]
            if action == "remove" and shape.covers(LineString((a, b))):
                continue
            through = []
            change = action
            if action != "remove":
                if _continues_past(points[i-1], a, index):
                    through.append("start")
                if _continues_past(points[i+2], b, index):
                    through.append("end")
                # An edit elsewhere cannot certify an unchanged disputed turn.
                if action == "add" and (a, b) in pairwise(original):
                    if not through:
                        continue
                    change = "retain"
            support = _ink(a, b, index, raster)
            ref = identifier("transition", candidate_id, change, i)
            transitions.append(dict(action=change, edge=i, support=support, evidence_id=ref, wall_continues_at=through,
                                    stroke_ids=measure_path((a, b), index).stroke_ids[:4]))
            required.append(ref)
            if change == "remove" and support != "missing":
                rejection = rejection or "supported_return"
            if change in ("add", "retain") and support not in ("drawn", "raster"):
                rejection = rejection or "missing_connector"
            if through:
                rejection = rejection or "ambiguous_return"

    face = "original" if unchanged else "connected"
    if unchanged:
        if not evidence.continuous and not all(_ink(a, b, index, raster) in ("drawn", "raster")
                                               for a, b in pairwise(path)):
            rejection = rejection or "unsupported_original"
    else:
        offsets = set(_offsets(original, path, winding, radius))
        if offsets:
            face = "interior" if offsets == {1} else "exterior" if offsets == {-1} else "mixed"
        if len(offsets) > 1:
            rejection = rejection or "switches_faces"
        if offsets and _turns_at_anchor(original, path):
            # A short transverse link can turn a locked corner into a point
            # on the adjoining wall. That wall is outside the search.
            rejection = rejection or "competing_boundary"
        # Do not let an unrelated gap elsewhere in the unchanged context
        # make two competing readings of a fully drawn side look decisive.
        prior_end = len(original) - (len(path) - end) + 1
        replaced = original[start:prior_end]
        if original_evidence.continuous or (len(replaced) > 1 and measure_path(replaced, index).continuous):
            # Two connected readings require a distinguishing fact. An
            # undimensioned deck cannot be chosen by signed offset alone.
            if transitions or not offsets:
                rejection = rejection or "competing_boundary"
            elif policy == "roof_deck" and not witnesses:
                rejection = rejection or "deck_face_uncertain"
            elif (policy == "inner_parapet" and face != "interior"
                  or policy == "outer_roof" and face != "exterior"):
                rejection = rejection or "contrary_boundary_policy"
        if evidence.turns < original_evidence.turns and not transitions and not witnesses:
            rejection = rejection or "unexplained_lost_turn"
    if len(required) > 32:
        rejection = rejection or "too_many_transitions"
    length = sum(dist(a, b) for a, b in pairwise(path))
    gaps = sum(measure_path(path[i:i+2], index).unsupported_px for i in inferred)
    return BoundaryAssessment(face, tuple(joins), tuple(transitions), round(length-evidence.unsupported_px, 3),
                              round(gaps, 3), evidence.turns-original_evidence.turns, measured,
                              rejection, tuple(required[:32]))
