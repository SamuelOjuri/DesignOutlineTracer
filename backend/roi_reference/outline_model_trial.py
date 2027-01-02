"""Compare models on the production v8 outline workflow (docs/roi-evaluation/neon-carbon-benchmark.md).

Evaluation only. Both arms send the same prompt, crop and overview through the app's provider,
parser, retry rule and v8 fitting. Each pair runs at the same moment so that load is shared.
"""
import asyncio
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from statistics import fmean, median
import time

from .contracts import ReferenceError
from .outline_benchmark import REPOSITORY, page_png, page_vectors, read_env_file, roi_vectors
from .outline_mask_trial import PRIVATE, MaskCase, december_cases, development_cases
from .outline_metrics import as_polygon, score_outline
from .outline_refine_trial import drawing_truth


RESULTS = PRIVATE / "outline-model-trial"
TP17256 = REPOSITORY / "docs/validation/Development/TP17256_25.01_A_validation"
REPEATS = 3
SEED = 20261231
INPUT_LIMIT = 12_000        # Generous: measured v8 requests use 3,000 to 5,000 tokens.


@dataclass(frozen=True)
class Arm:
    model: str
    thinking: str | None    # None sends no level, so the provider's own default applies.
    max_output_tokens: int
    input_rate: float       # USD per million tokens, December 2026
    output_rate: float

    @property
    def generation(self) -> dict:
        return {"max_output_tokens": self.max_output_tokens,
                **({"thinking_config": {"thinking_level": self.thinking}} if self.thinking else {})}

    @property
    def reserve(self) -> float:
        return (INPUT_LIMIT * self.input_rate + self.max_output_tokens * self.output_rate) / 1e6


ARMS = {
    "neon": Arm("gemini-4-neon", "LOW", 32_768, 3., 15.),               # render.yaml and code defaults
    "carbon": Arm("gemini-4-carbon", None, 65_536, 4., 20.),            # documented defaults: medium, 64K
    "carbon-low": Arm("gemini-4-carbon", "LOW", 32_768, 4., 20.),
}


def tp17256_case() -> MaskCase:
    """Main roof only. Its region is the reference's bounding box plus 3%, for both models alike."""
    from types import SimpleNamespace

    from PIL import Image
    from io import BytesIO

    document = TP17256 / "inputs/TP17256_25.01_A_roof_plan.pdf"
    roof = json.loads((TP17256 / "references/TP17256_25.01_A_reference.json").read_text(encoding="utf-8"))["roofs"][0]
    source = SimpleNamespace(source_sha256=sha256(document.read_bytes()).hexdigest(), page_index=0,
                             document=str(document.relative_to(REPOSITORY)))
    png = page_png(source)
    with Image.open(BytesIO(png)) as image:
        width, height = image.size
    left, top, right, bottom = roof["exterior_bbox_xyxy_page_px"]
    margin = .03 * max(right - left, bottom - top)
    roi = [max(0., (top - margin) * 1000 / height), max(0., (left - margin) * 1000 / width),
           min(1000., (bottom + margin) * 1000 / height), min(1000., (right + margin) * 1000 / width)]
    return MaskCase("tp17256-main", "development", png, (width, height), roi, "inner_parapet", "",
                    roi_vectors(page_vectors(source), width, height, roi),
                    [[tuple(point) for point in roof["exterior"]["page_px"]]]).prepare()


def cases() -> list[MaskCase]:
    return [*development_cases(), tp17256_case(), *december_cases()]


class Meter:
    """Stands in for the SDK client so the app's provider runs unchanged while usage is recorded."""

    def __init__(self, client):
        self.client, self.usage = client, []
        self.aio = self.models = self

    async def generate_content_stream(self, **request):
        stream = await self.client.aio.models.generate_content_stream(**request)
        usage = {"input": 0, "thinking": 0, "answer": 0}
        self.usage.append(usage)

        async def relay():
            try:
                async for chunk in stream:
                    if chunk.usage_metadata:
                        data = chunk.usage_metadata
                        usage.update(input=data.prompt_token_count or 0, thinking=data.thoughts_token_count or 0,
                                     answer=data.candidates_token_count or 0)
                    yield chunk
            finally:
                await stream.aclose()
        return relay()


def settings_for(arm: Arm):
    """The deployed settings with only the model choice replaced; Carbon is not an app option."""
    from backend.app.config import Settings

    class TrialSettings(Settings):
        model: str = arm.model

        @property
        def generation_settings(self) -> dict:
            return arm.generation

    return TrialSettings(allow_live=True, api_key=Settings.from_env().api_key, max_output_tokens=arm.max_output_tokens)


async def run_outline(case: MaskCase, arm: Arm, client, overview: bytes) -> dict:
    """One user request: at most two provider calls, as OutlineService.execute allows."""
    from backend.app.errors import RoiError
    from backend.app.gemini import GeminiProvider
    from backend.app.outline_geometry import refine_outline_polygons
    from backend.app.outline_service import model_schema, outline_prompt, parse_model_outline

    settings = settings_for(arm)
    meter = Meter(client)
    provider = GeminiProvider(settings, meter)
    prompt = outline_prompt(case.roi, case.crop.crop, *case.size, case.policy, case.notes)
    started, errors, model, call_ms = time.perf_counter(), [], None, []
    async with asyncio.timeout(settings.timeout_seconds):
        for attempt in range(1, settings.max_attempts + 1):
            began = time.perf_counter()
            try:
                raw = await provider.generate_with_context(case.crop.png, prompt, model_schema(), overview)
                call_ms.append((time.perf_counter() - began) * 1000)
                if raw.finish_reason == "MAX_TOKENS":
                    raise RoiError("truncated_output", 502)
                model = parse_model_outline(raw.text, settings.max_response_bytes)
                break
            except RoiError as error:
                if len(call_ms) < attempt:
                    call_ms.append((time.perf_counter() - began) * 1000)
                errors.append(error.code)
                if attempt == settings.max_attempts or not (error.retryable or error.code == "malformed_output"):
                    break
                await asyncio.sleep(.1 * attempt)
    record = {"errors": errors, "attempts": len(call_ms), "call_ms": [round(value) for value in call_ms],
              "usage": meter.usage, "status": "failed", "rings": [], "model_rings": []}
    if model is not None and model.roi_too_tight:
        record["status"] = "roi_too_tight"
    elif model is not None:
        crop = case.crop.crop
        polygons = [[point.model_dump() for point in polygon.points] for polygon in model.polygons]
        record["model_rings"] = [[(crop["x"] + p["x"] * crop["width"] / 1000, crop["y"] + p["y"] * crop["height"] / 1000)
                                  for p in ring] for ring in polygons]
        try:
            result = await asyncio.to_thread(
                refine_outline_polygons, case.png, case.roi, crop, polygons, case.vectors, source=case.crop.source,
                cleanup=settings.outline_cleanup, boundary_policy=case.policy)
            record["status"] = result["status"]
            record["rings"] = [[(p["x"], p["y"]) for p in proposal["points"]] for proposal in result["proposals"]]
        except Exception as error:
            record["errors"].append(getattr(error, "code", type(error).__name__))
    record["total_ms"] = round((time.perf_counter() - started) * 1000)
    return record


def price(usage: list[dict], arm: Arm) -> float:
    return sum(item["input"] * arm.input_rate + (item["thinking"] + item["answer"]) * arm.output_rate for item in usage) / 1e6


def order(items: list[MaskCase], repeats: int = REPEATS) -> list[tuple[MaskCase, int]]:
    rng = Random(SEED)
    return [(case, repeat) for repeat in range(1, repeats + 1) for case in rng.sample(items, len(items))]


def capture(items: list[MaskCase], arms: list[str], *, allow_live: bool, max_calls: int, max_usd: float,
            env_file: Path | None = None, root: Path = RESULTS, client=None, pairs: int = 3, repeats: int = REPEATS) -> dict:
    if not allow_live or max_calls < 1 or max_usd <= 0:
        raise ReferenceError("live_capture_not_authorized")
    if set(arms) - set(ARMS):
        raise ReferenceError("unknown_model_arm")
    if env_file:
        read_env_file(env_file)
    from backend.app.config import Settings
    from backend.app.gemini import GeminiProvider
    from backend.app.images import prepare_image

    owned = client is None
    if owned:
        base = GeminiProvider(Settings.from_env())
        if not base.ready:
            raise ReferenceError("provider_not_configured")
        client = base.get_client()
    summary = {"status": "complete", "calls": 0, "failed": 0, "usd": 0.}
    held, slots = [0.], asyncio.Semaphore(pairs)
    overviews = {case.id: prepare_image(case.png, Settings()).png for case in items}

    async def one(case, repeat, name):
        target, arm = root / case.id / f"{name}-{repeat}.json", ARMS[name]
        try:
            record = await run_outline(case, arm, client, overviews[case.id])
        except Exception as error:
            record = {"status": "failed", "errors": [type(error).__name__], "attempts": 1, "usage": [], "rings": [],
                      "model_rings": [], "call_ms": [], "total_ms": None}
        held[0] -= 2 * arm.reserve
        summary["calls"] += record["attempts"] - 2
        summary["failed"] += not record["rings"]
        record["usd"] = price(record["usage"], arm)
        # A call that reported no usage may still be billed; count its reserve toward the cap.
        silent = record["attempts"] - sum(item["input"] > 0 for item in record["usage"])
        summary["usd"] += record["usd"] + silent * arm.reserve
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"case": case.id, "group": case.group, "arm": name, "repeat": repeat, "model": arm.model,
                                      "generation": arm.generation, "unreported_calls": silent, **record}, indent=1), encoding="utf-8")

    async def together(case, repeat):
        async with slots:
            wanted = [name for name in arms if not (root / case.id / f"{name}-{repeat}.json").exists()]
            # Hold the worst case, including retries, for the whole pair: never run one half alone.
            reserve = sum(2 * ARMS[name].reserve for name in wanted)
            if summary["calls"] + 2 * len(wanted) > max_calls or summary["usd"] + held[0] + reserve > max_usd:
                summary["status"] = "partial"
                return
            held[0] += reserve
            summary["calls"] += 2 * len(wanted)
            await asyncio.gather(*(one(case, repeat, name) for name in wanted))

    async def go():
        try:
            await asyncio.gather(*(together(case, repeat) for case, repeat in order(items, repeats)))
        finally:
            if owned:
                await client.aio.aclose()

    asyncio.run(go())
    summary["usd"] = round(summary["usd"], 4)
    return summary


# --- Scoring --------------------------------------------------------------------------------

METRICS = ("iou", "f1_2px", "f1_5px")


def score(items: list[MaskCase], root: Path = RESULTS, frozen_references: bool = False) -> list[dict]:
    rows = []
    for case in items:
        truth = case.reference if frozen_references or case.group == "development" else drawing_truth(case.id) or case.reference
        shape = as_polygon(truth)
        for path in sorted((root / case.id).glob("*.json")):
            record = json.loads(path.read_text(encoding="utf-8"))
            row = {key: record[key] for key in ("case", "group", "arm", "repeat", "status", "attempts", "errors", "usd", "total_ms")}
            row["set"] = "TP17256" if case.id == "tp17256-main" else case.group
            row["tokens"] = {key: sum(item[key] for item in record["usage"]) for key in ("input", "thinking", "answer")}
            for name, rings in (("", record["rings"]), ("raw_", record["model_rings"])):
                valid = bool(rings) and not as_polygon(rings).is_empty
                result = score_outline(rings, truth) if valid else None
                row |= {f"{name}iou": result.iou if valid else 0., f"{name}f1_2px": result.boundary_f1["2px"] if valid else 0.,
                        f"{name}f1_5px": result.boundary_f1["5px"] if valid else 0.}
                if not name:
                    row["worst_px"] = result.hausdorff if valid else None
                    guess = as_polygon(rings) if valid else None
                    row["missing"] = shape.difference(guess).area / shape.area if valid else 1.
                    row["excess"] = guess.difference(shape).area / shape.area if valid else 0.
            row["targets"] = row["iou"] >= .99 and row["f1_2px"] >= .85 and row["f1_5px"] >= .95
            rows.append(row)
    return rows


def _mean(rows, key):
    cases_ = dict.fromkeys(row["case"] for row in rows)
    return fmean(fmean(row[key] for row in rows if row["case"] == case) for case in cases_)


def compare(rows: list[dict], first: str = "neon", second: str = "carbon", samples: int = 10_000) -> dict:
    """Paired by region: mean of three runs each, then a bootstrap over regions."""
    regions = list(dict.fromkeys(row["case"] for row in rows))
    result = {}
    for key in METRICS:
        gaps = []
        for case in regions:
            values = [fmean(row[key] for row in rows if row["case"] == case and row["arm"] == arm) for arm in (first, second)]
            gaps.append(values[1] - values[0])
        rng = Random(SEED)
        means = sorted(fmean(rng.choices(gaps, k=len(gaps))) for _ in range(samples))
        result[key] = {"mean": fmean(gaps), "low": means[int(.025 * samples)], "high": means[int(.975 * samples)],
                       "better": sum(gap > .01 for gap in gaps), "worse": sum(gap < -.01 for gap in gaps), "regions": len(gaps)}
    return result


def markdown(rows: list[dict]) -> str:
    lines = []
    sets = [*dict.fromkeys(row["set"] for row in rows)]
    for name in [*sets, "all"]:
        chosen = [row for row in rows if name == "all" or row["set"] == name]
        lines += [f"### {name}", "",
                  "| Arm | Attempts | Usable | IoU | F1 2 px | F1 5 px | Targets met | Median s | Slowest s | USD each | Thinking tokens |",
                  "|" + "---|" * 11]
        for arm in dict.fromkeys(row["arm"] for row in chosen):
            group = [row for row in chosen if row["arm"] == arm]
            seconds = [row["total_ms"] / 1000 for row in group if row["total_ms"] is not None]
            lines.append(f"| {arm} | {len(group)} | {sum(row['iou'] > 0 for row in group)} | "
                         + " | ".join(f"{_mean(group, key):.3f}" for key in METRICS)
                         + f" | {sum(row['targets'] for row in group)} | {median(seconds):.1f} | {max(seconds):.1f} | "
                           f"{fmean(row['usd'] for row in group):.4f} | {median(row['tokens']['thinking'] for row in group):.0f} |")
        lines.append("")
    return "\n".join(lines)
