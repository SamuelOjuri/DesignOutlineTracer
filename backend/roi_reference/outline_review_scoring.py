"""Offline, paired assessment of frozen outline captures. No provider or renderer imports."""
from collections import Counter, defaultdict
from hashlib import sha256
from math import ceil, isfinite
from random import Random
from statistics import fmean, median
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely.geometry import MultiPolygon, Polygon

from .contracts import ReferenceError
from .outline_metrics import score_outline


class Assessment(BaseModel):
    """Independent assessor's findings on the proposal and the completed task."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    pair_id: str
    arm: Literal["A", "B", "C", "D"]
    designer: str = Field(min_length=1, pattern=r"\S")
    elapsed_ms: float = Field(gt=0)
    editing_ms: float = Field(ge=0)
    waiting_ms: float = Field(ge=0)
    confirmed_correct: bool
    manual_rebuild: bool
    wrong_faces: int = Field(ge=0)
    unflagged_material_errors: int = Field(ge=0)
    silent_lost_returns: int = Field(ge=0)
    section_inspected: bool | None = None
    path_available: bool | None = None
    path_selected: bool | None = None
    validation_accepted: bool | None = None

    @model_validator(mode="after")
    def check_time(self):
        # Designers can inspect the original while review is still running.
        if max(self.editing_ms, self.waiting_ms) > self.elapsed_ms:
            raise ValueError("invalid_assessment_time")
        return self


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    max_mean_cost_usd: float | None = Field(default=None, gt=0)
    max_p95_ms: float | None = Field(default=None, gt=0)
    engineering_passed: bool = False


def _check_pairs(pairs):
    if not pairs or len({p["pair_id"] for p in pairs}) != len(pairs):
        raise ReferenceError("empty_or_duplicate_pairs")
    jobs = {}
    for p in pairs:
        allowed = ["ABC", "ABCD"]
        if p["mode"] == "scripted" and p["split"] == "development":
            allowed.extend(["ABCT", "ABCDT"])
        if "".join(sorted(p["arms"])) not in allowed or p["arms"].keys() != pairs[0]["arms"].keys():
            raise ReferenceError("incomplete_pair")
        if jobs.setdefault(p["case_id"], p["job_id"]) != p["job_id"]:
            raise ReferenceError("inconsistent_job")
        if any(p[key] != pairs[0][key] for key in ("split", "mode")):
            raise ReferenceError("mixed_review_cohorts")


def study_schedule(pairs: list[dict], designers: list[str], *, seed: int) -> dict:
    """Shuffle jobs, rotate policies across designers, then hide the assignment key.

    With at least as many designers as arms each repeat goes to distinct people.
    With fewer, the same designer may see the same drawing more than once.
    """
    _check_pairs(pairs)
    if not designers or any(not d.strip() for d in designers) or len(set(designers)) != len(designers):
        raise ReferenceError("invalid_study_designers")
    rng = Random(seed)
    people = rng.sample(designers, len(designers))
    methods = rng.sample("ABC", 3)
    tasks, key, blanks = [], [], []
    order = Counter()
    shuffled = rng.sample(pairs, len(pairs))
    for offset, name in enumerate([*methods, "D"]):
        for i, pair in enumerate(shuffled):
            if name not in pair["arms"]:
                continue
            designer = people[(i + offset) % len(people)]
            arm = pair["arms"][name]
            identity = f"{seed}/{pair['pair_id']}/{name}/{designer}"
            task_id = sha256(identity.encode()).hexdigest()[:20]
            assignment = dict(task_id=task_id, designer=designer)
            key.append(dict(**assignment, pair_id=pair["pair_id"], arm=name))
            issues = [{k: issue[k] for k in ("proposal_id", "start_edge", "end_edge", "decision", "explanation")}
                      for issue in arm.get("issues", [])]
            tasks.append(dict(**assignment, case_id=pair["case_id"], duration_ms=arm["duration_ms"],
                              original_rings=pair["arms"]["A"]["rings"], rings=arm["rings"],
                              proposal_ids=arm.get("proposal_ids", []), warnings=arm.get("warnings", []),
                              issues=issues, omitted_sections=arm.get("omitted_sections", []),
                              inferred_edges=arm.get("inferred_edges", [])))
    rng.shuffle(tasks)
    for task in tasks:
        order[task["designer"]] += 1
        task["order"] = order[task["designer"]]
        blank = dict.fromkeys(k for k in Assessment.model_fields if k not in ("pair_id", "arm", "designer"))
        blanks.append(dict(task_id=task["task_id"], designer=task["designer"], **blank))
    return {"tasks": tasks, "key": key, "assessments": blanks}


def unblind(schedule: dict, completed: list[dict]) -> list[dict]:
    """Only the coordinator needs the task key. Partial returns remain unassessed."""
    keys = {r["task_id"]: r for r in schedule["key"]}
    if len(keys) != len(schedule["key"]):
        raise ReferenceError("duplicate_study_key")
    output = []
    for record in completed:
        item = dict(record)
        key = keys.pop(item.pop("task_id", None), None)
        if (key is None or item.get("designer") != key["designer"] or "arm" in item or "pair_id" in item):
            raise ReferenceError("unknown_or_duplicate_study_task")
        output.append(Assessment(**item, pair_id=key["pair_id"], arm=key["arm"]).model_dump())
    return output


def _valid(rings):
    return (all(len(ring) >= 3 and all(isfinite(x) and isfinite(y) for x, y in ring) for ring in rings)
            and MultiPolygon([Polygon(ring) for ring in rings]).is_valid)


def _missing(predicted, reference):
    # Strict majority IoU gives one-to-one matches for disjoint components.
    # Preserve the reference indices to catch losing roof X while recovering Y.
    guesses = [Polygon(ring) for ring in predicted]
    return [i for i, truth in enumerate(map(Polygon, reference))
            if not any(3 * truth.intersection(g).area > truth.area + g.area for g in guesses)]


def _menu_counts(arm):
    records = arm.get("review_trace")
    if records is None:
        return None  # Phase 6 captured menu totals, without stage counters.
    counts = Counter(dict.fromkeys(("views", "skipped", "empty", "initial_paths", "additional_paths",
                                    "snap_display_limited", "menu_limited", "tried", "accepted", "lost_in_batch"), 0))
    groups = {k: Counter() for k in ("first_blocker", "reasons", "limits", "graph", "losses", "kinds")}
    seen = set()
    for index, view in enumerate(records):
        if view["skipped"]:
            counts["skipped"] += 1
            continue
        counts["views"] += 1
        counts["snap_display_limited"] += int(view["snap_display_limited"])
        counts["menu_limited"] += int(bool(view.get("filtered_candidates") or view["losses"].get("menu_limit")))
        for field in ("reasons", "limits", "graph", "losses"):
            groups[field].update(view[field])
        candidates = [p for p in view["candidates"] if not p["original"] and not p["rejection"]]
        if not candidates:
            counts["empty"] += 1
            groups["first_blocker"][view.get("blocking_reason") or "unknown"] += 1
        initial = view.get("initial", index < arm["diagnostics"].get("initial_views", 0))
        for candidate in candidates:
            key = (view["proposal_id"], tuple(map(tuple, candidate["points"])))
            if key not in seen:
                counts["initial_paths" if initial else "additional_paths"] += 1
                seen.add(key)
            groups["kinds"][candidate["kind"]] += 1
            isolation = candidate.get("isolation")
            if isolation:
                counts["tried"] += 1
                counts["accepted"] += int(isolation["accepted"])
                decision = view.get("decision_result") or {}
                if (isolation["accepted"] and decision.get("candidate_id") == candidate["candidate_id"]
                        and decision["validation_failure"]):
                    counts["lost_in_batch"] += 1
    return dict(counts=counts, **groups)


def _aggregate_menus(rows):
    if any(r["menus"] is None for r in rows):
        return None
    totals = defaultdict(Counter)
    for row in rows:
        for key, counts in row["menus"].items():
            totals[key].update(counts)
    return {k: dict(v) for k, v in totals.items()}


def _score_arm(pair, name, ref, assessment):
    arm = pair["arms"][name]
    rings, truth = arm["rings"], ref["rings"]
    invalid = not _valid(rings)
    if invalid:
        rings = []  # Never repair a broken prediction into a successful match.
    scale, tolerance = ref.get("mm_per_px"), ref.get("tolerance_mm")
    if any(v is not None and (type(v) not in (float, int) or v <= 0 or not isfinite(v))
           for v in (scale, tolerance)):
        raise ReferenceError("invalid_physical_units")
    physical = (tolerance / scale,) if scale and tolerance else ()
    score = score_outline(rings, truth, tolerances=(2., 5., *physical))
    missing = _missing(rings, truth)
    row = {k: pair[k] for k in ("pair_id", "case_id", "job_id", "tags")}
    row.update({k: arm[k] for k in ("status", "reason_code", "deferred", "calls", "cost_usd",
                                   "duration_ms", "diagnostics")})
    row.update(arm=name, menus=_menu_counts(arm), failed=not rings or arm["status"] == "failed", invalid=invalid,
               review_ms=arm["duration_ms"] - pair["arms"]["A"]["duration_ms"],
               missing_component_ids=missing, missing_components=len(missing), iou=score.iou,
               excess_area_px2=score.excess_area_px2, missing_area_px2=score.missing_area_px2,
               mean_distance_px=score.mean_distance if rings else None,
               hausdorff_px=score.hausdorff if rings else None,
               hausdorff_mm=score.hausdorff * scale if scale and rings else None, tolerance_mm=tolerance,
               physical_f1=score.boundary_f1[f"{physical[0]:g}px"] if physical else None)
    for metric in ("boundary_f1", "true_turns", "false_turns", "lost_turns"):
        for t in ("2px", "5px"):
            row[f"{metric}_{t}"] = getattr(score, metric)[t]
    if assessment:
        row.update(assessment.model_dump())
    return row


def _summarize(rows):
    measured = [r for r in rows if "confirmed_correct" in r]
    unresolved = sum(not r["confirmed_correct"] for r in measured)
    cost = [r["cost_usd"] for r in rows]
    known = all(c is not None for c in cost)
    n = len(rows)
    result = dict(n=n, jobs=len({r["job_id"] for r in rows}), assessed=len(measured), menus=_aggregate_menus(rows),
                  designers=len({r["designer"] for r in measured}),
                  unresolved=unresolved, unassessed=n-len(measured),
                  statuses=dict(Counter(r["status"] for r in rows)),
                  cost_usd=sum(cost) if known else None, mean_cost_usd=fmean(cost) if known else None,
                  p95_ms=sorted(r["duration_ms"] for r in rows)[ceil(.95 * n)-1],
                  median_review_ms=median(r["review_ms"] for r in rows))
    result["diagnostics"] = {
        key: sum(r["diagnostics"].get(key, 0) for r in rows)
        for key in ("inspected_sections", "candidates", "selected", "validated", "deferrals",
                    "tool_actions", "initial_views", "additional_views", "rejected_candidates", "truncated_views")
    }
    for key in ("calls", "deferred", "failed", "invalid", "missing_components", "true_turns_2px",
                "false_turns_2px", "lost_turns_2px", "true_turns_5px", "false_turns_5px", "lost_turns_5px"):
        result[key] = sum(r[key] for r in rows)
    for key in ("iou", "boundary_f1_2px", "boundary_f1_5px", "missing_area_px2", "excess_area_px2",
                "mean_distance_px", "hausdorff_px", "hausdorff_mm", "physical_f1"):
        values = [r[key] for r in rows if r[key] is not None]
        result[key] = fmean(values) if values else None
    for key in ("manual_rebuild", "wrong_faces", "unflagged_material_errors", "silent_lost_returns"):
        result[key] = sum(r[key] for r in measured) if measured else None
    for key in ("section_inspected", "path_available", "path_selected", "validation_accepted"):
        values = [r[key] for r in measured if r[key] is not None]
        result[key] = {"yes": sum(values), "assessed": len(values)}
    for key in ("elapsed_ms", "editing_ms", "waiting_ms"):
        # No successful-only median when one task was abandoned or not measured.
        result[f"median_{key}"] = median(r[key] for r in rows) if len(measured) == n and not unresolved else None
    return result


def _by_arm(rows):
    return {arm: _summarize([r for r in rows if r["arm"] == arm]) for arm in sorted({r["arm"] for r in rows})}


def _interval(values):
    """Percentile interval resampling whole jobs with replacement, never individual runs."""
    if len(values) < 2 or None in values:
        return None
    if min(values) == max(values):
        return [values[0], values[0]]
    rng = Random(123)
    sample = sorted(median(rng.choices(values, k=len(values))) for _ in range(2000))
    return [sample[49], sample[1949]]


def _compare(by_pair, candidate, baseline, regressions, *, include_assessments=True):
    grouped = defaultdict(list)
    for arms in by_pair.values():
        if baseline not in arms:
            continue
        current, previous = arms[candidate], arms[baseline]
        grouped[current["job_id"]].append((current, previous))
        worse = [key for key in ("failed", "invalid", "lost_turns_2px", "false_turns_2px",
                                 "wrong_faces", "unflagged_material_errors", "silent_lost_returns")
                 if key in current and key in previous and current[key] > previous[key]]
        if set(current["missing_component_ids"]) - set(previous["missing_component_ids"]):
            worse.append("missing_components")
        if current["iou"] < previous["iou"]:
            worse.append("iou")
        if worse:
            regressions.append(dict(pair_id=current["pair_id"], case_id=current["case_id"],
                                    arm=candidate, versus=baseline, metrics=worse))
    fields = ("iou", "boundary_f1_2px", "boundary_f1_5px", "false_turns_2px", "lost_turns_2px",
              "missing_components", "calls", "duration_ms", "cost_usd")
    if include_assessments:
        fields += ("manual_rebuild", "wrong_faces", "unflagged_material_errors", "silent_lost_returns")
    else:
        fields += ("false_turns_5px", "lost_turns_5px", "missing_area_px2", "excess_area_px2")
    deltas = {}
    for job, comparisons in grouped.items():
        delta = {}
        for key in fields:
            diffs = [a[key] - b[key] for a, b in comparisons if a.get(key) is not None and b.get(key) is not None]
            delta[key] = fmean(diffs) if len(diffs) == len(comparisons) else None
        if include_assessments:
            confirmed = all(a.get("confirmed_correct") and b.get("confirmed_correct") for a, b in comparisons)
            if confirmed:
                elapsed = median(a["elapsed_ms"] for a, b in comparisons)
                base = median(b["elapsed_ms"] for a, b in comparisons)
            delta["elapsed_saving_pct"] = 100 * (base - elapsed) / base if confirmed else None
        deltas[job] = delta
    values = {key: [delta[key] for delta in deltas.values()] for key in next(iter(deltas.values()))}
    return {"by_job": deltas,
            "median": {k: median(v) if None not in v else None for k, v in values.items()},
            "interval_95": {k: _interval(v) for k, v in values.items()}}


def _gates(pairs, references, rows, overall, comparisons, regressions, limits):
    blockers = []
    if not limits.engineering_passed:
        blockers.append("engineering_unconfirmed")
    if pairs[0]["split"] != "held_out" or pairs[0]["mode"] != "live":
        blockers.append("requires_live_held_out")
    if any(set(p["tags"]) & {"cohort:marked", "cohort:existing_scheme"} for p in pairs):
        blockers.append("separate_nonblind_cohort")
    if overall["C"]["jobs"] < 2 or min(Counter(p["case_id"] for p in pairs).values()) < 2:
        blockers.append("insufficient_independent_jobs_or_repeats")
    if any(references[p["case_id"]]["approved"] is not True for p in pairs):
        blockers.append("reference_unapproved")
    if any(overall[k]["unresolved"] or overall[k]["unassessed"] for k in "ABC"):
        blockers.append("unconfirmed_outcomes")
    if any(overall[k]["designers"] < 2 for k in "ABC"):
        blockers.append("insufficient_designers_per_arm")
    if any(r["arm"] == "C" and r["versus"] in ("A", "B") and
           set(r["metrics"]) & {"missing_components", "silent_lost_returns", "unflagged_material_errors"}
           for r in regressions):
        blockers.append("material_regression")
    if any(r["arm"] == "C" and (r["physical_f1"] is None or r["hausdorff_mm"] is None or
                               r["hausdorff_mm"] > r["tolerance_mm"]) for r in rows):
        blockers.append("physical_limit_unknown_or_exceeded")
    c = overall["C"]
    if not limits.max_p95_ms or c["p95_ms"] > limits.max_p95_ms:
        blockers.append("latency_limit_unknown_or_exceeded")
    if not limits.max_mean_cost_usd or c["mean_cost_usd"] is None or c["mean_cost_usd"] > limits.max_mean_cost_usd:
        blockers.append("cost_limit_unknown_or_exceeded")
    for baseline, target in (("A", 15), ("B", 5)):
        comparison = comparisons[f"C-{baseline}"]
        saving = comparison["median"]["elapsed_saving_pct"]
        interval = comparison["interval_95"]["elapsed_saving_pct"]
        if saving is None or saving < target or not interval or interval[0] <= 0:
            blockers.append(f"time_target_unproven_vs_{baseline}")
        if c["manual_rebuild"] is not None and overall[baseline]["manual_rebuild"] is not None and (
                c["manual_rebuild"] > overall[baseline]["manual_rebuild"]):
            blockers.append(f"more_rebuilds_vs_{baseline}")
    return {"eligible_for_pilot_review": not blockers, "blockers": blockers, "limits": limits.model_dump()}


def score_pairs(pairs: list[dict], references: dict[str, dict], *, assessments=None, limits=None) -> dict:
    """Join blinded findings to captured geometry. Missing assessments never imply success."""
    _check_pairs(pairs)
    limits = Limits.model_validate(limits or {})
    measured = {}
    for record in assessments or []:
        item = Assessment.model_validate(record)
        key = (item.pair_id, item.arm)
        if key in measured:
            raise ReferenceError("duplicate_assessment")
        measured[key] = item
    rows, by_pair = [], {}
    jobs, tags = defaultdict(list), defaultdict(list)
    for pair in pairs:
        ref = references.get(pair["case_id"])
        if not ref or not ref["rings"] or not _valid(ref["rings"]):
            raise ReferenceError("missing_or_invalid_reference")
        arms = by_pair[pair["pair_id"]] = {}
        for arm in sorted(pair["arms"]):
            assessment = measured.pop((pair["pair_id"], arm), None)
            row = arms[arm] = _score_arm(pair, arm, ref, assessment)
            rows.append(row)
            jobs[pair["job_id"]].append(row)
            for tag in set(pair["tags"]):
                tags[tag].append(row)
    if measured:
        raise ReferenceError("unknown_assessment")
    overall = _by_arm(rows)
    regressions = []
    comparisons = {f"{a}-{b}": _compare(by_pair, a, b, regressions)
                   for a, b in ("BA", "CA", "CB", "CD", "TC") if a in overall and b in overall}
    gates = _gates(pairs, references, rows, overall, comparisons, regressions, limits)
    return dict(overall=overall, by_job={job: _by_arm(data) for job, data in jobs.items()},
                by_tag={tag: _by_arm(data) for tag, data in sorted(tags.items())}, comparisons=comparisons,
                regressions=regressions, gates=gates, rows=rows)
