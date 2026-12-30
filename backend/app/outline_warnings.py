"""Read-only v9 audit of the final perimeter in source pixels.

Intervals are fractions of a directed edge. The editor interpolates them on
the returned ring, so a rotated drawing or a different first vertex needs no
separate coordinate transform. No reference outline or model call is used.
"""
from math import dist

from . import outline_geometry as g
from . import outline_verification as v8
from .outline_dimension_index import JOIN_TOLERANCE
from .outline_v9 import _connected
from .outline_wall_faces import JOIN, PROJECT, dot


def _check(edge, code, category, source, reason, action, start=0., end=1., vertex=None):
    item = dict(edge=edge, start=start, end=end, code=code, category=category,
                source=source, reason=reason, action=action)
    if vertex is not None:
        item["vertex"] = vertex
    return item


def _corner(points, edge, vertex, extent, *details):
    length = dist(points[edge], points[(edge+1) % len(points)])
    fraction = min(1., extent/length)
    start, end = (0., fraction) if vertex == edge else (1.-fraction, 1.)
    return _check(edge, *details, start, end, vertex)


def _dimensions(points, index):
    for issue in index.compare(points, report_limits=True, localize=True)["issues"]:
        edge, code = issue["edge"], issue["risk"]
        if code == "dimension_scale_conflict":
            yield _check(edge, code, "construction", "dimension", "The figured spans imply conflicting scales.",
                         "Verify the labelled faces, units and view before using a physical distance.")
            continue
        projected = code != "dimension_face_conflict"
        action = ("Find the wall end in the detail before extending it to this corner."
                  if code == "dimension_projection_limit" else
                  "Check the witness marks and confirm whether the insulation continues or returns here.")
        yield _corner(points, edge, issue["vertex"], issue["extent_px"], code,
                      "continuation" if projected else "construction", "dimension",
                      issue["reason"], action)


def _gaps(intervals, length):
    reached = 0.
    for lo, hi in intervals:
        if lo > reached + g.EPS:
            yield reached, lo
        reached = max(reached, hi)
    if reached < length - g.EPS:
        yield reached, length


def _raster_gaps(a, b, raster, snap):
    """Use the same local contrast test as perimeter verification, retaining locations."""
    direction, normal, offset = g._line(a, b)
    length = dist(a, b)
    count = min(256, int(length/max(4., 2*snap))+1)
    for i in range(count):
        lo, hi = length*i/count, length if i+1 == count else length*(i+1)/count
        p, q = (tuple(x+t*d for x, d in zip(a, direction)) for t in (lo, hi))
        if g._raster_support(p, q, normal, offset, raster) < .8:
            yield lo, hi


def _group_gaps(gaps):
    # Join adjacent raster windows. Bound the number of prompts on a dense
    # dashed line by splitting at the largest supported stretches.
    if not gaps:
        return
    breaks = sorted(((gaps[j][0]-gaps[j-1][1], j) for j in range(1, len(gaps))), reverse=True)
    cuts = sorted(j for length, j in breaks[:5] if length > g.EPS)
    for lo, hi in zip([0]+cuts, cuts+[len(gaps)]):
        yield gaps[lo][0], gaps[hi-1][1]


def _support(a, b, segments, raster, snap):
    length = dist(a, b)
    intervals = g._vector_intervals(a, b, segments)
    ink = min(1., g._union_length(intervals)/length)
    if ink >= .45:
        # An average raster vote can come from the other leaf. Keep finite
        # interruptions even when the image is dark across the whole gap.
        gaps = list(_gaps(intervals, length))
        significant = [(lo, hi) for lo, hi in gaps if hi-lo > 1.]
        return ink, "vector", significant or (gaps if ink < .98 else [])
    contrast = g._raster_support(a, b, *g._line(a, b)[1:], raster)
    # A short stretch of exact vector ink remains supported even if the
    # surrounding image is blank. Sample only the remaining intervals.
    direction = g._line(a, b)[0]
    gaps = []
    for lo, hi in _gaps(intervals, length):
        p, q = (tuple(x+t*d for x, d in zip(a, direction)) for t in (lo, hi))
        for start, end in _raster_gaps(p, q, raster, snap):
            gaps.append((lo+start, hi if end == dist(p, q) else lo+end))
    if contrast < .55 and not gaps:
        gaps = [(0., length)]
    return contrast, "raster", gaps


def _confirmed(i, points, options, snap):
    """Require a unique finite wall with both adjoining lines in their final positions."""
    plan = _connected(i, points, options, snap)
    if not plan or any(face.run_support(points[j], points[(j+1) % len(points)])["offset"] > JOIN
                       for j, face in plan.items()):
        return False
    # A second face stopping at both stations remains a possible contact
    # face even if the adjoining strokes extend to the outside leaf.
    a, b = points[i], points[(i+1) % len(points)]
    return not any(face is not plan[i] and max(*face.support(a), *face.support(b)) <= JOIN
                   for face in options[i])


def _nearby_end(i, points, options):
    """Check a through wall that stops on another face close to a drawn T."""
    n = len(points)
    a, b = points[i], points[(i+1) % n]
    for vertex, neighbour in ((i, (i-1) % n), ((i+1) % n, (i+1) % n)):
        p = points[vertex]
        far = points[(i-1) % n] if vertex == i else points[(i+2) % n]
        offsets = []
        for wall in options[i]:
            gap, through = wall.support(p)
            if wall.run_support(a, b)["offset"] > JOIN or gap > JOIN or not JOIN < through <= PROJECT:
                continue
            for face in options[neighbour]:
                if face.run_support(p, far)["offset"] > JOIN or max(face.support(p)) > JOIN:
                    continue
                for other in options[neighbour]:
                    if other is face or abs(dot(face.normal, other.axis)) > .0175:
                        continue
                    q = g._meet(wall.start, wall.end, other.start, other.end)
                    if (q and abs(dist(p, q)-through) <= JOIN and max(wall.support(q)) <= JOIN
                            and other.run_support(p, far)["projection"] <= JOIN):
                        offsets.append(dist(p, q))
        if offsets:
            yield vertex, max(offsets)


def _placement(i, points, length, gaps, source, options, unsupported):
    a, b = points[i], points[(i+1) % len(points)]
    # A single nearby, fully terminated stroke can locate the wall even
    # when its centre line is just outside the half-pixel ink test.
    if gaps and len(options) == 1:
        face = options[0]
        offset = face.run_support(a, b)["offset"]
        if .5 <= offset <= JOIN_TOLERANCE and max(*face.support(a), *face.support(b)) <= JOIN:
            yield _check(i, "boundary_position_unverified", "positioning", "vector",
                         f"The drawn line differs from the fitted edge by up to {offset:.2f} px.",
                         "Check the line position at both ends before adjusting the edge.")
            return
    for lo, hi in _group_gaps(gaps):
        vertex = i if lo == 0 else (i+1) % len(points) if hi == length else None
        if lo == 0 and hi == length:
            vertex = None
        length_px = hi-lo
        minor = length_px <= JOIN_TOLERANCE and not unsupported and source == "vector"
        code = ("boundary_position_unverified" if minor else
                "unsupported_boundary_segments" if unsupported else "boundary_connections_unverified")
        reason = ("The PDF line stops short" if source == "vector" and vertex is not None else
                  "The PDF line is interrupted" if source == "vector" else
                  "The image does not clearly show the boundary")
        yield _check(i, code, "positioning" if minor else "continuation", source,
                     f"{reason} over {length_px:.2f} px.",
                     "Check the exact line position against the drawing." if minor else
                     "Trace the wall on both sides of the gap and check for a return.",
                     lo/length, min(1., hi/length), vertex)


def assess(points, previous, warnings, evidence, raster, policy, locked, disputed_joins=()):
    """Recompute support even on unchanged edges. Keep independent construction objections."""
    notes = set(warnings) - {"ambiguous_parallel_edges", "unsupported_boundary_segments",
                             "boundary_connections_unverified", "boundary_policy_unverified"}
    snap = g._max_shift(evidence.bounds)
    winding = 1 if g._area(points) > 0 else -1
    runs = list(zip(points, points[1:]+points[:1]))
    segments = evidence.segments
    dense = [set() for _ in runs]
    options = [evidence.candidates(a, b, snap, False, dense[i]) for i, (a, b) in enumerate(runs)]
    checks = list(_dimensions(points, evidence.dimensions))
    edges = []
    for i, (a, b) in enumerate(runs):
        length = dist(a, b)
        support, source, gaps = _support(a, b, segments, raster, snap)
        unsupported = support < .55
        edges.append(dict(index=i, support=round(support, 4), source="unsupported" if unsupported else source))
        candidates = g._vector_candidates(a, b, segments, snap)
        if not candidates and source == "raster" and not unsupported:
            candidates = g._raster_candidates(a, b, raster, snap, g._dominant_direction(points))
        candidates.sort(key=lambda c: (-c["score"], c["displacement"], c["offset"]))
        separation = g._competing_lines(a, b, candidates)
        contrary = v8._contrary_face(a, b, segments, raster, winding, policy, snap)
        if locked.get(i) and "boundary_continuity_ambiguous" in notes:
            checks.append(_check(i, "boundary_continuity_ambiguous", "construction", "geometry",
                                 "A step may switch between two wall faces.",
                                 "Check whether the step changes the insulation extent at board level."))
        if contrary:
            checks.append(_check(i, "boundary_policy_unverified", "construction", "raster",
                                 "Contrast beside a parallel line favours a different wall face.",
                                 "Compare both faces with the selected boundary convention at each end."))
        elif dense[i]:
            checks.append(_check(i, "junction_faces_compete", "construction", "vector",
                                 "More than six drawn faces could form this run.",
                                 "Follow the wall layer through both corners and check the tie-in detail."))
        elif separation and not (policy == "inner_parapet" and source == "vector" and not gaps
                                 and i not in locked and _confirmed(i, points, options, snap)):
            checks.append(_check(i, "ambiguous_parallel_edges", "construction", candidates[0]["source"],
                                 f"Two possible boundary lines are {separation:.2f} px apart at midspan.",
                                 "Identify the specified face at both ends before choosing a line."))
        if i in disputed_joins:
            checks.append(_corner(points, i, i, snap, "junction_tie_in_unverified", "construction", "vector",
                                  "The adjoining lines do not establish a unique corner.",
                                  "Check the rounded corner and the wall layer in the tie-in detail."))
        if ("drawn_return_retained" in notes and length <= 2*snap and evidence.terminating_detail(points, i)):
            checks.append(_check(i, "drawn_return_retained", "construction", "vector",
                                 "Both wall runs stop at this short return.",
                                 "Confirm that the projection displaces insulation at board level."))
        if "roi_boundary_contact" in notes and g._contacts_roi([a, b], evidence.bounds):
            checks.append(_check(i, "roi_boundary_contact", "construction", "geometry",
                                 "This edge lies on the roof region border.",
                                 "Check for missing scope beyond the border before using the outline."))
        if "component_conflict" in notes or "local_fitting_limited" in notes and previous[i]["ambiguous"]:
            component = "component_conflict" in notes
            checks.append(_check(i, "component_conflict" if component else "local_fitting_limited",
                                 "construction", "geometry",
                                 "Fitting would join separate roofs." if component else
                                 "Moving this line would take a corner outside the fitting limit.",
                                 "Check the separation of the roof areas." if component else
                                 "Compare the retained corner with the adjoining wall ends."))
        for vertex, offset in _nearby_end(i, points, options):
            minor = offset <= JOIN_TOLERANCE
            checks.append(_corner(points, i, vertex, offset,
                                  "boundary_position_unverified" if minor else "junction_end_conflict",
                                  "positioning" if minor else "construction", "vector",
                                  f"The wall continues {offset:.2f} px past this corner to a parallel face.",
                                  "Confirm the contact face at the turn and preserve any genuine return."))
        checks.extend(_placement(i, points, length, gaps, source, options[i], unsupported))

    # Multiple labels may witness the same conflict. Keep the longest affected
    # span for each risk at each join, without merging opposite ends of a wall.
    distinct = {}
    for check in checks:
        key = check["edge"], check["code"], check.get("vertex")
        if check["source"] != "dimension":
            key += (check["start"], check["end"])
        other = distinct.get(key)
        if not other or check["end"]-check["start"] > other["end"]-other["start"]:
            distinct[key] = check
    checks = list(distinct.values())
    flagged = {c["edge"] for c in checks}
    for edge in edges:
        edge["ambiguous"] = edge["index"] in flagged
    notes.update(c["code"] for c in checks)
    return dict(edges=edges, checks=checks, warnings=sorted(notes))
