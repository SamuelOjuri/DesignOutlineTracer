"""Offline regression for historical replies predating the current first-pass prompt.

This is a geometry test. Reparse the original text, verify its saved crop and
fit with v8. Never present an old reply as an answer to a different prompt.
The fixed review uses the installed application's controller and real PDF.js
windows. Load the approved exteriors and stretch labels only for scoring.
"""
import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
from tempfile import mkdtemp

from .contracts import ReferenceError
from .outline_metrics import score_outline
from .outline_review_benchmark import RUNS, _development
from .outline_review_capture import replay_archive
from .outline_review_stretches import Labels, _extract, _matches, score_stretches
from .outline_review_validation import reviewed_development_references
from .runner import read_bounded_json, write_json


def score(report, case, files):
    ref = reviewed_development_references([case])[case["case_id"]]
    if len(ref["rings"]) != 1:
        raise ReferenceError("archive_requires_labelled_exterior")
    report["reference"] = ref
    pairs = []
    for row in report["rows"]:
        if "failure" in row:
            continue
        for arm in (row["A"], row["B"]):
            arm["metrics"] = score_outline(arm["rings"], ref["rings"]).as_dict()
        pairs.append(dict(pair_id=row["capture"], case_id=case["case_id"], job_id=case["job_id"],
                          tags=case["tags"], arms={"A": row["A"], "B": row["B"]}))
    report["stretches"] = {}
    for file in files:
        labels = Labels.model_validate(read_bounded_json(file))
        labels.stretches = [s for s in labels.stretches if s.case_id == case["case_id"]]
        if len({s.tolerance_px for s in labels.stretches}) != 1:
            raise ReferenceError("archive_requires_one_tolerance_per_file")
        for label in labels.stretches:
            target = _extract(ref["rings"][0], label.scope)
            if (label.status != "confirmed" or not label.acceptable
                    or not all(_matches(target, p, 1e-5) for p in label.acceptable)):
                raise ReferenceError("archive_label_mismatch")
        key = f"{labels.stretches[0].tolerance_px:g}px"
        if key in report["stretches"]:
            raise ReferenceError("duplicate_archive_tolerance")
        scored = score_stretches(pairs, [case], labels.model_dump())
        report["stretches"][key] = dict(labels_sha256=sha256(file.read_bytes()).hexdigest(),
                                        summary=scored["overall"]["confirmed"], rows=scored["rows"])


def compare(report, baseline):
    """Only count a gain from an empty control menu on an identical input."""
    for field in ("case_id", "input_sha256", "page_sha256", "request_sha256", "render_version", "reference"):
        if report[field] != baseline[field]:
            raise ReferenceError("archive_input_mismatch")
    if len(report["rows"]) != len(baseline["rows"]):
        raise ReferenceError("archive_set_mismatch")
    for row, old in zip(report["rows"], baseline["rows"]):
        if any(row.get(k) != old.get(k) for k in ("capture", "metadata_sha256", "reply_sha256", "failure", "base")):
            raise ReferenceError("archive_first_pass_mismatch")
        if "failure" not in old and any(not p["original"] and not p["rejection"]
                                        for v in old["B"]["menus"] for p in v["paths"]):
            raise ReferenceError("archive_control_already_offered_options")
    gains = {}
    for key, result in report["stretches"].items():
        if result["labels_sha256"] != baseline["stretches"][key]["labels_sha256"]:
            raise ReferenceError("archive_label_mismatch")
        gains[key] = [(r["pair_id"], r["stretch_id"]) for r in result["rows"]
                      if r["arm"] == "B" and r["problem"] and r["initial"] and r["delivered"]]
    return gains


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--date", required=True)
    parser.add_argument("--stretches", type=Path, action="append", required=True)
    parser.add_argument("--baseline", type=Path, help="Private control directory with no selectable alternatives")
    args = parser.parse_args()
    (case,), _ = _development([args.case])
    RUNS.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix="archive-", dir=RUNS))
    report = asyncio.run(replay_archive(case, directory, args.date))
    score(report, case, args.stretches)
    if args.baseline:
        path = (args.baseline / "archive.json").resolve()
        if not path.is_relative_to(RUNS.resolve()):
            raise ReferenceError("nonprivate_archive")
        report["baseline_sha256"] = sha256(path.read_bytes()).hexdigest()
        report["gains"] = compare(report, json.loads(path.read_text(encoding="utf-8")))
    write_json(directory / "archive.json", report)
    rows = report["rows"]
    print(json.dumps(dict(directory=str(directory), replies=len(rows), paid_attempts=0, gains=report.get("gains"),
                          failures=sum("failure" in row for row in rows),
                          revised=[row["capture"] for row in rows if row.get("B", {}).get("status") == "revised"])))


if __name__ == "__main__":
    main()
