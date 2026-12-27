"""Drawing-local construction hypotheses in absolute page pixels."""
from functools import cached_property
from math import cos, dist, radians

from shapely.geometry import LineString, Point, box
from shapely.strtree import STRtree

from backend.app.outline_wall_faces import JOIN, OFFSET, PROJECT, dot, rounded, sections
from .dimensions import continuation_limit


class WallIndex:
    def __init__(self, drawing):
        self.dimensions = drawing.dimensions
        self.bounds = drawing.bounds
        self.faces = list(sections(drawing))
        self.positions = {face.key: i for i, face in enumerate(self.faces)}
        self.lines = [LineString([f.start, f.end]) for f in self.faces]
        self.tree = STRtree(self.lines)
        x, y, r, s = drawing.bounds
        self.centre = ((x+r)/2, (y+s)/2)
        self.junctions = {}

    @cached_property
    def measured_junctions(self):
        """Exceptional intersections of two independently witnessed face pairs.

        Keep these outside the ordinary join graph. A long projection must
        never create a solid elbow, a return or a general extension allowance.
        """
        dims = self.dimensions
        checks = dims.calibration.get("checks", {})
        if len(dims.local) != 2 or dims.calibration["status"] != "consistent":
            return {}
        first, second = dims.local
        if set(checks) != {first.label.id, second.label.id}:
            return {}
        keys = first.faces + second.faces
        # Use only the actual witnessed axes, never other strokes grouped
        # into the same section or a length inferred from a label.
        if len(set(keys)) != 4 or not all(k in self.positions for k in keys):
            return {}
        result = {}
        roi = box(*self.bounds)
        for a in first.faces:
            for b in second.faces:
                face, other = (self.faces[self.positions[k]] for k in (a, b))
                slope = dot(face.normal, other.axis)
                if abs(slope) < cos(radians(6)):
                    return {}
                p = other.at(-face.across(other.start)/slope)
                point = Point(p)
                if not roi.covers(point) or max(face.support(p)[0], other.support(p)[0]) <= PROJECT:
                    continue
                lines = [dims.lines[a], dims.lines[b]]
                gaps = [line.distance(point) for line in lines]
                limits = [continuation_limit(line) for line in lines]
                allowed = all(g <= limit for g, limit in zip(gaps, limits))
                result[a, b] = dict(point=p, projection=gaps, limits=limits,
                                    status="projected" if allowed else "over_limit",
                                    dimensions=[first.label.id, second.label.id])
        return result

    def measured_join(self, a, b):
        join = self.measured_junctions.get((a, b))
        if join is None and (reverse := self.measured_junctions.get((b, a))):
            join = dict(reverse, projection=reverse["projection"][::-1], limits=reverse["limits"][::-1],
                        dimensions=reverse["dimensions"][::-1])
        return join

    def run_support(self, face, a, b):
        """Allow only the exact measured endpoint, including reversed and closing runs."""
        run = face.run_support(a, b)
        if run["projection"] <= PROJECT or run["offset"] > JOIN or run["ink"] <= JOIN:
            return run
        for p in (a, b):
            if face.support(p)[0] <= PROJECT:
                continue
            if not any(face.key in pair and j["status"] == "projected" and dist(p, j["point"]) < 1e-7
                       for pair, j in self.measured_junctions.items()):
                return run
        return dict(run, supported=True, measured_projection=True)

    def joins(self, i):
        if i in self.junctions:
            return self.junctions[i]
        face = self.faces[i]
        hits = []
        for j in self.tree.query(self.lines[i], predicate="dwithin", distance=2*PROJECT):
            other = self.faces[j]
            slope = dot(face.normal, other.axis)
            if abs(slope) < .1:
                continue
            # Intersect the supporting lines, then test both finite ink runs.
            p = other.at(-face.across(other.start)/slope)
            gap, through = face.support(p)
            missing, past = other.support(p)
            if max(gap, missing) <= PROJECT:
                hits.append((int(j), p, gap, missing, through, past))
        self.junctions[i] = hits
        return hits

    def parallels(self, i):
        face = self.faces[i]
        pairs = []
        for j in self.tree.query(self.lines[i], predicate="dwithin", distance=OFFSET):
            other = self.faces[j]
            if i == j or abs(dot(face.normal, other.axis)) > .0175:
                continue
            a, b = sorted([face.along(other.start), face.along(other.end)])
            lo, hi = max(0, a), min(face.length, b)
            if hi-lo < max(4, .25*min(face.length, other.length)):
                continue
            offsets = [face.across(other.at((t-face.along(other.start))/dot(face.axis, other.axis)))
                       for t in (lo, hi)]
            offset = sum(offsets)/2
            if JOIN < abs(offset) <= OFFSET and abs(offsets[0]-offsets[1]) <= 1:
                pairs.append((other.key, round(offset, 2), round(hi-lo, 2)))
        return sorted(pairs, key=lambda row: (-row[2], abs(row[1]), row[0]))

    def describe(self, i, window):
        face = self.faces[i]
        pairs = self.parallels(i)
        side = face.across(self.centre)
        joins, steps = [], []
        for j, p, gap, missing, through, past in self.joins(i):
            if not (window[0]-PROJECT <= p[0] <= window[2]+PROJECT and
                    window[1]-PROJECT <= p[1] <= window[3]+PROJECT):
                continue
            other = self.faces[j]
            joins.append([other.key, *rounded(p), *rounded([gap, missing, through, past])])
            # A connector between staggered parallel runs can be a step.
            # Crossings, gaps and T joins give weaker evidence than two elbows.
            if through > JOIN or other.length > 400:
                continue
            for k, q, g, h, u, v in self.joins(j):
                target = self.faces[k]
                if k == i or abs(dot(face.normal, target.axis)) > .0175 or v > JOIN:
                    continue
                if abs(face.across(q)) <= JOIN:
                    continue
                incoming = face.along(p)-face.length/2
                outgoing = target.along(q)-target.length/2
                if incoming*outgoing*dot(face.axis, target.axis) >= 0:
                    continue
                solid = (max(gap, missing, past, g, h, u) <= JOIN and not other.gaps
                         and min(dist(p, face.start), dist(p, face.end)) <= JOIN
                         and min(dist(q, target.start), dist(q, target.end)) <= JOIN)
                steps.append([other.key, target.key, "return" if solid else "possible"])
        joins.sort(key=lambda row: (max(row[3:5]) > JOIN, sum(row[5:]) > JOIN, row[0]))
        return dict(id=face.key, span=rounded((*face.start, *face.end)),
                    strokes=sorted(face.members)[:12], gaps=[rounded(g) for g in face.gaps[:8]],
                    roof_side_hint=0 if abs(side) <= JOIN else (1 if side > 0 else -1),
                    parallel=pairs[:5], joins=joins[:6], transitions=sorted(steps, key=lambda s: (s[2] != "return", s))[:4],
                    omitted=[max(0, len(rows)-limit) for rows, limit in
                             ((face.members, 12), (face.gaps, 8), (pairs, 5), (joins, 6), (steps, 4))])

    def evidence(self, bounds, limit=12):
        window = box(*bounds)
        ids = self.tree.query(window, predicate="intersects")
        ranked = sorted(ids, key=lambda i: (-self.lines[i].intersection(window).length, self.faces[i].key))
        return dict(items=[self.describe(i, bounds) for i in ranked[:limit]],
                    omitted=max(0, len(ids)-limit))
