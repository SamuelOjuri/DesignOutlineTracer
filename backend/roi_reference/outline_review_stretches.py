"""Score source-pixel stretches after generation. Never imported by the review controller."""
from collections import defaultdict
from math import atan2, degrees, dist, remainder
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely.geometry import LineString, Point, box
from shapely.ops import substring, unary_union

from .contracts import ReferenceError
from .outline_metrics import MAX_HEADING_ERROR_DEGREES, MIN_TURN_DEGREES


Coordinate = Annotated[float, Field(ge=0)]
XY = Annotated[list[Coordinate], Field(min_length=2, max_length=2)]
Path = Annotated[list[XY], Field(min_length=2, max_length=129)]
Name = Annotated[str, Field(pattern=r"\S", max_length=128)]


class Stretch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    case_id: Name
    source_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    stretch_id: Name
    reviewer: Name
    status: Literal["draft", "confirmed"]
    classification: Literal["correction_required", "genuine_return", "already_correct", "uncertain"]
    face: Literal["inner_parapet", "roof_deck", "outer_roof"]
    tolerance_px: float = Field(gt=0)
    association_px: float = Field(gt=0)
    scope: Path
    acceptable: list[Path] = Field(max_length=8)

    @model_validator(mode="after")
    def check_paths(self):
        if self.association_px < self.tolerance_px:
            raise ValueError("invalid_association")
        if not self.acceptable and self.classification != "uncertain":
            raise ValueError("missing_acceptable_boundary")
        for path in [self.scope, *self.acceptable]:
            if (not LineString(path).is_simple or len(set(map(tuple, path))) != len(path)
                    or any(dist(path[i], self.scope[i]) > self.tolerance_px for i in (0, -1))):
                raise ValueError("invalid_path_or_joins")
        if self.classification == "genuine_return" and any(not _bends(p) for p in self.acceptable):
            raise ValueError("missing_genuine_turns")
        return self


class Labels(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["outline-review-stretches-1"]
    stretches: list[Stretch] = Field(min_length=1, max_length=1024)


def _bends(path):
    headings = [degrees(atan2(b[1]-a[1], b[0]-a[0])) for a, b in zip(path, path[1:])]
    return [(point, before, after) for point, before, after in zip(path[1:], headings, headings[1:])
            if abs(remainder(after-before, 360.)) >= MIN_TURN_DEGREES]


def _same_bend(first, second, tolerance):
    (a, i, u), (b, j, v) = first, second
    return (dist(a, b) <= tolerance and abs(remainder(i-j, 360.)) <= MAX_HEADING_ERROR_DEGREES
            and abs(remainder(u-v, 360.)) <= MAX_HEADING_ERROR_DEGREES)


def _matches(path, target, tolerance):
    """Both joins, face coverage and every significant turn must agree, in order."""
    if not path or any(dist(path[i], target[i]) > tolerance for i in (0, -1)):
        return False
    if LineString(path).hausdorff_distance(LineString(target)) > tolerance:
        return False
    actual, expected = _bends(path), _bends(target)
    return len(actual) == len(expected) and all(_same_bend(a, b, tolerance) for a, b in zip(actual, expected))


def _clipped(points, scope):
    line = LineString(points)
    start, end = (line.project(Point(scope[i])) for i in (0, -1))
    return list(substring(line, start, end).coords) if start != end else []


def _extract(ring, scope):
    """Project both joins, then compare both ring arcs. Works across vertex zero and either winding."""
    if not ring:
        return []
    line = LineString([*ring, ring[0]])
    a, b = (line.project(Point(scope[i])) for i in (0, -1))
    if a == b:
        return []
    around = LineString([*ring, *ring, ring[0]])
    forward = list(substring(around, a, b if b > a else b + line.length).coords)
    reverse = list(substring(around, b, a if a > b else a + line.length).coords)[::-1]
    return min((forward, reverse), key=lambda p: LineString(scope).hausdorff_distance(LineString(p)))


def _assess(label, original, arm):
    scope = LineString(label.scope)
    # Associate once per spatial label, never once per audit or zoom. Ambiguous
    # components cannot earn credit by borrowing a neighbour's correct route.
    matches = [(i, path) for i, ring in enumerate(original["rings"])
               if (path := _extract(ring, label.scope))
               and scope.hausdorff_distance(LineString(path)) <= label.association_px]
    index, before = matches[0] if len(matches) == 1 else (None, [])
    after = _extract(arm["rings"][index], label.scope) if index is not None and index < len(arm["rings"]) else []
    pid = original["proposal_ids"][index] if index is not None else None
    corridor = scope.buffer(label.association_px, cap_style="flat")
    records = []
    for view in arm.get("review_trace", []):
        if view["proposal_id"] != pid:
            continue
        ring = original["rings"][index]
        if any(LineString([ring[i], ring[(i+1) % len(ring)]]).intersection(corridor).length > 0
               for i in view["disputed_edges"]):
            records.append(view)
    views = [r for r in records if not r["skipped"]]
    windows = [box(*r["bounds"]) for r in views if r["quality"] not in
               ("truncated", "unavailable", "high_detail_unavailable")]
    inspected = bool(windows) and unary_union(windows).covers(scope)

    def correct(path):
        return any(_matches(path, target, label.tolerance_px) for target in label.acceptable)

    decisions = [r["decision_result"] for r in records if r.get("decision_result")]
    selected = {d["candidate_id"] for d in decisions if d["decision"] == "select"}
    deferred = any(d["decision"] == "defer" or d["validation_failure"] for d in decisions)
    # The designer sees a warning for both a fallback and a deliberate
    # deferral. Only give judgement credit for a submitted, valid decision.
    # Older traces recorded omissions as "defer" without a submitted flag.
    delivered_deferrals = {i["issue_id"] for i in arm.get("issues", [])
                           if arm.get("reason_code") in ("unresolved_sections", "path_selected")
                           and i["decision"] == "defer" and i["reason_code"] != "unreviewed_section"}
    deliberate = any(d["decision"] == "defer" and not d["validation_failure"]
                     and d.get("submitted", d.get("issue_id") in delivered_deferrals) for d in decisions)
    options, initial, latest = set(), set(), set()
    pre_menu_losses = set()
    for view in views:
        for path in view.get("filtered_candidates", []):
            # These diagnostic matches never count as selectable options.
            if correct(_clipped(path["points"], label.scope)):
                pre_menu_losses.add(path["rejection"] or "valid_dropped_by_ranking")
        for path in view["candidates"]:
            if path["original"]:
                continue
            if path["rejection"]:
                if correct(_clipped(path["points"], label.scope)):
                    pre_menu_losses.add(path["rejection"])
                continue
            trial = path.get("isolation")
            if trial is None:
                raise ReferenceError("stretch_scoring_requires_isolated_options")
            if trial["accepted"] and correct(_extract(trial["points"], label.scope)):
                options.add(path["candidate_id"])
                if view.get("initial", not view.get("previous_view_id")):
                    initial.add(path["candidate_id"])
                if view["latest"]:
                    latest.add(path["candidate_id"])
            elif not trial["accepted"] and correct(_clipped(path["points"], label.scope)):
                pre_menu_losses.add(trial["reason"])
    valid_selection = bool(options & selected)
    passed = any(d["candidate_id"] in options and not d["validation_failure"] for d in decisions)
    before_ok, after_ok = correct(before), correct(after)
    changed = bool(before) and not _matches(after, before, 1e-6)
    uncertain = label.classification == "uncertain"
    problem = label.classification == "correction_required" and not before_ok
    return dict(stretch_id=label.stretch_id, status=label.status, classification=label.classification,
                before=before, after=after, problem=problem, audited=bool(records), inspected=inspected,
                initial=bool(initial), available=bool(options), chosen=valid_selection, selected=bool(selected),
                latest_available=bool(latest), pre_menu_losses=sorted(pre_menu_losses),
                kept=any(d["decision"] == "keep" for d in decisions),
                passed=passed, delivered=passed and after_ok, deferred=deferred,
                deliberate_deferral=deliberate, unresolved=uncertain or not after_ok,
                justified_deferral=uncertain and deliberate and not changed,
                unnecessary=not uncertain and before_ok and changed,
                wrong_face=not uncertain and changed and bool(after) and not after_ok,
                unflagged=not uncertain and not after_ok and not deferred,
                removed_turns=(sum(not any(_same_bend(a, b, label.tolerance_px) for b in _bends(after))
                                   for a in _bends(before))
                               if label.classification == "genuine_return" and before_ok else 0))


def _summary(rows):
    problems = [r for r in rows if r["problem"]]
    inspected = [r for r in problems if r["inspected"]]
    available = [r for r in problems if r["available"]]

    def ratio(count, total):
        return dict(count=count, total=total, fraction=count / total if total else None)

    return dict(
        stretches=len(rows), problems=len(problems), missed_audits=sum(not r["audited"] for r in problems),
        inspection=ratio(len(inspected), len(problems)), availability=ratio(len(available), len(problems)),
        among_inspected=ratio(sum(r["available"] for r in inspected), len(inspected)),
        no_option_after_inspection=sum(not r["available"] for r in inspected),
        lost_before_menu=sum(bool(r["pre_menu_losses"]) and not r["available"] for r in problems),
        initial=sum(r["initial"] for r in available), follow_up_gain=sum(not r["initial"] for r in available),
        follow_up_loss=sum(r["initial"] and not r["latest_available"] for r in available),
        correct_choices=sum(r["chosen"] for r in available),
        wrong_choices=sum((r["selected"] or r["kept"]) and not r["chosen"] for r in available),
        deferred_choices=sum(not (r["selected"] or r["kept"]) and r["deliberate_deferral"] for r in available),
        validated=sum(r["passed"] for r in available), displayed=sum(r["delivered"] for r in available),
        **{k: sum(r[k] for r in rows) for k in
           ("unresolved", "deliberate_deferral", "justified_deferral", "wrong_face", "removed_turns",
            "unflagged", "unnecessary")},
    )


def score_stretches(pairs, cases, labels):
    """Labels are supplied only to the scorer, independently of draft whole-ring references."""
    inputs = {case["case_id"]: case for case in cases}
    by_case = defaultdict(list)
    seen = set()
    for label in Labels.model_validate(labels).stretches:
        case = inputs.get(label.case_id)
        if (not case or case["split"] != "development" or case["source_sha256"] != label.source_sha256
                or case["boundary_policy"] != label.face):
            raise ReferenceError("stretch_source_mismatch")
        key = label.case_id, label.stretch_id
        if key in seen or any(LineString(label.scope).equals(LineString(other.scope)) for other in by_case[label.case_id]):
            raise ReferenceError("duplicate_stretch")
        seen.add(key)
        by_case[label.case_id].append(label)
    rows = []
    for pair in pairs:
        for label in by_case[pair["case_id"]]:
            for name, arm in pair["arms"].items():
                result = _assess(label, pair["arms"]["A"], arm)
                rows.append(dict(pair_id=pair["pair_id"], arm=name, job_id=pair["job_id"], tags=pair["tags"],
                                 **result))

    def summarize(items):
        return {status: {name: _summary([r for r in items if r["arm"] == name and r["status"] == status])
                         for name in sorted({r["arm"] for r in items})} for status in ("draft", "confirmed")}

    return dict(rows=rows, overall=summarize(rows),
                by_job={job: summarize([r for r in rows if r["job_id"] == job])
                        for job in sorted({r["job_id"] for r in rows})},
                by_tag={tag: summarize([r for r in rows if tag in r["tags"]])
                        for tag in sorted({t for r in rows for t in r["tags"]})})
