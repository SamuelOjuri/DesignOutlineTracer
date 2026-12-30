"""Independent held-out outline validation. Only 'capture' can send a drawing to a provider."""
import argparse
import asyncio
import json
from pathlib import Path

from ..contracts import ReferenceError
from ..outline_review_validation import VALIDATION_ROOT
from ..runner import read_bounded_json, write_json
from .phase13_capture import RUNS, capture, check_inputs, freeze
from .phase13_plan import Plan, approved_pack, audit, template


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    inspect = commands.add_parser("audit", help="Check the pack and optionally create a private plan template")
    inspect.add_argument("--template", action="store_true")
    inspect.add_argument("--check-inputs", action="store_true", help="Check PDF.js rendering and reference exteriors")
    prepare = commands.add_parser("freeze", help="Validate regions and freeze the inputs and references offline")
    prepare.add_argument("--plan", type=Path, required=True)
    for cmd in (inspect, prepare):
        cmd.add_argument("--validation-dir", type=Path, default=VALIDATION_ROOT)
    live = commands.add_parser("capture", help="Billable run on a previously frozen plan")
    live.add_argument("--allow-live", action="store_true", required=True)
    live.add_argument("--max-calls", type=int, required=True)
    live.add_argument("--max-usd", type=float, required=True)
    live.add_argument("--env-file", type=Path)
    report = commands.add_parser("score", help="Score frozen results against the supplied exteriors offline")
    for cmd in (live, report):
        cmd.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "audit":
        samples = approved_pack(args.validation_dir)
        result = audit(samples)
        if args.check_inputs:
            result["checked_inputs"] = len(asyncio.run(check_inputs(samples)))
        if args.template:
            RUNS.mkdir(parents=True, exist_ok=True)
            path = RUNS / "plan-template.json"
            blank = template(samples)
            if path.exists():
                if read_bounded_json(path) != blank:
                    raise ReferenceError("existing_template_differs_preserve_it_before_regenerating")
            else:
                write_json(path, blank)
            result["template"] = str(path)
    elif args.command == "freeze":
        plan = Plan.model_validate(read_bounded_json(args.plan))
        result = asyncio.run(freeze(approved_pack(args.validation_dir), plan))
    elif args.command == "capture":
        result = asyncio.run(capture(args.run, allow_live=args.allow_live, max_calls=args.max_calls,
                                     max_usd=args.max_usd, env_file=args.env_file))
    else:
        from .phase13_score import score
        result = score(args.run)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
