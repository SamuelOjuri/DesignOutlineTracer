"""Trial of the roof-area check on a frozen Phase 13 run (docs/roi-evaluation/outline-area-check.md).

Capture paints two masks per region and never opens the reference file. Scoring is offline: it
applies the live decision rule to the saved v8 outlines, then compares it with two cheaper
signals, a repeat Neon outline and the warnings v8 already gives.
"""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import time

from .contracts import ReferenceError
from .outline_benchmark import REPOSITORY, read_env_file
from .outline_metrics import as_polygon


RESULTS = REPOSITORY / "docs/roi-evaluation/private/outline-area-check"
# Published USD per million tokens, December 2026: input, text and thinking output, image output.
RATES = {"input": 1.5, "text": 7.5, "image": 30.}
# Highest development call was $0.136. Held back before each call so the cap cannot be passed.
RESERVE_USD = .25
SIGNALS = ("area_check", "neon_repeat", "v8_warning")


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _verified(run: Path, name: str) -> bytes:
    """Read one frozen input only if it still matches the run's own hash ledger."""
    data = (run / name).read_bytes()
    if _read(run / "frozen.json").get(name) != sha256(data).hexdigest():
        raise ReferenceError("frozen_run_changed")
    return data


def _regions(run: Path) -> list[dict]:
    protocol = json.loads(_verified(run, "protocol.json"))
    regions = []
    for index, case in enumerate(protocol["cases"]):
        frozen = json.loads(_verified(run, f"{index}.json"))
        regions.append({"index": index, "id": case["case_id"], "cohort": case["cohort"],
                        "size": (frozen["context"]["source_width"], frozen["context"]["source_height"]),
                        "request": frozen["request"]})
    return regions


def _prepared(run: Path, region: dict):
    from backend.app.outline_area_check import area_frame
    from backend.app.outline_geometry import prepare_outline_crop

    box = region["request"]["roi"]["box_2d"]
    prepared = prepare_outline_crop(_verified(run, f"{region['index']}.png"), box)
    return prepared, area_frame(prepared.crop, box, region["size"])


def cost(usage: dict) -> float | None:
    if not usage:
        return None
    image = usage["image_output"]
    return (usage["input"] * RATES["input"] + (usage["output"] - image) * RATES["text"]
            + image * RATES["image"]) / 1_000_000


def capture(run: Path, *, allow_live: bool, max_calls: int, max_usd: float, env_file: Path | None = None,
            output: Path | None = None, regions: list[str] | None = None, provider=None) -> dict:
    """Billable. Resumes by skipping saved masks; failed calls are recorded and not repeated."""
    if not allow_live or max_calls < 1 or max_usd <= 0:
        raise ReferenceError("live_capture_not_authorized")
    if env_file:
        read_env_file(env_file)
    from backend.app.errors import RoiError
    from backend.app.outline_area_check import (CALL_TIMEOUT_SECONDS, CHECK_VERSION, MASK_MODEL, MAX_MASKS,
                                                area_canvas, area_prompt)
    from backend.app.outline_service import POLICIES

    if provider is None:
        from backend.app.config import Settings
        from backend.app.gemini import GeminiProvider

        provider = GeminiProvider(Settings.from_env())
    if not provider.ready:
        raise ReferenceError("provider_not_configured")
    directory = output or RESULTS / run.name
    directory.mkdir(parents=True, exist_ok=True)
    cases = [region for region in _regions(run) if not regions or region["id"] in regions]
    if regions and len(cases) != len(set(regions)):
        raise ReferenceError("unknown_region")
    summary = {"status": "complete", "calls": 0, "failed": 0, "usd": 0., "directory": str(directory)}

    async def go():
        try:
            for region in cases:
                prepared, frame = _prepared(run, region)
                canvas = area_canvas(prepared.png)
                request = region["request"]
                prompt = area_prompt(frame, POLICIES[request["boundary_policy"]], request["boundary_notes"])
                for number in range(1, MAX_MASKS + 1):
                    target = directory / f"{region['id']}-{number}.json"
                    if target.exists():
                        continue
                    if summary["calls"] >= max_calls or summary["usd"] + RESERVE_USD > max_usd:
                        summary["status"] = "partial"
                        return
                    summary["calls"] += 1
                    record = {"region": region["id"], "mask": number, "version": CHECK_VERSION, "model": MASK_MODEL,
                              "prompt_sha256": sha256(prompt.encode()).hexdigest(),
                              "canvas_sha256": sha256(canvas).hexdigest(), "error": None}
                    started, usage = time.perf_counter(), {}
                    try:
                        async with asyncio.timeout(CALL_TIMEOUT_SECONDS):
                            mask = await provider.generate_area_mask(canvas, prompt)
                        usage = mask.usage
                        target.with_suffix(".mask").write_bytes(mask.data)
                    except (RoiError, TimeoutError) as error:
                        record["error"] = getattr(error, "code", "provider_timeout")
                        summary["failed"] += 1
                    # Unknown usage counts as the full reserve, never as free.
                    spent = cost(usage)
                    record.update(usage=usage, usd=RESERVE_USD if spent is None else spent, usage_known=spent is not None,
                                  duration_ms=round((time.perf_counter() - started) * 1000))
                    summary["usd"] += record["usd"]
                    target.write_text(json.dumps(record, indent=1), encoding="utf-8")
        finally:
            await provider.close()

    asyncio.run(go())
    summary["usd"] = round(summary["usd"], 4)
    return summary


def _iou(first, second) -> float:
    union = first.union(second).area
    return first.intersection(second).area / union if union else 0.


def score(run: Path, *, output: Path | None = None) -> dict:
    """Offline. An outline is wrong when its true IoU is below the live agreement threshold."""
    from backend.app.outline_area_check import CHECK_VERSION, MAX_MASKS, MIN_AGREEMENT, decide, mask_agreement

    directory = output or RESULTS / run.name
    references = json.loads(_verified(run, "references.json"))
    blocks = json.loads(_verified(run, "protocol.json"))["blocks"]
    ledger = _read(run / "complete.json")["files"]
    rows, pending, spent, durations = [], [], 0., []
    for region in _regions(run):
        files = [directory / f"{region['id']}-{number}.json" for number in range(1, MAX_MASKS + 1)]
        if not all(path.exists() for path in files):
            pending.append(region["id"])
            continue
        records = [_read(path) for path in files]
        spent += sum(record["usd"] for record in records)
        durations += [record["duration_ms"] for record in records]
        masks = [None if record["error"] else path.with_suffix(".mask").read_bytes()
                 for record, path in zip(records, files)]
        _, frame = _prepared(run, region)
        truth = as_polygon(references[region["id"]]["rings"])
        outlines = {}
        for index, block in enumerate(blocks):
            if block["index"] != region["index"]:
                continue
            data = (run / f"pair-{index}.json").read_bytes()
            if ledger.get(f"pair-{index}.json") != sha256(data).hexdigest():
                raise ReferenceError("frozen_run_changed")
            outlines[block["repeat"]] = json.loads(data)["A"]
        rings = {repeat: [[(point["x"], point["y"]) for point in proposal["points"]] for proposal in result["proposals"]]
                 for repeat, result in outlines.items()}
        repeats = sorted(rings)
        for position, repeat in enumerate(repeats):
            agreements = []
            while (verdict := decide(agreements)) is None:
                data = masks[len(agreements)]
                agreements.append(None if data is None else mask_agreement(data, rings[repeat], frame))
            shape = as_polygon(rings[repeat])
            other = as_polygon(rings[repeats[(position + 1) % len(repeats)]])
            true_iou, repeat_iou = _iou(shape, truth), _iou(shape, other)
            rows.append({"region": region["id"], "cohort": region["cohort"], "repeat": repeat,
                         "true_iou": round(true_iou, 4), "wrong": true_iou < MIN_AGREEMENT, "verdict": verdict,
                         "agreements": [None if value is None else round(value, 4) for value in agreements],
                         "neon_repeat_iou": round(repeat_iou, 4),
                         "flags": {"area_check": verdict == "disagree", "neon_repeat": repeat_iou < MIN_AGREEMENT,
                                   "v8_warning": outlines[repeat]["status"] == "needs_review"}})
    wrong, right = [row for row in rows if row["wrong"]], [row for row in rows if not row["wrong"]]

    def count(group, name):
        return sum(row["flags"][name] for row in group)

    return {
        "version": CHECK_VERSION, "threshold": MIN_AGREEMENT, "pending_regions": pending,
        "outlines": len(rows), "wrong": len(wrong), "wrong_regions": sorted({row["region"] for row in wrong}),
        "signals": {name: {"wrong_flagged": count(wrong, name), "right_flagged": count(right, name)} for name in SIGNALS},
        "only_area_check": sum(row["flags"]["area_check"] and not row["flags"]["neon_repeat"]
                               and not row["flags"]["v8_warning"] for row in wrong),
        "masks_usd": round(spent, 4), "mask_seconds_max": max(durations) / 1000 if durations else None, "rows": rows,
    }


def markdown(report: dict) -> str:
    right = report["outlines"] - report["wrong"]
    names = {"area_check": "Area check (Nano Banana 3)", "neon_repeat": "Repeat Neon outline", "v8_warning": "Existing v8 warning"}
    lines = ["| Signal | Wrong-area outlines flagged | Correct-area outlines flagged |", "|---|---|---|"]
    lines += [f"| {names[name]} | {value['wrong_flagged']}/{report['wrong']} | {value['right_flagged']}/{right} |"
              for name, value in report["signals"].items()]
    lines += ["", f"Wrong outlines caught only by the area check: {report['only_area_check']}.", "",
              "| Region | Group | Repeat | True IoU | Mask agreement | Verdict | Repeat Neon IoU | v8 warning |",
              "|---|---|---|---|---|---|---|---|"]
    for row in report["rows"]:
        agreement = ", ".join("unusable" if value is None else f"{value:.3f}" for value in row["agreements"])
        lines.append(f"| {row['region']} | {row['cohort']} | {row['repeat']} | {row['true_iou']:.3f} | {agreement} | "
                     f"{row['verdict']} | {row['neon_repeat_iou']:.3f} | {'yes' if row['flags']['v8_warning'] else 'no'} |")
    if report["pending_regions"]:
        lines += ["", "No masks yet: " + ", ".join(report["pending_regions"]) + "."]
    return "\n".join(lines)
