"""Post-freeze comparisons only. Nothing here is imported by the drawing agent."""
from collections import Counter
from itertools import combinations
from math import ceil, dist, isfinite
from statistics import fmean, median

from shapely.geometry import LineString, Point, Polygon

from ..outline_metrics import as_polygon, score_outline, _turns, _matched_turns
from ..outline_review_scoring import _missing, _valid
from ..outline_review_stretches import _extract, _matches


def polygons(geometry):
    if geometry.is_empty:
        return []
    if isinstance(geometry, Polygon):
        return [[list(line.coords) for line in [geometry.exterior, *geometry.interiors]]]
    return [p for part in getattr(geometry, "geoms", []) for p in polygons(part)]


def paths(geometry):
    if geometry.is_empty:
        return []
    if isinstance(geometry, LineString):
        return [list(geometry.coords)]
    return [p for part in getattr(geometry, "geoms", []) for p in paths(part)]


def unmatched(rings, reference, tolerance):
    # The selected Development regions each have one signed-off component.
    # Pick a whole ring before assigning turns, as in the benchmark.
    target = _turns(reference[0])
    components = [_turns(ring) for ring in rings]
    counts = [_matched_turns(turns, target, tolerance) for turns in components]
    chosen = counts.index(max(counts)) if counts else -1
    owners = {}
    turns = components[chosen] if components else []

    def match(i, seen):
        for j in sorted(range(len(target)), key=lambda k: dist(turns[i].point, target[k].point)):
            if j in seen or not _matched_turns([turns[i]], [target[j]], tolerance):
                continue
            seen.add(j)
            if j not in owners or match(owners[j], seen):
                owners[j] = i
                return True
        return False

    for i in range(len(turns)):
        match(i, set())
    return dict(extra=[t.point for j, group in enumerate(components) for i, t in enumerate(group)
                       if j != chosen or i not in owners.values()],
                lost=[t.point for j, t in enumerate(target) if j not in owners])


def uncertainty(row, rings):
    flags = []
    for item in row.get("uncertain", []):
        risks = ", ".join(item["risks"]).replace("_", " ")
        automatic = item.get("designer_check") or " ".join(item.get("dimension_review", []))
        reason = " ".join(dict.fromkeys(filter(None, [item["reason"], automatic])))
        flags.append((0, item["edge"], reason or risks, bool(item["reason"]) and row["mode"] != "offline"))
    for j, proposal in enumerate(row.get("proposals", [])):
        for edge in proposal["edges"]:
            if edge["ambiguous"] or edge["source"] == "unsupported":
                flags.append((j, edge["index"], "Edge evidence is ambiguous or unsupported", False))
    for issue in row.get("issues", []) + row.get("omitted_sections", []):
        if issue.get("decision", "defer") != "defer":
            continue
        j = row["proposal_ids"].index(issue["proposal_id"])
        start, end = issue["start_edge"], issue["end_edge"]
        if j < len(rings):
            for k in range((end-start) % len(rings[j])+1):
                flags.append((j, (start+k) % len(rings[j]), issue.get("explanation", "Skipped"), False))
    out = {}
    for j, i, reason, explicit in flags:
        if j < len(rings) and i < len(rings[j]):
            ring = rings[j]
            out[j, i] = dict(ring=j, edge=i, line=[ring[i], ring[(i+1) % len(ring)]],
                             reason=reason, explicit=explicit)
    for item in row.get("uncertain", []):
        flag = out.get((0, item["edge"]))
        if flag:
            # A model doubt can share an edge with an independent finding.
            # Under old protocols every raw risk was itself a flag.
            flag["automatic"] = bool(item.get("designer_check") if "classification" in item else item["risks"])
            flag.update({k: item[k] for k in ("classification", "finding", "at", "rule") if k in item})
    return list(out.values())


def stretch_metrics(rings, label, flags, precision=()):
    scope = LineString(label.scope)
    arcs = [p for ring in rings if (p := _extract(ring, label.scope))
            and scope.hausdorff_distance(LineString(p)) <= label.association_px]
    ok = len(arcs) == 1 and any(_matches(arcs[0], t, label.tolerance_px) for t in label.acceptable)
    corridor = scope.buffer(label.association_px, cap_style="flat")
    local = [f for f in flags if LineString(f["line"]).intersection(corridor).length > 0]
    # Preserve the original whole-edge proximity metric. Diagnose overlap
    # with an adjoining edge separately, without discounting a single flag.
    explicit = [f for f in local if f["explicit"]]
    automatic = any(f.get("automatic") for f in local)
    if automatic:
        source = "both" if explicit else "automatic"
    else:
        source = "model" if explicit else "other"
    centred = any(corridor.covers(LineString(f["line"]).interpolate(.5, normalized=True)) for f in explicit)
    return dict(name=label.stretch_id, scope=label.scope, ok=ok, flagged=bool(local),
                explicit=bool(explicit), kind=label.classification, warning_source=source if local else "none",
                model_midpoint_outside=bool(explicit) and not centred,
                precision_check=any(corridor.covers(Point(v["at"])) for v in precision))


def evaluate(row, reference, labels):
    valid = bool(row["rings"]) and _valid(row["rings"])
    rings = row["rings"] if valid else []
    score = score_outline(rings, reference).as_dict()
    for k in ("hausdorff", "mean_distance"):
        if not isfinite(score[k]):
            score[k] = None
    guess, truth = as_polygon(rings), as_polygon(reference)
    flags = uncertainty(row, rings)
    verification = row.get("checks", {}).get("verification")
    precision = (verification or {}).get("precision_checks", [])
    difference = dict(missing=polygons(truth.difference(guess)), excess=polygons(guess.difference(truth)))
    comparisons = {}
    for px in (2, 5):
        corners = unmatched(rings, reference, px)
        if (len(corners["extra"]) != score["false_turns"][f"{px}px"]
                or len(corners["lost"]) != score["lost_turns"][f"{px}px"]):
            raise ValueError("corner_marker_count_mismatch")
        comparisons[str(px)] = dict(
            **corners, incorrect=paths(guess.boundary.difference(truth.boundary.buffer(px))),
            absent=paths(truth.boundary.difference(guess.boundary.buffer(px))),
            stretches=[stretch_metrics(rings, label, flags, precision) for label in labels if label.tolerance_px == px])
    receipts = row.get("records", [])
    records = [r for r in receipts if r["dispatched"]]
    history = row.get("mode") == "historical"
    usage = {}
    for field in ("estimated_usd", "input_tokens", "output_tokens", "thinking_tokens"):
        usage[field] = (None if history or any(r.get(field) is None for r in records)
                        else sum(r[field] for r in records))
    # Include refused preflights and failed dispatches. Old captures did not time them separately.
    timed = not history and all("preflight_ms" in r for r in receipts if "slot" in r)
    usage["preflights"] = sum("preflight_ms" in r for r in receipts) if timed else None
    usage["preflight_ms"] = sum(r.get("preflight_ms", 0) for r in receipts) if timed else None
    usage["generation_ms"] = (sum(r["generation_ms"] for r in records)
                              if not history and all("generation_ms" in r for r in records) else None)
    stages = [t["observation"]["stage"] for t in row.get("trace", []) if "stage" in t["observation"]]
    actions = [event for turn in row.get("trace", []) for event in turn["events"]]
    return dict(status=row["status"], reason=row.get("reason", row.get("reason_code", "")),
                verification=verification,
                warnings=row.get("warnings", []), valid=valid, missing_components=_missing(rings, reference),
                rings=rings, draft=row.get("draft", []), closed=row.get("closed"), flags=flags,
                evidence=row.get("evidence", ""), score=score, diff=difference, compare=comparisons,
                duration_ms=row["duration_ms"], calls=row.get("calls", len(records)), stages=stages, **usage,
                tools=row.get("tools", 0), inspections=row.get("inspections", 0),
                review_tools=row.get("diagnostics", {}).get("tool_actions", 0),
                review_views=row.get("diagnostics", {}).get("inspected_sections", 0),
                tool_errors=[e["error"] for e in actions if "error" in e],
                operations=Counter(e["action"]["op"] for e in actions),
                mm_per_px=None, actual_usd=None, human_edits=None)


def summarize(rows):
    def total(field):
        values = [r[field] for r in rows]
        return sum(values) if None not in values else None

    durations = sorted(r["duration_ms"]/1000 for r in rows)
    valid = [r for r in rows if r["valid"]]
    summary = dict(attempts=len(rows), delivered=len(valid), statuses=Counter(r["status"] for r in rows),
                   missing_components=sum(len(r["missing_components"]) for r in rows),
                   timeouts=sum(r["reason"] == "timeout" for r in rows),
                   total_s=sum(durations), median_s=median(durations), p95_s=durations[ceil(.95*len(rows))-1],
                   flagged_edges=sum(len(r["flags"]) for r in rows),
                   model_flags=sum(f["explicit"] for r in rows for f in r["flags"]),
                   rejected_tools=sum(len(r["tool_errors"]) for r in rows),
                   stages=Counter(stage for r in rows for stage in r["stages"]),
                   **{k: total(k) for k in ("preflights", "preflight_ms", "generation_ms")},
                   **{k: total(k) for k in ("calls", "tools", "inspections", "input_tokens", "output_tokens",
                                            "thinking_tokens", "estimated_usd", "review_tools", "review_views")})
    cost = summary["estimated_usd"]
    summary["estimated_usd_per_attempt"] = cost / len(rows) if cost is not None else None
    for field in ("iou", "excess_area_px2", "missing_area_px2", "vertices"):
        summary[field] = fmean(r["score"][field] for r in rows)
    for field in ("mean_distance", "hausdorff"):
        summary[field] = fmean(r["score"][field] for r in valid) if valid else None
    summary["worst_px"] = max((r["score"]["hausdorff"] for r in valid), default=None)
    for px in (2, 5):
        for field in ("true_turns", "false_turns", "lost_turns", "boundary_f1"):
            aggregate = fmean if field == "boundary_f1" else sum
            summary[f"{field}_{px}"] = aggregate(r["score"][field][f"{px}px"] for r in rows)
        sections = [s for r in rows for s in r["compare"][str(px)]["stretches"]]
        summary[f"full_match_{px}"] = sum(r["score"]["boundary_f1"][f"{px}px"] == 1
                                          and not r["compare"][str(px)]["lost"]
                                          and not r["compare"][str(px)]["extra"] for r in rows)
        summary[f"sections_{px}"] = dict(total=len(sections), match=sum(s["ok"] for s in sections),
                                         mismatch_flagged=sum(not s["ok"] and s["flagged"] for s in sections),
                                         mismatch_explicit=sum(not s["ok"] and s["explicit"] for s in sections),
                                         correct_explicit=sum(s["ok"] and s["explicit"] for s in sections),
                                         correct_flagged=sum(s["ok"] and s["flagged"] for s in sections),
                                         **warning_breakdown(sections))
    return summary


def warning_breakdown(sections):
    correct = [s for s in sections if s["ok"]]
    missed = [s for s in sections if not s["ok"] and not s["flagged"]]
    return dict(correct_warning_sources=Counter(s["warning_source"] for s in correct),
                correct_model_only_midpoint_outside=sum(s["warning_source"] == "model" and
                                                         s["model_midpoint_outside"] for s in correct),
                correct_precision_checks=sum(s["precision_check"] for s in correct),
                mismatch_precision_only=sum(s["precision_check"] for s in missed),
                mismatch_without_flag_or_check=sum(not s["precision_check"] for s in missed))


def repeatability(rows):
    values = [score_outline(a["rings"], b["rings"]).boundary_f1["2px"]
              if a["valid"] and b["valid"] else 0. for a, b in combinations(rows, 2)]
    return dict(mean_pairwise_f1_2=fmean(values), pairwise_f1_2=values,
                unique_delivered_shapes=len({as_polygon(r["rings"]).normalize().wkb for r in rows if r["valid"]}))
