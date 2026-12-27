"""Small deterministic, reversible CAD kernel. All coordinates are absolute page pixels."""
from math import atan2, ceil, degrees, dist, isfinite, remainder

from shapely.geometry import LineString, Point, Polygon
from shapely.validation import explain_validity

from .verification import assess


def numbers(values, n):
    if not (isinstance(values, list) and len(values) == n and
            all(type(v) in (float, int) and abs(v) <= 100000 and isfinite(v) for v in values)):
        raise ValueError("invalid_coordinates")
    return values


def angle(a, b):
    return degrees(atan2(b[1]-a[1], b[0]-a[0]))


def intersection(first, second, extend=False):
    (x, y), (r, s) = first.coords
    (u, v), (m, n) = second.coords
    ax, ay, bx, by = r-x, s-y, m-u, n-v
    cross = ax*by - ay*bx
    if abs(cross) < 1e-7*first.length*second.length:
        raise ValueError("parallel_lines")
    t = ((u-x)*by - (v-y)*bx)/cross
    p = Point(x+t*ax, y+t*ay)
    gaps = [line.distance(p) for line in (first, second)]
    if max(gaps) > (48 if extend else 1e-5):
        raise ValueError("intersection_outside_segments")
    return list(p.coords[0]), gaps


def check_path(path, closed):
    if any(not isfinite(x) or not isfinite(y) for x, y in path):
        return "invalid_coordinates"
    if len(set(map(tuple, path))) != len(path):
        return "duplicate_vertex"
    if len(path) >= 2 and not LineString(path).is_simple:
        return "crossing_or_backtrack"
    if not closed:
        return "open"
    if len(path) < 3:
        return "too_few_vertices"
    shape = Polygon(path)
    if not shape.is_valid:
        return explain_validity(shape)
    return "valid" if shape.area >= 1 else "zero_area"


def _coverage(spans):
    end = total = 0.
    for start, stop in sorted(spans):
        total += max(0., stop-max(end, start))
        end = max(stop, end)
    return total


def edge_evidence(drawing, a, b):
    """Measure actual overlapping intervals, without double counting coincident strokes."""
    line = LineString([a, b])
    length = line.length
    dx, dy = (b[0]-a[0])/length, (b[1]-a[1])/length
    spans, support, parallel = [], [], []
    for i in drawing.nearby(line.buffer(16, cap_style="flat")):
        if i in drawing.dimensions.annotations:
            continue
        u, v = drawing.lines[i].coords
        if abs(remainder(angle(u, v)-angle(a, b), 180)) > 4:
            continue
        left, right = sorted((x-a[0])*dx+(y-a[1])*dy for x, y in (u, v))
        start, stop = max(left, 0.), min(right, length)
        if stop <= start:
            continue
        offset = max(abs((x-a[0])*dy-(y-a[1])*dx) for x, y in (u, v))
        if offset <= 1.6:
            spans.append((start, stop))
            support.append(i)
        elif offset <= 16 and stop-start >= .4*length:
            parallel.append(i)
    coverage = _coverage(spans)/length
    count = min(2048, max(2, ceil(length)))
    hits = 0
    w, h = drawing.size
    for k in range(count):
        t = length*(k+.5)/count
        x, y = a[0]+dx*t, a[1]+dy*t
        hits += any(drawing.gray.getpixel((min(w-1, max(0, int(x-dy*d))),
                                           min(h-1, max(0, int(y+dx*d))))) < 210 for d in (-1.5, 0, 1.5))
    risks = []
    if coverage < .8:
        risks.append("interrupted_or_inferred_face")
    if parallel:
        risks.append("competing_parallel")
    if coverage < .5 and hits/count < .5:
        risks.append("weak_drawing_support")
    return dict(length=round(length, 3), heading=round(angle(a, b), 3), vector=round(coverage, 3),
                ink=round(hits/count, 3), lines=support[:8], parallel=parallel[:5], risks=risks)


def verify(drawing, path, closed, *, policy="inner_parapet", phase7=True):
    """Keep the raw measurements available for diagnostics and exact earlier replays."""
    result = _measure(drawing, path, closed)
    if policy is not None and not drawing.legacy:
        if closed and result["status"] == "valid":
            left, top, right, bottom = drawing.bounds
            if not all(left <= x <= right and top <= y <= bottom for x, y in path):
                result["status"] = "outside_roi"
        result["verification"] = assess(drawing, path, result, policy, phase7=phase7)
    return result


def _measure(drawing, path, closed):
    status = check_path(path, closed)
    result = dict(status=status, edges=[], redundant=[])
    if status not in ("valid", "open") or len(path) < 2:
        return result
    edges = [edge_evidence(drawing, a, b) for a, b in zip(path, path[1:]+path[:int(closed)])]
    for i, edge in enumerate(edges):
        if not closed and i == 0:
            continue
        if abs(remainder(edge["heading"]-edges[i-1]["heading"], 360)) < 5:
            result["redundant"].append(i)
        if not closed and i == len(edges)-1:
            continue
        before, after = edges[i-1], edges[(i+1) % len(edges)]
        if (edge["length"] <= min(40, .65*max(before["length"], after["length"]))
                and abs(remainder(before["heading"]-after["heading"], 180)) < 8
                and abs(remainder(before["heading"]-edge["heading"], 180)) > 45):
            edge["risks"].append("short_connector_check_face_change")
    if closed and drawing.dimensions.local:
        result["dimensions"] = drawing.dimensions.compare(path)
        for issue in result["dimensions"]["issues"]:
            risks = edges[issue["edge"]]["risks"]
            if issue["risk"] not in risks:
                risks.append(issue["risk"])
    return dict(result, edges=edges)


class Sketch:
    def __init__(self, drawing):
        self.drawing = drawing
        self.path = []
        self.closed = False
        self.history = []
        self.visible = set()
        self.revision = 0

    def reveal(self, bounds, limit=32):
        result = self.drawing.strokes(bounds, limit)
        self.visible.update(row[0] for row in result["strokes"])
        return result

    def _point(self, action):
        lines = action.get("lines", [])
        if (not isinstance(lines, list) or len(lines) > 2
                or any(type(i) is not int or i not in self.visible for i in lines)):
            raise ValueError("inspect_line_first")
        xy = action.get("xy")
        snap = action.get("snap", "none")
        if snap == "none" and not lines:
            return numbers(xy, 2), {}
        picked = [self.drawing.lines[i] for i in lines]
        if snap in ("intersection", "extend") and len(lines) == 2:
            if snap == "extend" and not str(action.get("why", "")).strip():
                raise ValueError("explain_extension")
            p, gaps = intersection(*picked, extend=snap == "extend")
            return p, dict(extensions=gaps)
        if snap in ("endpoint", "nearest") and len(lines) == 1:
            target = Point(numbers(xy, 2))
            line = picked[0]
            p = (min(line.coords, key=lambda q: dist(q, xy)) if snap == "endpoint"
                 else line.interpolate(line.project(target)).coords[0])
            if dist(xy, p) > 32:
                raise ValueError("snap_too_far")
            return list(p), dict(displacement=dist(xy, p))
        raise ValueError("invalid_snap")

    def apply(self, action):
        op = action["op"]
        if op == "measure":
            if "lines" in action:
                p, more = self._point(dict(action, snap="extend", why="measure"))
                return dict(intersection=p, **more)
            a, b = numbers(action.get("a"), 2), numbers(action.get("b"), 2)
            return dict(distance=dist(a, b), heading=angle(a, b))
        if op == "undo":
            if not self.history:
                raise ValueError("empty_history")
            self.path, self.closed = self.history.pop()
            self.revision += 1
            return dict(path=self.path, closed=self.closed)
        if op not in {"start", "add", "insert", "move", "remove", "close"}:
            raise ValueError("unknown_operation")
        points, closed, note = self.path.copy(), self.closed, {}
        if op == "close":
            if closed:
                raise ValueError("already_closed")
            closed = True
        else:
            if op == "start" and points or op != "start" and not points or op == "add" and closed:
                raise ValueError("wrong_polyline_state")
            if op in ("move", "insert", "remove"):
                index = action.get("index")
                if type(index) is not int or not 0 <= index < len(points):
                    raise ValueError("unknown_vertex")
            else:
                index = len(points)
            if op == "remove":
                points.pop(index)
            else:
                p, note = self._point(action)
                p = list(p)
                if "axis" in action:
                    if (op != "add" or action["axis"] not in ("x", "y")
                            or action.get("snap", "none") != "none"):
                        raise ValueError("constraint_conflict")
                    fixed = 1 if action["axis"] == "x" else 0
                    p[fixed] = points[-1][fixed]
                left, top, right, bottom = self.drawing.bounds
                if not (left <= p[0] <= right and top <= p[1] <= bottom):
                    raise ValueError("outside_roi")
                if op == "move":
                    points[index] = p
                else:
                    points.insert(index, p)
                note["point"] = p
        state = check_path(points, closed)
        if state not in ("valid", "open"):
            raise ValueError(state)
        self.history.append((self.path, self.closed))
        self.path, self.closed = points, closed
        self.revision += 1
        return dict(status=state, count=len(points), **note)
