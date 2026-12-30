"""Offline Phase 13 scoring. Use only the supplied registered exteriors as ground truth."""
from collections import Counter, defaultdict
from math import ceil
from pathlib import Path
from statistics import fmean, median
from tempfile import mkdtemp
from types import SimpleNamespace

from ..contracts import ReferenceError
from ..outline_metrics import score_outline
from ..outline_review_scoring import _compare, _missing, _valid
from ..runner import write_json
from .metrics import stretch_metrics, uncertainty
from .phase13_capture import verified
from .phase13_plan import ARMS
from .provider import read


def points(proposal):
    return [[p["x"], p["y"]] for p in proposal["points"]]


def geometry(rings, ref):
    truth = ref["rings"]
    invalid = not _valid(rings)
    if invalid:
        rings = []
    scale = ref["mm_per_px"]
    physical_px = ref["tolerance_mm"]/scale if scale else None
    tolerances = (2., 5., physical_px) if scale else (2., 5.)
    score = score_outline(rings, truth, tolerances=tolerances)
    missing = _missing(rings, truth)
    row = dict(valid=bool(rings), invalid=invalid, failed=not rings, iou=score.iou,
               missing_component_ids=missing, missing_components=len(missing),
               excess_area_px2=score.excess_area_px2, missing_area_px2=score.missing_area_px2,
               mean_distance_px=score.mean_distance if rings else None,
               hausdorff_px=score.hausdorff if rings else None, tolerance_mm=ref["tolerance_mm"],
               hausdorff_mm=score.hausdorff * scale if rings and scale else None,
               physical_f1=score.boundary_f1[f"{physical_px:g}px"] if scale else None)
    for px in ("2px", "5px"):
        for field in ("boundary_f1", "true_turns", "false_turns", "lost_turns"):
            row[f"{field}_{px}"] = getattr(score, field)[px]
        row[f"complete_{px}"] = score.boundary_f1[px] == 1 and not (score.false_turns[px] or score.lost_turns[px])
    return row


def reference_edges(rings, truth, flags):
    """Measure warning proximity on each supplied exterior edge at both pixel tolerances."""
    for component, ring in enumerate(truth):
        for i, (a, b) in enumerate(zip(ring, ring[1:] + ring[:1])):
            if a == b:
                continue
            for px in (2, 5):
                label = SimpleNamespace(stretch_id=f"{component}-{i}", classification="reference_edge",
                                        scope=[a, b], acceptable=[[a, b]], association_px=16, tolerance_px=px)
                yield dict(stretch_metrics(rings, label, flags), px=px)


def evaluate(case, ref, pair_id, repeat, name, result):
    rings = [points(p) for p in result["proposals"]]
    row = geometry(rings, ref)
    row.update({k: case[k] for k in ("case_id", "job_id", "tags")})
    row.update({k: result[k] for k in ("status", "duration_ms", "calls", "cost_usd", "slot")})
    row.update(pair_id=pair_id, repeat=repeat, arm=name, reason=result.get("reason"),
               deferred=result["status"] in ("needs_review", "roi_too_tight", "no_outline"))
    flags = uncertainty(result, rings)
    row["flagged_edges"] = len(flags)
    row["sections"] = list(reference_edges(rings, ref["rings"], flags))
    option = result.get("measured_alternative")
    row["measured"] = geometry([points(option)], ref) if option else None
    return row


def summarize(rows):
    n = len(rows)
    valid = [r for r in rows if r["valid"]]
    calibrated = [r for r in rows if r["tolerance_mm"] is not None]
    cost = sum(r["cost_usd"] for r in rows) if all(r["cost_usd"] is not None for r in rows) else None
    durations = sorted(r["duration_ms"] for r in rows)
    out = dict(attempts=n, jobs=len({r["job_id"] for r in rows}), valid=len(valid),
               statuses=Counter(r["status"] for r in rows), calibrated_attempts=len(calibrated),
               median_ms=median(durations), p95_ms=durations[ceil(.95*n)-1],
               worst_mm=max((r["hausdorff_mm"] for r in calibrated if r["valid"]), default=None),
               worst_px=max((r["hausdorff_px"] for r in valid), default=None),
               outside_tolerance=(sum(r["failed"] or r["hausdorff_mm"] > r["tolerance_mm"] for r in calibrated)
                                  if calibrated else None),
               physical_f1=fmean(r["physical_f1"] for r in calibrated) if calibrated else None,
               estimated_usd_per_valid=cost/len(valid) if valid and cost is not None else None,
               options_offered=sum(bool(r["measured"]) for r in rows))
    for field in ("iou", "boundary_f1_2px", "boundary_f1_5px", "missing_area_px2", "excess_area_px2"):
        out[field] = fmean(r[field] for r in rows)
    for field in ("calls", "failed", "deferred", "missing_components", "complete_2px", "complete_5px",
                  "false_turns_2px", "lost_turns_2px", "false_turns_5px", "lost_turns_5px"):
        out[field] = sum(r[field] for r in rows)
    for px in (2, 5):
        sections = [s for r in rows for s in r["sections"] if s["px"] == px]
        correct = [s for s in sections if s["ok"]]
        out[f"corridor_{px}px"] = dict(total=len(sections), correct=len(correct),
                                       correct_flagged=sum(s["flagged"] for s in correct),
                                       mismatch_flagged=sum(not s["ok"] and s["flagged"] for s in sections))
    return out


def missed_targets(summary, p95_limit):
    """Only compare quantities this reference benchmark can measure."""
    missed = []
    if summary["failed"]:
        missed.append("invalid_or_missing_outline")
    if summary["missing_components"]:
        missed.append("missing_components")
    for key, minimum in (("iou", .99), ("boundary_f1_5px", .95), ("boundary_f1_2px", .85)):
        if summary[key] < minimum:
            missed.append(key)
    if summary["outside_tolerance"]:
        missed.append("physical_tolerance")
    if summary["median_ms"] > 25000:
        missed.append("median_ms")
    if p95_limit is not None and summary["p95_ms"] > p95_limit:
        missed.append("p95_ms")
    if summary["estimated_usd_per_valid"] is None or summary["estimated_usd_per_valid"] > .08:
        missed.append("cost_unknown_or_exceeded")
    return missed


def cohort_report(pairs, live_checks, limit):
    rows = [r for pair in pairs.values() for r in pair.values()]
    overall = {name: summarize([pair[name] for pair in pairs.values()]) for name in ARMS}
    regressions = []
    comparisons = {a+"-"+b: _compare(pairs, a, b, regressions, include_assessments=False)
                   for a, b in ("BA", "CA", "CB")}
    checks = summarize(live_checks) if live_checks else None
    targets = {name: missed_targets(summary, limit) for name, summary in overall.items()}
    if checks:
        targets["B_service_check"] = missed_targets(checks, limit)
    jobs = {job: {a: summarize([r for r in rows if r["job_id"] == job and r["arm"] == a]) for a in ARMS}
            for job in sorted({r["job_id"] for r in rows})}
    return dict(overall=overall, by_job=jobs, comparisons=comparisons, regressions=regressions,
                missed_targets=targets, hybrid_service_checks=checks, rows=rows, check_rows=live_checks)


def score(directory):
    protocol, results = verified(directory)
    refs = read(directory / "references.json")
    pairs, checks = defaultdict(dict), defaultdict(list)
    for n, block in enumerate(protocol["blocks"]):
        case = protocol["cases"][block["index"]]
        ref = refs[case["case_id"]]
        if not ref["approved"] or not ref["rings"] or not _valid(ref["rings"]):
            raise ReferenceError("missing_or_invalid_reference")
        key = f"pair-{n}"
        pairs[case["cohort"]][key] = {
            a: evaluate(case, ref, key, block["repeat"], a, results[key][a])
            for a in ARMS}
    for i, case in enumerate(protocol["cases"]):
        if case["check_hybrid"]:
            key = f"check-{i}"
            checks[case["cohort"]].append(evaluate(case, refs[case["case_id"]], key, None, "B", results[key]["B"]))
    cohorts = {c: cohort_report(data, checks[c], protocol["max_p95_ms"]) for c, data in pairs.items()}
    # Count A's dispatch once. B's cost and wait in a paired task model deployment
    # with that prompt. The independent B calls are additional actual dispatches.
    paid = [r for arms in results.values() for r in arms.values() if r["calls"]]
    spend = sum(r["cost_usd"] for r in paid) if all(r["cost_usd"] is not None for r in paid) else None
    report = dict(run_id=protocol["run_id"], arms=ARMS, generations=len(paid), estimated_usd=spend,
                  hybrid_paired_timing="A provider time plus B local time", max_p95_ms=protocol["max_p95_ms"],
                  cohorts=cohorts, default="v8")
    target = Path(mkdtemp(prefix="score-", dir=directory)) / "report.json"
    write_json(target, report)
    return dict(report=str(target), generations=len(paid), estimated_usd=spend,
                missed_targets={c: r["missed_targets"] for c, r in cohorts.items()})
