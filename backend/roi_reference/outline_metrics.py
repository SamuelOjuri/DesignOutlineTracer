"""Outline accuracy metrics. Coordinates are source-page pixels; nothing here calls a provider."""
from dataclasses import dataclass
import math

from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.ops import unary_union


# Ignore near-straight samples without imposing a minimum length on returns.
MIN_TURN_DEGREES = 5.
MAX_HEADING_ERROR_DEGREES = 15.


@dataclass(frozen=True)
class _Turn:
    point: tuple[float, float]
    incoming: float
    outgoing: float
    convex: bool


def _turns(ring) -> list[_Turn]:
    """Use original corners, before area union can merge or erase components."""
    points = []
    for point in ring:
        if not points or point != points[-1]:
            points.append(point)
    if len(points) > 1 and points[-1] == points[0]:
        points.pop()
    if len(points) < 3:
        return []
    polygon = Polygon(points)
    if not polygon.is_valid and polygon.buffer(0).is_empty:
        return []
    if not polygon.exterior.is_ccw:
        points.reverse()
    headings = [math.degrees(math.atan2(y2 - y1, x2 - x1))
                for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1])]
    turns = []
    for i, point in enumerate(points):
        angle = math.remainder(headings[i] - headings[i-1], 360.)
        if abs(angle) >= MIN_TURN_DEGREES:
            turns.append(_Turn(point, headings[i-1], headings[i], angle > 0))
    return turns


def _matched_turns(predicted: list[_Turn], reference: list[_Turn], tolerance: float) -> int:
    """Maximum one-to-one matches. A short step can put several turns in range."""
    candidates = [
        [i for i, other in enumerate(reference)
         if turn.convex == other.convex and math.dist(turn.point, other.point) <= tolerance
         and abs(math.remainder(turn.incoming - other.incoming, 360.)) <= MAX_HEADING_ERROR_DEGREES
         and abs(math.remainder(turn.outgoing - other.outgoing, 360.)) <= MAX_HEADING_ERROR_DEGREES]
        for turn in predicted
    ]
    owners = {}

    def assign(index, seen):
        for target in candidates[index]:
            if target in seen:
                continue
            seen.add(target)
            # Move an earlier match if it has another compatible corner.
            if target not in owners or assign(owners[target], seen):
                owners[target] = index
                return True
        return False

    for i in range(len(predicted)):
        assign(i, set())
    return len(owners)


def _match_components(predicted, reference, tolerance):
    """Pair whole rings so split, merged or duplicated roofs cannot share credit.

    The fitter and model each allow at most eight rings. Track the best count
    for each subset of the smaller side, independent of component ordering.
    """
    if len(predicted) < len(reference):
        predicted, reference = reference, predicted
    best = {0: 0}
    for ring in predicted:
        following = best.copy()  # Also allow this component to be unmatched.
        for j, target in enumerate(reference):
            matched = _matched_turns(ring, target, tolerance)
            if not matched:
                continue
            bit = 1 << j
            for used, count in best.items():
                if not used & bit:
                    following[used | bit] = max(following.get(used | bit, 0), count + matched)
        best = following
    return max(best.values())


def _turn_scores(predicted, reference, tolerances):
    guessed = [_turns(ring) for ring in predicted]
    actual = [_turns(ring) for ring in reference]
    true = {f"{t:g}px": _match_components(guessed, actual, t) for t in tolerances}
    predicted_count, reference_count = sum(map(len, guessed)), sum(map(len, actual))
    return {
        "true_turns": true,
        "false_turns": {key: predicted_count - count for key, count in true.items()},
        "lost_turns": {key: reference_count - count for key, count in true.items()},
    }


def as_polygon(rings: list[list[tuple[float, float]]]) -> Polygon | MultiPolygon:
    parts = [Polygon(ring) for ring in rings if len(ring) >= 3]
    return unary_union([part if part.is_valid else part.buffer(0) for part in parts]) if parts else Polygon()


def _boundary(geometry) -> LineString:
    return geometry.boundary


def _sample(boundary, step: float) -> list:
    points = []
    lines = getattr(boundary, "geoms", [boundary])
    for line in lines:
        count = max(1, math.ceil(line.length / step))
        points.extend(line.interpolate(index * line.length / count) for index in range(count))
    return points


@dataclass(frozen=True)
class OutlineScore:
    iou: float
    area_error: float
    boundary_precision: dict[str, float]
    boundary_recall: dict[str, float]
    boundary_f1: dict[str, float]
    hausdorff: float
    mean_distance: float
    vertices: int
    true_turns: dict[str, int]
    false_turns: dict[str, int]
    lost_turns: dict[str, int]
    excess_area_px2: float
    missing_area_px2: float

    def as_dict(self) -> dict:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


def score_outline(predicted: list[list[tuple[float, float]]], reference: list[list[tuple[float, float]]],
                  tolerances: tuple[float, ...] = (2., 5.), step: float = 1.) -> OutlineScore:
    """Score area, sampled boundary agreement and unsampled corner correspondence."""
    truth, guess = as_polygon(reference), as_polygon(predicted)
    if truth.is_empty:
        raise ValueError("empty_reference")
    turns = _turn_scores(predicted if not guess.is_empty else [], reference, tolerances)
    if guess.is_empty:
        zero = {f"{tolerance:g}px": 0. for tolerance in tolerances}
        return OutlineScore(0., 1., zero, zero, zero, math.inf, math.inf, 0,
                            excess_area_px2=0., missing_area_px2=truth.area, **turns)
    union = truth.union(guess).area
    shared = truth.intersection(guess).area
    truth_line, guess_line = _boundary(truth), _boundary(guess)
    guess_samples, truth_samples = _sample(guess_line, step), _sample(truth_line, step)
    guess_distances = [truth_line.distance(point) for point in guess_samples]
    truth_distances = [guess_line.distance(point) for point in truth_samples]
    precision, recall, f1 = {}, {}, {}
    for tolerance in tolerances:
        key = f"{tolerance:g}px"
        precision[key] = sum(distance <= tolerance for distance in guess_distances) / len(guess_distances)
        recall[key] = sum(distance <= tolerance for distance in truth_distances) / len(truth_distances)
        total = precision[key] + recall[key]
        f1[key] = 0. if total == 0 else 2 * precision[key] * recall[key] / total
    return OutlineScore(
        iou=shared / union if union else 0.,
        area_error=abs(guess.area - truth.area) / truth.area,
        boundary_precision=precision, boundary_recall=recall, boundary_f1=f1,
        hausdorff=max(max(guess_distances), max(truth_distances)),
        mean_distance=(sum(guess_distances) + sum(truth_distances)) / (len(guess_distances) + len(truth_distances)),
        vertices=sum(len(ring) for ring in predicted),
        excess_area_px2=max(0., guess.area - shared),
        missing_area_px2=max(0., truth.area - shared),
        **turns,
    )
