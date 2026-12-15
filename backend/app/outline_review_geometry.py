"""Identify disputed runs on fitted rings, independently of the first-pass status.

All distances here are source pixels. Audit thresholds only trigger inspection.
They never move a vertex or increase the verifier's movement allowance.
"""
from dataclasses import dataclass
from hashlib import sha256
from math import fsum
from typing import Sequence

from shapely.geometry import LineString

from . import outline_geometry as g
from .outline_models import OutlineProposal
from .outline_review_graph import Path, Point, StrokeIndex, segment
from .outline_review_models import ReviewSpan, ReviewStroke


Bounds = tuple[float, float, float, float]


def identifier(kind: str, *parts) -> str:
    return kind + "_" + sha256(repr(parts).encode()).hexdigest()[:16]


def window(path: Path, margin: float) -> Bounds:
    xs, ys = zip(*path)
    return min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin


@dataclass(frozen=True)
class DimensionWitness:
    """An independently identified extension line tied to an original side.

    No printed measurements or agent-supplied coordinates are accepted. Untagged
    PDF ink alone cannot establish that a line belongs to a dimension.
    """
    proposal_id: str
    edge: int
    stroke_id: str


@dataclass(frozen=True)
class Section:
    section_id: str
    proposal_id: str
    kind: str
    indices: tuple[int, ...]  # vertices in stored order, including both anchors
    disputed_edges: tuple[int, ...]  # exclude neighbours included just for context
    path: Path
    anchor_ids: tuple[str, str]
    reasons: tuple[str, ...]
    impact_px2: float
    witness_ids: tuple[str, ...]
    context_edges: tuple[int, ...] = ()  # Read-only parent, never an additional decision.

    @property
    def span(self) -> ReviewSpan:
        return ReviewSpan(proposal_id=self.proposal_id, start_edge=self.indices[0], end_edge=self.indices[-2])

    @property
    def explanation(self) -> str:
        descriptions = {
            "unstable_anchors": "The adjoining sides do not establish two fixed corners. Check this stretch manually.",
            "dimension_conflict": "The dimension witness and fitted side follow different faces.",
            "short_return": "The trace changes wall face twice. Check both highlighted joins before using this outline.",
            "corner_gap": "A stroke stops before the corner. Check where the adjoining sides meet.",
            "unsupported": "The drawing provides weak support for this part of the perimeter.",
            "parallel_face": "More than one nearby face could account for this side.",
            "face_change": "A short connector switches between parallel faces.",
            "interrupted_stroke": "A gap interrupts the line along this side.",
            "dense_linework": "Dense linework prevented a complete check of this side.",
        }
        return next((message for code, message in descriptions.items() if code in self.reasons),
                    "Check the alignment of this section against the drawing.")


def _runs(marked: list[set[str]], points: Path):
    """The closing edge and edge zero belong to the same circular run."""
    if all(marked):
        first = points.index(min(points))
        yield tuple((first + i) % len(points) for i in range(len(points)))
        return
    for i, reasons in enumerate(marked):
        if reasons and not marked[i - 1]:
            run = []
            while marked[i]:
                run.append(i)
                i = (i + 1) % len(points)
            yield tuple(run)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _mark_steps(points: Path, lengths, axes, marked, radius):
    # A transverse connector between forward runs can be real, even with
    # perfect vector support. Inspect both changes of face as one abutment.
    size = len(points)
    for i, length in enumerate(lengths):
        after = (i + 1) % size
        if (length <= radius and max(lengths[i - 1], lengths[after]) >= 2 * length
                and _dot(axes[i - 1], axes[after]) > .99
                and max(abs(_dot(axes[i], axes[j])) for j in (i - 1, after)) < .18):
            marked[i].add("face_change")
    for i in range(size):
        j = (i + 2) % size
        if ("face_change" in marked[i] and "face_change" in marked[j]
                and _dot(axes[i], axes[j]) < -.97):
            for k in (i - 1, i, i + 1, j, j + 1):
                marked[k % size].add("short_return")


def _check_edge(a, b, strokes, radius, reasons):
    """Check gaps and competing faces without pairing arbitrary strokes."""
    if len(strokes) > 512:
        reasons.add("dense_linework")
        return radius
    direction, normal, offset = g._line(a, b)
    length = g._distance(a, b)
    faces = {}
    for stroke in strokes:
        p, q = segment(stroke)
        if abs(_dot(direction, g._line(p, q)[0])) < .995:
            continue
        distances = [_dot(normal, v) - offset for v in (p, q)]
        if max(map(abs, distances)) > radius or abs(distances[0] - distances[1]) > 1:
            continue
        low, high = sorted(_dot(direction, (v[0] - a[0], v[1] - a[1])) for v in (p, q))
        if high > 0 and low < length:
            key = round(sum(distances) / 2)
            faces.setdefault(key, []).append((max(0., low), min(high, length)))
    on_side = faces.get(0, [])
    if on_side and (min(p for p, _ in on_side) > 1 or max(q for _, q in on_side) < length - 1):
        reasons.add("corner_gap")
    if on_side and g._union_length(on_side) < length * .98:
        reasons.add("interrupted_stroke")
    offsets = [abs(k) for k, intervals in faces.items()
               if abs(k) >= 2 and g._union_length(intervals) >= .45 * length]
    if offsets:
        reasons.add("parallel_face")
    return max(offsets, default=0.)


def reliable(edge):
    return edge.source != "unsupported" and edge.support >= .55 and not edge.ambiguous


def _risk_groups(marked, points, proposal):
    """Merge risks when finding an outside anchor would cross into the next one.

    The intervening edge supplies context only. Two independent, supported
    risks can still use the same unchanged leg, e.g. opposite parallel walls.
    """
    groups = marked.copy()
    for i, reasons in enumerate(marked):
        left, right = i-1, (i+1) % len(points)
        if (not reasons and marked[left] and marked[right]
                and not (reliable(proposal.edges[left]) and reliable(proposal.edges[right]))):
            groups[i] = {"context"}
    yield from _runs(groups, points)


def _partition(run, points, proposal, marked, impact):
    """Assign risks once, before issuing IDs. Search outwards from both joins.

    A reliable edge may still carry an audit warning (e.g. competing ink).
    A change of face needs the legs on either side of its connector. Keep
    paired connectors together even when a broader warning crosses zero.
    """
    n = len(points)
    stable = [reliable(e) for e in proposal.edges]
    risks = tuple(i for i in run if marked[i])

    def extent(core):
        if len(core) >= n - 2:
            return None
        left, right = (core[0] - 1) % n, (core[-1] + 1) % n
        span = [left, *core, right]
        while len(span) < n and not stable[span[0] - 1]:
            span.insert(0, (span[0] - 1) % n)
        while len(span) < n and not stable[(span[-1] + 1) % n]:
            span.append((span[-1] + 1) % n)
        if len(span) == n or any(marked[i] and i not in risks for i in span):
            return None
        return tuple(span)

    if not any(stable):
        yield run, risks, False
        return
    if len(run) <= 5 and (span := extent(run)):
        yield span, risks, True
        return

    # A long wall group can include every edge on a roof. Start at each
    # physical wall in turn, considering both endpoints rather than pinning
    # the ends of a short connector. Prefer a complete recess to its parts.
    remaining = set(risks)
    choices = []
    returns = list(_runs([{"step"} if "short_return" in m else set() for m in marked], points))
    protected = {i for group in returns for i in group}
    seeds = [group for group in returns if group[0] in remaining]
    seeds.extend((i,) for i in risks if i not in protected)
    connectors = {i for i in risks if "face_change" in marked[i] and i not in protected}
    for core in seeds:
        span = extent(core)
        if span and len(span) == n - 1 and len(run) == n and sum(stable) == 1:
            span = None  # A single unaffected wall cannot localise a circular warning.
        if span and any(set(span) & set(group) and not set(group) <= set(span) for group in returns):
            span = None
        # A long neighbouring wall must not claim a connector as its final
        # edge, pinning one of the two turns that establish a change of face.
        if span and (span[0] in connectors or span[-1] in connectors):
            span = None
        path = tuple(points[i] for i in (*core, (core[-1] + 1) % n))
        key = (len(core) == 1, core[0] not in connectors, span is None,
               -round(fsum(impact[i] for i in core), 6),
               min(path, path[::-1]))
        choices.append((key, core, span))
    for _, core, span in sorted(choices):
        if not remaining.issuperset(core):
            continue
        if span is None or any(i in risks and i not in remaining for i in span):
            continue
        owned = tuple(i for i in span if i in remaining)
        remaining.difference_update(owned)
        yield span, owned, True
    for _, core, _ in sorted(choices):
        if remaining.issuperset(core):
            yield core, core, False


def audit_sections(scope: str, proposals: Sequence[OutlineProposal], bounds: Bounds, index: StrokeIndex,
                   witnesses: Sequence[DimensionWitness] = ()) -> tuple[Section, ...]:
    """Rank whole issues first, followed by addressable individual edges and corners."""
    issues, singles = [], []
    snap = g._max_shift(bounds)
    radius = 5 * snap
    for proposal in proposals:
        points = tuple((float(p.x), float(p.y)) for p in proposal.points)
        n = len(points)
        pairs = list(zip(points, points[1:] + points[:1]))
        lengths = [g._distance(*pair) for pair in pairs]
        axes = [g._line(*pair)[0] for pair in pairs]
        marked = [set() for _ in points]
        impact, witness_ids = [], [[] for _ in points]
        corners = [identifier("corner", scope, proposal.id, p) for p in points]
        _mark_steps(points, lengths, axes, marked, radius)
        for i, (a, b) in enumerate(pairs):
            edge, reasons = proposal.edges[i], marked[i]
            if edge.source == "unsupported" or edge.support < .55:
                reasons.add("unsupported")
            if edge.ambiguous:
                reasons.add("ambiguous")
            local = index.query(window((a, b), radius))
            separation = _check_edge(a, b, local, radius, reasons)
            for witness in witnesses:
                if (witness.proposal_id, witness.edge) != (proposal.id, i):
                    continue
                line = next((s for s in local if s.id == witness.stroke_id), None)
                if line is None or line.start_clipped or line.end_clipped:
                    raise ValueError("invalid_dimension_witness")
                p, q = segment(line)
                axis, normal, offset = g._line(p, q)
                if abs(_dot(axis, axes[i])) < .999 or min(g._distance(v, w) for v in (a, b)
                                                           for w in (p, q)) > radius:
                    raise ValueError("unrelated_dimension_witness")
                witness_ids[i].append(line.id)
                if max(abs(_dot(normal, v) - offset) for v in (a, b)) > .5:
                    reasons.add("dimension_conflict")
            impact.append(lengths[i] * max(snap, separation, (1 - edge.support) * radius))

        def section(kind, edges, reasons, score=0., disputed=None, context=()):
            vertices = (*edges, (edges[-1] + 1) % n)
            path = tuple(points[i] for i in vertices)
            key = tuple(sorted(tuple(sorted(pairs[i])) for i in disputed or edges))
            sid = corners[vertices[1]] if kind == "corner" else identifier(kind, scope, proposal.id, key)
            return Section(sid, proposal.id, kind, vertices, disputed or edges, path,
                           (corners[vertices[0]], corners[vertices[-1]]),
                           tuple(sorted(reasons)), score, tuple(sorted({w for i in edges for w in witness_ids[i]})),
                           context)

        for run in _risk_groups(marked, points, proposal):
            for span, owned, editable in _partition(run, points, proposal, marked, impact):
                reasons = set.union(*(marked[i] for i in owned))
                if not editable:
                    reasons.add("unstable_anchors")
                score = fsum(impact[i] for i in owned)
                issues.append(section("issue", span, reasons, score, owned, run))
        for i in range(n):
            singles.append(section("edge", (i,), marked[i]))
            singles.append(section("corner", ((i - 1) % n, i), marked[i - 1] | marked[i]))

    # Sort by the physical footprint rather than an edge number, proposal UUID,
    # starting vertex or the direction in which the outline was traced.
    issues.sort(key=lambda item: ("unstable_anchors" in item.reasons, -("dimension_conflict" in item.reasons),
                                  -("short_return" in item.reasons), -len(item.reasons),
                                  -round(item.impact_px2, 6), min(item.path, item.path[::-1])))
    return tuple(issues + singles)


@dataclass(frozen=True)
class PathEvidence:
    """Finite vector coverage. Raster support is reported on the draft edges."""

    turns: int
    support: float
    unsupported_px: float
    continuous: bool
    stroke_ids: tuple[str, ...]


def measure_path(path: Path, index: StrokeIndex) -> PathEvidence:
    """Measure actual finite coverage, including fragments shorter than a pixel."""
    covered = total = 0.
    turns = 0
    ids = set()
    previous = None
    for a, b in zip(path, path[1:]):
        axis = g._line(a, b)[0]
        if previous is not None and _dot(previous, axis) < .99999:
            turns += 1
        previous = axis
        length = g._distance(a, b)
        intervals = []
        for low, high, stroke in _coverage(a, b, index):
            intervals.append((low, high))
            ids.add(stroke.id)
        covered += g._union_length(intervals)
        total += length
    return PathEvidence(turns, min(1., covered / total), max(0., total - covered),
                        total - covered <= g.EPS, tuple(sorted(ids)))


def _coverage(a, b, index):
    axis, normal, offset = g._line(a, b)
    length = g._distance(a, b)
    for stroke in index.query(window((a, b), .5)):
        p, q = segment(stroke)
        if max(abs(_dot(normal, v) - offset) for v in (p, q)) > .5 or abs(_dot(axis, g._line(p, q)[0])) < .995:
            continue
        start, end = sorted(_dot(axis, (v[0] - a[0], v[1] - a[1])) for v in (p, q))
        low, high = max(0., start), min(length, end)
        if low < high:
            yield low, high, stroke


def _corroborated_gap(a, b, index, raster, witnessed, radius):
    """Check just the missing intervals. Strong ink elsewhere cannot hide a break."""
    axis, normal, offset = g._line(a, b)
    length = g._distance(a, b)
    intervals = [(lo, hi) for lo, hi, stroke in _coverage(a, b, index)
                 if not stroke.start_clipped and not stroke.end_clipped]
    reached = missing = 0.
    for lo, hi in sorted(intervals) + [(length, length)]:
        if lo > reached + g.EPS:
            missing += lo - reached
            if missing > radius:
                return False
            if not witnessed:
                p, q = ((a[0] + t * axis[0], a[1] + t * axis[1]) for t in (reached, lo))
                if raster is None or g._raster_support(p, q, normal, offset, raster) < .9:
                    return False
        reached = max(reached, hi)
    return missing > 0


def path_kind(original: Path, route: Path, inferred=()) -> str:
    """Name the changed interpretation, ignoring shared context on both ends."""
    if inferred:
        return "inferred_join"
    if route == original:
        return "original"
    while min(len(route), len(original)) > 2 and route[1] == original[1]:
        original, route = original[1:], route[1:]
    while min(len(route), len(original)) > 2 and route[-2] == original[-2]:
        original, route = original[:-1], route[:-1]
    if len(route) == 2:
        return "continuous_side"
    if len(route) >= len(original) + 4:
        return "real_return"
    for a, b in zip(route, route[1:]):
        axis, normal, offset = g._line(a, b)
        for p, q in zip(original, original[1:]):
            if _dot(axis, g._line(p, q)[0]) < .995:
                continue
            lo, hi = (_dot(axis, x) for x in (a, b))
            overlap = min(hi, _dot(axis, q)) - max(lo, _dot(axis, p))
            if overlap > g.EPS and min(abs(_dot(normal, x)-offset) for x in (p, q)) > g.EPS:
                return "parallel_face"
    return "joined_corner"


def follows_faces(original: Path, route: Path, nodes: set[Point], radius: float) -> bool:
    """Reject arbitrary graph detours, diagonal hatch and through-crossings alone.

    A new detail must follow a local face or transverse direction and join
    existing corners or real endpoints. Length alone cannot establish a turn.
    """
    # A split on a straight stroke, or roundoff at a finite crossing, is not
    # another boundary interpretation.
    if LineString(original).hausdorff_distance(LineString(route)) <= g.EPS:
        return False
    axes = [g._line(a, b)[0] for a, b in zip(original, original[1:])]
    for a, b in zip(route, route[1:]):
        direction = g._line(a, b)[0]
        if not any(abs(_dot(direction, axis)) > .995 or abs(_dot(direction, axis)) < .1 for axis in axes):
            return False
    original_length = sum(map(g._distance, original, original[1:]))
    if sum(map(g._distance, route, route[1:])) > original_length + 4 * radius:
        return False
    # A collinear split is harmless. Every changed turn, including both
    # ends of a real return, needs a finite endpoint on an incident arm.
    return all(p in nodes or p in original or abs(g._cross(a, p, b)) <= g.EPS*g._distance(a, b)
               for a, p, b in zip(route, route[1:], route[2:]))


def matches_witness(a: Point, b: Point, stroke: ReviewStroke, radius: float) -> bool:
    direction, normal, offset = g._line(a, b)
    p, q = segment(stroke)
    return (not stroke.start_clipped and not stroke.end_clipped
            and abs(_dot(direction, g._line(p, q)[0])) > .999
            and all(abs(_dot(normal, v) - offset) <= .5 for v in (p, q))
            and min(g._distance(v, w) for v in (p, q) for w in (a, b)) <= radius)


def _unclipped(a, b, index):
    return [(lo, hi, s.id) for lo, hi, s in _coverage(a, b, index)
            if not s.start_clipped and not s.end_clipped]


def _supported(a, b, index):
    coverage = g._union_length([(lo, hi) for lo, hi, _ in _unclipped(a, b, index)])
    return coverage >= g._distance(a, b) - g.EPS


def _join_points(anchor, corner, endpoints, radius, index):
    """Real endpoints on the adjacent wall arm, never projections."""
    length = g._distance(anchor, corner)
    direction = g._line(anchor, corner)[0]
    aligned = (p for p in endpoints if p != anchor and p != corner and g._distance(p, corner) <= radius
               and abs(g._cross(anchor, corner, p)) <= g.EPS * length
               and _dot(g._line(anchor, p)[0], direction) > .999)
    nearest = sorted(aligned, key=lambda p: (g._distance(p, corner), p))[:4]
    return [p for p in nearest if _supported(anchor, p, index)]


def inferred_routes(section: Section, index: StrokeIndex, witnesses: Sequence[ReviewStroke],
                    targets, radius: float, source: g.SourceRaster | None, *,
                    rejected: list[str] | None = None):
    """Separate hypotheses from graph paths. Never bridge an uncorroborated gap."""
    path = section.path
    raster = None if source is None else (source.gray.load(), source.origin, *source.gray.size)

    def witnessed(a, b):
        return any(matches_witness(a, b, s, radius) for s in witnesses)

    def reject(reason):
        if rejected is not None:
            rejected.append(reason)

    # A pair of returns hides a possible continuous side. Require supporting
    # ink on BOTH straight legs plus an independent witness or raster evidence.
    for i in range(len(path) - 5):
        a, b, _, _, c, d = path[i:i + 6]
        if a == d:
            continue
        axis, normal, offset = g._line(a, d)
        if (any(abs(_dot(normal, v) - offset) > .5 for v in (b, c))
                or min(_dot(axis, g._line(p, q)[0]) for p, q in ((a, b), (c, d))) < .999
                or _dot(axis, g._line(b, c)[0]) < .999):
            continue
        if not _supported(a, b, index) or not _supported(c, d, index):
            reject("unsupported_join")
            continue
        if _corroborated_gap(b, c, index, raster, witnessed(a, d), radius):
            yield path[:i + 1] + path[i + 5:], (i,)
        elif not measure_path((b, c), index).continuous:
            reject("unsupported_gap")

    # A fragmented parallel side needs both real joins. Evidence for one
    # interval cannot vouch for another break on the same side.
    endpoints = {t.point for t in targets if t.kind == "endpoint" and not t.clipped}
    for i in range(len(path)-3):
        a, b, c, d = path[i:i+4]
        axis = g._line(b, c)[0]
        starts = _join_points(a, b, endpoints, radius, index)
        ends = _join_points(d, c, endpoints, radius, index)
        for p in starts:
            for q in ends:
                if p == q or _dot(axis, g._line(p, q)[0]) < .995:
                    continue
                ink = _unclipped(p, q, index)
                length = g._distance(p, q)
                if (not ink or min(lo for lo, _, _ in ink) > g.EPS
                        or max(hi for _, hi, _ in ink) < length - g.EPS):
                    continue
                if _corroborated_gap(p, q, index, raster, witnessed(p, q), radius):
                    yield path[:i+1] + (p, q) + path[i+3:], (i+1,)
                elif not measure_path((p, q), index).continuous:
                    reject("unsupported_gap")

    # For a missing corner, both incident strokes must point at the same
    # intersection. Each extension needs its own witness or raster contrast.
    if not witnesses and not raster:
        if any(t.kind == "extension" and t.gap_px <= radius for t in targets):
            reject("unsupported_extension")
        return
    extensions = [t for t in targets if t.kind == "extension" and not t.clipped and t.gap_px <= radius]
    for i, corner in enumerate(path[1:-1], 1):
        a, b = path[i-1], path[i+1]
        for target in extensions[:32]:
            p = target.point
            if p in path or g._distance(corner, p) > radius or min(g._distance(a, p), g._distance(b, p)) < 1:
                continue
            arms = ((a, p), (p, b))
            if any(_dot(g._line(*arm)[0], g._line(*old)[0]) < .995
                   for arm, old in zip(arms, ((a, corner), (corner, b)))):
                continue
            inferred = []
            for j, (u, v) in enumerate(arms):
                ink = _unclipped(u, v, index)
                length = g._distance(u, v)
                coverage = g._union_length([(lo, hi) for lo, hi, _ in ink])
                if (not ink or not any(sid in target.stroke_ids for _, _, sid in ink)
                        or coverage < .8 * length
                        or (j == 0 and min(lo for lo, _, _ in ink) > g.EPS)
                        or (j == 1 and max(hi for _, hi, _ in ink) < length - g.EPS)
                        or (length - coverage > g.EPS and not _corroborated_gap(
                            u, v, index, raster, witnessed(u, v), radius))):
                    reject("unsupported_extension")
                    break
                if length - coverage > g.EPS:
                    inferred.append(i-1+j)
            else:
                if inferred:
                    yield path[:i] + (p,) + path[i+1:], tuple(inferred)
