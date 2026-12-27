"""Finite, collinear PDF wall sections shared by the single-pass and direct fitters."""
from dataclasses import dataclass
from math import dist


# Subpixel registration, limited interruptions and local projection only.
JOIN = .65
BREAK = 24
PROJECT = 12
OFFSET = 60


def dot(a, b):
    return a[0]*b[0] + a[1]*b[1]


def delta(a, b):
    return a[0]-b[0], a[1]-b[1]


def rounded(p):
    return [round(x, 3) for x in p]


@dataclass
class Face:
    key: int
    start: tuple
    end: tuple
    axis: tuple
    members: list
    gaps: list

    @property
    def normal(self):
        x, y = self.axis
        return -y, x

    @property
    def length(self):
        return dist(self.start, self.end)

    def along(self, p):
        return dot(delta(p, self.start), self.axis)

    def across(self, p):
        return dot(delta(p, self.start), self.normal)

    def at(self, t):
        return tuple(x+t*u for x, u in zip(self.start, self.axis))

    def support(self, p):
        """Distance to ink along axis and uninterrupted ink past the junction."""
        t = self.along(p)
        lo = 0
        for a, b in self.gaps:
            if t <= a:
                break
            if t < b:
                return min(t-a, b-t), 0
            lo = b
        else:
            a = self.length
        through = min(t-lo, a-t)
        return max(0, -through), max(0, through)

    def run_support(self, a, b):
        """Use the same finite face test for tracing and independent verification."""
        lo, hi = sorted((self.along(a), self.along(b)))
        gaps = [[max(lo, x), min(hi, y)] for x, y in self.gaps if x < hi and y > lo]
        lateral = max(abs(self.across(p)) for p in (a, b))
        missing = max(self.support(p)[0] for p in (a, b))
        ink = min(self.length, hi)-max(0, lo)-sum(y-x for x, y in gaps)
        return dict(supported=lateral <= JOIN and missing <= PROJECT and ink > JOIN,
                    offset=lateral, projection=missing, ink=max(0, ink), gaps=gaps)


def sections(drawing):
    # Anchor on longest remaining stroke. Never let a chain of slight lateral
    # shifts walk from one leaf to the next.
    raw = {}
    for i, line in enumerate(drawing.lines):
        if i in drawing.dimensions.annotations:
            continue
        a, b = line.coords
        length = dist(a, b)
        if length < 2:
            continue
        dx, dy = delta(b, a)
        if (dx if abs(dx) >= abs(dy) else dy) < 0:
            a, b = b, a
        raw[i] = Face(i, a, b, tuple(v/length for v in delta(b, a)), [i], [])

    for i in sorted(raw, key=lambda k: (-raw[k].length, k)):
        if i not in raw:
            continue
        face = raw.pop(i)
        lo, hi = 0, face.length
        spans = [(lo, hi)]
        pending = [i]
        while pending:
            k = pending.pop()
            for j in drawing.tree.query(drawing.lines[k], predicate="dwithin", distance=BREAK):
                other = raw.get(j)
                if other is None or abs(dot(face.normal, other.axis)) > .0175:
                    continue
                if max(abs(face.across(p)) for p in (other.start, other.end)) > JOIN:
                    continue
                a, b = sorted((face.along(other.start), face.along(other.end)))
                spans.append((a, b))
                lo, hi = min(lo, a), max(hi, b)
                pending.append(other.key)
                face.members.append(other.key)
                del raw[j]
        last = lo
        for a, b in sorted(spans):
            if a-last > JOIN:
                face.gaps.append((last-lo, a-lo))
            last = max(last, b)
        face.start, face.end = face.at(lo), face.at(hi)
        yield face
