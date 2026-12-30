"""Optional inner-parapet interpretation from two independently witnessed spans.

All distances are source pixels. A measured outline is a comparison for the
designer, never an assignment to the fitted ring or evidence of physical scale.
"""
from math import cos, dist, radians

from shapely.geometry import Point

from . import outline_geometry as g
from . import outline_verification as checks
from .outline_dimension_index import JOIN_TOLERANCE, continuation_limit
from .outline_wall_faces import dot


MAX_SKEW = cos(radians(84))


def _perimeter(index, winding):
    readings = index.local
    if (len(readings) != 2 or index.calibration["status"] != "consistent"
            or set(index.calibration["checks"]) != {r.label.id for r in readings}):
        return None
    (a, b), (c, d) = (r.faces for r in readings)
    if len({a, b, c, d}) != 4:
        return None
    # Alternate the pairs. Keep the actual headings, including any slight skew.
    faces = [index.lines[i] for i in (a, c, b, d)]
    corners = []
    for i, face in enumerate(faces):
        previous = faces[i-1]
        if abs(dot(g._line(*previous.coords)[0], g._line(*face.coords)[0])) > MAX_SKEW:
            return None
        corners.append(g._meet(*previous.coords, *face.coords))
    if not g._valid_ring(corners):
        return None
    if g._area(corners) * winding < 0:
        corners = corners[:1] + corners[:0:-1]
        faces.reverse()

    edges, projections = [], []
    for i, face in enumerate(faces):
        j = (i+1) % 4
        length = dist(corners[i], corners[j])
        missing = 0.
        for vertex in (i, j):
            gap = face.distance(Point(corners[vertex]))
            if gap > continuation_limit(face):
                return None
            if gap > g.EPS:
                projections.append(dict(edge=i, vertex=vertex, length_px=gap))
                missing += gap
        if missing > .35 * length:
            return None
        edges.append(dict(index=i, support=round(1 - missing/length, 4), source="vector",
                          ambiguous=missing > 0))
    return corners, edges, projections


def _matches(a, b, p, q):
    """The original side follows the same finite run, possibly short at one end."""
    axis, normal, offset = g._line(a, b)
    return (dot(axis, g._line(p, q)[0]) >= .995 and dist(p, q) >= .65*dist(a, b)
            and max(abs(dot(normal, end)-offset) for end in (p, q)) <= JOIN_TOLERANCE)


def _wall(points, corners, disputed, evidence):
    """Match three intact sides and one wall with potential steps at its ends.

    A mid-wall pier, an unrelated return, a curve or several possible mappings
    cannot be explained by a pair of overall dimensions. Check both tie-ins
    even when the witness comparison only flagged one of them.
    """
    if len(points) not in (4, 6, 8):
        return None
    matches = []
    for i, a in enumerate(corners):
        b, c, d = (corners[(i+k) % 4] for k in (1, 2, 3))
        axis = g._line(a, b)[0]
        for start, p in enumerate(points):
            path = points[start:] + points[:start]
            if (dist(path[-2], c) > JOIN_TOLERANCE or dist(path[-1], d) > JOIN_TOLERANCE
                    or not _matches(d, a, path[-1], p) or not _matches(b, c, path[-3], path[-2])):
                continue
            # Only the two ends of this wall may be in dispute.
            end = (start + len(path)-4) % len(path)
            if not disputed <= {start, end}:
                continue
            wall = path[:-2]
            runs = list(zip(wall, wall[1:]))
            headings = [dot(axis, g._line(u, v)[0]) for u, v in runs]
            if (any(h < .995 for h in headings[::2])
                    or any(abs(h) > MAX_SKEW for h in headings[1::2])):
                continue
            if len(runs) > 1:
                # A long witnessed middle face must actually be present. Never
                # bridge across a recess in the middle of an otherwise intact wall.
                main = [k for k, (u, v) in enumerate(runs) if _matches(a, b, u, v)]
                if len(main) != 1 or (len(runs) == 5 and main != [2]):
                    continue
                if any(evidence.terminating_detail(path, k) for k in range(1, len(runs), 2)):
                    continue
            matches.append(i)
    return matches[0] if len(matches) == 1 else None


def measured_alternative(fitted, original, evidence, policy, locked):
    points, _, warnings = fitted
    if (policy != "inner_parapet" or locked or set(warnings) & {
            "component_conflict", "fitting_rejected", "local_fitting_limited", "roi_boundary_contact",
            "boundary_continuity_ambiguous", "outline_repaired", "clipped_to_roi", "thin_features_removed",
            "dimension_projection_limit", "dimension_scale_conflict", "drawn_return_retained"}):
        return None
    index = evidence.dimensions
    measured = _perimeter(index, g._area(points))
    if measured is None:
        return None
    candidate, edges, projections = measured
    bounds = evidence.bounds
    if (g._contacts_roi(candidate, bounds) or index.compare(candidate, report_limits=True)["issues"]
            or evidence.loses_detail(original, candidate)
            or not all(checks._safe(candidate, ring, bounds, 5*g._max_shift(bounds))
                       for ring in (original, points))):
        return None
    issues = index.compare(points)["issues"]
    if not issues or len({issue["id"] for issue in issues}) != 1:
        return None
    wall = _wall(points, candidate, {issue["edge"] for issue in issues}, evidence)
    if wall is None:
        return None
    edges[wall]["ambiguous"] = True
    return dict(points=g._serialize(candidate, bounds), edges=edges, wall_edge=wall, projections=projections,
                dimensions=[dict(value=r.label.value, unit=r.label.unit) for r in index.local])
