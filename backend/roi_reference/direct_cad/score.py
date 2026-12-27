"""Offline only. Verify the complete generation index before opening any answers."""
from base64 import b64encode
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from statistics import fmean, median
from tempfile import TemporaryDirectory
from time import monotonic

from PIL import Image

from ..outline_metrics import score_outline
from ..outline_review_benchmark import _read_run
from ..outline_review_stretches import Labels, _extract, _matches
from ..outline_review_validation import reviewed_development_references
from .agent import finish, mark_unresolved
from .benchmark import ARCHIVE, verify_run
from .cad import verify
from .exports import export_drafts
from .metrics import evaluate, repeatability, summarize
from .provider import read, write
from .source import Drawing, REGIONS, ROOT, digest, prepare


def reassess(drawing, row, policy):
    """Hold geometry fixed and separate automatic checks from saved model doubts."""
    started = monotonic()
    if len(row["rings"]) != 1:
        raise ValueError("reassessment_requires_one_closed_draft")
    check = verify(drawing, row["rings"][0], True, policy=policy)
    elapsed = (monotonic()-started)*1000
    explicit = [dict(edge=f["edge"], reason=f["reason"]) for f in row["uncertain"] if f["reason"]]
    results = {}
    for key, doubts in (("automatic", []), ("combined", explicit)):
        checks = deepcopy(check)
        flags = finish(dict(evidence=row["evidence"], uncertain=doubts), checks)
        mark_unresolved(checks, flags)
        results[key] = dict(mode="reassessment", rings=row["rings"], checks=checks, uncertain=flags,
                            status="needs_review" if flags else "no_local_flags", duration_ms=elapsed,
                            evidence="Offline verification of the original draft. Geometry unchanged.")
    return results


def reassess_run(directory, protocol):
    """Only for frozen model outputs. Do this before opening any answers."""
    if protocol["mode"] not in ("live", "replay"):
        raise ValueError("reassessment_requires_frozen_model_drafts")
    results = {}
    with TemporaryDirectory() as temp:
        for region in REGIONS:
            cid = region.case_id
            drawing = prepare(region, Path(temp))
            if digest(drawing.source) != protocol["pages"][cid]:
                raise ValueError("different_reassessment_source")
            for n in range(1, 4):
                row = read(directory / f"{cid}-{n}-direct" / "result.json")
                results[cid, n] = reassess(drawing, row, region.boundary_policy)
    return results


def sections(refs):
    labels, hashes = [], {}
    for px in (2, 5):
        path = ROOT.parent / f"step-1/stretches-{px}px.json"
        if not path.exists():
            continue
        hashes[path.name] = digest(path.read_bytes())
        seen = set()
        for s in Labels.model_validate(read(path)).stretches:
            ref = refs[s.case_id]
            arc = _extract(ref["rings"][0], s.scope)
            if (s.status != "confirmed" or s.tolerance_px != px or s.source_sha256 != ref["source_sha256"]
                    or s.face != "inner_parapet" or (s.case_id, s.stretch_id) in seen or not s.acceptable
                    or not all(_matches(arc, p, 1e-5) for p in s.acceptable)):
                raise ValueError("unverified_section")
            seen.add((s.case_id, s.stretch_id))
            labels.append(s)
    return labels, hashes


def history(protocol):
    if not (ARCHIVE / "complete.json").exists():
        return {}
    setup, _, pairs, _ = _read_run(ARCHIVE)
    if (setup["runs"] != 3 or setup["mode"] != "live" or setup["arms"] != "ABC"
            or [{k: item[k] for k in expected} for item, expected in zip(
                setup["cases"], protocol["cases"], strict=True)] != protocol["cases"]):
        raise ValueError("unpaired_history")
    output = {}
    for p in pairs:
        cid = p["case_id"]
        n = int(p["pair_id"].split("-")[-1])
        if p["source_image_hash"] != protocol["pages"][cid]:
            raise ValueError("different_historical_source")
        output[cid, n] = {method: dict(p["arms"][key], mode="historical")
                          for method, key in [("prior v8", "A"), ("fixed", "B"), ("adaptive", "C")]}
    return output


def paired(samples, challenger="direct"):
    def change(a, b):
        return dict(f1_2=b["score"]["boundary_f1"]["2px"]-a["score"]["boundary_f1"]["2px"],
                    f1_5=b["score"]["boundary_f1"]["5px"]-a["score"]["boundary_f1"]["5px"],
                    iou=b["score"]["iou"]-a["score"]["iou"],
                    elapsed_s=(b["duration_ms"]-a["duration_ms"])/1000)

    rows = [dict(case_id=cid, repeat=n, job=case["job"], **change(r["v8"], r[challenger]))
            for cid, case in samples.items() for n, r in enumerate(case["attempts"], 1)]
    comparisons = {}
    for k in ("f1_2", "f1_5", "iou", "elapsed_s"):
        values = [r[k] for r in rows]
        jobs = {r["job"] for r in rows}
        by_job = {j: fmean(r[k] for r in rows if r["job"] == j) for j in sorted(jobs)}
        comparisons[k] = dict(mean=fmean(values), median=median(values), by_job=by_job,
                              median_job=median(by_job.values()), positive=sum(v > 1e-10 for v in values),
                              negative=sum(v < -1e-10 for v in values))
    return dict(rows=rows, changes=comparisons)


def construction(row, reference):
    """Retrospective observation only. The first closed sketch was never offered to the user."""
    trace = row["trace"]
    actions = [e["action"] for turn in trace for e in turn["events"] if "error" not in e]
    snaps = Counter(a.get("snap", "free") for a in actions if a["op"] in ("start", "add", "move", "insert"))
    for i, turn in enumerate(trace):
        state = turn["observation"]
        if state["checks"]["status"] == "valid":
            initial = [state["vertices"]]
            first = score_outline(initial, reference)
            paid = [r for r in row["records"][:i] if r["dispatched"]]
            cost = [r.get("estimated_usd") for r in paid]
            return dict(snaps=snaps, first_closed_after=i, changed=initial != row["rings"],
                        f1=first.boundary_f1, iou=first.iou, estimated_usd=sum(cost) if None not in cost else None)
    return dict(snaps=snaps, first_closed_after=None)


def html(directory, report):
    drawings, details = {}, {}
    for region in REGIONS:
        cid = region.case_id
        item = report["cases"][cid]
        page = (directory / f"{cid}.png").read_bytes()
        drawings[item["job"]] = b64encode(page).decode()
        drawing = Drawing(page, tuple(item["size"]), region.roi, [], region.document.read_bytes())
        info, image = drawing.view(drawing.bounds, detail=True, region_limit=5400)
        details[cid] = dict(bounds=info["bounds"], png=b64encode(image).decode())
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    data = json.dumps(dict(report, images=drawings, details=details, drafts=export_drafts(directory, report)),
                      separators=(",", ":"), allow_nan=False)
    (directory / "comparison.html").write_text(template.replace("__REPORT__", data.replace("<", r"\u003c")),
                                               encoding="utf-8")


def score(directory, *, recheck=False):
    protocol = verify_run(directory)
    challenger = "v9" if "v9" in protocol else "direct"
    if recheck and challenger == "v9":
        raise ValueError("reassess_requires_direct_cad")
    verification = reassess_run(directory, protocol) if recheck else {}
    references = reviewed_development_references(protocol["cases"])
    labels, label_hashes = sections(references)
    archived = history(protocol) if challenger == "direct" else {}
    cases, receipts = {}, []
    for region in REGIONS:
        cid = region.case_id
        with Image.open(directory / f"{cid}.png") as image:
            w, h = image.size
        top, left, bottom, right = region.roi
        ref = references[cid]
        if len(ref["rings"]) != 1:
            raise ValueError("expected_one_registered_roof")
        attempts = []
        for n in range(1, 4):
            current = {}
            for method in ("v8", challenger):
                row = read(directory / f"{cid}-{n}-{method}/result.json")
                if (row["method"], row["case_id"], row["repeat"], row["mode"]) != (method, cid, n, protocol["mode"]):
                    raise ValueError("attempt_mismatch")
                receipts.extend(row["records"])
                current[method] = row
            if verification:
                current.update(verification[cid, n])
            if archived:
                current.update(archived[cid, n])
                if protocol["mode"] == "offline" and current["v8"]["rings"] != current["prior v8"]["rings"]:
                    raise ValueError("v8_replay_drift")
            attempt = {method: evaluate(row, ref["rings"], [s for s in labels if s.case_id == cid])
                       for method, row in current.items()}
            if challenger == "direct":
                attempt["direct"]["construction"] = construction(current["direct"], ref["rings"])
            attempts.append(attempt)
        cases[cid] = dict(size=[w, h], job=region.sample,
                          roi=[left*w/1000, top*h/1000, right*w/1000, bottom*h/1000],
                          reference=ref["rings"], reference_sha256=ref["registration"]["reference_sha256"],
                          attempts=attempts)
    index = read(directory / "complete.json")
    if (sum(r["dispatched"] for r in receipts) != index["budget"]["calls"]
            or protocol["mode"] == "live" and sorted(r["slot"] for r in receipts)
            != list(range(1, index["budget"]["checks"]+1))):
        raise ValueError("receipt_count_mismatch")
    methods = list(attempts[0])
    summary, by_case = {}, {}
    for cid, region in cases.items():
        by_case[cid] = {}
        for m in methods:
            rows = [r[m] for r in region["attempts"]]
            by_case[cid][m] = dict(**summarize(rows), **repeatability(rows))
    for m in methods:
        summary[m] = summarize([r[m] for region in cases.values() for r in region["attempts"]])
    report = dict(mode=protocol["mode"], run=directory.name, summary=summary, by_case=by_case, methods=methods,
                  replay_differences=index.get("replay_differences"),
                  cases=cases, paired=paired(cases, challenger), budget=index["budget"], setup_seconds=protocol["setup_seconds"],
                  elapsed_seconds=index["elapsed_seconds"], label_hashes=label_hashes,
                  operations=sum((r[challenger]["operations"] for c in cases.values()
                                  for r in c["attempts"]), Counter()))
    if "phase8" in protocol or "v9" in protocol:
        from .phase8_report import comparison
        plan = "v9" if "v9" in protocol else "phase8"
        report[plan] = protocol[plan]
        (directory / f"{plan}.md").write_text(comparison(report), encoding="utf-8")
    write(directory / "report.json", report)
    html(directory, report)
    print(directory / "comparison.html")
    print(json.dumps(summary, indent=2))
