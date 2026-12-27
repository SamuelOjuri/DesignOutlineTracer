"""Run generation without importing a scorer. Scoring is a separate, offline process."""
import argparse
import asyncio
from dataclasses import asdict
import json
import math
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic

from shapely.geometry import LineString, box
from shapely.ops import polygonize, unary_union

from backend.app.config import Settings
from backend.app import outline_v9
from backend.app.outline_models import ConstructionEvidence
from backend.app.gemini import OUTLINE_SYSTEM_PROMPT
from backend.app.images import prepare_image
from backend.app.outline_geometry import ALGORITHM_VERSION, prepare_outline_crop, refine_outline_polygons
from backend.app.outline_service import outline_prompt, parse_model_outline

from .agent import Agent, CONSTRUCTION_SYSTEM, DIMENSION_SYSTEM, LEGACY_SYSTEM, Limits, SYSTEM, WALL_SYSTEM, failure
from .cad import angle, check_path, intersection
from .conditional import CONDITIONAL_SYSTEM, PHASE6_SYSTEM, ConditionalAgent
from .dimensions import continuation_limit
from .provider import Budget, Live, Replay, live_client, read, write
from .source import REGIONS, ROOT, digest, prepare


ARCHIVE = ROOT.parent / "outline-review/20261216-live-v8bak7s0"
CONTEXT = "Full-page overview for context only. Return coordinates in the FIRST detailed crop image."
REPEATS = 3


def schedule(challenger="direct"):
    """Rotate which arm starts first within each pair. Each entry gets a new provider and sketch."""
    for n in range(1, REPEATS + 1):
        for i, region in enumerate(REGIONS, 1):
            for method in (("v8", challenger) if (i+n) % 2 else (challenger, "v8")):
                yield i, region, n, method


def phase8_plan(protocol):
    """Pin A versus F independently of the defaults for other experiments."""
    live = protocol["mode"] == "live"
    ceiling = protocol["budget"]["max_usd"] if live else 10
    budget = Budget(48, ceiling, input_rate=3, output_rate=15, input_limit=24000, output_limit=8192)
    reservation = budget.max_calls * budget.reservation / 1e6
    pairs = len(REGIONS) * REPEATS
    if (protocol["mode"] not in ("live", "offline") or pairs != 12
            or {r.case_id for r in REGIONS} != {"251004-terrace", "tp17221-roof", "tp17202-north", "tp17202-south"}
            or protocol["repeats"] != 3 or not reservation <= ceiling <= 10
            or protocol["v8"] != "source-supported-outline-v8" or protocol["prompt"] != CONDITIONAL_SYSTEM
            or protocol["limits"] != dict(turns=3, tools=48, inspections=6, seconds=180)
            or protocol["settings"] != dict(model="gemini-4-neon", thinking_level="low", storage_backend="memory",
                                            max_attempts=1, timeout_seconds=180, max_output_tokens=8192)
            or protocol["budget"] != asdict(budget if live else Budget(0, 0))):
        raise ValueError("phase8_requires_fixed_A_F_configuration")
    return dict(arms={"A": "v8", "F": "direct"}, rehearsal=not live,
                attempts_per_method=pairs, max_generations=budget.max_calls, ceiling_usd=budget.max_usd,
                max_reserved_usd=reservation,
                order=[f"{r.case_id}-{n}-{method}" for _, r, n, method in schedule()])


def single_pass_plan(protocol):
    live = protocol["mode"] == "live"
    budget = Budget(24, protocol["budget"]["max_usd"] if live else 5)
    reservation = budget.max_calls * budget.reservation / 1e6
    if (len(REGIONS) != 4 or REPEATS != 3 or protocol["repeats"] != REPEATS
            or {r.case_id for r in REGIONS} != {"251004-terrace", "tp17221-roof", "tp17202-north", "tp17202-south"}
            or not reservation <= budget.max_usd <= 5 or protocol["v8"] != "source-supported-outline-v8"
            or protocol["prompt"] != outline_v9.GUIDANCE
            or protocol["limits"] != dict(turns=1, tools=0, inspections=0, seconds=180)
            or protocol["settings"] != dict(model="gemini-4-neon", thinking_level="low", storage_backend="memory",
                                            max_attempts=1, timeout_seconds=180, max_output_tokens=8192)
            or protocol["budget"] != asdict(budget if live else Budget(0, 0))):
        raise ValueError("v9_requires_fixed_single_pass_configuration")
    return dict(version=outline_v9.VERSION, same_reply=protocol["mode"] == "offline",
                max_generations=24 if live else 0, max_reserved_usd=reservation if live else 0,
                order=[f"{r.case_id}-{n}-{method}" for _, r, n, method in schedule("v9")])


def verify_phase8(directory, protocol, index):
    """Reconcile frozen attempts with individual receipts before scoring or replaying."""
    if protocol["phase8"] != phase8_plan(protocol):
        raise ValueError("phase8_plan_changed")
    verify_receipts(directory, protocol, index, "direct")


def verify_receipts(directory, protocol, index, challenger):
    budget = Budget(**protocol["budget"])
    slots, first = [], {}
    for _, region, n, method in schedule(challenger):
        folder = directory / f"{region.case_id}-{n}-{method}"
        row = read(folder / "result.json")
        if (row["case_id"], row["repeat"], row["method"], row["mode"]) != (
                region.case_id, n, method, protocol["mode"]):
            raise ValueError("attempt_mismatch")
        records = row["records"]
        if protocol["mode"] != "live":
            if any(r["dispatched"] or "slot" in r for r in records):
                raise ValueError("unexpected_offline_dispatch")
            continue
        stages = ["interpret", "confirm", "investigate"] if method == "direct" else [None]
        mandatory = 2 if method == "direct" else 1
        if ([r.get("stage") for r in records] != stages[:len(records)]
                or (row["rings"] and sum("reply" in r for r in records[:mandatory]) < mandatory)):
            raise ValueError("phase8_unexpected_turns")
        if records:
            initial = records[0]["request_hash"]
            if first.setdefault((region.case_id, method), initial) != initial:
                raise ValueError("phase8_initial_request_changed")
        for i, record in enumerate(records, 1):
            if (record != read(folder / f"call-{i}.json") or record["reserved_usd"] != budget.reservation / 1e6
                    or ("reply" in record and not record["dispatched"])):
                raise ValueError("phase8_receipt_changed")
            if "estimated_usd" in record and record["estimated_usd"] != budget.cost(
                    record["input_tokens"], record["output_tokens"]):
                raise ValueError("phase8_usage_mismatch")
            slots.append(record["slot"])
            budget.reserve()
            budget.calls += int(record["dispatched"])
    budget.stopped = index["budget"]["stopped"]
    if sorted(slots) != list(range(1, budget.checks+1)) or asdict(budget) != index["budget"]:
        raise ValueError("receipt_count_mismatch")


class ArchivedFirstPass:
    """The v8 arm alone may consume a historical v8 raw reply."""
    def __init__(self, case, repeat):
        name = f"7080b3ca5db0-p{case:03d}-{repeat:03d}"
        self.prefix = ARCHIVE / name / f"{name}-A-1"
        self.records = []

    async def __call__(self, system, state, images):
        expected = read(Path(str(self.prefix)+"-request.json"))
        observed = dict(prompt_sha256=digest((system+state).encode()), crop_sha256=digest(images[0][1]),
                        overview_sha256=digest(images[1][1]))
        if expected["request"] != observed:
            raise ValueError("historical_input_mismatch")
        reply = read(Path(str(self.prefix)+"-response.json"))
        if reply["call_id"] != expected["call_id"] or reply["finish_reason"] != "STOP":
            raise ValueError("historical_reply_mismatch")
        self.records.append(dict(dispatched=False, archived_id=reply["call_id"],
                                 reply_hash=digest(reply["text"].encode())))
        return reply["text"]


def measured_corners(state, *, perimeter=False):
    """Offline experiment only. Test two crossing measured pairs as a continuous perimeter.

    Use the original face angles and the kernel's extension limit. Never infer a
    polygon from the numbers alone or choose a subset of competing measurements.
    """
    calibration = state["calibration"]
    items = [d for d in state["dimensions"]["items"] if d["status"] == "associated"]
    if (calibration["status"] != "consistent" or len(items) != 2
            or set(calibration["checks"]) != {d["id"] for d in items}):
        return []
    (a, b), (c, d) = (item["faces"] for item in items)
    lines = {i: LineString([(x, y), (u, v)]) for i, x, y, u, v in (a, b, c, d)}
    if len(lines) != 4:
        return []
    corners, points = [], []
    for first, second in ((a, c), (a, d), (b, d), (b, c)):
        ids = [first[0], second[0]]
        u, v = (lines[i] for i in ids)
        if abs(math.remainder(angle(*u.coords)-angle(*v.coords), 180)) < 84:
            return []
        try:
            point, gaps = intersection(u, v, extend=True)
        except ValueError:
            return []
        if any(gap > continuation_limit(line) for gap, line in zip(gaps, (u, v))):
            return []
        points.append(point)
        corners.append(dict(op="add" if corners else "start", lines=ids, snap="extend",
                            why="Test continuation of the two witnessed faces"))
    if check_path(points, True) != "valid" or not box(*state["roi"]).covers(LineString(points)):
        return []
    if perimeter:
        visible = {w["id"] for w in state["walls"]["items"]}
        visible.update(row[0] for row in state["walls"]["linked_spans"])
        if not lines.keys() <= visible:
            return []
        return [dict(op="perimeter", faces=[a[0], d[0], b[0], c[0]],
                     why="Test continuity across interruptions using both pairs of witnessed faces")]
    return corners + [dict(op="close")]


class StrokeControl:
    """Offline CAD smoke test. Exercise witnessed joins or the largest enclosed native face."""
    def __init__(self):
        self.records = []
        self.lines = {}
        self.measured = []

    async def __call__(self, system, state, images):
        def remember(view):
            for i, x, y, r, b in view.get("strokes", []):
                self.lines[i] = LineString([(x, y), (r, b)])

        if "region_lines" in state:
            remember(state["region_lines"])
        for event in state.get("previous_actions", []):
            if isinstance(event.get("result"), dict):
                remember(event["result"])
        left, top, right, bottom = state["roi"]
        mid = (left+right)/2
        if state["turn"] == 1:
            for join in state.get("walls", {}).get("measured_junctions", []):
                if join["status"] == "over_limit":
                    why = (f"Witnessed faces {join['faces']} require {join['projection']} px of projection "
                           f"against limits of {join['limits']} px. Check the intervening wall direction.")
                    return json.dumps(dict(actions=[dict(op="abstain", why=why)]))
            self.measured = measured_corners(state, perimeter=system == CONDITIONAL_SYSTEM)
        if system != CONDITIONAL_SYSTEM and state["turn"] == 1 and state["turns_including_this"] >= 3:
            if self.measured:
                commands = []
                for item in state["dimensions"]["items"]:
                    if item["status"] == "associated":
                        points = item["text"] + [w["tip"] for w in item["witnesses"]]
                        view = LineString(points).buffer(16).intersection(box(*state["inspection_bounds"]))
                        commands.append(dict(op="inspect", bounds=view.bounds, why="Check the label and end marks"))
            else:
                commands = [dict(op="inspect", bounds=[left, top, mid, bottom], why="Read shorter strokes in west half"),
                            dict(op="inspect", bounds=[mid, top, right, bottom], why="Read shorter strokes in east half")]
        elif state["checks"]["status"] == "valid":
            evidence = ("Test of continuous dimensioned faces. Confirm any interruptions or returns."
                        if self.measured else "Largest enclosed observed native face")
            commands = [dict(op="finish", evidence=evidence,
                             uncertain=[dict(edge=i, reason="No semantic boundary interpretation in control")
                                        for i in range(len(state["vertices"]))])]
        elif self.measured:
            commands = self.measured
        else:
            faces = polygonize(unary_union(list(self.lines.values())))
            roi = box(left, top, right, bottom)
            face = max((p for p in faces if roi.covers(p)), key=lambda p: p.area, default=None)
            if face is None or face.area < .05*roi.area:
                commands = [dict(op="abstain", why="No substantial enclosed face on observed strokes")]
            else:
                points = list(face.simplify(.25).exterior.coords)[:-1]
                commands = [dict(op="add" if i else "start", xy=p) for i, p in enumerate(points)]
                commands.append(dict(op="close"))
        return json.dumps(dict(actions=commands))


async def v8(drawing, policy, provider, settings, *, v9=False, same_reply=False):
    """Production crop, request, parser, Shapely cleanup, verification and v8 fitting. No service cache."""
    started = monotonic()
    try:
        async with asyncio.timeout(settings.timeout_seconds):
            page = prepare_image(drawing.source, settings)
            crop = prepare_outline_crop(page.original, drawing.roi)
            prompt = outline_prompt(drawing.roi, crop.crop, *drawing.size, policy, "")
            evidence = None
            if v9:
                evidence = outline_v9.Evidence(drawing.roi, drawing.size, drawing.vectors,
                                               ConstructionEvidence.model_validate(drawing.construction))
                if not same_reply:
                    prompt += evidence.prompt(crop.crop)
            text = await provider(OUTLINE_SYSTEM_PROMPT, prompt, [("", crop.png), (CONTEXT, page.png)])
            parsed = parse_model_outline(text, settings.max_response_bytes)
            if parsed.roi_too_tight:
                result = dict(status="roi_too_tight", rings=[])
            else:
                result = refine_outline_polygons(
                    page.original, drawing.roi, crop.crop,
                    [[p.model_dump() for p in poly.points] for poly in parsed.polygons], drawing.vectors,
                    source=crop.source, cleanup="shapely", boundary_policy=policy, construction=evidence)
                result["rings"] = [[[p["x"], p["y"]] for p in poly["points"]] for poly in result["proposals"]]
    except Exception as exc:
        result = dict(status="failed", reason=failure(exc), rings=[])
    return dict(result, duration_ms=(monotonic()-started)*1000, tools=0, inspections=0)


def verify_run(directory):
    directory = directory.resolve()
    if directory.parent != ROOT.resolve():
        raise ValueError("private_run_required")
    index = read(directory / "complete.json")
    challenger = "v9" if any(k.endswith("-v9/result.json") for k in index["files"]) else "direct"
    expected = {"protocol.json", *(f"{r.case_id}-{n}-{m}/result.json" for _, r, n, m in schedule(challenger))}
    if set(index["files"]) != expected:
        raise ValueError("incomplete_run")
    for path, fingerprint in index["files"].items():
        if digest((directory / path).read_bytes()) != fingerprint:
            raise ValueError("capture_changed")
    protocol = read(directory / "protocol.json")
    if ("v9" in protocol) != (challenger == "v9"):
        raise ValueError("method_mismatch")
    if challenger == "v9":
        if protocol["v9"] != single_pass_plan(protocol):
            raise ValueError("v9_plan_changed")
        verify_receipts(directory, protocol, index, challenger)
    if protocol["cases"] != [r.metadata() for r in REGIONS]:
        raise ValueError("input_cohort_changed")
    for r in REGIONS:
        if digest((directory / f"{r.case_id}.png").read_bytes()) != protocol["pages"][r.case_id]:
            raise ValueError("page_changed")
    if "phase8" in protocol:
        verify_phase8(directory, protocol, index)
    return protocol


async def capture(options):
    live = options.mode == "live"
    single = getattr(options, "v9", False)
    same_reply = single and options.mode == "offline"
    if live != options.allow_live or (options.mode == "replay" or same_reply) != bool(options.run):
        raise ValueError("explicit_live_opt_in_or_replay_directory_required")
    limits = Limits(options.turns, options.tools, options.inspections, options.seconds)
    settings = dict(model=options.model, thinking_level=options.thinking, storage_backend="memory",
                    max_attempts=1, timeout_seconds=limits.seconds, max_output_tokens=8192)
    source_run = None
    legacy = False
    if options.run:
        source_run = verify_run(options.run)
        if source_run["mode"] != "live":
            raise ValueError("require_frozen_direct_live_capture")
        if same_reply and not ("phase8" in source_run or "v9" in source_run):
            raise ValueError("require_frozen_v8_control_arm")
        single = same_reply or "v9" in source_run
        legacy = source_run["prompt"] == LEGACY_SYSTEM
        if not single and source_run["prompt"] not in (LEGACY_SYSTEM, DIMENSION_SYSTEM, WALL_SYSTEM, CONSTRUCTION_SYSTEM,
                                        SYSTEM, PHASE6_SYSTEM, CONDITIONAL_SYSTEM):
            raise ValueError("unknown_direct_cad_protocol")
        if not single:
            limits = Limits(**source_run["limits"])
        settings = source_run["settings"]
    prompt = source_run["prompt"] if source_run else CONDITIONAL_SYSTEM
    if single:
        prompt = outline_v9.GUIDANCE
    config = Settings(**settings)
    budget = Budget(options.max_calls, options.max_usd, options.input_rate, options.output_rate)
    if live:
        required = len(REGIONS)*REPEATS*(2 if single else 1+limits.turns)
        if (options.max_calls < required or not math.isfinite(options.max_usd)
                or min(budget.input_rate, budget.output_rate) <= 0
                or required*budget.reservation > options.max_usd*1e6):
            raise ValueError("insufficient_call_or_cost_ceiling")
        if options.model == "gemini-4-neon":
            if budget.input_rate < 3 or budget.output_rate < 15:
                raise ValueError("rate_below_benchmark_tariff")
        elif not options.confirm_rates:
            raise ValueError("verify_custom_model_tariff")
    if prompt in (PHASE6_SYSTEM, CONDITIONAL_SYSTEM) and limits.turns not in (2, 3):
        raise ValueError("conditional_requires_two_or_three_turns")
    protocol = dict(mode=options.mode, settings=settings, limits=asdict(limits), repeats=REPEATS, budget=asdict(budget),
                    cases=[r.metadata() for r in REGIONS], pages={}, v8=ALGORITHM_VERSION,
                    prompt=prompt,
                    source={f.name: digest(f.read_bytes()) for f in Path(__file__).parent.glob("*.py")})
    if getattr(options, "phase8", False):
        protocol["phase8"] = phase8_plan(protocol)
    if single:
        protocol["limits"] = dict(turns=1, tools=0, inspections=0, seconds=settings["timeout_seconds"])
        protocol["v9"] = single_pass_plan(protocol)
        repo = Path(__file__).resolve().parents[3]
        for f in [*(repo / "backend/app").glob("outline*.py"), *(repo / "backend/app/prompts").glob("outline*.txt"),
                  repo / "backend/app/prompts/roof-outline-v1.txt", repo / "src/utils/outlineConstruction.ts",
                  repo / "src/utils/pdfVectorSegments.ts", repo / "scripts/render-outline-review-tiles.mjs"]:
            protocol["source"][f.relative_to(repo).as_posix()] = digest(f.read_bytes())
    ROOT.mkdir(exist_ok=True, parents=True)
    directory = Path(mkdtemp(prefix=options.mode+"-", dir=ROOT))
    print(directory, flush=True)
    if source_run:
        protocol["replayed"] = options.run.name
    started = monotonic()
    drawings = {}
    for r in REGIONS:
        drawing = prepare(r, directory / "sources", legacy=legacy)
        if single:
            # Validate the same browser payload as production before permitting a single dispatch.
            evidence = ConstructionEvidence.model_validate(drawing.construction)
            if any(p.x > drawing.size[0] or p.y > drawing.size[1]
                   for s in [*evidence.strokes, *evidence.labels] for p in (s.start, s.end)):
                raise ValueError("invalid_vector_geometry")
        drawings[r.case_id] = drawing
        protocol["pages"][r.case_id] = digest(drawing.source)
        (directory / f"{r.case_id}.png").write_bytes(drawing.source)
    protocol["setup_seconds"] = monotonic()-started
    write(directory / "protocol.json", protocol)
    hashes = {"protocol.json": digest((directory / "protocol.json").read_bytes())}
    semaphore = asyncio.Semaphore(3 if live else 1)
    client = live_client(options.env_file, settings) if live else None

    async def attempt(i, region, n, method):
        async with semaphore:
            key = f"{region.case_id}-{n}-{method}"
            folder = directory / key
            folder.mkdir()
            if live:
                provider = Live(client, config, budget, folder)
            elif source_run:
                saved = f"{region.case_id}-{n}-v8" if same_reply else key
                provider = Replay(read(options.run / saved / "result.json")["records"])
            else:
                provider = ArchivedFirstPass(i, n) if method == "v8" else StrokeControl()
            drawing = drawings[region.case_id]
            if method in ("v8", "v9"):
                result = await v8(drawing, region.boundary_policy, provider, config,
                                  v9=method == "v9", same_reply=same_reply)
            elif prompt in (PHASE6_SYSTEM, CONDITIONAL_SYSTEM):
                agent = ConditionalAgent(drawing, region.boundary_policy, limits, folder,
                                         phase7=prompt == CONDITIONAL_SYSTEM)
                result = await agent.run(provider)
            else:
                result = await Agent(drawing, region.boundary_policy, limits, folder,
                                     walls=prompt in (WALL_SYSTEM, CONSTRUCTION_SYSTEM, SYSTEM),
                                     construction=prompt in (CONSTRUCTION_SYSTEM, SYSTEM),
                                     verification=prompt == SYSTEM, phase7=False).run(provider)
            result.update(case_id=region.case_id, repeat=n, method=method, mode=options.mode, records=provider.records)
            write(folder / "result.json", result)
            hashes[key+"/result.json"] = digest((folder / "result.json").read_bytes())
            print(key, result["status"], result.get("reason", ""), f"{result['duration_ms']/1000:.1f}s",
                  "checks", budget.checks, "sent", budget.calls, flush=True)

    try:
        await asyncio.gather(*(attempt(*entry) for entry in schedule("v9" if single else "direct")))
    finally:
        if client:
            await client.aio.aclose()
            client.close()
    index = dict(files=hashes, budget=asdict(budget), elapsed_seconds=monotonic()-started)
    if source_run:
        differences = []
        for name in hashes:
            if not name.endswith("/result.json") or same_reply and name.endswith("-v9/result.json"):
                continue
            original, replay = read(options.run / name), read(directory / name)
            if any(original.get(k) != replay.get(k)
                   for k in ("status", "rings", "uncertain", "checks", "trace", "warnings", "proposals")):
                differences.append(name)
        index["replay_differences"] = differences
        print("Replay differences:", differences, flush=True)
    write(directory / "complete.json", index)
    verify_run(directory)
    return directory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["offline", "live", "replay", "score"])
    parser.add_argument("--run", type=Path)
    parser.add_argument("--reassess", action="store_true", help="Score current verification on frozen model drafts")
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--v9", action="store_true",
                        help="Compare single-pass v8/v9 offline --run LIVE_WITH_V8 or live --max-calls 24 --max-usd 5")
    parser.add_argument("--phase8", action="store_true",
                        help="Pin the A/F protocol for offline rehearsal or live --max-calls 48 --max-usd 10")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--max-calls", type=int, default=0)
    parser.add_argument("--max-usd", type=float, default=0)
    parser.add_argument("--model", default="gemini-4-neon")
    parser.add_argument("--thinking", default="low")
    parser.add_argument("--confirm-rates", action="store_true")
    parser.add_argument("--turns", type=int, choices=(2, 3), default=Limits.turns,
                        help="Two direct interactions, optionally a third for a disputed detail (default 3)")
    for option, default in (("input-rate", 3), ("output-rate", 15), ("tools", 48),
                            ("inspections", 6), ("seconds", 180)):
        parser.add_argument("--"+option, type=int, default=default)
    args = parser.parse_args()
    if args.v9 and (args.phase8 or args.mode not in ("offline", "live")):
        parser.error("--v9 is an alternative to --phase8 for offline and live captures")
    if args.phase8 and args.mode not in ("offline", "live"):
        parser.error("--phase8 applies to offline and live captures only")
    if args.reassess and args.mode != "score":
        parser.error("--reassess is for offline scoring only")
    if args.mode == "score":
        if not args.run or args.allow_live:
            parser.error("score requires --run and is offline only")
        from .score import score
        score(args.run, recheck=args.reassess)
    else:
        asyncio.run(capture(args))


if __name__ == "__main__":
    main()

