"""Post-freeze summary of the two Phase 8 arms. Never imported during generation."""

SECTIONS = {
    "251004-terrace": ("ashp-head", "green-roof-base", "gully-to-reentrant"),
    "tp17221-roof": ("hip-to-existing-wall", "east-to-south-return", "west-return"),
    "tp17202-north": ("north-abutment",),
    "tp17202-south": ("south-abutment",),
}


def section_result(row, section):
    if section is None:
        return "Unscored"
    if not row["valid"]:
        return "No draft"
    cell = "Match" if section["ok"] else "Miss"
    if section["flagged"]:
        source = section["warning_source"]
        cell += " · warning" if source == "other" else f" · warning ({source})"
    if section["precision_check"]:
        cell += " · inspection"
    return cell


def comparison(report):
    if "v9" in report:
        mode = report["mode"]
        title = {"offline": "Same v8 replies", "live": "Fresh live pairs", "replay": "Replay of live pairs"}[mode]
        methods = {"v8": "v8", "v9": "v9"}
        lines = [f"# Production v8 and v9 · {title}", "",
                 "[Inspect the drawings](comparison.html) · [Scores](report.json) · "
                 "[Protocol](protocol.json) · [Completion index](complete.json)", ""]
        if mode == "live":
            costs = [report["summary"][m]["estimated_usd"] for m in methods]
            estimate = "unavailable" if None in costs else f"${sum(costs):.6f}"
            lines += [f"{report['budget']['calls']} generations. Estimated spend is {estimate}. "
                      f"The ceiling was ${report['budget']['max_usd']:.2f}.", ""]
        else:
            lines += ["Offline comparison. No generations or token checks ran. "
                      "Timing excludes the original AI request.", ""]
        return tables(report, methods, lines, mode != "live")
    plan, budget = report["phase8"], report["budget"]
    rehearsal = plan["rehearsal"]
    methods = {"v8": "Saved v8" if rehearsal else "A · v8",
               "direct": "Stroke control" if rehearsal else "F · Direct CAD"}
    title = "Offline rehearsal" if rehearsal else "Live A versus F"
    lines = [f"# Phase 8 · {title}", "",
             "[Inspect the drawings](comparison.html) · [Scores](report.json) · "
             "[Protocol](protocol.json) · [Completion index](complete.json)", ""]
    if rehearsal:
        lines += ["**No fresh model results.** This checks saved v8 replies and a deterministic drawing control. "
                  "No token checks or generations ran. Timings and costs cannot predict live performance.", ""]
    else:
        totals = [report["summary"][m]["estimated_usd"] for m in methods]
        estimate = "unavailable" if None in totals else f"${sum(totals):.6f}"
        lines += [f"{budget['calls']} generations from {budget['checks']} reserved slots. "
                  f"The run allowed {plan['max_generations']} generations, with a maximum reservation of "
                  f"${plan['max_reserved_usd']:.5f} and a ${plan['ceiling_usd']} ceiling. "
                  f"Estimated spend is {estimate}.", ""]
        missing = [f"{cid} {n} {methods[m]}" for cid, case in report["cases"].items()
                   for n, pair in enumerate(case["attempts"], 1) for m in methods if not pair[m]["calls"]]
        if missing:
            lines += ["**Incomplete live coverage.** No generation for " + ", ".join(missing) + ".", ""]

    return tables(report, methods, lines, rehearsal)


def tables(report, methods, lines, rehearsal):
    lines += ["All attempts count, including failures and abstentions. Costs use reported token totals. "
              "A complete match requires full boundary coverage and every significant turn at that tolerance.", "",
              "| Method | Valid | Mean IoU | F1 at 5 px | F1 at 2 px | Median time | USD per attempt | Generations |",
              "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for m, name in methods.items():
        s = report["summary"][m]
        cost = s["estimated_usd_per_attempt"]
        price = "—" if rehearsal or cost is None else f"${cost:.4f}"
        time = "—" if rehearsal else f"{s['median_s']:.2f} s"
        lines.append(f"| {name} | {s['delivered']}/{s['attempts']} | {s['iou']:.2%} | "
                     f"{s['boundary_f1_5']:.2%} | {s['boundary_f1_2']:.2%} | {time} | {price} | {s['calls']} |")

    for px in (5, 2):
        lines += ["", f"## Regression checks at {px} px", "",
                  "| Region | Method | Valid | Mean F1 | Complete matches |",
                  "|---|---|---:|---:|---:|"]
        for cid, region in report["by_case"].items():
            for m, name in methods.items():
                r = region[m]
                lines.append(f"| {cid} | {name} | {r['delivered']}/{r['attempts']} | "
                             f"{r[f'boundary_f1_{px}']:.2%} | {r[f'full_match_{px}']}/{r['attempts']} |")
        lines += ["", "Read the ASHP head alongside the complete terrace. A nearby warning can come from "
                  "an adjoining edge. A precision check alone is an inspection, separate from a designer warning.", ""]
        if any({s["name"] for s in case["attempts"][0]["v8"]["compare"][str(px)]["stretches"]}
               != set(SECTIONS[cid]) for cid, case in report["cases"].items()):
            lines += ["**Incomplete section labels.** Check both private stretch files before interpreting coverage.", ""]
        lines += ["| Region | Section | Method | Run 1 | Run 2 | Run 3 |", "|---|---|---|---|---|---|"]
        for cid, case in report["cases"].items():
            for m, name in methods.items():
                rows = [pair[m] for pair in case["attempts"]]
                sections = [{s["name"]: s for s in row["compare"][str(px)]["stretches"]} for row in rows]
                for label in SECTIONS[cid]:
                    cells = [section_result(row, items.get(label)) for row, items in zip(rows, sections, strict=True)]
                    lines.append(f"| {cid} | {label} | {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"
