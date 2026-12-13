"""Finite PDF linework in a source-pixel corridor around one directed section.

Only drawing nodes and the two locked anchors join graph edges. Projection,
clipping and extension observations are separate, even at sub-pixel gaps.
"""
from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import pairwise
from math import cos, dist, isfinite, radians
from typing import Literal, Sequence

from shapely import STRtree, linestrings, prepare
from shapely.geometry import LineString, Point as Location, box

from .outline_geometry import EPS, MAX_POINTS, _cross
from .outline_review_models import MAX_STROKES, ReviewStroke

Point = tuple[float, float]
Path = tuple[Point, ...]
TargetKind = Literal["endpoint", "finite_crossing", "projection", "parallel_face", "extension"]

# Independent per-view budgets. The tool ranks at most three alternatives from
# this internal search alongside the unchanged path.
MAX_PAIRS = 16_384
MAX_INTERSECTIONS = 2_048
MAX_TARGETS = 4_096
MAX_EXPANSIONS = 4_096
MAX_ROUTES = 16


def segment(stroke: ReviewStroke) -> tuple[Point, Point]:
    return (stroke.start.x, stroke.start.y), (stroke.end.x, stroke.end.y)


class StrokeIndex:
    """Index entire strokes, retaining direction, clip flags, IDs and source order."""

    def __init__(self, strokes: Sequence[ReviewStroke]):
        self.strokes = tuple(strokes)
        self._tree = STRtree(linestrings([segment(s) for s in self.strokes]) if self.strokes else [])

    def query(self, bounds: tuple[float, float, float, float]) -> list[ReviewStroke]:
        return [self.strokes[i] for i in sorted(self._tree.query(box(*bounds), predicate="intersects"))]


@dataclass(frozen=True)
class SnapTarget:
    point: Point
    kind: TargetKind
    stroke_ids: tuple[str, ...]
    clipped: bool
    gap_px: float


def _simplify(path: Path) -> Path:
    """Collapse splits on the same line, retaining every true turn and both anchors."""
    result = []
    for p in path:
        if len(result) >= 2:
            a, b = result[-2:]
            if (abs(_cross(a, b, p)) <= EPS * dist(a, p)
                    and dist(a, p) > max(dist(a, b), dist(b, p))):
                result.pop()
        result.append(p)
    return tuple(result)


@dataclass(frozen=True)
class StrokeGraph:
    targets: tuple[SnapTarget, ...]
    truncated: bool
    _anchors: tuple[Point, Point]
    _adjacent: dict[Point, set[Point]]
    _routes: tuple[Path, ...]

    def paths(self) -> tuple[Path, ...]:
        return self._routes

    def supports_path(self, points: Sequence[Point]) -> bool:
        """Check a directed chain against actual edges, including intermediate splits."""
        if (not 2 <= len(points) <= MAX_POINTS or (points[0], points[-1]) != self._anchors
                or any(not isfinite(v) for p in points for v in p)
                or len(set(points)) != len(points) or not LineString(points).is_simple):
            return False
        # Also reject a retrace through a split hidden by simplification or
        # tiny floating-point deviations in a rotated collinear chain.
        visited = {points[0]}
        for a, b in pairwise(points):
            length = dist(a, b)
            current = a
            while current != b:
                remaining = dist(current, b)
                forward = [p for p in self._adjacent.get(current, ())
                           if abs(_cross(a, b, p)) <= EPS * length and dist(p, b) < remaining
                           and dist(current, p) <= remaining + EPS]
                if not forward:
                    return False
                current = min(forward, key=lambda p: dist(current, p))
                if current in visited:
                    return False
                visited.add(current)
        return True


def _search(adjacent, start, end):
    """Bounded best-first enumeration. Search canonically for either ring winding."""
    reverse = start > end
    if reverse:
        start, end = end, start
    if start not in adjacent or end not in adjacent:
        return (), False
    queue = [(dist(start, end), 0., (start,))]
    routes = []
    expansions = 0
    while queue:
        _, length, path = heappop(queue)
        last = path[-1]
        if last == end:
            candidate = _simplify(path)
            if len(candidate) <= MAX_POINTS and LineString(candidate).is_simple:
                routes.append(candidate[::-1] if reverse else candidate)
                if len(routes) == MAX_ROUTES:
                    return tuple(routes), bool(queue)
            continue
        for following in sorted(adjacent[last]):
            if following in path:
                continue
            if expansions >= MAX_EXPANSIONS:
                return tuple(routes), True
            expansions += 1
            total = length + dist(last, following)
            heappush(queue, (total + dist(following, end), total, path + (following,)))
    return tuple(routes), False


@dataclass(frozen=True)
class _Line:
    a: Point
    b: Point
    ids: tuple[str, ...]
    clipped: frozenset[Point]

    def projection(self, p):
        """Signed position along the stroke in pixels and the unbounded projection."""
        dx, dy = self.b[0] - self.a[0], self.b[1] - self.a[1]
        length = dist(self.a, self.b)
        t = ((p[0] - self.a[0]) * dx + (p[1] - self.a[1]) * dy) / length
        return t, (self.a[0] + dx * t / length, self.a[1] + dy * t / length)


def _deduplicate(strokes):
    # A duplicate in reverse order contributes provenance, not another branch.
    groups = defaultdict(list)
    for stroke in strokes:
        a, b = segment(stroke)
        if dist(a, b) > EPS:
            groups[min(a, b), max(a, b)].append(stroke)
    for (a, b), group in sorted(groups.items()):
        clipped = {a, b}
        for s in group:
            start, end = segment(s)
            if not s.start_clipped:
                clipped.discard(start)
            if not s.end_clipped:
                clipped.discard(end)
        yield _Line(a, b, tuple(sorted({s.id for s in group})), frozenset(clipped))


class _Window:
    def __init__(self, path, radius, lines):
        self.path = path
        self.radius = radius
        self.source = LineString(path)
        self.lines = lines
        self.splits = [set() for _ in lines]
        self.sources = defaultdict(set)
        self.endpoints = set()
        self.crossings = set()
        self.hints = {}
        self.truncated = False
        # Share arithmetic roundoff at coincident intersections. Prefer the exact
        # source coordinates of an anchor, then an original stroke endpoint.
        self.nodes = {}
        for p in (path[0], path[-1]):
            self.canonical(p)

    def canonical(self, p):
        return self.nodes.setdefault((round(p[0], 8), round(p[1], 8)), p)

    def split(self, i, p):
        self.splits[i].add(p)
        self.sources[p].update(self.lines[i].ids)

    def hint(self, p, kind, gap, ids, clipped=False):
        key = p, kind, clipped
        if key in self.hints:
            old_gap, sources = self.hints[key]
            gap = min(gap, old_gap)
            sources.update(ids)
        elif len(self.hints) >= MAX_TARGETS:
            self.truncated = True
            return
        else:
            sources = set(ids)
        self.hints[key] = gap, sources

    def inspect(self, i, line):
        length = dist(line.a, line.b)
        for p in (line.a, line.b):
            gap = self.source.distance(Location(p))
            if gap > self.radius + EPS:
                continue
            if p in line.clipped:
                self.hint(p, "endpoint", gap, line.ids, True)
            else:
                node = self.canonical(p)
                self.endpoints.add(node)
                self.split(i, node)
        # Continue joining anchors after exhausting the observation budget.
        # Dense hatching must not allocate a projection for every vertex/stroke.
        if len(self.hints) >= MAX_TARGETS:
            self.truncated = True
            for p in (self.path[0], self.path[-1]):
                t, q = line.projection(p)
                if EPS < t < length - EPS and dist(p, q) <= EPS:
                    self.split(i, p)
            return
        projections = [line.projection(p) for p in self.path]
        for p, (t, q) in zip(self.path, projections):
            gap = dist(p, q)
            if EPS < t < length - EPS and gap <= self.radius + EPS:
                self.hint(q, "projection", gap, line.ids)
                if gap <= EPS and p in (self.path[0], self.path[-1]):
                    self.split(i, p)
        for (a, b), ((s, u), (t, v)) in zip(pairwise(self.path), pairwise(projections)):
            # A parallel face is an observation on the overlapping part, never
            # evidence that a perpendicular connection exists to either end.
            lo, hi = max(0., min(s, t)), min(length, max(s, t))
            if hi <= lo or abs(t - s) < cos(radians(6)) * dist(a, b):
                continue
            fraction = ((lo + hi) / 2 - s) / (t - s)
            q = tuple(x + (y - x) * fraction for x, y in zip(u, v))
            gap = abs(_cross(a, b, q)) / dist(a, b)
            if .5 <= gap <= self.radius + EPS:
                self.hint(q, "parallel_face", gap, line.ids)

    def intersect(self, i, j):
        first, second = self.lines[i], self.lines[j]
        a, b, c, d = first.a, first.b, second.a, second.b
        ab, cd = dist(a, b), dist(c, d)
        denominator = (b[0]-a[0]) * (d[1]-c[1]) - (b[1]-a[1]) * (d[0]-c[0])
        if abs(denominator) <= 1e-12 * ab * cd:
            # Partial coincident strokes share all splits within their overlap.
            overlapping = False
            if abs(_cross(a, b, c)) <= EPS * ab:
                for index, other in ((i, second), (j, first)):
                    for p in (other.a, other.b):
                        if p in other.clipped or self.canonical(p) not in self.endpoints:
                            continue
                        t, q = self.lines[index].projection(p)
                        if EPS < t < dist(self.lines[index].a, self.lines[index].b) - EPS and dist(p, q) <= EPS:
                            self.split(index, self.canonical(p))
                            overlapping = True
            return overlapping

        t = _cross(a, c, d) / denominator
        u = -_cross(a, b, c) / denominator
        gap = max(0., -t * ab, (t-1) * ab, -u * cd, (u-1) * cd)
        if gap > self.radius + EPS:
            return False
        p = a[0] + t * (b[0]-a[0]), a[1] + t * (b[1]-a[1])
        if self.source.distance(Location(p)) > self.radius + EPS:
            return False
        clipped = any((v * length <= EPS and line.a in line.clipped)
                      or ((1-v) * length <= EPS and line.b in line.clipped)
                      for v, length, line in ((t, ab, first), (u, cd, second)))
        if gap > EPS:
            self.hint(p, "extension", gap, first.ids + second.ids, clipped)
        elif not clipped:
            # Keep the exact endpoint of a T-junction, including at large
            # page coordinates where the computed crossing can lose precision.
            p = next((q for q in (a, b, c, d) if dist(p, q) <= EPS), p)
            node = self.canonical(p)
            self.split(i, node)
            self.split(j, node)
            if EPS < t * ab < ab - EPS or EPS < u * cd < cd - EPS:
                self.crossings.add(node)
        return True

    def split_intersections(self):
        if not self.lines:
            return
        tree = STRtree(linestrings([(line.a, line.b) for line in self.lines]))
        pairs = hits = 0
        for i, segment in enumerate(tree.geometries):
            for j in sorted(tree.query(segment, predicate="dwithin", distance=2*self.radius + EPS)):
                if j <= i:
                    continue
                if pairs >= MAX_PAIRS or hits >= MAX_INTERSECTIONS:
                    self.truncated = True
                    return
                pairs += 1
                hits += int(self.intersect(i, j))

    def finish(self):
        corridor = self.source.buffer(self.radius + EPS, quad_segs=32)
        prepare(corridor)
        adjacent = defaultdict(set)
        for line, nodes in zip(self.lines, self.splits):
            for a, b in pairwise(sorted(nodes, key=lambda p: dist(line.a, p))):
                if dist(a, b) > EPS and corridor.covers(LineString((a, b))):
                    adjacent[a].add(b)
                    adjacent[b].add(a)
        targets = []
        for kind, points in (("endpoint", self.endpoints), ("finite_crossing", self.crossings)):
            for p in points:
                targets.append(SnapTarget(p, kind, tuple(sorted(self.sources[p])), False,
                                          self.source.distance(Location(p))))
        for (p, kind, clipped), (gap, ids) in self.hints.items():
            if kind == "projection":
                p = self.canonical(p)
                if p in self.endpoints or p in self.crossings:
                    continue
            targets.append(SnapTarget(p, kind, tuple(sorted(ids)), clipped, gap))
        targets.sort(key=lambda t: (t.clipped or t.kind not in ("endpoint", "finite_crossing"),
                                    t.gap_px, t.kind, t.point, t.stroke_ids))
        anchors = self.path[0], self.path[-1]
        # An all-risk ring still has inspectable targets, but no stable
        # outside anchors. Only a smaller directed section can be routed.
        routes, limited = _search(adjacent, *anchors) if anchors[0] != anchors[1] else ((), False)
        return StrokeGraph(tuple(targets[:MAX_TARGETS]), self.truncated or limited or len(targets) > MAX_TARGETS,
                           anchors, dict(adjacent), routes)


def build_graph(strokes: Sequence[ReviewStroke], path: Path, radius: float) -> StrokeGraph:
    """Build a bounded local graph without moving an anchor or extending a stroke."""
    closed = len(path) >= 4 and path[0] == path[-1]
    if (not isfinite(radius) or radius < 0 or not 2 <= len(path) <= MAX_POINTS + int(closed)
            or (path[0] == path[-1] and not closed) or any(not isfinite(v) for p in path for v in p)
            or any(dist(a, b) <= EPS for a, b in pairwise(path))):
        raise ValueError("invalid_review_corridor")
    lines = list(_deduplicate(strokes))
    if lines:
        tree = STRtree(linestrings([(line.a, line.b) for line in lines]))
        nearby = tree.query(LineString(path), predicate="dwithin", distance=radius + EPS)
        lines = [lines[i] for i in sorted(nearby)]
    window = _Window(path, radius, lines[:MAX_STROKES])
    window.truncated = len(lines) > MAX_STROKES
    for i, line in enumerate(window.lines):
        window.inspect(i, line)
    window.split_intersections()
    return window.finish()
