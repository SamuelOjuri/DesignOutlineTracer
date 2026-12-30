"""Opt-in single-pass outline evidence and conservative refinement in page pixels."""
from itertools import product
import json
from math import dist
from types import SimpleNamespace

from shapely import STRtree
from shapely.geometry import LineString, Point, box

from . import outline_geometry as g
from . import outline_verification as v8
from .outline_dimension_index import DimensionIndex
from .outline_wall_faces import JOIN, dot, sections


VERSION = "source-supported-outline-v9"
PROMPT_VERSION = "roof-outline-v9"
GUIDANCE = """
Follow the specified convention throughout. For inner parapets use the board contact face (B01).
Maintain continuity through thickness changes (B02). Step only for a projection at board level
with two supported returns (B03). Check both ends of interruptions independently (B04).
Drainage symbols alone do not change the perimeter (B05). Preserve real skew and returns,
square incidental corner marks (B06), and check which layer meets an existing wall (B07).
Use dimensions only between their witnessed faces (B08). Where these match the requested face,
check both corners against its direction before following a nearby detail. Never infer scale or units.
Below are possible straight faces in the FIRST crop's 0-1000 coordinates. Each row is
[x1,y1,x2,y2]. Values outside this range are context only. Each witnessed span lists
its numeric label, unit and two faces. Prefer continuous runs that meet at drawn ends over
parallels that run through a turn. Check the drawing for omitted walls and genuine steps.
These are clues only. Keep the requested convention and the original polygon JSON format.
"""


class Evidence:
    """One bounded, read-only index per page region. Never cache a model decision."""

    def __init__(self, roi, size, vectors, construction):
        self.bounds = g._bounds(roi, *size)
        self.lines = [LineString([(s.start.x, s.start.y), (s.end.x, s.end.y)])
                      for s in construction.strokes]
        self.tree = STRtree(self.lines)
        self.dimensions = DimensionIndex(self, {"labels": construction.labels}, set())
        annotations = {frozenset(self.lines[i].coords) for i in self.dimensions.annotations}
        lines = [LineString([(s[k]["x"], s[k]["y"]) for k in ("start", "end")]) for s in vectors]
        excluded = {i for i, line in enumerate(lines) if frozenset(line.coords) in annotations}
        # The final support audit must not count a dimension baseline as a wall.
        self.segments = [tuple(line.coords) for i, line in enumerate(lines) if i not in excluded]
        drawing = SimpleNamespace(lines=lines, tree=STRtree(lines), dimensions=SimpleNamespace(annotations=excluded))
        self.faces = list(sections(drawing))
        self.spans = [LineString([f.start, f.end]) for f in self.faces]
        self.index = STRtree(self.spans)
        # Short connectors in the measurement window can be missing from
        # the length-ranked fitting vectors. Use them as a veto only, never
        # as extra prompt faces or a reason to move the proposal.
        known = {frozenset(line.coords) for line in lines} | annotations
        extra = [line for line in self.lines if frozenset(line.coords) not in known]
        self.detail_faces, self.detail_index = self.faces, self.index
        if extra:
            drawing.lines = lines + extra
            drawing.tree = STRtree(drawing.lines)
            self.detail_faces = list(sections(drawing))
            self.detail_index = STRtree([LineString([f.start, f.end]) for f in self.detail_faces])

    def nearby(self, area):
        return sorted(int(i) for i in self.tree.query(area, predicate="intersects"))

    def terminating_detail(self, points, i):
        """A finite connector and two runs that stop at it are evidence of a return.

        A transverse stroke on a thickness change can look identical in a crop
        but one of the runs continues through the junction. Test both ends.
        """
        a, b = points[i], points[(i+1) % len(points)]
        for p, q, connector in ((a, b, True), (a, points[i-1], False),
                                (b, points[(i+2) % len(points)], False)):
            def stops(face):
                run = face.run_support(p, q)
                return (run["offset"] <= JOIN and max(face.support(p)) <= JOIN
                        and run["ink"] >= .9 * dist(p, q) and not run["gaps"]
                        and (not connector or max(face.support(q)) <= JOIN))

            nearby = self.detail_index.query(Point(p), predicate="dwithin", distance=JOIN)
            if not any(stops(self.detail_faces[j]) for j in nearby):
                return False
        return True

    def loses_detail(self, points, simplified):
        if len(simplified) >= len(points):
            return False
        kept = [any(dist(p, q) <= JOIN for q in simplified) for p in points]
        return any(self.terminating_detail(points, i) for i in range(len(points))
                   if not (kept[i] and kept[(i+1) % len(points)]))

    def prompt(self, crop):
        def coords(a, b):
            return [round(1000*(p[j]-crop[k])/crop[d], 2) for p in (a, b)
                    for j, (k, d) in enumerate((("x", "width"), ("y", "height")))]

        region = box(*self.bounds)
        rows = [i for i in self.index.query(region, predicate="intersects") if not self.faces[i].gaps]
        rows.sort(key=lambda i: (-self.spans[i].intersection(region).length, self.faces[i].key))
        spans = [[r.label.value, r.label.unit, *(coords(*self.lines[i].coords) for i in r.faces)]
                 for r in self.dimensions.local[:4]]
        return GUIDANCE + json.dumps(dict(faces=[coords(*self.spans[i].coords) for i in rows[:16]],
                                          witnessed=spans), separators=(",", ":"), allow_nan=False)

    def candidates(self, a, b, snap, locked, notes=None):
        if dist(a, b) < 4*snap:
            return []
        axis = g._line(a, b)[0]
        options = []
        for i in self.index.query(LineString([a, b]), predicate="dwithin", distance=snap):
            face = self.faces[i]
            if abs(dot(face.normal, axis)) > .0524:
                continue
            run = face.run_support(a, b)
            if (run["offset"] <= (.05 if locked else snap) and run["ink"] >= .9*dist(a, b)
                    and run["projection"] <= snap and not run["gaps"]):
                options.append(face)
                if len(options) > 6:
                    if not locked and notes is not None:
                        notes.add("junction_faces_compete")
                    return []
        return options


def _connected(i, points, options, snap):
    """Rank triples using finite endpoints, including both turns of the central run."""
    size = len(points)
    indices = ((i-1) % size, i, (i+1) % size)
    plans = []
    for first, face, last in product(*(options[j] for j in indices)):
        a = g._meet(first.start, first.end, face.start, face.end)
        b = g._meet(face.start, face.end, last.start, last.end)
        if a is None or b is None or max(dist(points[i], a), dist(points[indices[2]], b)) > 1.6*snap:
            continue
        # The central line actually stops at both turns. At least one adjacent
        # face must also terminate there. A through-line cannot win by length.
        if max(max(face.support(a)), max(face.support(b))) > JOIN or face.run_support(a, b)["gaps"]:
            continue
        ends = first.support(a), last.support(b)
        elbows = sum(max(end) <= JOIN for end in ends)
        if not elbows or max(end[0] for end in ends) > JOIN:
            continue
        plans.append((elbows, (first, face, last)))
    if not plans:
        return {}
    best = max(score for score, _ in plans)
    winners = [faces for score, faces in plans if score == best]
    if len(winners) != 1:
        return {}
    return dict(zip(indices, winners[0]))


def _junction(i, points, options, snap):
    """Check a hip against the existing wall and both adjoining faces together.

    Either straight face can extend past the far tie-in, as on an existing
    wall. In that case it is the flanking stroke that must end there. The two
    field faces must actually terminate at the hip. A rounded gap, crossing,
    or an internal hip running through the field is not a corner witness.
    """
    n = len(points)
    before, left, right, after = ((i+k) % n for k in (-2, -1, 0, 1))
    if n < 4 or not options[left] or not options[right]:
        return {}
    anchored = []
    for side, flank, vertex in ((left, before, left), (right, after, after)):
        # Hold adjoining lines fixed. Intersect at their native headings,
        # never snap a near-perpendicular wall to a page axis.
        a, b = points[flank], points[(flank+1) % n]
        anchors = [f for f in options[flank] if f.run_support(a, b)["offset"] <= JOIN]
        if len(anchors) != 1:
            return {}
        anchor = anchors[0]
        choices = []
        for face in options[side]:
            far = g._meet(a, b, face.start, face.end)
            if (far is None or dist(far, points[vertex]) > snap
                    or max(anchor.support(far)) > JOIN or face.support(far)[0] > JOIN):
                continue
            choices.append((face, far))
        anchored.append(choices)
    plans = []
    for (first, a), (second, b) in product(*anchored):
        corner = g._meet(first.start, first.end, second.start, second.end)
        if corner is None or dist(corner, points[i]) > 1.6*snap:
            continue
        if any(max(face.support(corner)) > JOIN or face.run_support(far, corner)["gaps"]
               for face, far in ((first, a), (second, b))):
            continue
        plans.append({left: first, right: second})
    return plans[0] if len(plans) == 1 else {}


def _align(points, edges, original, evidence, snap, notes=None, disputed_joins=None):
    # Preserve verified sides and avoid promoting ambiguous or conflicting plans.
    options = [evidence.candidates(a, b, snap, not edges[i]["ambiguous"], notes)
               for i, (a, b) in enumerate(zip(points, points[1:]+points[:1]))]
    chosen, central = {}, set()
    for i, edge in enumerate(edges):
        if not edge["ambiguous"]:
            continue
        plan = _connected(i, points, options, snap)
        if plan:
            central.add(i)
        for j, face in plan.items():
            if j in chosen and chosen[j] is not face:
                return points
            chosen[j] = face
    # Evaluate each isolated pair even if an unrelated wall has a good
    # three-face plan. A tie-in needs two independently verified flanks.
    for i, edge in enumerate(edges):
        if not (edge["ambiguous"] and edges[i-1]["ambiguous"]):
            continue
        flank_disputed = edges[i-2]["ambiguous"] or edges[(i+1) % len(edges)]["ambiguous"]
        plan = {} if flank_disputed else _junction(i, points, options, snap)
        if not plan:
            if (notes is not None and (options[i-1] or options[i])
                    and i not in chosen and (i-1) % len(points) not in chosen):
                notes.add("junction_tie_in_unverified")
                if disputed_joins is not None:
                    disputed_joins.add(i)
            continue
        if any(j in chosen and chosen[j] is not face for j, face in plan.items()):
            return points
        chosen.update(plan)
        central.update(plan)
    if not chosen:
        return points
    candidate = v8._reconstruct(points, {i: g._line(f.start, f.end)[1:] for i, f in chosen.items()
                                          if edges[i]["ambiguous"]})
    if (candidate is None or not v8._safe(candidate, original, evidence.bounds, 5*snap)
            or g._contacts_roi(candidate, evidence.bounds)):
        return points
    movement = max(dist(a, b) for a, b in zip(points, candidate))
    if not .05 < movement <= 1.6*snap:
        return points
    for i, face in chosen.items():
        a, b = candidate[i], candidate[(i+1) % len(points)]
        run = face.run_support(a, b)
        # A disputed neighbour can end just short of its far corner. Keep
        # that gap under review. Never extend a central or confirmed face.
        limit = JOIN if i in central or not edges[i]["ambiguous"] else snap
        if (run["gaps"] or run["projection"] > limit or run["offset"] > JOIN
                or run["ink"] < .98*dist(a, b)):
            return points
    return candidate


def refine(fitted, original, evidence, segments, raster, policy, locked, *, disputed_joins=None):
    """Work on a copy of v8. No replacement of open, unsafe or disputed geometry."""
    points, edges, warnings = fitted
    notes = set(warnings)
    edges = [dict(e) for e in edges]
    snap = g._max_shift(evidence.bounds)
    issues = evidence.dimensions.compare(points, report_limits=True)["issues"]
    blocked = {"component_conflict", "fitting_rejected", "local_fitting_limited", "boundary_continuity_ambiguous"}
    if policy == "inner_parapet" and not (locked or issues or notes & blocked) and any(e["ambiguous"] for e in edges):
        candidate = _align(points, edges, original, evidence, snap, notes, disputed_joins)
        if candidate is not points and not evidence.dimensions.compare(candidate, report_limits=True)["issues"]:
            # Never lose support at the far join. A raster vote for a nearby
            # parallel cannot resolve the layer without both terminations.
            winding = 1 if g._area(points) > 0 else -1
            changed = {}
            disputed = False
            for i, (a, b) in enumerate(zip(candidate, candidate[1:]+candidate[:1])):
                if max(dist(a, points[i]), dist(b, points[(i+1) % len(points)])) < .05:
                    continue
                continuous = g._continuous_vector_span(a, b, segments)
                old = points[i], points[(i+1) % len(points)]
                same = v8._same_line(g._line(*old)[1:], g._line(a, b)[1:], (a, b))
                if not continuous and (not edges[i]["ambiguous"] or g._continuous_vector_span(*old, segments)):
                    break
                contrary = v8._contrary_face(a, b, segments, raster, winding, policy, snap)
                if contrary and not same and (not continuous or not edges[i]["ambiguous"]):
                    break
                disputed |= contrary
                support = max((c["support"] for c in g._vector_candidates(a, b, segments, .5)), default=0.)
                if not continuous and not same and support < .98:
                    break
                source = "vector"
                if support < .55:
                    support = g._raster_support(a, b, *g._line(a, b)[1:], raster)
                    source = "raster" if support >= .55 else "unsupported"
                changed[i] = dict(index=i, support=round(support, 4), source=source,
                                  ambiguous=not continuous or contrary or (same and edges[i]["ambiguous"]))
            else:
                points = candidate
                for i, edge in changed.items():
                    edges[i] = edge
                notes.add("wall_face_aligned")
                if disputed:
                    notes.add("boundary_policy_unverified")
                if any(e["ambiguous"] for e in changed.values()):
                    notes.add("boundary_connections_unverified")
                if any(e["source"] == "unsupported" for e in changed.values()):
                    notes.add("unsupported_boundary_segments")
                if not any(e["ambiguous"] for e in edges):
                    notes.difference_update(("ambiguous_parallel_edges", "boundary_connections_unverified"))
                if all(e["source"] != "unsupported" for e in edges):
                    notes.discard("unsupported_boundary_segments")
    for issue in issues:
        edges[issue["edge"]]["ambiguous"] = True
        notes.add(issue["risk"])
    return points, edges, sorted(notes)
