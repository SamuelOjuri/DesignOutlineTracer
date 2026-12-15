"""Finite PDF linework in a source-pixel corridor around one directed section.

Only drawing nodes and the two locked anchors join graph edges. Projection,
clipping and extension observations are separate, even at sub-pixel gaps.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import pairwise
from math import cos, dist, isfinite, radians
from typing import Literal, Sequence

from shapely import STRtree, linestrings, prepare
from shapely.geometry import LineString, Point as Location, box

from .outline_geometry import EPS, MAX_POINTS, _cross, _line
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


def _turn_allowed(previous, node, following, ends):
    """A T or a real endpoint can establish a turn. Two through-lines cannot.

    An unrelated stroke ending at this crossing must not grant permission to
    leave via an arm that has no endpoint there.
    """
    if previous is None:
        return True
    if abs(_cross(previous, node, following)) <= EPS * dist(previous, following):
        return True
    return previous in ends.get(node, ()) or following in ends.get(node, ())


@dataclass(frozen=True)
class StrokeGraph:
    targets: tuple[SnapTarget, ...]
    truncated: bool
    _anchors: tuple[Point, Point]
    _adjacent: dict[Point, set[Point]]
    _routes: tuple[Path, ...]
    stats: dict[str, int]
    limits: tuple[str, ...]
    _ends: dict[Point, set[Point]]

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
        previous = None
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
                following = min(forward, key=lambda p: dist(current, p))
                if not _turn_allowed(previous, current, following, self._ends):
                    return False
                previous, current = current, following
                if current in visited:
                    return False
                visited.add(current)
        return True


def _search(adjacent, start, end, stats, limits, ends, faces):
    """Round-robin best-first walks on different faces, sharing both caps."""
    reverse = start > end
    if reverse:
        start, end = end, start
    if start not in adjacent or end not in adjacent:
        return ()
    active = deque([None])
    queues = {None: [(dist(start, end), 0., (start,))]}
    routes = []
    seen = set()
    expansions = 0
    while active:
        branch = active.popleft()
        queue = queues[branch]
        _, length, path = heappop(queue)
        if queue:
            active.append(branch)
        else:
            del queues[branch]
        last = path[-1]
        if last == end:
            candidate = _simplify(path)
            if candidate in seen:
                stats["duplicates"] += 1
                continue
            if len(candidate) <= MAX_POINTS and LineString(candidate).is_simple:
                seen.add(candidate)
                routes.append(candidate[::-1] if reverse else candidate)
                if len(routes) == MAX_ROUTES:
                    if active:
                        limits.add("graph_routes")
                    return tuple(routes)
            continue
        for following in sorted(adjacent[last]):
            if following in path:
                continue
            previous = path[-2] if len(path) > 1 else None
            if not _turn_allowed(previous, last, following, ends):
                stats["through_turns_rejected"] += 1
                continue
            if expansions >= MAX_EXPANSIONS:
                limits.add("graph_expansions")
                return tuple(routes)
            expansions += 1
            stats["expansions"] = expansions
            total = length + dist(last, following)
            key = branch
            # Keep each first turn onto a face in contention even where the
            # lower-cost straight path shares most of its prefix.
            if previous is None or abs(_cross(previous, last, following)) > EPS * dist(previous, following):
                key = last, faces.get((last, following), following)
            if key not in queues:
                active.append(key)
                queues[key] = []
            heappush(queues[key], (total + dist(following, end), total, path + (following,)))
    return tuple(routes)


@dataclass(frozen=True)
class _Line:
    a: Point
    b: Point
    ids: tuple[str, ...]
    clipped: frozenset[Point]

    def continues(self, anchor, axis):
        """Replacing a corner leaves the other end of this arm fixed."""
        return (_aligned(self.a, self.b, axis) >= .995
                and abs(_cross(self.a, self.b, anchor)) <= .5 * dist(self.a, self.b))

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


def _aligned(a, b, axis):
    return abs((b[0] - a[0])*axis[0] + (b[1] - a[1])*axis[1]) / dist(a, b)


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
        self.faces = {}
        self.stats = dict(pairs=0, intersections=0, finite_intersections=0, expansions=0,
                          through_turns_rejected=0, duplicates=0)
        self.limits: set[str] = set()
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
            self.limits.add("graph_hints")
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
            self.limits.add("graph_hints")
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
            signed_offset = _cross(a, b, q) / dist(a, b)
            gap = abs(signed_offset)
            if gap <= self.radius + EPS:
                # Classify overlapping fragments by signed wall offset. This
                # affects queue scheduling only, never joins disconnected ink.
                key = tuple(sorted((a, b))), round(signed_offset if a < b else -signed_offset, 2)
                if i not in self.faces or (lo-hi, gap, key) < self.faces[i]:
                    self.faces[i] = lo-hi, gap, key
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
            self.stats["finite_intersections"] += 1
            # Keep the exact endpoint of a T-junction, including at large
            # page coordinates where the computed crossing can lose precision.
            p = next((q for q in (a, b, c, d) if dist(p, q) <= EPS), p)
            node = self.canonical(p)
            self.split(i, node)
            self.split(j, node)
            if EPS < t * ab < ab - EPS or EPS < u * cd < cd - EPS:
                self.crossings.add(node)
        return True

    def _pairs(self, tree):
        # Intersect finite ink first. A broad pairwise radius around the
        # entire corridor floods the intersection cap with extrapolations.
        seen = set()
        for i, geometry in enumerate(tree.geometries):
            for j in sorted(tree.query(geometry, predicate="dwithin", distance=2*EPS)):
                if i < j:
                    seen.add((i, j))
                    yield i, j
        # An extension can only help at an original corner, between strokes
        # that already point along the two incident arms. A qualifying stroke
        # must approach within the corner displacement plus one gap allowance.
        for k in sorted(range(1, len(self.path)-1), key=self.path.__getitem__):
            a, p, b = self.path[k-1:k+2]
            nearby = sorted(tree.query(Location(p), predicate="dwithin", distance=2*self.radius + EPS))
            # A stroke on a different offset cannot establish the fixed end
            # of the arm. Do not spend the intersection budget extending it.
            first, second = ([i for i in nearby if self.lines[i].continues(anchor, axis)]
                             for anchor, axis in ((a, _line(a, p)[0]), (b, _line(p, b)[0])))
            for i in first:
                for j in second:
                    pair = min(i, j), max(i, j)
                    if i != j and pair not in seen:
                        seen.add(pair)
                        yield pair

    def split_intersections(self):
        if not self.lines:
            return
        tree = STRtree(linestrings([(line.a, line.b) for line in self.lines]))
        for i, j in self._pairs(tree):
            if self.stats["pairs"] >= MAX_PAIRS:
                self.limits.add("graph_pairs")
            if self.stats["intersections"] >= MAX_INTERSECTIONS:
                self.limits.add("graph_intersections")
            if "graph_pairs" in self.limits or "graph_intersections" in self.limits:
                return
            self.stats["pairs"] += 1
            self.stats["intersections"] += int(self.intersect(i, j))

    def finish(self):
        corridor = self.source.buffer(self.radius + EPS, quad_segs=32)
        prepare(corridor)
        adjacent = defaultdict(set)
        ends = defaultdict(set)
        faces = {}
        for i, (line, nodes) in enumerate(zip(self.lines, self.splits)):
            for a, b in pairwise(sorted(nodes, key=lambda p: dist(line.a, p))):
                if dist(a, b) > EPS and corridor.covers(LineString((a, b))):
                    adjacent[a].add(b)
                    adjacent[b].add(a)
                    for p, q in ((a, b), (b, a)):
                        if any(x not in line.clipped and dist(p, x) <= EPS for x in (line.a, line.b)):
                            ends[p].add(q)
                        if i in self.faces:
                            faces[p, q] = self.faces[i][2]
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
        routes = _search(adjacent, *anchors, self.stats, self.limits, ends, faces) if anchors[0] != anchors[1] else ()
        if len(targets) > MAX_TARGETS:
            self.limits.add("graph_targets")
        self.stats.update(connected_anchors=sum(p in adjacent for p in set(anchors)),
                          nodes=len(adjacent), edges=sum(map(len, adjacent.values())) // 2,
                          targets=len(targets), hints=len(self.hints), raw_paths=len(routes),
                          faces=len({entry[2] for entry in self.faces.values()}))
        return StrokeGraph(tuple(targets[:MAX_TARGETS]), bool(self.limits),
                           anchors, dict(adjacent), routes, self.stats, tuple(sorted(self.limits)), ends)


def build_graph(strokes: Sequence[ReviewStroke], path: Path, radius: float, *,
                travel_px: float | None = None) -> StrokeGraph:
    """Build a bounded local graph without moving an anchor or extending a stroke."""
    closed = len(path) >= 4 and path[0] == path[-1]
    if (not isfinite(radius) or radius < 0
            or (travel_px is not None and (not isfinite(travel_px) or travel_px < 0))
            or not 2 <= len(path) <= MAX_POINTS + int(closed)
            or (path[0] == path[-1] and not closed) or any(not isfinite(v) for p in path for v in p)
            or any(dist(a, b) <= EPS for a, b in pairwise(path))):
        raise ValueError("invalid_review_corridor")
    lines = list(_deduplicate(strokes))
    distinct = len(lines)
    if travel_px is not None:
        radius = min(radius, travel_px)
    if lines:
        tree = STRtree(linestrings([(line.a, line.b) for line in lines]))
        nearby = tree.query(LineString(path), predicate="dwithin", distance=radius + EPS)
        lines = [lines[i] for i in sorted(nearby)]
    corridor_strokes = len(lines)
    if len(lines) * (len(lines)-1) > 2 * MAX_PAIRS:
        # Dense hatch crossings can consume the entire pair allowance before
        # either join is reached. Filter by local wall directions, never by
        # length: even sub-pixel transverse connectors are significant.
        axes = [_line(a, b)[0] for a, b in pairwise(path)]
        lines = [line for line in lines
                 if any(not .1 <= _aligned(line.a, line.b, axis) <= .995 for axis in axes)]
    window = _Window(path, radius, lines[:MAX_STROKES])
    window.stats.update(strokes_received=len(strokes), distinct_strokes=distinct,
                        corridor_strokes=corridor_strokes, off_axis_strokes=corridor_strokes-len(lines),
                        retained_strokes=len(window.lines),
                        clipped_ends=sum(len(line.clipped) for line in window.lines))
    if len(lines) > MAX_STROKES:
        window.limits.add("graph_strokes")
    for i, line in enumerate(window.lines):
        window.inspect(i, line)
    window.split_intersections()
    return window.finish()
