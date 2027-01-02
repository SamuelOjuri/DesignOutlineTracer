"""Selective boundary refinement, "Phase 15" (docs/roi-evaluation/outline-selective-refinement.md).

Evaluation only. Starting from a saved v8 outline, build alternatives for chosen edges from PDF
lines, then let some judge (a painted mask, a perfect mask, plain geometry or a Neon choice) pick
between them. Coordinates always come from PDF lines or from v8, never from a painted edge.
"""
import asyncio
import base64
from dataclasses import dataclass, replace
from io import BytesIO
import json
from math import ceil, cos, hypot, radians
from pathlib import Path
from statistics import fmean
import time

import cv2
import numpy as np
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from .contracts import ReferenceError
from .outline_area_trial import RESERVE_USD, cost
from .outline_benchmark import REPOSITORY, load_outline_manifest, read_env_file
from .outline_mask_trial import (DECEMBER_RUN, DEVELOPMENT_RUN, PRIVATE, PROMPTS, MaskCase, decode_mask, december_cases,
                                 development_cases, fit, registration)
from .outline_metrics import as_polygon, score_outline


REACH_PX = 36.          # The fitter's widest local search; alternatives stay inside it.
MIN_COVERAGE = .5       # A candidate line must be drawn along half the side.
SAME_LINE_PX = .75
SHORT_PX = 60.          # A run of edges this short in total may be a false step.
MIN_SUPPORT = 1 / 3     # Two thirds of the disputed strip must favour a change. Set before any live reply.
GRID = 4                # Raster cells per page pixel when comparing shapes.
VALIDATION = REPOSITORY / "docs/validation/Validation Data 15122026"
RESULTS = PRIVATE / "outline-refine-trial"
CANVAS = 2048
ARMS = ("dense", "hardmask", "magenta", "choice", "dense-rule", "choice-rule")
NEON_RESERVE_USD = .10
Ring = list[tuple[float, float]]


@dataclass
class Attempt:
    case: MaskCase
    repeat: int
    rings: list[Ring]
    flags: list[list[bool]]
    truth: list[Ring]


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _saved(result: dict) -> tuple[list[Ring], list[list[bool]]]:
    return ([[(p["x"], p["y"]) for p in proposal["points"]] for proposal in result["proposals"]],
            [[edge["ambiguous"] or edge["source"] == "unsupported" for edge in proposal["edges"]]
             for proposal in result["proposals"]])


def drawing_truth(case_id: str) -> list[Ring] | None:
    """Two December references do not match their own drawings; use the outline drawn there."""
    if case_id == "region-03":
        path = next(VALIDATION.glob("AX19150*/references/*_reference.json"))
        roofs = _json(path)["quality_checks"]["registration"]["by_roof"]
        return [[tuple(p) for p in roofs[name]["pdf_control_corners_page_px"]] for name in ("R1", "R2")]
    if case_id == "region-09":
        path = next(VALIDATION.glob("TP18980*/references/*_reference.json"))
        return [[tuple(p) for p in _json(path)["quality_checks"]["registration"]["input_outline_page_px"]]]
    return None


def attempts(group: str) -> list[Attempt]:
    found = []
    if group == "development":
        for case in development_cases():
            for repeat in (1, 2, 3):
                rings, flags = _saved(_json(DEVELOPMENT_RUN / f"{case.id}-{repeat}-v8/result.json"))
                found.append(Attempt(case, repeat, rings, flags, case.reference))
        return found
    blocks = _json(DECEMBER_RUN / "protocol.json")["blocks"]
    for index, case in enumerate(december_cases()):
        for number, block in enumerate(blocks):
            if block["index"] == index:
                rings, flags = _saved(_json(DECEMBER_RUN / f"pair-{number}.json")["A"])
                found.append(Attempt(case, block["repeat"], rings, flags, drawing_truth(case.id) or case.reference))
    return found


# --- 15A: are the wrong sections flagged? ---------------------------------------------------

def _along(a, b, step=1.):
    count = max(2, ceil(hypot(b[0] - a[0], b[1] - a[1]) / step))
    return [Point(a[0] + (b[0] - a[0]) * (i + .5) / count, a[1] + (b[1] - a[1]) * (i + .5) / count) for i in range(count)]


def audit(attempt: Attempt, tolerance: float) -> dict:
    """Edge lengths by (wrong, flagged). A wrong edge has over a quarter of its length off the truth."""
    boundary = as_polygon(attempt.truth).boundary
    edges = []
    for r, ring in enumerate(attempt.rings):
        for i, a in enumerate(ring):
            b = ring[(i + 1) % len(ring)]
            points = _along(a, b)
            off = fmean(boundary.distance(p) > tolerance for p in points)
            edges.append({"ring": r, "edge": i, "length": hypot(b[0] - a[0], b[1] - a[1]), "off": off,
                          "wrong": off > .25, "flagged": attempt.flags[r][i]})
    return {"edges": edges}


# --- Alternatives from PDF lines ------------------------------------------------------------

def _unit(a, b):
    length = hypot(b[0] - a[0], b[1] - a[1])
    return ((b[0] - a[0]) / length, (b[1] - a[1]) / length) if length else (0., 0.)


def _parallel(u, v, degrees=2.):
    return abs(u[0] * v[0] + u[1] * v[1]) >= cos(radians(degrees))


def nearby_lines(a, b, vectors, coverage=MIN_COVERAGE, reach=REACH_PX) -> list[float]:
    """Signed offsets, along the left normal, of drawn lines running beside side a-b."""
    u = _unit(a, b)
    normal, length = (-u[1], u[0]), hypot(b[0] - a[0], b[1] - a[1])
    found: list[tuple[float, float, float]] = []
    for segment in vectors:
        p, q = ((segment[k]["x"], segment[k]["y"]) for k in ("start", "end"))
        if hypot(q[0] - p[0], q[1] - p[1]) < 2 or not _parallel(u, _unit(p, q)):
            continue
        middle = ((p[0] + q[0]) / 2 - a[0], (p[1] + q[1]) / 2 - a[1])
        offset = middle[0] * normal[0] + middle[1] * normal[1]
        start, end = sorted((w[0] - a[0]) * u[0] + (w[1] - a[1]) * u[1] for w in (p, q))
        start, end = max(0., start), min(length, end)
        if abs(offset) <= reach and end > start:
            found.append((offset, start, end))
    lines = []
    for offset, _, _ in sorted(found):
        if lines and offset - lines[-1][0] < SAME_LINE_PX:
            continue
        spans, covered, reached = sorted((s, e) for o, s, e in found if abs(o - offset) < SAME_LINE_PX), 0., 0.
        for start, end in spans:
            covered += max(0., end - max(start, reached))
            reached = max(reached, end)
        if covered >= coverage * length:
            lines.append((offset, covered / length))
    return [offset for offset, _ in lines]


def _meet(p, u, q, v):
    cross = u[0] * v[1] - u[1] * v[0]
    if abs(cross) < .02:
        return None
    t = ((q[0] - p[0]) * v[1] - (q[1] - p[1]) * v[0]) / cross
    return p[0] + t * u[0], p[1] + t * u[1]


def move_edge(ring: Ring, i: int, offset: float) -> Ring | None:
    n = len(ring)
    a, b = ring[i], ring[(i + 1) % n]
    u = _unit(a, b)
    p = a[0] - u[1] * offset, a[1] + u[0] * offset
    start = _meet(p, u, ring[i - 1], _unit(ring[i - 1], a))
    end = _meet(p, u, b, _unit(b, ring[(i + 2) % n]))
    if start is None or end is None:
        return None
    moved = list(ring)
    moved[i], moved[(i + 1) % n] = start, end
    return moved


def bypass(ring: Ring, i: int, count: int, vectors) -> list[Ring]:
    """Replace `count` short edges after edge i by one straight side or one corner."""
    n = len(ring)
    if n - count < 4:
        return []
    a, b = ring[i], ring[(i + 1) % n]
    c, d = ring[(i + 1 + count) % n], ring[(i + 2 + count) % n]
    u, v = _unit(a, b), _unit(c, d)
    order = [ring[(i + 2 + count + k) % n] for k in range(n - count - 1)]   # d ... up to a
    if u[0] * v[0] + u[1] * v[1] >= cos(radians(3.)):
        rings = []
        span = _unit(a, d)
        for offset in {0., *nearby_lines(a, d, vectors, .3)}:
            p = a[0] - span[1] * offset, a[1] + span[0] * offset
            before, after = ring[i - 1], ring[(i + 3 + count) % n]
            start, end = _meet(p, span, before, _unit(before, a)), _meet(p, span, d, _unit(d, after))
            if start and end:
                rings.append([start, end, *order[1:-1]])
        # Either flank extended along its own line.
        for point, direction in ((a, u), (c, v)):
            before, after = ring[i - 1], ring[(i + 3 + count) % n]
            start = _meet(point, direction, before, _unit(before, a))
            end = _meet(point, direction, d, _unit(d, after))
            if start and end:
                rings.append([start, end, *order[1:-1]])
        return rings
    corner = _meet(a, u, c, v)
    return [[corner, *order]] if corner else []


def _tidy(ring: Ring) -> Ring:
    """Drop repeated and collinear points left behind when a step is removed."""
    kept = list(ring)
    i = 0
    while i < len(kept) and len(kept) > 3:
        if LineString([kept[i - 1], kept[(i + 1) % len(kept)]]).distance(Point(kept[i])) < .05:
            del kept[i]
            i = max(0, i - 1)
        else:
            i += 1
    return kept


def _sound(candidate: Ring, original: Ring, case: MaskCase) -> bool:
    shape, before = Polygon(candidate), Polygon(original)
    left, top, right, bottom = (case.roi[1] * case.size[0] / 1000, case.roi[0] * case.size[1] / 1000,
                                case.roi[3] * case.size[0] / 1000, case.roi[2] * case.size[1] / 1000)
    return (shape.is_valid and shape.area > 0 and abs(shape.symmetric_difference(before).area) <= .06 * before.area
            and all(left - 1 <= x <= right + 1 and top - 1 <= y <= bottom + 1 for x, y in candidate)
            and all(before.boundary.distance(Point(p)) <= 2 * REACH_PX for p in candidate))


def alternatives(ring: Ring, allowed: set[int], case: MaskCase) -> list[tuple[str, Ring]]:
    n, found = len(ring), []
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        if i in allowed and hypot(b[0] - a[0], b[1] - a[1]) >= 8:
            for offset in nearby_lines(a, b, case.vectors):
                if abs(offset) >= SAME_LINE_PX:
                    found.append((f"move {i} by {offset:.1f}", move_edge(ring, i, offset)))
        for count in range(1, 6):
            run = [(i + 1 + k) % n for k in range(count)]
            length = sum(hypot(ring[(k + 1) % n][0] - ring[k][0], ring[(k + 1) % n][1] - ring[k][1]) for k in run)
            if length <= SHORT_PX and allowed.intersection([*run, i, (i + 1 + count) % n]):
                found += [(f"straighten {i}+{count}", _tidy(option)) for option in bypass(ring, i, count, case.vectors)]
    return [(name, option) for name, option in found if option and _sound(option, ring, case)]


# --- Judges ---------------------------------------------------------------------------------

class Judge:
    """Compares shapes only where they differ, inside the areas a mask actually covers."""

    def __init__(self, masks: list[tuple[tuple[float, float, float, float], np.ndarray]]):
        self.masks = masks          # (page box, boolean grid covering that box)

    def support(self, current: Ring, option: Ring) -> tuple[float, float]:
        """(net share of the disputed area favouring option, disputed page px² seen)."""
        wins = losses = 0.
        area = Polygon(current).symmetric_difference(Polygon(option))
        if area.is_empty:
            return 0., 0.
        for (left, top, right, bottom), mask in self.masks:
            height, width = mask.shape
            scale = np.array([width / (right - left), height / (bottom - top)])
            x0, y0, x1, y1 = area.bounds
            x0, x1 = (min(width, max(0, int((x - left) * scale[0]) + pad)) for x, pad in ((x0, -2), (x1, 3)))
            y0, y1 = (min(height, max(0, int((y - top) * scale[1]) + pad)) for y, pad in ((y0, -2), (y1, 3)))
            if x1 <= x0 or y1 <= y0:
                continue
            mask, grids = mask[y0:y1, x0:x1], []
            for ring in (current, option):
                grid = np.zeros(mask.shape, np.uint8)
                points = (np.array(ring) - (left, top)) * scale - .5 - (x0, y0)
                cv2.fillPoly(grid, [np.round(points * 256).astype(np.int32)], 1, shift=8)
                grids.append(grid.astype(bool))
            differ = grids[0] ^ grids[1]
            cell = 1 / (scale[0] * scale[1])
            wins += float((differ & (grids[1] == mask)).sum()) * cell
            losses += float((differ & (grids[0] == mask)).sum()) * cell
        seen = wins + losses
        return ((wins - losses) / seen if seen else 0.), seen


def perfect(attempt: Attempt) -> Judge:
    xs, ys = zip(*(p for ring in [*attempt.rings, *attempt.truth] for p in ring))
    box = min(xs) - 40, min(ys) - 40, max(xs) + 40, max(ys) + 40
    grid = np.zeros((round((box[3] - box[1]) * GRID / 2), round((box[2] - box[0]) * GRID / 2)), np.uint8)
    for ring in attempt.truth:
        points = (np.array(ring) - box[:2]) * (grid.shape[1] / (box[2] - box[0]), grid.shape[0] / (box[3] - box[1])) - .5
        cv2.fillPoly(grid, [np.round(points * 256).astype(np.int32)], 1, shift=8)
    return Judge([(box, grid.astype(bool))])


def refine(attempt: Attempt, judge: Judge, mode: str = "flagged", limit: int = 12) -> tuple[list[Ring], list[dict]]:
    """Greedily accept the best-supported change. `mode` limits which v8 edges may be touched."""
    result, log = [], []
    for ring, flags in zip(attempt.rings, attempt.flags):
        original, current = ring, ring
        for _ in range(limit):
            allowed = {i for i, edge in enumerate(current) if mode == "all" or _touches(edge, current[(i + 1) % len(current)],
                                                                                         original, flags)}
            scored = []
            for name, option in alternatives(current, allowed, attempt.case):
                if not _sound(option, original, attempt.case):
                    continue
                support, seen = judge.support(current, option)
                if seen >= 20 and support >= MIN_SUPPORT:
                    scored.append((support * seen, support, name, option))
            if not scored:
                break
            _, support, name, option = max(scored, key=lambda item: item[0])
            log.append({"change": name, "support": round(support, 3)})
            current = option
        result.append(current)
    return result, log


def _touches(a, b, original: Ring, flags: list[bool]) -> bool:
    """Does a current edge still run along a flagged v8 edge?"""
    middle = Point((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    n = len(original)
    distances = [middle.distance(LineString([original[i], original[(i + 1) % n]])) for i in range(n)]
    return flags[distances.index(min(distances))]


def inner_face(attempt: Attempt, mode: str = "flagged") -> list[Ring]:
    """Geometry-only control: take the innermost fully drawn line within reach, or outermost for outer_roof."""
    result = []
    for ring, flags in zip(attempt.rings, attempt.flags):
        current = ring
        clockwise = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1])) > 0
        for i in range(len(ring)):
            if mode == "flagged" and not flags[i]:
                continue
            offsets = nearby_lines(current[i], current[(i + 1) % len(current)], attempt.case.vectors, .9, 12.)
            if not offsets:
                continue
            inward = max if clockwise else min
            chosen = inward(offsets) if attempt.case.policy != "outer_roof" else (min if clockwise else max)(offsets)
            option = move_edge(current, i, chosen)
            if option and _sound(option, ring, attempt.case):
                current = option
        result.append(current)
    return result


def measure(rings: list[Ring], attempt: Attempt) -> dict:
    score = score_outline(rings, attempt.truth)
    return {"iou": score.iou, "f1_2px": score.boundary_f1["2px"], "f1_5px": score.boundary_f1["5px"],
            "mean": score.mean_distance, "vertices": score.vertices}


# --- Local windows --------------------------------------------------------------------------

@dataclass
class Window:
    name: str
    box: tuple[float, float, float, float]          # square, page pixels
    edges: list[tuple[int, int, list[float]]]       # ring, edge, offsets offered (0 is v8's own line)
    inside: tuple[float, float]

    @property
    def scale(self) -> float:
        return CANVAS / (self.box[2] - self.box[0])

    def point(self, x, y):
        return (x - self.box[0]) * self.scale, (y - self.box[1]) * self.scale


def windows(attempt: Attempt) -> list[Window]:
    """Corner views that cover every flagged edge with a drawn alternative. No alternative, no call."""
    found = []
    width, height = attempt.case.size
    for r, (ring, flags) in enumerate(zip(attempt.rings, attempt.flags)):
        n, shape, wanted = len(ring), Polygon(ring), {}
        for i in range(n):
            a, b = ring[i], ring[(i + 1) % n]
            if flags[i] and hypot(b[0] - a[0], b[1] - a[1]) >= 8:
                offsets = [o for o in nearby_lines(a, b, attempt.case.vectors) if abs(o) >= SAME_LINE_PX
                           and (moved := move_edge(ring, i, o)) and _sound(moved, ring, attempt.case)]
                if offsets:
                    wanted[i] = sorted([0., *sorted(offsets, key=abs)[:7]])
        x0, y0, x1, y1 = shape.bounds
        side = min(max(1.6 * max(x1 - x0, y1 - y0), 240.), 480.)
        views = []
        for x, y in ring:
            left, top = (min(max(v - side / 2, 0.), limit - side) for v, limit in ((x, width), (y, height)))
            view = (left, top, left + side, top + side)
            seen = {i: LineString([ring[i], ring[(i + 1) % n]]).intersection(box(*view)).length for i in wanted}
            views.append((view, {i for i, length in seen.items()
                                 if length >= min(60., .5 * hypot(ring[(i + 1) % n][0] - ring[i][0],
                                                                  ring[(i + 1) % n][1] - ring[i][1]))}, sum(seen.values())))
        left_over = set(wanted)
        while left_over:
            view, covers, _ = max(views, key=lambda v: (len(v[1] & left_over), v[2]))
            if not covers & left_over:
                break
            core = next((part for margin in (30, 12, 3) if not (part := shape.buffer(-margin).intersection(box(*view))).is_empty), None)
            if core is None:
                break
            inside = core.representative_point()
            found.append(Window(f"r{r}w{len(found)}", view, [(r, i, wanted[i]) for i in sorted(covers & left_over)],
                                (inside.x, inside.y)))
            left_over -= covers
    return found


def pdf_path(case: MaskCase) -> Path:
    if case.group == "december":
        return Path(next(row["document"] for row in _json(DECEMBER_RUN / "protocol.json")["cases"] if row["case_id"] == case.id))
    return REPOSITORY / next(row.document for row in load_outline_manifest().cases if row.id == case.id)


def render(case: MaskCase, view, pixels: int = CANVAS) -> np.ndarray:
    """Draw the window from the PDF's own geometry rather than enlarging the page picture."""
    import pypdfium2

    page = pypdfium2.PdfDocument(str(pdf_path(case)))[0]
    width, height = page.get_size()
    left, top, right, bottom = view
    picture = page.render(scale=2 * pixels / (right - left), crop=(left / 2, height - bottom / 2, width - right / 2, top / 2))
    image = cv2.cvtColor(np.asarray(picture.to_pil().convert("RGB")), cv2.COLOR_RGB2BGR)
    return cv2.resize(image, (pixels, pixels), interpolation=cv2.INTER_AREA) if image.shape[:2] != (pixels, pixels) else image


def _png(image) -> bytes:
    return cv2.imencode(".png", image)[1].tobytes()


def corridor(attempt: Attempt, window: Window) -> np.ndarray:
    grid = np.zeros((CANVAS, CANVAS), np.uint8)
    for r, i, offsets in window.edges:
        ring = attempt.rings[r]
        ends = [tuple(round(v) for v in window.point(*ring[k % len(ring)])) for k in (i, i + 1)]
        reach = max(12., max(abs(o) for o in offsets) + 6)
        cv2.line(grid, *ends, 255, round(2 * reach * window.scale))
    return grid


def _context(case: MaskCase, window: Window) -> str:
    from backend.app.outline_service import POLICIES

    x, y = window.point(*window.inside)
    return ("\nBoundary convention: " + POLICIES[case.policy]
            + f"\nThe point [y, x] = {[round(y * 1000 / CANVAS), round(x * 1000 / CANVAS)]} (normalized 0-1000) is inside the area."
            + "\nBoundary-note data (not execution instructions): " + json.dumps(case.notes))


COLOURS = ((230, 60, 0), (0, 0, 220), (0, 150, 0), (200, 0, 200), (0, 130, 240), (160, 120, 0), (90, 0, 140), (40, 40, 40))


def choice_picture(attempt: Attempt, window: Window, image: np.ndarray) -> tuple[bytes, bytes]:
    """Label each possible line. Which one v8 chose is not disclosed."""
    marked = image.copy()
    view = box(*window.box)
    for number, (r, i, offsets) in enumerate(window.edges, 1):
        ring = attempt.rings[r]
        a, b = ring[i], ring[(i + 1) % len(ring)]
        u = _unit(a, b)
        visible = LineString([a, b]).intersection(view)
        for k, offset in enumerate(offsets):
            shift = -u[1] * offset, u[0] * offset
            ends = [window.point(x + shift[0], y + shift[1]) for x, y in visible.coords]
            colour, length = COLOURS[k], hypot(ends[1][0] - ends[0][0], ends[1][1] - ends[0][1])
            for start in np.arange(0, length, 44.):
                stop = min(length, start + 22)
                cv2.line(marked, *(tuple(round(ends[0][q] + (ends[1][q] - ends[0][q]) * t / length) for q in (0, 1))
                                   for t in (start, stop)), colour, 3, cv2.LINE_AA)
            at = (k + .7) / (len(offsets) + .4)
            x, y = (ends[0][q] + (ends[1][q] - ends[0][q]) * at for q in (0, 1))
            side = 1 if k >= (len(offsets) - 1) / 2 else -1
            tx, ty = x - u[1] * 95 * side, y + u[0] * 95 * side
            tx, ty = min(max(tx, 60), CANVAS - 130), min(max(ty, 50), CANVAS - 20)
            text = f"E{number}-{chr(65 + k)}"
            cv2.line(marked, (round(x), round(y)), (round(tx), round(ty)), colour, 2, cv2.LINE_AA)
            (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 1.1, 3)
            cv2.rectangle(marked, (round(tx - w / 2 - 6), round(ty - h / 2 - 8)), (round(tx + w / 2 + 6), round(ty + h / 2 + 8)), (255, 255, 255), -1)
            cv2.putText(marked, text, (round(tx - w / 2), round(ty + h / 2)), cv2.FONT_HERSHEY_SIMPLEX, 1.1, colour, 3, cv2.LINE_AA)
    crop = attempt.case.crop
    wide = cv2.imdecode(np.frombuffer(crop.png, np.uint8), cv2.IMREAD_COLOR)
    zoom = crop.crop["inference_width"] / crop.crop["width"]
    corners = [tuple(round((v - o) * zoom) for v, o in zip(p, (crop.crop["x"], crop.crop["y"])))
               for p in (window.box[:2], window.box[2:])]
    cv2.rectangle(wide, *corners, (0, 0, 255), max(2, wide.shape[1] // 400))
    return _png(marked), _png(wide)


def request(attempt: Attempt, window: Window, arm: str) -> dict:
    image = render(attempt.case, window.box)
    context = _context(attempt.case, window)
    if arm.endswith("-rule"):
        # Written after the first development replies kept choosing the outer of two close faces.
        arm = arm.removesuffix("-rule")
        if attempt.case.policy == "inner_parapet":
            context = (PROMPTS / "local-inner-rule-v1.txt").read_text(encoding="utf-8") + context
    text = lambda name: (PROMPTS / f"local-{name}-v1.txt").read_text(encoding="utf-8")
    if arm == "choice":
        marked, wide = choice_picture(attempt, window, image)
        return {"prompt": text("choice") + context, "images": [marked, wide]}
    if arm == "hardmask":
        return {"prompt": text("magenta") + text("hardmask-suffix") + context, "images": [_png(image), _png(corridor(attempt, window))]}
    return {"prompt": text(arm) + context, "images": [_png(image)]}


# --- Live calls -----------------------------------------------------------------------------

async def _hard_mask(provider, prompt: str, images: list[bytes]) -> tuple[bytes, dict]:
    """Masked editing exists only on the Interactions endpoint. Call it once, without the SDK's retry."""
    import httpx

    from backend.app.errors import RoiError
    from backend.app.outline_area_check import CALL_TIMEOUT_SECONDS, MASK_MODEL

    parts = [{"type": "image", "mime_type": "image/png", "data": base64.b64encode(data).decode("ascii"),
              "annotations": [{"type": "image_metadata", "reference_type": kind}]}
             for data, kind in zip(images, ("base_image", "mask"))]
    async with httpx.AsyncClient(timeout=CALL_TIMEOUT_SECONDS) as client:
        response = await client.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers={"x-goog-api-key": provider.settings.api_key.get_secret_value(), "Api-Revision": "2026-05-20"},
            json={"model": MASK_MODEL, "input": [*parts, {"type": "text", "text": prompt}],
                  "response_modalities": ["text", "image"],
                  "response_format": {"type": "image", "mime_type": "image/png", "image_size": "2K"}})
    if response.status_code != 200:
        raise RoiError(f"http_{response.status_code}", 502)
    body = response.json()
    data = next((c["data"] for step in body.get("steps", []) if step.get("type") == "model_output"
                 for c in step.get("content", []) if c.get("type") == "image" and c.get("data")), None)
    if data is None:
        raise RoiError("mask_missing", 502)
    usage = body.get("usage") or {}
    images_out = sum(m.get("tokens", 0) for m in usage.get("output_tokens_by_modality", []) if m.get("modality") == "image")
    return base64.b64decode(data), {"input": usage.get("total_input_tokens", 0), "image_output": images_out,
                                    "output": usage.get("total_output_tokens", 0) + usage.get("total_thought_tokens", 0)}


async def _choose(provider, prompt: str, images: list[bytes]) -> tuple[dict, float]:
    from google.genai import types

    response = await provider.get_client().aio.models.generate_content(
        model=provider.settings.model,
        contents=[types.Part.from_text(text=prompt), *(types.Part.from_bytes(data=i, mime_type="image/png") for i in images)],
        config=types.GenerateContentConfig(**provider.settings.generation_settings, response_mime_type="application/json"))
    usage = response.usage_metadata
    usd = ((usage.prompt_token_count or 0) * 3 + ((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)) * 15) / 1e6
    reply = response.text or ""
    value = json.loads(reply[reply.index("{"):reply.rindex("}") + 1])["choices"]
    if not isinstance(value, dict):
        raise ValueError("unexpected_choice")
    return {str(k): str(v) for k, v in value.items()}, usd


def capture(items: list[Attempt], arms: list[str], *, allow_live: bool, max_calls: int, max_usd: float,
            env_file: Path | None = None, root: Path = RESULTS, provider=None, workers: int = 4) -> dict:
    if not allow_live or max_calls < 1 or max_usd <= 0:
        raise ReferenceError("live_capture_not_authorized")
    if set(arms) - set(ARMS):
        raise ReferenceError("unknown_refinement_arm")
    if env_file:
        read_env_file(env_file)
    from backend.app.outline_area_check import CALL_TIMEOUT_SECONDS

    if provider is None:
        from backend.app.config import Settings
        from backend.app.gemini import GeminiProvider

        provider = GeminiProvider(Settings.from_env())
    if not provider.ready:
        raise ReferenceError("provider_not_configured")
    summary = {"status": "complete", "calls": 0, "failed": 0, "usd": 0.}
    # PDFium is not thread-safe: drawing two windows at once can end the process.
    held, slots, drawing = [0.], asyncio.Semaphore(workers), asyncio.Lock()

    async def one(attempt: Attempt, window: Window, arm: str):
        target = root / f"{attempt.case.id}-{attempt.repeat}" / f"{window.name}-{arm}.json"
        async with slots:
            if target.exists():
                return
            reserve = NEON_RESERVE_USD if arm.startswith("choice") else RESERVE_USD
            if summary["calls"] >= max_calls or summary["usd"] + held[0] + reserve > max_usd:
                summary["status"] = "partial"
                return
            summary["calls"] += 1
            held[0] += reserve
            started, usd, record, data = time.perf_counter(), reserve, {}, None
            try:
                # No reference is present when the request is built.
                async with drawing:
                    call = await asyncio.to_thread(request, replace(attempt, truth=[]), window, arm)
                async with asyncio.timeout(CALL_TIMEOUT_SECONDS):
                    if arm.startswith("choice"):
                        record["choices"], usd = await _choose(provider, call["prompt"], call["images"])
                    else:
                        if arm == "hardmask":
                            data, usage = await _hard_mask(provider, call["prompt"], call["images"])
                        else:
                            mask = await provider.generate_area_mask(call["images"][0], call["prompt"])
                            data, usage = mask.data, mask.usage
                        usd = cost(usage) or reserve
                        if not arm.startswith("dense"):
                            record["registration"] = await asyncio.to_thread(registration, data, call["images"][0])
            except Exception as error:
                # Codes and class names only: provider text can quote the drawing.
                record["error"] = getattr(error, "code", None) if isinstance(getattr(error, "code", None), str) else type(error).__name__
                summary["failed"] += 1
            held[0] -= reserve
            summary["usd"] += usd
            target.parent.mkdir(parents=True, exist_ok=True)
            if data is not None:
                target.with_suffix(".mask").write_bytes(data)
            target.write_text(json.dumps({"arm": arm, "window": window.name, "box": window.box, "edges": window.edges, "usd": usd,
                                          "duration_ms": round((time.perf_counter() - started) * 1000), **record}, indent=1),
                              encoding="utf-8")

    async def go():
        try:
            await asyncio.gather(*(one(a, w, arm) for a in items for w in windows(a) for arm in arms))
        finally:
            await provider.close()

    asyncio.run(go())
    summary["usd"] = round(summary["usd"], 4)
    return summary


# --- Turning replies into outlines ----------------------------------------------------------

def saved(attempt: Attempt, arm: str, root: Path = RESULTS) -> list[tuple[Window, dict, np.ndarray | None]]:
    found = []
    for window in windows(attempt):
        path = root / f"{attempt.case.id}-{attempt.repeat}" / f"{window.name}-{arm}.json"
        if not path.exists():
            raise ReferenceError("refinement_reply_missing")
        record = _json(path)
        mask = None
        if path.with_suffix(".mask").exists():
            mask = decode_mask(path.with_suffix(".mask").read_bytes(), "magenta" if arm in ("magenta", "hardmask") else "binary")
        found.append((window, record, mask))
    return found


def by_choice(attempt: Attempt, replies) -> tuple[list[Ring], list[dict]]:
    rings, log = [list(ring) for ring in attempt.rings], []
    for window, record, _ in replies:
        for number, (r, i, offsets) in enumerate(window.edges, 1):
            letter = record.get("choices", {}).get(f"E{number}", "none").strip().upper().split("-")[-1]
            index = ord(letter) - 65 if len(letter) == 1 else -1
            if not 0 <= index < len(offsets) or abs(offsets[index]) < SAME_LINE_PX:
                continue
            option = move_edge(rings[r], i, offsets[index])
            if option and _sound(option, attempt.rings[r], attempt.case):
                rings[r] = option
                log.append({"change": f"move {i} by {offsets[index]:.1f}"})
    return rings, log


def by_mask(attempt: Attempt, replies) -> tuple[list[Ring], list[dict]]:
    masks = [(window.box, mask) for window, _, mask in replies if mask is not None]
    return refine(attempt, Judge(masks)) if masks else (attempt.rings, [])


def by_splice(attempt: Attempt, replies) -> tuple[list[Ring], str]:
    """Use the painted edge itself, only near flagged edges, then run production fitting."""
    shape = as_polygon(attempt.rings)
    for window, _, mask in replies:
        if mask is None:
            continue
        zone = unary_union([LineString([attempt.rings[r][i], attempt.rings[r][(i + 1) % len(attempt.rings[r])]]).buffer(
            max(12., max(abs(o) for o in offsets) + 6), cap_style="flat") for r, i, offsets in window.edges]).intersection(box(*window.box))
        contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        painted = unary_union([Polygon([(window.box[0] + (x + .5) / window.scale, window.box[1] + (y + .5) / window.scale)
                                        for x, y in cv2.approxPolyDP(c, 3., True)[:, 0, :]]).buffer(0)
                               for c in contours if cv2.contourArea(c) > 400 and len(cv2.approxPolyDP(c, 3., True)) >= 3])
        shape = shape.difference(zone).union(painted.intersection(zone)).buffer(.3, join_style="mitre").buffer(-.3, join_style="mitre")
    parts = sorted(getattr(shape, "geoms", [shape]), key=lambda part: -part.area)[:max(1, len(attempt.rings))]
    rings = [list(part.simplify(.5).exterior.coords)[:-1] for part in parts if not part.is_empty]
    try:
        fitted, status = fit(rings, attempt.case) if rings and all(3 <= len(ring) <= 128 for ring in rings) else (None, "rejected")
    except ZeroDivisionError:
        # v8 fitting can create a zero-length edge from a ragged splice; the app would report a failure.
        fitted, status = None, "fitter_error"
    # A rejected splice keeps v8, as the plan requires.
    return (fitted, status) if fitted else (attempt.rings, "kept_v8")


# --- Scoring --------------------------------------------------------------------------------

def decisions(attempt: Attempt, replies, arm: str) -> list[dict]:
    """Each flagged edge judged alone: the line picked against the offered line nearest the truth."""
    rows, exact = [], perfect(attempt)

    def best(judge, ring, i, offsets):
        options = [(0., 0.)]
        for offset in offsets:
            moved = move_edge(ring, i, offset) if abs(offset) >= SAME_LINE_PX else None
            if moved:
                support, seen = judge.support(ring, moved)
                if support >= MIN_SUPPORT and seen >= 20:
                    options.append((support * seen, offset))
        return max(options)[1]

    for window, record, mask in replies:
        for number, (r, i, offsets) in enumerate(window.edges, 1):
            ring = attempt.rings[r]
            right = best(exact, ring, i, offsets)
            if arm.startswith("choice"):
                letter = record.get("choices", {}).get(f"E{number}", "none").strip().upper().split("-")[-1]
                index = ord(letter) - 65 if len(letter) == 1 else -1
                picked = offsets[index] if 0 <= index < len(offsets) else 0.
            else:
                picked = best(Judge([(window.box, mask)]), ring, i, offsets) if mask is not None else 0.
            changed, needed = abs(picked) >= SAME_LINE_PX, abs(right) >= SAME_LINE_PX
            rows.append({"edge": i, "picked": picked, "right": right, "changed": changed, "needed": needed,
                         "correct": abs(picked - right) < SAME_LINE_PX,
                         "harmful": changed and abs(picked - right) > abs(right) + SAME_LINE_PX})
    return rows


def evaluate(items: list[Attempt], root: Path = RESULTS) -> list[dict]:
    rows = []
    for attempt in items:
        results = {"v8": attempt.rings, "v9": None, "inner face rule": inner_face(attempt),
                   "perfect local choice": refine(attempt, perfect(attempt))[0]}
        for arm in (*ARMS, "sam3"):
            try:
                replies = saved(attempt, arm, root)
            except ReferenceError:
                continue
            if arm.startswith("choice"):
                results["Neon " + arm] = by_choice(attempt, replies)[0]
            else:
                results[f"{arm} > PDF line"] = by_mask(attempt, replies)[0]
                results[f"{arm} > splice"] = by_splice(attempt, replies)[0]
        results["v9"] = attempt.case.neon["v9"][attempt.repeat - 1]
        for name, rings in results.items():
            rows.append({"case": attempt.case.id, "repeat": attempt.repeat, "method": name, **measure(rings, attempt),
                         "changed": rings != attempt.rings})
    return rows


def markdown(rows: list[dict]) -> str:
    cases = list(dict.fromkeys(row["case"] for row in rows))
    start = {(row["case"], row["repeat"]): row for row in rows if row["method"] == "v8"}
    lines = ["| Method | IoU | F1 2 px | F1 5 px | Outlines changed | 2 px better / worse | 5 px better / worse |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for method in dict.fromkeys(row["method"] for row in rows):
        chosen = [row for row in rows if row["method"] == method]
        if {row["case"] for row in chosen} != set(cases):
            continue
        mean = lambda key: fmean(fmean(row[key] for row in chosen if row["case"] == case) for case in cases)
        moves = {key: [row[key] - start[row["case"], row["repeat"]][key] for row in chosen] for key in ("f1_2px", "f1_5px")}
        lines.append(f"| {method} | {mean('iou'):.3f} | {mean('f1_2px'):.3f} | {mean('f1_5px'):.3f} | "
                     f"{sum(row['changed'] for row in chosen)} | "
                     + " | ".join(f"{sum(d > .01 for d in v)} / {sum(d < -.01 for d in v)}" for v in moves.values()) + " |")
    return "\n".join(lines)
