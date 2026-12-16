"""Paired review commands. Only outline-review-capture can construct a live provider."""
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
from tempfile import mkdtemp
from uuid import uuid4

from .contracts import ReferenceError, load_json
from .outline_benchmark import PRIVATE, REPOSITORY, load_outline_manifest, read_env_file
from .outline_review_scoring import Limits, score_pairs, study_schedule, unblind
from .outline_review_validation import (VALIDATION_ROOT, audit_validation, load_validation,
                                        reviewed_development_references)
from .runner import read_bounded_json, write_json


RUNS = PRIVATE.parent / "outline-review"
VERSION = "outline-review-benchmark-1"


def add_commands(commands):
    audit = commands.add_parser("outline-review-audit", help="Check the private validation pack offline")
    audit.add_argument("--validation-dir", type=Path, default=VALIDATION_ROOT)
    capture = commands.add_parser("outline-review-capture", help="Billable paired PDF.js capture with explicit opt-in")
    capture.add_argument("--allow-live", action="store_true")
    capture.add_argument("--max-calls", type=int, default=0)
    capture.add_argument("--env-file", type=Path)
    capture.add_argument("--held-out", type=Path, help="Approved, independently specified validation cases")
    capture.add_argument("--validation-dir", type=Path, default=VALIDATION_ROOT)
    capture.add_argument("--limits", type=Path, help="Frozen cost, latency and engineering criteria")
    replay = commands.add_parser("outline-review-replay", help="Offline development stress test using saved first replies")
    replay.add_argument("--since", default="2026-12-08")
    replay.add_argument("--checkpoint", choices=("diagnostics", "sections", "routes", "evidence"),
                        default="evidence", help="Identify the implementation stage in the frozen protocol")
    replay.add_argument("--targeted", action="store_true", help="Also run T, a one-view reason-directed probe")
    replay.add_argument("--isolate", action="store_true", help="Test each offered path on a fresh copy after review")
    for command in (replay, capture):
        command.add_argument("--case", action="append", dest="cases", help="Development region ID (repeatable)")
        command.add_argument("--runs", type=int, default=1, help="Repetitions per region")
        command.add_argument("--equal-budget", action="store_true", help="Also run diagnostic D")
    study = commands.add_parser("outline-review-study", help="Create blind tasks for a frozen capture")
    study.add_argument("--run", type=Path, required=True)
    study.add_argument("--designer", action="append", dest="designers", required=True)
    study.add_argument("--seed", type=int, required=True)
    score = commands.add_parser("outline-review-score", help="Offline paired report, including failures")
    score.add_argument("--run", type=Path, required=True)
    score.add_argument("--assessments", type=Path, help="Completed blinded assessment records")
    score.add_argument("--costs", type=Path, help="Dispatch ID to actual USD amount, including retries")
    score.add_argument("--stretches", type=Path, help="Private source-pixel labels for development scoring only")
    score.add_argument("--development-review", action="store_true",
                       help="Rescore a scripted run against the current hash-checked, reviewed development exteriors")
    score.add_argument("--baseline", type=Path, help="Earlier frozen scripted run of the same replies and settings")
    diagnose = commands.add_parser("outline-review-diagnose", help="Investigate private Phase 7 development searches")
    diagnose.add_argument("--run", type=Path, required=True)
    diagnose.add_argument("--stretches", type=Path, required=True, help="One confirmed development label set")


def _development(ids):
    manifest = load_outline_manifest()
    selected = [c for c in manifest.cases if c.split == "development" and (not ids or c.id in ids)]
    if not selected or ids and len(selected) != len(ids):
        raise ReferenceError("unknown_or_duplicate_development_case")
    # Regions on the same drawing belong to one job. This is true of the
    # four legacy development cases. Validation cases use project_group.
    cases, refs = [], {}
    for c in selected:
        cases.append(dict(case_id=c.id, job_id=c.source_sha256, tags=c.tags, split=c.split,
                          document=str(REPOSITORY / c.document), source_sha256=c.source_sha256,
                          page_index=c.page_index, roi_box=c.roi_box, boundary_policy=c.boundary_policy))
        refs[c.id] = dict(rings=c.reference.polygons, approved=c.status == "reviewed",
                          mm_per_px=None, tolerance_mm=None)
        if c.review:
            refs[c.id]["review"] = c.review.model_dump(mode="json")
        if c.reference.registration:
            refs[c.id]["registration"] = c.reference.registration.model_dump()
    return cases, refs


def _replies(case_id, runs, since, settings):
    from .outline_review_capture import ScriptedProvider

    replies = []
    for path in sorted((PRIVATE / "captures" / case_id).glob("*.json")):
        metadata = read_bounded_json(path)
        if (metadata["captured_at"] < since or metadata["model"] != settings.model
                or metadata.get("thinking_level") != settings.thinking_level):
            continue
        if metadata["case_id"] != case_id:
            raise ReferenceError("replay_case_mismatch")
        text = path.with_suffix(".txt").read_text(encoding="utf-8")
        replies.append(ScriptedProvider(metadata, text))
        if len(replies) == runs:
            return replies
    raise ReferenceError("insufficient_matching_first_pass_replies")


def _hash(path: Path):
    return sha256(path.read_bytes()).hexdigest()


def _protocol(settings, cases, arms, runs, mode, limits, cap):
    from backend.app.gemini import review_instructions
    from backend.app.outline_geometry import ALGORITHM_VERSION
    from backend.app.outline_service import PROMPT_VERSION

    app = REPOSITORY / "backend/app"
    return dict(
        schema_version=VERSION, run_id=uuid4().hex[:12], mode=mode, arms=arms, cases=cases, runs=runs,
        limits=limits, max_calls=cap,
        algorithm=ALGORITHM_VERSION, first_pass=PROMPT_VERSION,
        eligibility="usable first pass and deterministic issues, including complete rings",
        fixed="first three ranked issues, decision only",
        diagnostic="first two ranked views at high detail with 48 px context" if "D" in arms else None,
        model=settings.model, generation=settings.generation_settings,
        settings=settings.model_dump(include={"outline_cleanup", "max_attempts", "outline_review_max_calls",
                                              "outline_review_max_total_attempts", "outline_review_timeout_seconds",
                                              "timeout_seconds", "max_response_bytes", "structured_output", "json_mode"}),
        review_prompts=[sha256(review_instructions(final).encode()).hexdigest() for final in (False, True)],
        source_hashes={p.relative_to(REPOSITORY).as_posix(): _hash(p) for p in [
            *sorted(app.glob("outline*.py")), *sorted((app / "prompts").glob("*outline*.txt")),
            *sorted(Path(__file__).parent.glob("outline_review*.py")), Path(__file__).parent / "outline_metrics.py",
            app / "gemini.py", app / "service.py", REPOSITORY / "package-lock.json",
            REPOSITORY / "src/utils/pdfSource.ts", REPOSITORY / "src/utils/pdfVectorSegments.ts",
            REPOSITORY / "src/utils/outlineReviewTiles.ts", REPOSITORY / "scripts/render-outline-review-tiles.mjs",
        ]},
    )


async def _execute(directory, cases, settings, budget, arms, runs, replies, provider):
    from .outline_review_capture import run_pair
    from .outline_review_renderer import PdfJsRenderer

    pairs, receipts = {}, {}
    protocol = load_json((directory / "protocol.json").read_text(encoding="utf-8"))
    run_id = protocol["run_id"]
    for index, case in enumerate(cases):
        renderer = PdfJsRenderer(Path(case["document"]), case["source_sha256"], case["page_index"],
                                 case["roi_box"], directory / f"source-{index+1}")
        if case.get("source_size") and (
                case["source_size"] != [renderer.context.source_width, renderer.context.source_height]
                or case["source_rotation"] != renderer.context.render_rotation):
            raise ReferenceError("validation_page_frame_mismatch")
        for repeat in range(runs):
            pair_id = f"{run_id}-p{index+1:03d}-{repeat+1:03d}"
            selected = provider or replies[case["case_id"]][repeat]
            pair = await run_pair(case, renderer, selected, directory / pair_id, settings, budget,
                                  equal_budget="D" in arms, targeted="T" in arms,
                                  isolate=protocol.get("isolate", False),
                                  schema_version=protocol.get("review_schema", "outline-review-1"))
            pairs[pair_id] = _hash(directory / pair_id / "pair.json")
            if provider:
                for arm in pair["arms"].values():
                    receipts.update(dict.fromkeys(arm["call_ids"]))
    if len(receipts) != budget.spent:
        raise ReferenceError("dispatch_count_mismatch")
    write_json(directory / "costs-template.json", receipts)
    # A partial directory never has a completion index. It cannot silently
    # change the denominator of a later score or lead to a paid auto-resume.
    write_json(directory / "complete.json", dict(protocol_sha256=_hash(directory / "protocol.json"),
                                                references_sha256=_hash(directory / "references.json"),
                                                pairs=pairs, paid_attempts=budget.spent))
    return dict(status="complete", mode="live" if provider else "scripted", directory=str(directory),
                pairs=len(pairs), arms=arms, paid_attempts=budget.spent)


async def capture(arguments):
    live = arguments.command == "outline-review-capture"
    if live and (not arguments.allow_live or arguments.max_calls < 1):
        raise ReferenceError("live_capture_not_authorized")
    if not 1 <= arguments.runs <= 100:
        raise ReferenceError("invalid_repetition_count")
    from backend.app.config import Settings
    from backend.app.gemini import GeminiProvider
    from .outline_review_capture import CallBudget

    limits = {}
    if live and arguments.limits:
        limits = Limits.model_validate(read_bounded_json(arguments.limits)).model_dump()
    if live and arguments.held_out:
        if arguments.cases or not limits.get("max_mean_cost_usd") or not limits.get("max_p95_ms"):
            raise ReferenceError("held_out_requires_frozen_cases_and_limits")
        cases, refs = load_validation(arguments.validation_dir, arguments.held_out)
    else:
        cases, refs = _development(arguments.cases)
    arms = "ABCD" if arguments.equal_budget else "ABC"
    if not live and arguments.targeted:
        arms += "T"
    # Base success on attempt 1 costs at most 1+1+2(+2). A second base
    # attempt leaves at most one review attempt per arm, never a larger sum.
    required = len(cases) * arguments.runs * (6 if "D" in arms else 4)
    budget = CallBudget(arguments.max_calls if live else 0)
    if live and required > budget.maximum:
        raise ReferenceError("insufficient_call_cap_for_complete_pairs")
    if live and arguments.env_file:
        read_env_file(arguments.env_file)
    settings = Settings.from_env() if live else Settings(max_attempts=1)
    if live and not (settings.allow_live and settings.api_key and settings.api_key.get_secret_value().strip()):
        raise ReferenceError("provider_not_configured")
    if settings.outline_cleanup != "shapely":
        raise ReferenceError("benchmark_requires_shapely")
    # Keep experiments independent of public endpoints, API storage and
    # production enablement. The live opt-in still applies to every arm.
    settings = settings.model_copy(update=dict(outline_review_enabled=True, storage_backend="memory",
                                               deployment_mode="localhost_only"))
    replies = {} if live else {c["case_id"]: _replies(c["case_id"], arguments.runs, arguments.since, settings)
                               for c in cases}
    for case in cases:
        if _hash(Path(case["document"])) != case["source_sha256"]:
            raise ReferenceError("outline_source_hash_mismatch")
    mode = "live" if live else "scripted"
    protocol = _protocol(settings, cases, arms, arguments.runs, mode, limits, budget.maximum)
    checkpoint = getattr(arguments, "checkpoint", "live")
    protocol.update(checkpoint=checkpoint, isolate=not live and (arguments.isolate or arguments.targeted),
                    review_schema="outline-review-2" if checkpoint in ("evidence", "live") else "outline-review-1",
                    policies={"B": "fixed-1", "C": "adaptive-1" if live else "shortest-edge-1",
                              **({"T": "targeted-2"} if "T" in arms else {}),
                              **({"D": "preplanned-1"} if "D" in arms else {})},
                    reply_sha256={key: [sha256(json.dumps(
                        [p.metadata, p.text], sort_keys=True).encode()).hexdigest() for p in values]
                                  for key, values in replies.items()})
    RUNS.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix=datetime.now(timezone.utc).strftime(f"%Y%m%d-{mode}-"), dir=RUNS))
    write_json(directory / "protocol.json", protocol)
    write_json(directory / "references.json", refs)
    provider = GeminiProvider(settings) if live else None
    try:
        return await _execute(directory, cases, settings, budget, arms, arguments.runs, replies, provider)
    finally:
        if provider:
            await provider.close()


def _read_run(directory):
    directory = directory.resolve()
    if not directory.is_relative_to(RUNS.resolve()) or not (directory / "complete.json").is_file():
        raise ReferenceError("incomplete_or_nonprivate_run")
    index = load_json((directory / "complete.json").read_text(encoding="utf-8"))
    protocol_path, refs_path = directory / "protocol.json", directory / "references.json"
    if _hash(protocol_path) != index["protocol_sha256"] or _hash(refs_path) != index["references_sha256"]:
        raise ReferenceError("frozen_inputs_changed")
    protocol = load_json(protocol_path.read_text(encoding="utf-8"))
    refs = load_json(refs_path.read_text(encoding="utf-8"))
    run_id = protocol["run_id"]
    if len(run_id) != 12 or any(c not in "0123456789abcdef" for c in run_id):
        raise ReferenceError("invalid_run_id")
    expected = {f"{run_id}-p{i+1:03d}-{n+1:03d}": c
                for i, c in enumerate(protocol["cases"]) for n in range(protocol["runs"])}
    if protocol["schema_version"] != VERSION or set(index["pairs"]) != set(expected):
        raise ReferenceError("incomplete_paired_capture")
    pairs = []
    for name, case in expected.items():
        path = directory / name / "pair.json"
        if _hash(path) != index["pairs"][name]:
            raise ReferenceError("pair_changed")
        pair = load_json(path.read_text(encoding="utf-8"))
        if (pair["pair_id"] != name or pair["mode"] != protocol["mode"] or set(pair["arms"]) != set(protocol["arms"])
                or any(pair[k] != case[k] for k in ("case_id", "job_id", "split", "tags"))):
            raise ReferenceError("pair_identity_mismatch")
        pairs.append(pair)
    return protocol, refs, pairs, index["paid_attempts"]


def _costs(pairs, paid_attempts, path):
    receipts = load_json(path.read_text(encoding="utf-8"))
    arms = [a for p in pairs for a in p["arms"].values()]
    expected = {k for a in arms for k in a["call_ids"]}
    if (not isinstance(receipts, dict) or set(receipts) != expected or len(expected) != paid_attempts or
            any(type(v) not in (int, float) or not isfinite(v) or v < 0 for v in receipts.values())):
        raise ReferenceError("invalid_or_incomplete_cost_receipts")
    for arm in arms:
        arm["cost_usd"] = sum(receipts[k] for k in arm["call_ids"])
    return sum(receipts.values())


def _arm_history(directory, pair, name):
    """Compare physical menus, ignoring fresh run-scoped proposal and candidate IDs."""
    arm = pair["arms"][name]
    history = []
    for call_id in arm["call_ids"][pair["arms"]["A"]["calls"]:]:
        if not re.fullmatch(rf"{pair['pair_id']}-{name}-[0-9]+", call_id):
            raise ReferenceError("invalid_call_identity")
        path = directory / pair["pair_id"] / f"{call_id}-request.json"
        views = load_json(path.read_text(encoding="utf-8"))["request"]["observation"]["views"]
        history.append([(v["indices"], [(p["points"], p["rejection"], p["inferred_edges"]) for p in v["paths"]])
                        for v in views])
    return history


def _compare_replays(directory, protocol, pairs, baseline):
    previous, _, originals, _ = _read_run(baseline)
    if (protocol["mode"] != "scripted" or previous["mode"] != "scripted"
            or any(previous[k] != protocol[k] for k in ("algorithm", "first_pass", "model", "generation", "settings"))
            or previous.get("reply_sha256") and protocol.get("reply_sha256")
            and previous["reply_sha256"] != protocol["reply_sha256"]):
        raise ReferenceError("replay_protocol_mismatch")

    def keyed(items):
        result = {(p["case_id"], p["base_captured_at"]): p for p in items}
        if len(result) != len(items):
            raise ReferenceError("duplicate_replay")
        return result

    before, after = keyed(originals), keyed(pairs)
    if before.keys() != after.keys():
        raise ReferenceError("replay_set_mismatch")
    common = set(protocol["arms"]) & set(previous["arms"])
    counts = {name: dict(rings_changed=0, decisions_changed=0, menus_changed=0,
                         gained_menu=0, lost_menu=0) for name in sorted(common)}
    for key, pair in after.items():
        original = before[key]
        if (any(pair[k] != original[k] for k in ("source_image_hash", "render_version", "job_id"))
                or any(pair["arms"]["A"][k] != original["arms"]["A"][k] for k in ("rings", "status", "calls"))):
            raise ReferenceError("replay_first_pass_mismatch")
        for name, row in counts.items():
            earlier, current = original["arms"][name], pair["arms"][name]
            row["rings_changed"] += earlier["rings"] != current["rings"]
            row["decisions_changed"] += ([i["decision"] for i in earlier["issues"]]
                                         != [i["decision"] for i in current["issues"]])
            row["menus_changed"] += (_arm_history(baseline, original, name)
                                     != _arm_history(directory, pair, name))
            had = bool(earlier["diagnostics"].get("candidates"))
            has = bool(current["diagnostics"].get("candidates"))
            row["gained_menu"] += has and not had
            row["lost_menu"] += had and not has
    return dict(run_id=previous["run_id"], pairs=len(pairs), by_arm=counts)


def markdown(report):
    """Shareable aggregate only. Keep case IDs, observations and the study key private."""
    def fmt(number, decimals=3):
        return "—" if number is None else f"{number:.{decimals}f}"

    scripted = report["mode"] == "scripted"
    lines = [
        "# Paired outline review",
        "",
        ("**Scripted development replay.** Calls are simulated and elapsed machine times exclude model latency."
         if scripted else f"**Live capture.** The experiment dispatched {report['paid_attempts']} paid attempts."),
        "A is the original, B the fixed review and C the adaptive review. D is the optional preplanned comparison.",
        "Arms share one first pass. Each arm includes its first-pass cost. A dash means unavailable.",
        "",
        "| Arm | Pairs | Jobs | Failed | Deferred | IoU | F1 at 2 px | F1 at 5 px | False turns at 2 px | Lost turns at 2 px | Missing components |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, row in report["overall"].items():
        lines.append(f"| {name} | {row['n']} | {row['jobs']} | {row['failed']} | {row['deferred']} | "
                     f"{fmt(row['iou'])} | {fmt(row['boundary_f1_2px'])} | {fmt(row['boundary_f1_5px'])} | "
                     f"{row['false_turns_2px']} | {row['lost_turns_2px']} | {row['missing_components']} |")
    if "development_review" in report:
        lines += ["", "Scored against the reviewed development exteriors. The captured references are unchanged. "
                  "Drawing scales are nominal and physical acceptance remains unverified."]
    lines += ["", "| Arm | Calls | Mean USD | Median review ms | Machine p95 ms | Assessed | Unresolved | Median time to approval ms | Rebuilds |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name, row in report["overall"].items():
        lines.append(f"| {name} | {row['calls']} | {fmt(row['mean_cost_usd'], 4)} | "
                     f"{fmt(row['median_review_ms'], 0)} | {fmt(row['p95_ms'], 0)} | "
                     f"{row['assessed']} | {row['unresolved']} | {fmt(row['median_elapsed_ms'], 0)} | "
                     f"{fmt(row['manual_rebuild'], 0)} |")
    if any(row.get("menus") is not None for row in report["overall"].values()):
        lines += ["", "## Candidate availability", "",
                  "A path counts once per component and coordinate sequence. "
                  "The additional count excludes paths already seen. A menu is empty when no change is selectable.",
                  "", "| Arm | Views | Skipped issues | Empty | Initial paths | Additional paths | "
                  "Snap display limits | First cause of empty menus |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
        for name, row in report["overall"].items():
            menu = row["menus"]
            if menu is None:
                continue
            counts = menu["counts"]
            causes = ", ".join(f"{k.replace('_', ' ')} ({v})" for k, v in sorted(menu["first_blocker"].items()))
            lines.append(f"| {name} | {counts.get('views', 0)} | {counts.get('skipped', 0)} | "
                         f"{counts.get('empty', 0)} | {counts.get('initial_paths', 0)} | "
                         f"{counts.get('additional_paths', 0)} | {counts.get('snap_display_limited', 0)} | "
                         f"{causes or '—'} |")
        if "T" in report["overall"]:
            lines += ["", "C probes the shortest edge on a truncated view. T uses the recorded blocker to "
                      "choose one join or face. Both are scripted stress tests. Neither measures reviewer accuracy."]
    if "baseline" in report:
        change = report["baseline"]
        lines += ["", "## Change from frozen replay", "",
                  f"All {change['pairs']} original results matched. Counts are paired runs. "
                  "Menu gains and losses indicate whether any selectable alternative appeared.",
                  "", "| Arm | Rings changed | Decisions changed | Menus changed | Gained | Lost |",
                  "| --- | ---: | ---: | ---: | ---: | ---: |"]
        for name, row in change["by_arm"].items():
            lines.append(f"| {name} | {row['rings_changed']} | {row['decisions_changed']} | "
                         f"{row['menus_changed']} | {row['gained_menu']} | {row['lost_menu']} |")
    if "stretches" in report:
        tolerances = ", ".join(f"{v:g} px" for v in report["stretches"].get("tolerances_px", []))
        heading = "## Labelled stretches" + (f" at {tolerances}" if tolerances else "")
        lines += ["", heading, "",
                  "Each labelled stretch counts once per replay. A missing audit stays in the denominator. "
                  "Independent path trials measure availability. Only accepted selections can reach the designer.",
                  "", "| Labels | Arm | Problems | Inspected | Options available | Of inspected | "
                  "Initial | Gained on follow-up | Chosen correctly | Validated | Displayed |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]

        def fraction(rate):
            return f"{rate['count']}/{rate['total']}" if rate["total"] else "—"

        for status, arms in report["stretches"]["overall"].items():
            for name, row in arms.items():
                if name == "A" or not row["stretches"]:
                    continue
                lines.append(f"| {status} | {name} | {row['problems']} | {fraction(row['inspection'])} | "
                             f"{fraction(row['availability'])} | {fraction(row['among_inspected'])} | "
                             f"{row['initial']} | {row['follow_up_gain']} | {row['correct_choices']} | "
                             f"{row['validated']} | {row['displayed']} |")
    lines += ["", "## Paired changes by job", "",
              "| Candidate minus baseline | Median IoU change | Median time saved | 95% interval for time saved |",
              "| --- | ---: | ---: | ---: |"]
    for name, comparison in report["comparisons"].items():
        saving = comparison["median"]["elapsed_saving_pct"]
        interval = comparison["interval_95"]["elapsed_saving_pct"]
        bounds = f"{interval[0]:.1f}% to {interval[1]:.1f}%" if interval else "—"
        percent = "—" if saving is None else f"{saving:.1f}%"
        lines.append(f"| {name} | {fmt(comparison['median']['iou'], 5)} | {percent} | {bounds} |")
    blockers = report["gates"]["blockers"]
    messages = {
        "engineering_unconfirmed": "The frozen run has no engineering sign-off.",
        "requires_live_held_out": "The evaluation needs live results on unseen jobs.",
        "separate_nonblind_cohort": "Marked drawings and existing schemes require separate reporting.",
        "insufficient_independent_jobs_or_repeats": "Include at least two jobs and two runs per region.",
        "reference_unapproved": "A designer must approve all reference perimeters.",
        "unconfirmed_outcomes": "Some tasks lack an independently confirmed correct result.",
        "insufficient_designers_per_arm": "Each primary arm needs results from at least two designers.",
        "material_regression": "Review new missing roofs, silent losses of returns or unflagged scope errors.",
        "physical_limit_unknown_or_exceeded": "Physical tolerance is unverified or exceeded.",
        "cost_limit_unknown_or_exceeded": "Mean cost is unverified or exceeds the agreed limit.",
        "latency_limit_unknown_or_exceeded": "The p95 delay is unverified or exceeds the agreed limit.",
        "time_target_unproven_vs_A": "A 15% time saving against the original remains unproven.",
        "time_target_unproven_vs_B": "A 5% time saving against fixed review remains unproven.",
        "more_rebuilds_vs_A": "Adaptive review required more rebuilds than the original.",
        "more_rebuilds_vs_B": "Adaptive review required more rebuilds than fixed review.",
    }
    lines += ["", "## Pilot decision", "",
              "Keep review off pending the following checks." if blockers else "Ready for a pilot decision by the design team.",
              "", *(f"- {messages[item]}" for item in blockers)]
    return "\n".join(lines) + "\n"


def run_command(args):
    if args.command == "outline-review-audit":
        audit = audit_validation(args.validation_dir)
        return dict(status="ok" if audit["eligible"] else "blocked", **audit)
    if args.command in ("outline-review-capture", "outline-review-replay"):
        return asyncio.run(capture(args))
    protocol, refs, pairs, paid_attempts = _read_run(args.run)
    if args.command == "outline-review-diagnose":
        from .outline_review_failures import diagnose
        if protocol["mode"] != "scripted" or paid_attempts or any(c["split"] != "development" for c in protocol["cases"]):
            raise ReferenceError("diagnostic_requires_isolated_development_replay")
        refs = reviewed_development_references(protocol["cases"])
        report = diagnose(args.run, protocol, pairs, refs, read_bounded_json(args.stretches))
        report.update(run_id=protocol["run_id"], labels_sha256=_hash(args.stretches),
                      reference_sha256={k: v["registration"]["reference_sha256"] for k, v in refs.items()})
        path = Path(mkdtemp(prefix="diagnosis-", dir=args.run)) / "diagnosis.json"
        write_json(path, report)
        return dict(status="complete", report=str(path), **report["summary"])
    if args.command == "outline-review-study":
        schedule = study_schedule(pairs, args.designers, seed=args.seed)
        cases = {case["case_id"]: case for case in protocol["cases"]}
        for task in schedule["tasks"]:
            case = cases[task["case_id"]]
            task.update(page_index=case["page_index"], source_sha256=case["source_sha256"],
                        roi_box=case["roi_box"], boundary_policy=case["boundary_policy"],
                        boundary_notes=case.get("boundary_notes", ""))
        directory = args.run / "study"
        directory.mkdir()
        for key, value in schedule.items():
            write_json(directory / f"{key}.json", value)
        return dict(status="complete", directory=str(directory), tasks=len(schedule["tasks"]))
    assessments, total = None, None
    if args.assessments:
        key = load_json((args.run / "study/key.json").read_text(encoding="utf-8"))
        assessments = unblind({"key": key}, load_json(args.assessments.read_text(encoding="utf-8")))
    if args.costs:
        total = _costs(pairs, paid_attempts, args.costs)
    rescore = getattr(args, "development_review", False)
    if rescore:
        if protocol["mode"] != "scripted" or paid_attempts:
            raise ReferenceError("development_review_requires_scripted_run")
        refs = reviewed_development_references(protocol["cases"])
    report = score_pairs(pairs, refs, assessments=assessments, limits=protocol["limits"])
    if rescore:
        report["development_review"] = refs
    if getattr(args, "baseline", None):
        report["baseline"] = _compare_replays(args.run, protocol, pairs, args.baseline)
    if getattr(args, "stretches", None):
        from .outline_review_stretches import score_stretches
        if not protocol.get("isolate") or protocol["mode"] != "scripted":
            raise ReferenceError("stretch_scoring_requires_isolated_replay")
        labels = read_bounded_json(args.stretches)
        report["stretches"] = score_stretches(pairs, protocol["cases"], labels)
        report["stretches"]["tolerances_px"] = sorted({s["tolerance_px"] for s in labels["stretches"]})
        report["stretches"]["labels_sha256"] = _hash(args.stretches)
    report["checkpoint"] = protocol.get("checkpoint")
    report.update(schema_version=VERSION, mode=protocol["mode"], paid_attempts=paid_attempts,
                  total_billed_usd=total)
    directory = Path(mkdtemp(prefix="scores-", dir=args.run))
    write_json(directory / "report.json", report)
    (directory / "report.md").write_text(markdown(report), encoding="utf-8")
    return dict(status="complete", report=str(directory / "report.json"), mode=protocol["mode"],
                paid_attempts=paid_attempts, total_billed_usd=total, overall=report["overall"],
                gates=report["gates"], regressions=len(report["regressions"]))
