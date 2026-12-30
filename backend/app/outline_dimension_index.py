"""Read figured spans before a sketch exists. All geometry uses the source pixel frame."""
from collections import Counter
from dataclasses import dataclass
from itertools import combinations
from math import dist

from shapely.geometry import LineString, box

from .outline_geometry import _line
from .outline_review_dimensions import _delta, _dot, _mid
from .outline_review_graph import Point, segment
from .outline_models import DimensionLabel


# Source-pixel thresholds for the pinned scale-2 frame, never physical tolerances.
JOIN_TOLERANCE = 2


def continuation_limit(line):
    return min(48, .35*line.length)


def _xy(p):
    return [round(v, 3) for v in p]


def _window(p, radius):
    x, y = p
    return box(x-radius, y-radius, x+radius, y+radius)


@dataclass(frozen=True)
class End:
    tip: Point
    style: str
    marks: tuple[int, ...]
    extensions: tuple[int, ...]


@dataclass(frozen=True)
class Span:
    baseline: int
    ends: tuple[End, End]

    @property
    def annotations(self):
        return {self.baseline, *(i for end in self.ends for i in end.marks + end.extensions)}

    @property
    def length(self):
        return dist(self.ends[0].tip, self.ends[1].tip)


@dataclass(frozen=True)
class Reading:
    label: DimensionLabel
    span: Span | None
    faces: tuple[int, ...] = ()

    @property
    def value(self):
        # An unqualified number remains in drawing units, even on a metric sheet.
        return self.label.value * (1000 if self.label.unit == "m" else 1)

    def summary(self, lines):
        result = dict(id=self.label.id, value=self.label.value, unit=self.label.unit,
                      text=[_xy(p) for p in segment(self.label)], status="text_only")
        if self.span:
            result.update(status="associated" if self.faces else "unbound", baseline=self.span.baseline,
                          span_px=round(self.span.length, 3),
                          witnesses=[dict(tip=_xy(e.tip), style=e.style, marks=e.marks, extensions=e.extensions)
                                     for e in self.span.ends],
                          faces=[[i, *[v for p in lines[i].coords for v in _xy(p)]] for i in self.faces])
        return result


def _mark(tip, axis, nearby):
    """A diagonal through the tip, two halves of that diagonal, or paired arrow wings."""
    rays, ticks = [], []
    for i, a, b in nearby:
        if not 1 <= dist(a, b) <= 20:
            continue
        u, v = sorted((a, b), key=lambda q: dist(tip, q))
        if dist(u, tip) <= .8:
            direction = _line(u, v)[0]
            rays.append((i, direction, _dot(direction, axis)))
        elif dist(_mid(a, b), tip) <= .85 and .5 <= abs(_dot(_line(a, b)[0], axis)) <= .86:
            ticks.append(i)
    # Duplicate strokes at a chained tick describe the same mark.
    if ticks:
        return "tick", tuple(ticks)
    if len(rays) > 32:
        return None
    for (i, a, x), (j, b, y) in combinations(rays, 2):
        if .5 <= abs(x) <= .86 and _dot(a, b) < -.99:
            return "tick", (i, j)
        if (.82 <= abs(x) <= .995 and x*y > 0 and abs(x-y) < .05
                and _dot(a, b) < .98 and abs(_dot(a, b) - (2*x*y-1)) < .06):
            return ("arrow_in" if x > 0 else "arrow_out"), (i, j)
    return None


def _end(origin, opposite, nearby):
    """Intersect perpendicular witnesses with the baseline, allowing a CAD overshoot."""
    axis, normal, _ = _line(origin, opposite)
    options = []
    for i, a, b in nearby:
        u, v = sorted((a, b), key=lambda p: dist(p, origin))
        direction = _line(u, v)[0]
        if abs(_dot(axis, direction)) > .035:
            continue
        t = -_dot(normal, _delta(u, origin)) / _dot(normal, direction)
        tip = (u[0]+t*direction[0], u[1]+t*direction[1])
        if (-.65 <= _dot(axis, _delta(tip, origin)) <= min(10, .2*dist(origin, opposite))
                and -.65 <= t <= 10 and dist(u, v)-t >= 2):
            options.append((i, tip))
    if not options or any(dist(p, options[0][1]) > .75 for _, p in options):
        return None
    tip = options[0][1]
    mark = _mark(tip, axis, nearby)
    if mark:
        return End(tip, *mark, tuple(i for i, _ in options))
    return None


def _find_span(label, nearby):
    a, b = segment(label)
    text_axis = _line(a, b)[0]
    centre = _mid(a, b)
    found = []
    for i, u, v in nearby(centre, 26):
        length = dist(u, v)
        if length < max(12, dist(a, b)):
            continue
        axis, normal, _ = _line(u, v)
        offset = _delta(centre, _mid(u, v))
        if (abs(_dot(axis, text_axis)) < .999 or abs(_dot(offset, axis)) > min(10, .2*length)
                or abs(_dot(offset, normal)) > 24):
            continue
        first = _end(u, v, nearby(u, 12))
        if first:
            second = _end(v, u, nearby(v, 12))
            if second and first.style == second.style:
                found.append(Span(i, (first, second)))
    return found[0] if len(found) == 1 else None


def _bind(end, normal, lines, nearby, annotations):
    """Trace each extension away from the end mark to finite, distinct construction ink."""
    faces = set()
    for extension in end.extensions:
        far = max(lines[extension].coords, key=lambda p: dist(p, end.tip))
        direction = _line(end.tip, far)[0]
        for i, a, b in nearby(far, 10):
            if i in annotations or abs(_dot(direction, _line(a, b)[0])) < .999:
                continue
            u, v = sorted((a, b), key=lambda p: _dot(direction, _delta(p, far)))
            # A small printed gap is normal. Require real continuation beyond it.
            gap = max(0., _dot(direction, _delta(u, far)))
            if gap > 10 or _dot(direction, _delta(v, far)) < gap+6:
                continue
            at = (far[0]+gap*direction[0], far[1]+gap*direction[1])
            if abs(_dot(_line(a, b)[1], _delta(at, a))) <= 1.25:
                faces.add((i, _dot(normal, direction) > 0))
    return faces


def _associate(span, lines, nearby, annotations):
    normal = _line(*(e.tip for e in span.ends))[1]
    first, second = (_bind(e, normal, lines, nearby, annotations) for e in span.ends)
    pairs = {(i, j) for i, side in first for j, other in second if side == other and i != j}
    return next(iter(pairs)) if len(pairs) == 1 else ()


def _same_span(a, b):
    """Repeated dimensions or reversed labels cannot independently confirm a scale."""
    if set(a.faces) == set(b.faces):
        return True
    start, stop = (e.tip for e in a.span.ends)
    axis = _line(start, stop)[0]
    p, q = (e.tip for e in b.span.ends)
    lo, hi = sorted(_dot(axis, _delta(point, start)) for point in (p, q))
    return abs(_dot(axis, _line(p, q)[0])) > .995 and max(abs(lo), abs(hi-a.span.length)) <= 2


def _calibration(readings):
    """Cross-check local spans in pixels. This never certifies a physical tolerance."""
    result = dict(status="insufficient", physical_verified=False)
    if len(readings) < 2:
        return result
    if len({r.label.unit == "unknown" for r in readings}) > 1:
        return dict(result, status="mixed_units")
    independent = {}
    readings = sorted(readings, key=lambda r: -r.span.length)
    for a, b in combinations(readings, 2):
        duplicate = _same_span(a, b)
        # Predict the shorter span from the longer to limit plotting roundoff.
        residual = abs(b.value*a.span.length/a.value - b.span.length)
        if (duplicate and a.value != b.value) or residual > max(1., .005*b.span.length):
            return dict(result, status="conflict", ids=[a.label.id, b.label.id])
        if not duplicate:
            independent.setdefault(a.label.id, b)
            independent.setdefault(b.label.id, a)
    if not independent:
        return result
    longest = readings[0]
    return dict(result, status="consistent", unit="unknown" if longest.label.unit == "unknown" else "mm",
                units_per_px=round(longest.value/longest.span.length, 6),
                checks={r.label.id: dict(using=other.label.id,
                                         expected_px=round(r.value*other.span.length/other.value, 3))
                        for r in readings if (other := independent.get(r.label.id))})


def _project(point, axis, face):
    """Meet the actual (possibly skew) face along the measurement direction."""
    a, b = face.coords
    direction, normal, _ = _line(a, b)
    shift = _dot(normal, _delta(a, point)) / _dot(normal, axis)
    target = (point[0]+axis[0]*shift, point[1]+axis[1]*shift)
    along = _dot(direction, _delta(target, a))
    return target, shift, max(0., -along, along-face.length)


def _crossings(reading, lines, path, *, report_limits=False, localize=False):
    """Test comparable runs at their own stations, including the opposite join.

    One endpoint must already be on a witnessed face. An unrelated inside or
    outside dimension must not impose its length on the perimeter. Only explore
    short continuations past finite ink and always label these as inferences.
    """
    axis = _line(*(e.tip for e in reading.span.ends))[0]
    faces = [lines[i] for i in reading.faces]
    for i, (p, q) in enumerate(zip(path, path[1:]+path[:1])):
        if abs(_dot(axis, _line(p, q)[0])) < .995:
            continue
        width = _dot(axis, _delta(q, p))
        if abs(width) < .65*reading.span.length:
            continue
        # Each join belongs to the adjoining edge as well as the transverse run.
        ends = [(p, (i-1) % len(path), i), (q, (i+1) % len(path), (i+1) % len(path))]
        if width < 0:
            ends.reverse()
        hits = [_project(point, axis, face) for (point, _, _), face in zip(ends, faces)]
        if (min(max(abs(shift), extra) for _, shift, extra in hits) > JOIN_TOLERANCE
                or max(abs(shift) for _, shift, _ in hits) > .35*reading.span.length):
            continue
        remote = [j for j, (_, _, extra) in enumerate(hits) if extra > continuation_limit(faces[j])]
        if remote and not report_limits:
            continue
        span = _dot(axis, _delta(hits[1][0], hits[0][0]))
        comparison = dict(id=reading.label.id, edge=i, draft_px=round(abs(width), 3),
                          face_span_px=round(span, 3), extension_px=[round(h[2], 3) for h in hits])
        side = max(range(2), key=lambda j: abs(hits[j][1]))
        target, shift, extra = hits[side]
        label = f"{reading.label.value:g}" + ("" if reading.label.unit == "unknown" else reading.label.unit)
        issue = None
        if remote:
            # Only the opposite corner is anchored. Surface the failed check at
            # the far join, without treating the extrapolation as a measurement.
            side = remote[0]
            point, edge, _ = ends[side]
            issue = dict(id=reading.label.id, edge=edge, join=_xy(point), risk="dimension_projection_limit",
                         reason=f"The wall needs {hits[side][2]:.2f} px of projection beyond the drawn end. "
                                f"The limit is {continuation_limit(faces[side]):.2f} px.")
            if not localize:
                issue["reason"] += " Check the far join."
        elif abs(shift) > JOIN_TOLERANCE:
            point, edge, _ = ends[side]
            projected = extra > JOIN_TOLERANCE
            kind = "projected continuation of the face" if projected else "face"
            issue = dict(id=reading.label.id, edge=edge, join=_xy(point), target=_xy(target),
                         risk="dimension_continuation_unresolved" if projected else "dimension_face_conflict",
                         reason=f"The join is {abs(shift):.1f} px from the {kind} indicated by {label}.")
            if not localize:
                issue["reason"] += " Check whether the wall continues or the insulation returns here."
        projected = max(h[2] for h in hits) > JOIN_TOLERANCE
        comparison["status"] = "review" if issue else "projected" if projected else "aligned"
        if localize:
            # The anchored end is within tolerance. Only the other join can
            # need projection, even when its lateral offset is negligible.
            if projected and not issue:
                side = max(range(2), key=lambda j: hits[j][2])
                point, edge, _ = ends[side]
                issue = dict(id=reading.label.id, edge=edge, join=_xy(point), risk="dimension_continuation_unresolved",
                             reason=f"The face indicated by {label} ends {hits[side][2]:.2f} px before this join.")
            if issue:
                issue.update(vertex=ends[side][2], extent_px=max(abs(hits[side][1]), hits[side][2]))
        yield comparison, issue


class DimensionIndex:
    """Separate searchable page evidence from the spans tied to the selected roof."""

    def __init__(self, drawing, native, clipped):
        self.lines = drawing.lines
        self.annotations = set()
        self.readings, self.local = [], []
        self.calibration = _calibration([])
        self.status = native.get("text_status", "complete")
        if self.status != "complete":
            return
        labels = [DimensionLabel.model_validate(item) for item in native.get("labels", ())]
        if native.get("vector_status", "complete") != "complete":
            self.status = native["vector_status"]
            self.readings = [Reading(label, None) for label in labels]
            return

        def nearby(point, radius):
            ids = drawing.nearby(_window(point, radius))
            if len(ids) > 256:
                return []
            return [(i, *self.lines[i].coords) for i in ids if i not in clipped]

        spans = [_find_span(label, nearby) for label in labels]
        counts = Counter(s.baseline for s in spans if s)
        for span in spans:
            if span:
                self.annotations.update(span.annotations)
        region = box(*drawing.bounds)
        for label, span in zip(labels, spans):
            faces = ()
            if span and counts[span.baseline] == 1:
                faces = _associate(span, self.lines, nearby, self.annotations)
            reading = Reading(label, span, faces)
            self.readings.append(reading)
            if faces and all(region.intersection(self.lines[i]).length >= 6 for i in faces):
                self.local.append(reading)
        self.calibration = _calibration(self.local)

    def evidence(self, bounds, *, region=False, limit=8):
        window = box(*bounds)
        rows = self.local.copy() if region else []
        for r in self.readings:
            if region and r in self.local:
                continue
            if (window.intersects(LineString(segment(r.label)))
                    or r.span and any(window.intersects(self.lines[i]) for i in r.span.annotations)):
                rows.append(r)
        return dict(status=self.status, items=[r.summary(self.lines) for r in rows[:limit]],
                    omitted=max(0, len(rows)-limit))

    def compare(self, path, *, report_limits=False, localize=False):
        comparisons, issues = [], []
        for reading in self.local:
            scale_check = self.calibration.get("checks", {}).get(reading.label.id)
            for comparison, issue in _crossings(reading, self.lines, path, report_limits=report_limits,
                                                localize=localize):
                # Do not transplant a figured width to a different station on
                # diverging walls, or past the end of a finite face.
                span = reading.span.length
                if (scale_check and max(comparison["extension_px"]) <= JOIN_TOLERANCE
                        and abs(comparison["face_span_px"]-span) <= max(1., .005*span)):
                    comparison.update(**scale_check,
                                      residual_px=round(comparison["draft_px"]-scale_check["expected_px"], 3))
                comparisons.append(comparison)
                if issue:
                    issues.append(issue)
                if reading.label.id in self.calibration.get("ids", ()):
                    issues.append(dict(id=reading.label.id, edge=comparison["edge"],
                                       join=_xy(_mid(*segment(reading.label))), risk="dimension_scale_conflict",
                                       reason="The figured spans imply conflicting scales. Check the labelled "
                                              "faces, units and view before using a physical distance."))
        return dict(comparisons=comparisons, issues=issues)
