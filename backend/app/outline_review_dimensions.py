"""Identify paired, tick-marked dimensions in a single validated native window.

All geometry is in source-page pixels. None of the routines construct roof
coordinates from measurements. Unsupported annotation styles give no vote.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from math import dist, floor
from typing import Literal, Sequence

from .outline_geometry import _line
from .outline_models import OutlineProposal
from .outline_review_geometry import Bounds, DimensionWitness, Section, identifier, window
from .outline_review_graph import Point, StrokeIndex, segment
from .outline_review_models import (
    MAX_LABELS, DimensionLabel, OutlineReviewStart, ReviewCalibration, ReviewStroke, ReviewTile,
)


def validate_calibration(start: OutlineReviewStart, bounds: Bounds) -> None:
    """Scope IDs are checked by OutlineReviewStart. Only the service knows page size."""
    left, top, right, bottom = bounds
    if start.calibration and not all(left <= x <= right and top <= y <= bottom
                                     for x, y in segment(start.calibration)):
        raise ValueError("calibration_outside_region")


@dataclass(frozen=True)
class Measurement:
    evidence_id: str
    witness: DimensionWitness
    status: Literal["verified", "conflict", "unverified"]
    distance_px: float
    residual_mm: float | None
    tolerance_mm: float | None

    def summary(self) -> dict:
        return dict(evidence_id=self.evidence_id, proposal_id=self.witness.proposal_id,
                    edge=self.witness.edge, extension_id=self.witness.stroke_id, status=self.status,
                    distance_px=round(self.distance_px, 3), residual_mm=self.residual_mm,
                    tolerance_mm=self.tolerance_mm)


@dataclass(frozen=True)
class DimensionEvidence:
    annotation_ids: frozenset[str] = frozenset()
    measurements: tuple[Measurement, ...] = ()
    incomplete: bool = False

    def for_section(self, section: Section, view_id: str) -> tuple[Measurement, ...]:
        return tuple(replace(m, evidence_id=identifier("measurement", view_id, m.evidence_id))
                     for m in self.measurements if m.witness.proposal_id == section.proposal_id
                     and m.witness.edge in section.indices[:-1])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _delta(a, b):
    return a[0] - b[0], a[1] - b[1]


def _mid(a, b):
    return (a[0]+b[0])/2, (a[1]+b[1])/2


def _label_near(line: ReviewStroke, label: DimensionLabel) -> bool:
    a, b = segment(line)
    p, q = segment(label)
    axis, normal, _ = _line(a, b)
    offset = _delta(_mid(p, q), _mid(a, b))
    return (dist(p, q) <= dist(a, b) and abs(_dot(_line(p, q)[0], axis)) > .999
            and abs(_dot(axis, offset)) <= min(8., dist(a, b) * .2)
            and abs(_dot(normal, offset)) <= 10)


def _check(line, label, calibration):
    if not calibration or not label or label.unit != calibration.unit:
        return "unverified", None
    a, b = segment(line)
    p, q = segment(calibration)
    axis = _line(a, b)[0]
    # Reject the same measured span even if the designer clicked the face
    # ends instead of the parallel dimension baseline or reversed the clicks.
    projected = sorted(_dot(axis, _delta(point, a)) for point in (p, q))
    if (abs(_dot(axis, _line(p, q)[0])) > .995
            and max(abs(projected[0]), abs(projected[1]-dist(a, b))) <= 2):
        return "unverified", None
    units = 1000 if calibration.unit == "m" else 1
    residual = abs(calibration.distance * dist(a, b)/dist(p, q) - label.value) * units
    status = "verified" if residual <= calibration.tolerance_mm + 1e-7 else "conflict"
    return status, round(residual, 5)


def _bind(extension, tip, index, annotations, sides, radius):
    """Require finite face ink continuing away from the extension's far end."""
    face = max(segment(extension), key=lambda point: dist(point, tip))
    direction, normal, offset = _line(tip, face)
    nearby = index.query(window((face,), 3))
    if len(nearby) > 128:
        return None
    # The face must reach the witness. A dimension across an arbitrary
    # empty part of the drawing cannot substantiate an inferred wall.
    if not any(stroke.id not in annotations and not stroke.start_clipped and not stroke.end_clipped
               and abs(_dot(direction, _line(*segment(stroke))[0])) > .999
               and max(abs(_dot(normal, p)-offset) for p in segment(stroke)) <= .5
               and min(dist(p, face) for p in segment(stroke)) <= 3
               and max(_dot(direction, _delta(p, face)) for p in segment(stroke)) > 3
               for stroke in nearby):
        return None
    candidates = [(proposal, i) for proposal, i, a, b, axis in sides
                  if abs(_dot(direction, axis)) > .999 and min(dist(a, face), dist(b, face)) <= radius
                  and max(_dot(direction, _delta(p, face)) for p in (a, b)) > 3]
    if len(candidates) != 1:
        return None
    return DimensionWitness(*candidates[0], extension.id)


def detect_dimensions(tile: ReviewTile, proposals: Sequence[OutlineProposal],
                      calibration: ReviewCalibration | None, radius: float) -> DimensionEvidence:
    """Find two diagonal ticks and two distinct, unclipped perpendicular witnesses.

    Use a midpoint index for short ticks before querying extensions. Keep the
    work bounded even in dense hatching. Reject ambiguous associations in both
    directions, including one label near more than one dimension.
    """
    if tile.vector_status != "complete" or not tile.strokes:
        return DimensionEvidence()
    bounds = tile.source_bounds
    index = StrokeIndex(tile.strokes)
    annotations, pairs = set(), []
    ticks = defaultdict(list)
    for stroke in tile.strokes:
        a, b = segment(stroke)
        if 2 <= dist(a, b) <= 18:
            mid = _mid(a, b)
            ticks[floor(mid[0]), floor(mid[1])].append((stroke, mid, _line(a, b)[0]))

    def visible(s: ReviewStroke):
        return (not s.start_clipped and not s.end_clipped
                and all(bounds.left <= x <= bounds.right and bounds.top <= y <= bounds.bottom
                        for x, y in segment(s)))

    remaining = 16_384
    for line in tile.strokes:
        ends = segment(line)
        if dist(*ends) < 12:
            continue
        axis = _line(*ends)[0]
        marks = []
        for p in ends:
            x, y = map(floor, p)
            near = [t for i in range(x-1, x+2) for j in range(y-1, y+2) for t in ticks.get((i, j), ())]
            remaining -= len(near)
            if remaining < 0:
                return DimensionEvidence(frozenset(annotations), incomplete=True)
            matches = [(tick, direction) for tick, mid, direction in near
                       if dist(p, mid) <= .5 and .5 <= abs(_dot(direction, axis)) <= .86]
            if len(matches) != 1:
                break
            marks.extend(matches)
        if len(marks) != 2 or abs(_dot(marks[0][1], marks[1][1])) < .995:
            continue
        annotations.update((line.id, marks[0][0].id, marks[1][0].id))
        extensions = []
        for p in ends:
            nearby = index.query(window((p,), .5))
            remaining -= len(nearby)
            if remaining < 0:
                return DimensionEvidence(frozenset(annotations), incomplete=True)
            options = []
            for stroke in nearby:
                u, v = sorted(segment(stroke), key=lambda q: dist(p, q))
                if dist(p, u) > 6 or dist(p, v) <= 6:
                    continue
                direction, normal, offset = _line(u, v)
                if (abs(_dot(direction, axis)) < .015 and abs(_dot(normal, p)-offset) <= .5
                        and _dot(direction, _delta(p, u)) >= -.5 and abs(_dot(axis, _delta(v, p))) <= .5):
                    options.append(stroke)
            if len(options) == 1:
                annotations.add(options[0].id)
                extensions.extend(options)
        if (len(extensions) != 2 or not all(visible(s) for s in (line, *extensions, *(m[0] for m in marks)))):
            continue
        if len(pairs) >= MAX_LABELS:
            return DimensionEvidence(frozenset(annotations), incomplete=True)
        pairs.append((line, extensions, [label for label in tile.labels or () if _label_near(line, label)]))

    if not pairs:
        return DimensionEvidence(frozenset(annotations))
    sides = []
    for proposal in proposals:
        points = [(p.x, p.y) for p in proposal.points]
        for i, (a, b) in enumerate(zip(points, points[1:] + points[:1])):
            if a != b:
                sides.append((proposal.id, i, a, b, _line(a, b)[0]))
    counts = Counter(label.id for _, _, labels in pairs for label in labels)
    results = []
    for line, extensions, labels in pairs:
        first, second = (_bind(s, p, index, annotations, sides, radius)
                         for s, p in zip(extensions, segment(line)))
        if not first or not second or first.proposal_id != second.proposal_id or first.edge == second.edge:
            continue
        label = labels[0] if len(labels) == 1 and counts[labels[0].id] == 1 else None
        status, residual = _check(line, label, calibration)
        for witness in (first, second):
            token = identifier("dimension", tile.tile_id, line.id, witness, label)
            results.append(Measurement(token, witness, status, dist(*segment(line)), residual,
                                       calibration.tolerance_mm if residual is not None else None))
    # A contradictory physical reading anywhere in the same calibrated window
    # makes its scale unreliable. Never let a different match break that tie.
    if any(m.status == "conflict" for m in results):
        results = [replace(m, status="conflict") if m.status == "verified" else m for m in results]
    return DimensionEvidence(frozenset(annotations), tuple(results))
