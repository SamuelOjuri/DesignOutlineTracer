"""Frozen Phase 13 inputs and uncached production service runs. No scoring here."""
from dataclasses import asdict
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from time import monotonic
from uuid import uuid4

from backend.app.config import Settings
from backend.app.errors import RoiError
from backend.app.gemini import OUTLINE_SYSTEM_PROMPT, ProviderResult
from backend.app.images import prepare_image
from backend.app.models import PageContext
from backend.app.outline_models import OutlineInput
from backend.app.outline_service import OutlineService
from backend.app.service import RoiService

from ..contracts import ReferenceError
from ..outline_benchmark import REPOSITORY
from ..outline_review_renderer import PdfJsRenderer
from ..outline_review_validation import _rings
from ..runner import write_json
from .benchmark import CONTEXT
from .phase13_plan import ARMS, REPEATS, blocks, default_scope, select
from .provider import Budget, Live, Replay, live_client, read, request_hash
from .source import ROOT, digest


RUNS = ROOT / "phase13"
SETTINGS = dict(model="gemini-4-neon", thinking_level="low", storage_backend="memory",
                max_attempts=1, timeout_seconds=180, max_output_tokens=8192, outline_cleanup="shapely",
                outline_v9_enabled=True, outline_review_enabled=False)
VERSION = "outline-phase13-capture-2"


def fingerprint(path):
    return digest(path.read_bytes())


def build_hashes():
    here = Path(__file__).parent
    app = REPOSITORY / "backend/app"
    files = [*app.glob("*.py"), *(app / "prompts").glob("*outline*.txt"),
             *here.glob("phase13*.py"), here / "provider.py", here / "benchmark.py", here / "metrics.py",
             *here.parent.glob("outline*.py"), here.parent / "requirements.lock",
             REPOSITORY / "package-lock.json", REPOSITORY / "scripts/render-outline-review-tiles.mjs",
             *(REPOSITORY / "src/utils" / name for name in
               ("pdfSource.ts", "pdfVectorSegments.ts", "outlineConstruction.ts"))]
    return {p.relative_to(REPOSITORY).as_posix(): fingerprint(p) for p in sorted(files)}


class ServiceProvider:
    """Verify the exact prepared request *before* dispatch, including on B's shared reply."""
    ready = True

    def __init__(self, provider=None, expected=None):
        self.provider, self.expected = provider, expected
        self.observed = None
        self.calls = 0
        self.wait_ms = 0.

    async def generate_with_context(self, crop, prompt, schema, overview):
        self.calls += 1
        images = [("", crop), (CONTEXT, overview)]
        self.observed = dict(request_hash=request_hash(OUTLINE_SYSTEM_PROMPT, prompt, images),
                             crop=digest(crop), overview=digest(overview))
        if self.calls != 1 or self.expected and self.expected != self.observed:
            raise ReferenceError("phase13_request_changed")
        if self.provider is None:
            return ProviderResult('{"polygons":[],"roi_too_tight":false}')
        start = monotonic()
        try:
            return ProviderResult(await self.provider(OUTLINE_SYSTEM_PROMPT, prompt, images))
        finally:
            self.wait_ms = (monotonic()-start)*1000

    async def close(self):
        pass


async def run_arm(source, arm, bridge):
    context, image, request = source
    settings = Settings(**SETTINGS, outline_v9_prompt="v9" if arm == "C" else "v8")
    service = RoiService(settings, bridge)
    if arm == "A":
        request = request.model_copy(update={"construction": None})
    try:
        service.upload("validation", context, image)
        start = monotonic()
        try:
            result = await OutlineService(service).generate("validation", request)
        except RoiError as exc:
            row = dict(status="failed", reason=exc.code, proposals=[], warnings=[])
        else:
            if (result.run.cached or result.run.provider_attempts != 1
                    or result.run.algorithm_version != "source-supported-outline-" + ("v8" if arm == "A" else "v9")
                    or result.run.prompt_version != ("roof-outline-v9" if arm == "C" else "roof-outline-v1")):
                raise ReferenceError("phase13_service_mismatch")
            row = result.model_dump(include={"status", "warnings", "proposals", "measured_alternative"},
                                    exclude={"proposals": {"__all__": {"id"}}})
        duration = (monotonic()-start)*1000
        # The service masks provider exceptions. A protocol mismatch is fatal even
        # when it got translated into a failed outline.
        if bridge.calls != 1 or bridge.expected and bridge.observed != bridge.expected:
            raise ReferenceError("phase13_request_changed")
        return dict(row, local_ms=duration-bridge.wait_ms, duration_ms=duration)
    finally:
        await service.close()


async def prepare(case, output=None, index=0):
    with TemporaryDirectory() as tmp:
        page = PdfJsRenderer(Path(case["document"]), case["source_sha256"], case["page_index"],
                             case["roi_box"], Path(tmp), dimension_evidence=True)
        ctx = page.context
        if (case["source_size"] != [ctx.source_width, ctx.source_height]
                or case["source_rotation"] != ctx.render_rotation):
            raise ReferenceError("validation_page_frame_mismatch")
        image = prepare_image(page.png, Settings(**SETTINGS))
        request = OutlineInput(schema_version="outline-1", request_id="validation", page_id=ctx.page_id,
                               source_image_hash=image.source_hash, roi_revision=1, geometry_revision=0,
                               roi=dict(id="region", revision=1, box_2d=case["roi_box"]),
                               boundary_policy=case["boundary_policy"], boundary_notes=case["boundary_notes"],
                               vector_segments=page.vectors, construction=page.native["construction"])
        observed = {}
        for arm in ARMS:
            bridge = ServiceProvider()
            result = await run_arm((ctx, image, request), arm, bridge)
            if result["status"] != "no_outline":
                raise ReferenceError("phase13_preflight_failed")
            observed[arm] = bridge.observed
        if (observed["A"] != observed["B"] or any(observed["A"][k] != observed["C"][k]
                                                  for k in ("crop", "overview"))):
            raise ReferenceError("phase13_source_conditions_differ")
        if output:
            (output / f"{index}.png").write_bytes(page.png)
            write_json(output / f"{index}.json", dict(context=ctx.model_dump(), request=request.model_dump()))
        return observed


async def check_inputs(samples):
    """Validate each reference separately from the full-page input smoke test."""
    checked = {}
    for sid, (row, document, sample) in samples.items():
        if not row["eligible"]:
            continue
        _rings(sample, **default_scope(sample))
        page = sample["input"]
        case = dict(document=document, source_sha256=page["sha256"], page_index=page["page_index"],
                    source_size=row["source_size"], source_rotation=page["rotation_deg"],
                    roi_box=[0, 0, 1000, 1000], boundary_policy="inner_parapet", boundary_notes="")
        checked[sid] = await prepare(case)
    return checked


def required_budget(cases):
    count = len(cases) * REPEATS * 2 + sum(c["check_hybrid"] for c in cases)
    return Budget(count, count * Budget(0, 0).reservation / 1e6)


async def freeze(samples, plan):
    cases, refs = select(samples, plan)
    RUNS.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix="trial-", dir=RUNS))
    budget = required_budget(cases)
    protocol = dict(version=VERSION, run_id=uuid4().hex, arms=ARMS, settings=SETTINGS, repeats=REPEATS,
                    cases=cases, seed=plan.seed, excluded=plan.excluded,
                    max_p95_ms=plan.max_p95_ms, build=build_hashes(), budget=asdict(budget),
                    blocks=blocks(cases, plan.seed))
    write_json(directory / "references.json", refs)
    for i, case in enumerate(cases):
        case["observations"] = await prepare(case, directory, i)
    write_json(directory / "protocol.json", protocol)
    write_json(directory / "frozen.json", {p.name: fingerprint(p) for p in directory.iterdir()})
    return dict(directory=str(directory), regions=len(cases), pairs=len(protocol["blocks"]),
                max_calls=budget.max_calls, max_reserved_usd=budget.max_usd)


def frozen(directory):
    if directory.resolve().parent != RUNS.resolve():
        raise ReferenceError("private_phase13_run_required")
    index = read(directory / "frozen.json")
    protocol = read(directory / "protocol.json")
    cases = protocol["cases"]
    expected = {"protocol.json", "references.json", *(f"{i}.{ext}" for i in range(len(cases))
                                                      for ext in ("json", "png"))}
    if (not cases or set(index) != expected or any(fingerprint(directory / k) != index[k] for k in expected)
            or protocol["version"] != VERSION or protocol["arms"] != ARMS or protocol["settings"] != SETTINGS
            or protocol["repeats"] != REPEATS or protocol["blocks"] != blocks(cases, protocol["seed"])
            or protocol["budget"] != asdict(required_budget(cases)) or protocol["build"] != build_hashes()):
        raise ReferenceError("phase13_frozen_inputs_changed")
    return protocol


def source_for(directory, index):
    data = read(directory / f"{index}.json")
    image = prepare_image((directory / f"{index}.png").read_bytes(), Settings(**SETTINGS))
    return PageContext.model_validate(data["context"]), image, OutlineInput.model_validate(data["request"])


def schedule(protocol):
    for n, block in enumerate(protocol["blocks"]):
        yield f"pair-{n}", block["index"], block["live"]
    for i, case in enumerate(protocol["cases"]):
        if case["check_hybrid"]:
            yield f"check-{i}", i, "B"


async def execute(directory, protocol, client):
    """Two live slots per block. Additional hybrid checks never enter the paired sample."""
    budget = Budget(**protocol["budget"])
    hashes = {}
    for key, i, order in schedule(protocol):
        source = source_for(directory, i)
        observed = protocol["cases"][i]["observations"]
        rows = {}
        for arm in order:
            folder = directory / f"{key}-{arm}"
            folder.mkdir()
            live = Live(client, Settings(**SETTINGS), budget, folder)
            row = await run_arm(source, arm, ServiceProvider(live, observed[arm]))
            receipt, = live.records
            rows[arm] = dict(row, slot=receipt["slot"])
            hashes[f"{key}-{arm}/call-1.json"] = fingerprint(folder / "call-1.json")
            if budget.stopped:
                raise ReferenceError("phase13_provider_stopped")
            if arm == "A":
                # Even a malformed or failed A gets its own B outcome. No second dispatch.
                bridge = ServiceProvider(Replay([receipt]), observed["B"])
                hybrid = await run_arm(source, "B", bridge)
                rows["B"] = dict(hybrid, slot=receipt["slot"],
                                 duration_ms=hybrid["local_ms"] + receipt["elapsed_ms"])
        path = directory / f"{key}.json"
        write_json(path, rows)
        hashes[path.name] = fingerprint(path)
    write_json(directory / "complete.json", dict(frozen=fingerprint(directory / "frozen.json"),
                                                  files=hashes, budget=asdict(budget)))
    return dict(directory=str(directory), generations=budget.calls, slots=budget.checks)


async def capture(directory, *, allow_live, max_calls, max_usd, env_file=None):
    if not allow_live:
        raise ReferenceError("live_capture_not_authorized")
    protocol = frozen(directory)
    budget = Budget(**protocol["budget"])
    if max_calls < budget.max_calls or not isfinite(max_usd) or max_usd < budget.max_usd:
        raise ReferenceError("insufficient_call_or_cost_ceiling")
    client = live_client(env_file, SETTINGS)
    try:
        # Exclusive creation prevents two operators or a restart spending the same slots.
        write_json(directory / "started.json", dict(max_calls=max_calls, max_usd=max_usd))
        return await execute(directory, protocol, client)
    finally:
        await client.aio.aclose()
        client.close()


def verified(directory):
    """Check the entire schedule and reconcile every slot before scoring."""
    protocol = frozen(directory)
    index = read(directory / "complete.json")
    if index["frozen"] != fingerprint(directory / "frozen.json"):
        raise ReferenceError("phase13_freeze_changed")
    files = index["files"].copy()

    def checked(name):
        if files.pop(name, None) != fingerprint(directory / name):
            raise ReferenceError("phase13_capture_changed")
        return read(directory / name)

    budget = Budget(**protocol["budget"])
    results = {}
    for key, i, order in schedule(protocol):
        rows = checked(f"{key}.json")
        if set(rows) != ({"B"} if order == "B" else set(ARMS)):
            raise ReferenceError("phase13_missing_arm")
        for arm in order:
            record = checked(f"{key}-{arm}/call-1.json")
            expected = protocol["cases"][i]["observations"][arm]
            if (record["slot"] != budget.reserve() or rows[arm]["slot"] != record["slot"]
                    or record["request_hash"] != expected["request_hash"]
                    or record["reserved_usd"] != budget.reservation / 1e6
                    or "estimated_usd" in record and record["estimated_usd"] != budget.cost(
                        record["input_tokens"], record["output_tokens"])
                    or rows[arm]["proposals"] and not (record["dispatched"] and record.get("finish") == "STOP")):
                raise ReferenceError("phase13_receipt_mismatch")
            budget.calls += int(record["dispatched"])
            rows[arm].update(calls=int(record["dispatched"]),
                             cost_usd=record.get("estimated_usd") if record["dispatched"] else 0.)
        if "A" in rows:
            if rows["B"]["slot"] != rows["A"]["slot"]:
                raise ReferenceError("phase13_unpaired_reply")
            rows["B"].update(calls=0, cost_usd=rows["A"]["cost_usd"])
        results[key] = rows
    if files or asdict(budget) != index["budget"]:
        raise ReferenceError("phase13_budget_mismatch")
    return protocol, results
