import argparse
import json
import logging
from pathlib import Path

from pydantic import ValidationError

from .contracts import TASKS, ReferenceError
from .evaluation import audit_manifest, check_fixtures, evaluate, load_manifest
from . import outline_area_trial, outline_mask_trial, outline_model_trial, outline_refine_trial
from .outline_benchmark import capture, markdown, review_sheets, score
from .runner import INPUT_VARIANTS, ROOT, read_bounded_json, run_reference


EVALUATION = ROOT.parents[1] / "docs/roi-evaluation"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline-first ROI reference tooling. Live runs send images to Google.")
    commands = parser.add_subparsers(dest="command", required=True)
    fixtures = commands.add_parser("fixtures", help="Validate synthetic response contracts without networking")
    fixtures.add_argument("--path", type=Path, default=EVALUATION / "response-fixtures.json")
    audit = commands.add_parser("audit", help="Report missing domain review and dataset coverage")
    audit.add_argument("--manifest", type=Path, default=EVALUATION / "manifest.json")
    evaluation = commands.add_parser("evaluate", help="Score one complete run set; never calls a provider")
    evaluation.add_argument("--manifest", type=Path, default=EVALUATION / "manifest.json")
    evaluation.add_argument("--runs", type=Path, required=True)
    evaluation.add_argument("--split", choices=("development", "held_out"), required=True)
    evaluation.add_argument("--iou-threshold", type=float, required=True)
    run = commands.add_parser("run", help="Prepare locally or explicitly authorize ONE billable request")
    run.add_argument("--image", type=Path, required=True)
    run.add_argument("--case-id", required=True)
    run.add_argument("--input-variant", choices=INPUT_VARIANTS, required=True)
    run.add_argument("--task", choices=TASKS, default="roof_roi")
    run.add_argument("--profile", choices=("reference", "json", "json-minimal"), default="reference")
    run.add_argument("--provider", choices=("developer", "vertex"), default="developer")
    run.add_argument("--parents", type=Path)
    run.add_argument("--prepare-only", action="store_true")
    run.add_argument("--allow-live", action="store_true")
    run.add_argument("--max-calls", type=int, default=0)
    run.add_argument("--max-output-tokens", type=int, default=4096)
    outline_capture = commands.add_parser(
        "outline-capture", help="Capture model outlines for the outline manifest (billable; explicit cap required)")
    outline_capture.add_argument("--case", action="append", dest="cases")
    outline_capture.add_argument("--runs", type=int, default=1)
    outline_capture.add_argument("--allow-live", action="store_true")
    outline_capture.add_argument("--max-calls", type=int, default=0)
    outline_capture.add_argument("--env-file", type=Path)
    outline_score = commands.add_parser("outline-score", help="Score geometry variants on captured outlines; never calls a provider")
    outline_score.add_argument("--variant", action="append", dest="variants")
    outline_score.add_argument("--since", help="Only captures at or after this ISO timestamp")
    outline_score.add_argument("--output", type=Path, help="Also write the JSON report here")
    outline_score.add_argument("--markdown", action="store_true", help="Print a Markdown table instead of JSON")
    outline_review = commands.add_parser("outline-review", help="Render reference review sheets; never calls a provider")
    outline_review.add_argument("--case", action="append", dest="cases")
    outline_review.add_argument("--output", type=Path, help="Directory for the sheets (default: private/outline/review)")
    area_capture = commands.add_parser(
        "area-check-capture", help="Paint roof-area masks for a frozen Phase 13 run (billable; explicit caps required)")
    area_capture.add_argument("--run", type=Path, required=True)
    area_capture.add_argument("--region", action="append", dest="regions")
    area_capture.add_argument("--allow-live", action="store_true")
    area_capture.add_argument("--max-calls", type=int, default=0)
    area_capture.add_argument("--max-usd", type=float, default=0)
    area_capture.add_argument("--env-file", type=Path)
    area_score = commands.add_parser("area-check-score", help="Score saved roof-area masks; never calls a provider")
    area_score.add_argument("--run", type=Path, required=True)
    area_score.add_argument("--markdown", action="store_true", help="Print Markdown tables instead of JSON")
    mask_capture = commands.add_parser(
        "mask-trial-capture", help="Paint development masks for conversion to outlines (billable; explicit caps required)")
    mask_capture.add_argument("--arm", action="append", dest="arms", choices=tuple(outline_mask_trial.LIVE_ARMS))
    mask_capture.add_argument("--runs", type=int, default=1, choices=(1, 2, 3))
    mask_capture.add_argument("--allow-live", action="store_true")
    mask_capture.add_argument("--max-calls", type=int, default=0)
    mask_capture.add_argument("--max-usd", type=float, default=0)
    mask_capture.add_argument("--env-file", type=Path)
    mask_score = commands.add_parser("mask-trial-score", help="Score saved masks as outlines; never calls a provider")
    mask_score.add_argument("--set", action="append", dest="sets", choices=("development", "december"))
    mask_score.add_argument("--markdown", action="store_true", help="Print Markdown tables instead of JSON")
    refine_capture = commands.add_parser(
        "refine-trial-capture", help="Ask about v8's flagged edges only (billable; explicit caps required)")
    refine_capture.add_argument("--set", dest="group", choices=("development", "december"), required=True)
    refine_capture.add_argument("--arm", action="append", dest="arms", choices=outline_refine_trial.ARMS, required=True)
    refine_capture.add_argument("--allow-live", action="store_true")
    refine_capture.add_argument("--max-calls", type=int, default=0)
    refine_capture.add_argument("--max-usd", type=float, default=0)
    refine_capture.add_argument("--env-file", type=Path)
    refine_score = commands.add_parser("refine-trial-score", help="Score selective refinement; never calls a provider")
    refine_score.add_argument("--set", dest="group", choices=("development", "december"), required=True)
    model_capture = commands.add_parser(
        "model-trial-capture", help="Run models side by side on the v8 workflow (billable; explicit caps required)")
    model_capture.add_argument("--arm", action="append", dest="arms", choices=tuple(outline_model_trial.ARMS))
    model_capture.add_argument("--case", action="append", dest="cases")
    model_capture.add_argument("--runs", type=int, default=3, choices=(1, 2, 3))
    model_capture.add_argument("--allow-live", action="store_true")
    model_capture.add_argument("--max-calls", type=int, default=0)
    model_capture.add_argument("--max-usd", type=float, default=0)
    model_capture.add_argument("--env-file", type=Path)
    model_capture.add_argument("--pairs", type=int, default=3, choices=(1, 2, 3), help="Regions run at the same time")
    commands.add_parser("model-trial-score", help="Score saved model comparisons; never calls a provider")
    arguments = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    try:
        if arguments.command == "outline-review":
            result = review_sheets(arguments.cases, output=arguments.output)
        elif arguments.command == "area-check-capture":
            result = outline_area_trial.capture(
                arguments.run, allow_live=arguments.allow_live, max_calls=arguments.max_calls,
                max_usd=arguments.max_usd, env_file=arguments.env_file, regions=arguments.regions)
        elif arguments.command == "area-check-score":
            result = outline_area_trial.score(arguments.run)
            if arguments.markdown:
                print(outline_area_trial.markdown(result))
                return 0
        elif arguments.command == "mask-trial-capture":
            result = outline_mask_trial.capture(
                outline_mask_trial.development_cases(), arguments.arms or list(outline_mask_trial.LIVE_ARMS),
                arguments.runs, allow_live=arguments.allow_live, max_calls=arguments.max_calls,
                max_usd=arguments.max_usd, env_file=arguments.env_file)
        elif arguments.command == "mask-trial-score":
            loaders = {"development": outline_mask_trial.development_cases, "december": outline_mask_trial.december_cases}
            rows = outline_mask_trial.evaluate([case for name in arguments.sets or loaders for case in loaders[name]()])
            if arguments.markdown:
                print(outline_mask_trial.markdown(rows))
                return 0
            result = {"rows": rows}
        elif arguments.command == "refine-trial-capture":
            result = outline_refine_trial.capture(
                outline_refine_trial.attempts(arguments.group), arguments.arms, allow_live=arguments.allow_live,
                max_calls=arguments.max_calls, max_usd=arguments.max_usd, env_file=arguments.env_file)
        elif arguments.command == "refine-trial-score":
            print(outline_refine_trial.markdown(outline_refine_trial.evaluate(outline_refine_trial.attempts(arguments.group))))
            return 0
        elif arguments.command == "model-trial-capture":
            result = outline_model_trial.capture(
                [case for case in outline_model_trial.cases() if not arguments.cases or case.id in arguments.cases],
                arguments.arms or ["neon", "carbon"], allow_live=arguments.allow_live, max_calls=arguments.max_calls,
                max_usd=arguments.max_usd, env_file=arguments.env_file, repeats=arguments.runs, pairs=arguments.pairs)
        elif arguments.command == "model-trial-score":
            print(outline_model_trial.markdown(outline_model_trial.score(outline_model_trial.cases())))
            return 0
        elif arguments.command == "outline-capture":
            result = capture(arguments.cases, arguments.runs, allow_live=arguments.allow_live,
                             max_calls=arguments.max_calls, env_file=arguments.env_file)
        elif arguments.command == "outline-score":
            report = score(arguments.variants, since=arguments.since)
            if arguments.output:
                arguments.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
            if arguments.markdown:
                print(markdown(report))
                return 0
            result = report
        elif arguments.command == "fixtures":
            result = check_fixtures(arguments.path)
        elif arguments.command == "audit":
            result = audit_manifest(load_manifest(arguments.manifest), arguments.manifest.parent)
        elif arguments.command == "evaluate":
            result = evaluate(arguments.manifest, arguments.runs, arguments.split, arguments.iou_threshold)
        else:
            directory, result = run_reference(
                arguments.image, case_id=arguments.case_id, input_variant=arguments.input_variant,
                task=arguments.task, profile=arguments.profile, provider=arguments.provider,
                parents=read_bounded_json(arguments.parents) if arguments.parents else None,
                prepare_only=arguments.prepare_only, allow_live=arguments.allow_live,
                max_calls=arguments.max_calls, max_output_tokens=arguments.max_output_tokens,
            )
            result = {"status": result["status"], "request_id": result["request_id"],
                      "error": result.get("error"), "artifacts": str(directory)}
        print(json.dumps(result, indent=2, allow_nan=False))
        return 2 if result.get("status") in ("error", "partial", "blocked") else 0
    except ReferenceError as error:
        print(json.dumps({"status": "error", "error": error.code}))
    except (ValidationError, OSError, ValueError, KeyError, TypeError):
        print(json.dumps({"status": "error", "error": "invalid_local_input_or_configuration"}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())