"""Phase 12 offline Development regression. No live mode, credentials or provider retries."""
import argparse
import asyncio
from collections import defaultdict
from math import dist
from pathlib import Path
from statistics import fmean
from tempfile import mkdtemp

from backend.app import outline_geometry as geometry
from backend.app.outline_models import MeasuredAlternative
from backend.app.outline_verification import _safe
from backend.app.service import digest

from ..outline_metrics import score_outline
from ..outline_review_scoring import _missing, _valid
from ..outline_review_validation import reviewed_development_references
from .metrics import stretch_metrics, uncertainty, unmatched
from .provider import read, write
from .regression_replay import PHASE8, SINGLE, points, replay_all
from .score import history, sections
from .source import REGIONS, ROOT


# The earlier batches have v8 results but no frozen v9 arm. Replayed with
# the unmodified v9 fitter at 0e4e7f7a, in replay_all order, rounded to 1e-5 px.
# Keep that regression check separate from the comparison with production v8.
HISTORICAL_V9 = {
    "251004-terrace": "2c15cec88c74f6391e92f44bba88f631e9eebd7bbfd211a93a456cbebcb55de1",
    "tp17221-roof": "5f4a289d06bc5f6dba8ce280271349cc5820300b487800ac9f17875291c03453",
    "tp17202-north": "bab83b9445827b6b565b9db7075a2c125646fae4e13050be4db8ac9627c61f9d",
    "tp17202-south": "b4d67cd52b145c467ea1f78205292828c5502d509b124925b9344c9250b5e9ec",
}


def historical_fingerprints(rows):
    cases = defaultdict(list)
    for row in rows:
        if row["batch"] in (PHASE8, SINGLE) or row["arm"] == "v8" or "failure" in row:
            continue
        rings = [[[round(x, 5), round(y, 5)] for x, y in points(p)] for p in row["result"]["proposals"]]
        cases[row["case_id"]].append([row["batch"], row["attempt"], rings])
    return {cid: digest(items) for cid, items in cases.items()}


def complete(score, px):
    key = f"{px}px"
    return score["boundary_f1"][key] == 1 and not (score["lost_turns"][key] or score["false_turns"][key])


def regressions(current, baseline):
    """A better average cannot compensate for losing a previously matched corner or section."""
    errors = []
    if current["iou"] + 1e-9 < baseline["iou"]:
        errors.append("iou")
    for px in ("2px", "5px"):
        if current["boundary_f1"][px] + 1e-9 < baseline["boundary_f1"][px]:
            errors.append(f"boundary_f1_{px}")
        if any(p not in baseline["lost_corners"][px] for p in current["lost_corners"][px]):
            errors.append(f"lost_turns_{px}")
        if current["false_turns"][px] > baseline["false_turns"][px]:
            errors.append(f"false_turns_{px}")
        for name, section in baseline["sections"][px].items():
            if section["ok"] and not current["sections"][px][name]["ok"]:
                errors.append(f"{name}_{px}")
    return errors


def measure(rings, reference, labels, flags=()):
    score = score_outline(rings, reference).as_dict()
    score["sections"] = {}
    score["lost_corners"] = {}
    for px in (2, 5):
        score["lost_corners"][f"{px}px"] = unmatched(rings, reference, px)["lost"]
        scores = [stretch_metrics(rings, s, flags) for s in labels if s.tolerance_px == px]
        score["sections"][f"{px}px"] = {s["name"]: dict(ok=s["ok"], flagged=s["flagged"]) for s in scores}
    return score


def check_joins(cid, proposal, reference):
    # V2 and V3 are the signed ends of these abutments. Require a marker at the
    # actual disputed turn, not just a neighbouring edge inside the 16 px corridor.
    required = {
        "tp17202-north": [(2, "dimension_projection_limit", "continuation")],
        "tp17202-south": [(1, "dimension_face_conflict", "construction"),
                          (2, "dimension_continuation_unresolved", "continuation")],
    }
    ring = points(proposal)
    errors = []
    for vertex, code, category in required.get(cid, []):
        if not any(c["source"] == "dimension" and c["code"] == code and c["category"] == category
                   and "vertex" in c and dist(ring[c["vertex"]], reference[vertex]) <= 16
                   and proposal["edges"][c["edge"]]["ambiguous"] and c["reason"].strip() and c["action"].strip()
                   for c in proposal["checks"]):
            errors.append(f"missing_local_{code}")
    return errors


def assess(row, bounds, reference, labels, choices):
    result, cid = row["result"], row["case_id"]
    proposals = result["proposals"]
    rings = [points(p) for p in proposals]
    errors = []
    report = dict(original=None, measured=None, chosen=None, errors=errors)
    if (len(rings) != len(reference) or not _valid(rings) or _missing(rings, reference)
            or not geometry._disjoint(rings)):
        errors.append("invalid_or_missing_component")
        return report
    proposal, = proposals
    ring, = rings
    cleaned = points(proposal, "proposed_points")
    radius = 5*geometry._max_shift(bounds)
    if not _safe(ring, cleaned, bounds, radius):
        errors.append("unsafe_fitted_ring")
    score = measure(rings, reference, labels, uncertainty(result, rings))
    report["original"] = dict(rings=rings, score=score, status=result["status"])
    if row["arm"] == "v8":
        if row["baseline"] != rings or "checks" in proposal or "measured_alternative" in result:
            errors.append("v8_drift")
        return report

    baseline = row["baseline"]
    if baseline != rings:
        previous = measure(baseline, reference, labels)
        losses = regressions(score, previous)
        if row["batch"] in (PHASE8, SINGLE):
            errors.extend(losses)
        else:
            report["v8_comparison"] = dict(score=previous, lower_metrics=losses)
    if proposal.get("checks") is None or proposal["checks"] and result["status"] != "needs_review":
        errors.append("missing_review")
    else:
        errors.extend(check_joins(cid, proposal, reference[0]))
    if cid == "251004-terrace" and (row["batch"] != "archive" or row["attempt"].startswith("2026-12")):
        if len(ring) != 6 or not all(complete(score, px) for px in (2, 5)):
            errors.append("terrace_geometry")
    if cid == "tp17221-roof" and row["batch"] in (PHASE8, SINGLE):
        if len(ring) != 12 or not all(score["sections"]["5px"][s]["ok"]
                                      for s in ("west-return", "east-to-south-return")):
            errors.append("lost_return")
    option = result.get("measured_alternative")
    if cid == "tp17202-south":
        if result["status"] != "needs_review" or len(ring) != 8:
            errors.append("silent_south_change")
        if not option and row["batch"] != "archive":
            errors.append("missing_south_option")
    if option:
        MeasuredAlternative.model_validate(option)
        candidate = points(option)
        if (cid != "tp17202-south" or result["status"] != "needs_review"
                or not all(_safe(candidate, original, bounds, radius) for original in (cleaned, ring))
                or geometry._contacts_roi(candidate, bounds)):
            errors.append("unsafe_measured_option")
        alternative = score_outline([candidate], reference).as_dict()
        report["measured"] = dict(rings=[candidate], score=alternative)
        if (not any(p["edge"] == option["wall_edge"] and abs(p["length_px"]-33.15) <= .01
                    for p in option["projections"]) or alternative["iou"] < .99
                or not all(complete(alternative, px) for px in (2, 5))):
            errors.append("south_option_geometry")

    # Bind any explicit choice to this attempt and to the exact pair of geometries.
    key = digest([row["batch"], cid, row["attempt"], row["arm"], rings, option])
    report["choice_id"] = key
    if key in choices:
        selected = choices.pop(key)
        if selected not in ("original", "measured") or report[selected] is None:
            raise ValueError("unavailable_choice")
        report["chosen"] = dict(selection=selected, **report[selected])
    return report


def score_replay(replay, choices):
    """Only open approved exteriors and section labels after the last proposal is frozen."""
    protocol = read(ROOT / SINGLE / "protocol.json")
    references = reviewed_development_references([r.metadata() for r in REGIONS])
    labels, hashes = sections(references)
    if any(sum(label.tolerance_px == px for label in labels) != 8 for px in (2, 5)):
        raise ValueError("missing_section_labels")
    prior = history(protocol)
    attempts, groups = [], defaultdict(list)
    choices = dict(choices)
    fingerprints = historical_fingerprints(replay["rows"])
    errors = [dict(case_id=cid, errors=["historical_v9_geometry_changed"])
              for cid, expected in HISTORICAL_V9.items() if fingerprints.get(cid) != expected]
    for row in replay["rows"]:
        cid, batch, arm = row["case_id"], row["batch"], row["arm"]
        identity = {k: row[k] for k in ("batch", "case_id", "attempt", "arm")}
        if "failure" in row:
            attempts.append(dict(identity, failure=row["failure"]))
            groups[f"{batch}/{arm}"].append(dict(original=None, measured=None, chosen=None))
            continue
        if batch == "review":
            row = dict(row, baseline=prior[cid, row["attempt"]]["prior v8"]["rings"])
        attempt = assess(row, replay["bounds"][cid], references[cid]["rings"],
                         [s for s in labels if s.case_id == cid], choices)
        if attempt["errors"]:
            errors.append(dict(identity, errors=attempt["errors"]))
        attempts.append(dict(identity, **attempt))
        groups[f"{batch}/{arm}"].append(attempt)
    if choices:
        raise ValueError("stale_or_unknown_choice")
    summary = {}
    for name, group in groups.items():
        scores = [a["original"]["score"] for a in group if a["original"]]
        summary[name] = dict(attempts=len(group), valid=len(scores),
                             mean_iou=fmean(s["iou"] for s in scores) if scores else None,
                             mean_f1_5px=fmean(s["boundary_f1"]["5px"] for s in scores) if scores else None,
                             mean_f1_2px=fmean(s["boundary_f1"]["2px"] for s in scores) if scores else None,
                             complete_5px=sum(complete(s, 5) for s in scores),
                             complete_2px=sum(complete(s, 2) for s in scores),
                             offered=sum(bool(a["measured"]) for a in group),
                             selected=sum(bool(a["chosen"]) and a["chosen"]["selection"] == "measured" for a in group))
    return dict(summary=summary, errors=errors, attempts=attempts, section_hashes=hashes,
                historical_v9=fingerprints,
                archive_failures=replay["archive_failures"], unscored=replay["unscored"], live_calls=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--choices", type=Path, help="Optional JSON object mapping choice_id to original or measured")
    args = parser.parse_args()
    frozen = asyncio.run(replay_all())
    directory = Path(mkdtemp(prefix="regression-", dir=ROOT))
    print(directory, flush=True)
    write(directory / "replay.json", frozen)
    report = score_replay(frozen, read(args.choices) if args.choices else {})
    write(directory / "report.json", report)
    for group, summary in report["summary"].items():
        print(group, summary)
    print("Legacy failures retained", report["archive_failures"])
    for row in report["attempts"]:
        if losses := row.get("v8_comparison", {}).get("lower_metrics"):
            print("Below v8 on historical reply", row["case_id"], row["batch"], row["attempt"], losses)
    for row in report["errors"]:
        print(row)
    if report["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
