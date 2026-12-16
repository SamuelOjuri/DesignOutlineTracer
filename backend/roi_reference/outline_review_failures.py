"""Post-replay investigation of missing routes. No provider, new tiles or selectable edits."""
from collections import Counter
from hashlib import sha256
from itertools import pairwise
from math import dist
from pathlib import Path
from types import SimpleNamespace

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

import backend.app.outline_geometry as g
from backend.app.outline_models import OutlineResponse
from backend.app.outline_review_boundary import _connectors, _ink, assess_boundary
from backend.app.outline_review_dimensions import detect_dimensions
from backend.app.outline_review_geometry import _dot, _unclipped, measure_path, reliable, window
from backend.app.outline_review_graph import StrokeIndex, build_graph
from backend.app.outline_review_models import ReviewBounds, ReviewTile
from backend.app.outline_review_splice import Edit, _check_geometry, _splice

from .contracts import ReferenceError, load_json
from .outline_review_stretches import Labels, _bends, _extract, _matches, score_stretches


def _load(path):
    return load_json(path.read_text(encoding="utf-8"))


def _points(points):
    return [(p.x, p.y) for p in points]


def _component(graph, start):
    seen, stack = set(), [start]
    while stack:
        point = stack.pop()
        if point not in seen:
            seen.add(point)
            stack.extend(graph._adjacent.get(point, ()))
    return seen


def _displacement(ring, proposed, snap):
    # The splice check spends the movement budget from the cleaned model proposal, not the fit.
    original, candidate = Polygon(proposed), Polygon(ring)
    return dict(max_px=original.exterior.hausdorff_distance(candidate.exterior),
                limit_px=snap * (3 if len(ring) != len(proposed) else 5),
                symmetric_difference_fraction=original.symmetric_difference(candidate).area / original.area)


def _geometry_rejection(ring, fitted, proposed, bounds):
    try:
        _check_geometry(ring, fitted, proposed, bounds)
    except ValueError as exc:
        return str(exc)
    return None


def _joined_faces(path):
    """Counterfactual only. Extend each substantial transverse run to both opposing flanks."""
    if len(path) < 6:
        return
    axis = g._line(*path[:2])[0]
    if _dot(axis, g._line(*path[-2:])[0]) > -.99:
        return
    height = dist(path[0], path[-1])
    for i, (a, b) in enumerate(pairwise(path[1:-1]), 1):
        if dist(a, b) < height / 3 or abs(_dot(axis, g._line(a, b)[0])) > .1:
            continue
        p, q = g._meet(*path[:2], a, b), g._meet(*path[-2:], a, b)
        if p and q and len({path[0], p, q, path[-1]}) == 4:
            yield i, (path[0], p, q, path[-1])


def _gaps(a, b, index):
    """Only the missing intervals count when testing for corroborating ink."""
    axis = g._line(a, b)[0]
    end = dist(a, b)
    reached = 0.
    for lo, hi, _ in sorted(_unclipped(a, b, index)) + [(end, end, None)]:
        if lo > reached + g.EPS:
            yield tuple((a[0] + t * axis[0], a[1] + t * axis[1]) for t in (reached, lo))
        reached = max(reached, hi)


def _zoom_support(projections, tile, file):
    """Read-only contrast check in the tile's own pixels. Exclude cropped intervals."""
    if not projections:
        return []
    xx, xy, yx, yy, tx, ty = tile.source_to_tile
    with g._rgb(file.read_bytes()) as rgb, rgb.convert("L") as gray:
        raster = (gray.load(), (0, 0), *gray.size)
        if gray.size != (tile.width, tile.height):
            raise ReferenceError("diagnostic_tile_mismatch")
        results = []
        for projection in projections:
            for i, edge in enumerate(projection["edges"]):
                for gap in edge["gaps"]:
                    p, q = [(xx*x + yx*y + tx, xy*x + yy*y + ty) for x, y in gap]
                    if all(3 <= x < gray.width-3 and 3 <= y < gray.height-3 for x, y in (p, q)):
                        results.append(dict(leg=projection["leg"], edge=i, gap=gap,
                                            contrast=g._raster_support(p, q, *g._line(p, q)[1:], raster)))
        return results


def _probe(view, path, index, proposal, bounds, source, policy):
    """Use only the observed path and drawing. Evaluate independent objections, even after a veto."""
    snap = g._max_shift(bounds)
    raster = (source.gray.load(), source.origin, *source.gray.size)
    fitted, proposed = _points(proposal.points), _points(proposal.proposed_points)
    connectors = [dict(edge=i, support=_ink(path[i], path[i+1], index, raster))
                  for i in _connectors(path, 5 * snap)]
    gaps = []
    # Measure the interval between two connectors separately from the long face.
    # The recorded losses tell us whether the service actually rejected a gap.
    links = {row["edge"] for row in connectors}
    for i in sorted(links):
        if i + 2 in links and i >= 1 and i + 4 < len(path):
            ends = path[i], path[i+3]
            gaps.append(dict(points=ends, missing_px=measure_path(ends, index).unsupported_px,
                             gap_limit_px=3 * snap))
    projections = []
    indices = view["section_indices"]
    for i, points in _joined_faces(path):
        edit = Edit(proposal.id, indices[0], indices[-2], points)
        ring, _ = _splice(fitted, [edit])
        geometry = _geometry_rejection(ring, fitted, proposed, bounds)
        context = SimpleNamespace(id=view["view_id"], section=SimpleNamespace(path=path, reasons=view["audit_reasons"]),
                                  index=index, measurements=(), truncated=False, coverage_missing=False)
        assessment = assess_boundary(context, "diagnostic", points, measure_path(points, index), (),
                                     measure_path(path, index), 1 if g._area(fitted) > 0 else -1,
                                     policy, 5 * snap, source, ())
        projections.append(dict(leg=i, ring=ring, geometry_rejection=geometry,
                                boundary_rejection=assessment.rejection, transitions=assessment.transitions,
                                movement=_displacement(ring, proposed, snap) if not geometry or
                                geometry == "review_displacement_limit" else None,
                                edges=[dict(missing_px=measure_path((a, b), index).unsupported_px,
                                            gaps=list(_gaps(a, b, index)),
                                            support=_ink(a, b, index, raster)) for a, b in pairwise(points)]))
    return dict(connectors=connectors, intervening_gaps=gaps, projections=projections)


def _source(directory, number, case):
    folders = list((directory / f"source-{number}").glob("pdfjs-*"))
    if len(folders) != 1:
        raise ReferenceError("missing_diagnostic_source")
    folder = folders[0]
    context = _load(folder / "evidence.json")["context"]
    png = (folder / "source.png").read_bytes()
    digest = sha256(png).hexdigest()
    size = g._page_size(png)
    if (context["source_image_hash"] != digest or context["render_scale"] != 2 or context["render_rotation"] != 0
            or size != (context["source_width"], context["source_height"])
            or context["document_id"] != "document_" + case["source_sha256"]
            or context["page_index"] != case["page_index"]):
        raise ReferenceError("diagnostic_source_mismatch")
    bounds = g._bounds(case["roi_box"], *size)
    region = g._raster_region(bounds, *size)
    with g._rgb(png, region) as image:
        source = g.SourceRaster(image.convert("L"), region[:2], size)
    # Identical batches can be reused for another repetition under different issue IDs.
    cache = {}
    for path in sorted(folder.glob("pdfjs-*/evidence.json")):
        batch = _load(path)
        if batch["context"] != context:
            raise ReferenceError("diagnostic_source_mismatch")
        for i, raw in enumerate(batch["evidence"], 1):
            if raw["status"] != "available":
                continue
            tile = ReviewTile.model_validate(raw)
            file = path.parent / f"tile-{i}.png"
            if sha256(file.read_bytes()).hexdigest() != tile.png_sha256:
                raise ReferenceError("diagnostic_tile_mismatch")
            key = tile.png_sha256, tile.source_bounds.model_dump_json()
            if cache.setdefault(key, (tile, file))[0].strokes != tile.strokes:
                raise ReferenceError("diagnostic_tile_mismatch")
    return source, bounds, digest, cache


def _signature(view):
    return (view["graph"], view["limits"], view["losses"], view["reasons"], view["local_strokes"],
            [(c["points"], c["rejection"]) for c in view["candidates"] + view["filtered_candidates"]])


def _wider_spans(indices, stable):
    """Move one end at a time to the next reliable outside edge, leaving the ring open."""
    n = len(stable)
    for left in (True, False):
        span = list(indices)
        while len(span) < n:
            if left:
                span.insert(0, (span[0] - 1) % n)
            else:
                span.append((span[-1] + 1) % n)
            if stable[span[0] - 1] and stable[span[-1]]:
                yield span
                break


def _reanchor(views, proposal, tiles, annotations, bounds, radius):
    """Pool complete initial windows for an offline connectivity test. Never offer these paths."""
    fitted = _points(proposal.points)
    stable = [reliable(e) for e in proposal.edges]
    coverage = unary_union([box(t.source_bounds.left, t.source_bounds.top,
                                t.source_bounds.right, t.source_bounds.bottom) for t in tiles])
    strokes = {s.id: s for t in tiles for s in t.strokes if s.id not in annotations}
    index = StrokeIndex(list(strokes.values()))
    for view in views:
        view["wider_spans"] = []
        if view["blocker"] == "unstable_anchors":
            continue
        for indices in _wider_spans(view["indices"], stable):
            path = tuple(fitted[i] for i in indices)
            shape = LineString(path)
            covered = coverage.covers(shape.buffer(radius).intersection(box(*bounds)))
            trial = dict(indices=indices, covered=covered, alternatives=[])
            view["wider_spans"].append(trial)
            if not covered:
                continue
            graph = build_graph(index.query(window(path, radius)), path, radius)
            trial.update(limits=graph.limits, raw_paths=graph.stats["raw_paths"],
                         connected=path[-1] in _component(graph, path[0]))
            if graph.truncated:
                continue
            for route in graph.paths():
                if shape.hausdorff_distance(LineString(route)) > g.EPS:
                    edit = Edit(proposal.id, indices[0], indices[-2], route)
                    ring, _ = _splice(fitted, [edit])
                    trial["alternatives"].append(dict(ring=ring))


def _initial(view, tile, annotations, base, bounds, source):
    proposal = next(p for p in base.proposals if p.id == view["proposal_id"])
    fitted = _points(proposal.points)
    path = tuple(fitted[i] for i in view["section_indices"])
    snap = g._max_shift(bounds)
    graph_path = path
    if stops := view.get("fixed_flank_stops"):
        graph_path = (tuple(stops[0]), *path[1:-1], tuple(stops[1]))
    corridor = window(graph_path, 5 * snap)
    local = tuple(fn(a, b) for a, b, fn in zip(bounds, corridor, (max, max, min, min)))
    index = StrokeIndex([s for s in tile.strokes if s.id not in annotations])
    graph = build_graph(index.query(local), graph_path, 5 * snap)
    if (graph.stats != view["graph"] or list(graph.limits) != view["limits"] or graph.truncated
            or tuple(map(tuple, view["candidates"][0]["points"])) != path):
        raise ReferenceError("diagnostic_graph_mismatch")
    degrees = [len(graph._adjacent.get(p, ())) for p in (graph_path[0], graph_path[-1])]
    connected = graph_path[-1] in _component(graph, graph_path[0])
    options = []
    for candidate in view["candidates"] + view["filtered_candidates"]:
        if candidate["original"]:
            continue
        edit = Edit(proposal.id, view["section_indices"][0], view["section_indices"][-2],
                    tuple(map(tuple, candidate["points"])))
        ring, _ = _splice(fitted, [edit])
        geometry = _geometry_rejection(ring, fitted, _points(proposal.proposed_points), bounds)
        options.append(dict(candidate_id=candidate["candidate_id"], kind=candidate["kind"],
                            geometry_rejection=geometry, isolation=candidate.get("isolation"),
                            rejection=candidate["rejection"], hidden=candidate in view["filtered_candidates"],
                            turn_delta=len(_bends(edit.points)) - len(_bends(path)),
                            ring=ring, valid_polygon=Polygon(ring).is_valid))
    return dict(issue_id=view["issue_id"], proposal_id=proposal.id, indices=view["section_indices"],
                blocker=view["blocking_reason"], losses=view["losses"], degrees=degrees,
                original_gaps_px=[measure_path((a, b), index).unsupported_px for a, b in pairwise(path)],
                connected=connected, raw_paths=graph.stats["raw_paths"], alternatives=options,
                labels=len(tile.labels or []), strokes=len(tile.strokes), size=[tile.width, tile.height],
                measurement=view["candidates"][0]["boundary"]["measurement"], extensions=[
                    dict(point=t.point, gap_px=t.gap_px, strokes=t.stroke_ids) for t in graph.targets
                    if t.kind == "extension" and not t.clipped and t.gap_px <= 3 * snap][:32],
                **_probe(view, path, index, proposal, bounds, source, base.boundary_policy))


def _trace(directory, pair, source, bounds, digest, cache):
    folder = directory / pair["pair_id"]
    if (not pair["initial_evidence_sha256"] or pair["initial_evidence_by_arm"] !=
            {k: pair["initial_evidence_sha256"] for k in pair["arms"] if k != "A"}):
        raise ReferenceError("unequal_initial_diagnostics")
    base = OutlineResponse.model_validate(_load(folder / "A.json")["response"])
    original = pair["arms"]["A"]
    if (base.source_image_hash != digest or pair["source_image_hash"] != digest
            or [p.id for p in base.proposals] != original["proposal_ids"]
            or [[list(pt) for pt in _points(p.points)] for p in base.proposals] != original["rings"]):
        raise ReferenceError("diagnostic_proposal_mismatch")
    snap = g._max_shift(bounds)
    first, followups = {}, []
    for arm in sorted(set(pair["arms"]) - {"A"}):
        result = pair["arms"][arm]
        batches = _load(folder / f"{arm}.json")["batches"]
        tiles = {}
        for batch in batches:
            for meta in batch["evidence"]:
                key = meta["png_sha256"], ReviewBounds.model_validate(meta["source_bounds"]).model_dump_json()
                tile, file = cache.get(key, (None, None))
                if (not tile or tile.vector_status != "complete" or
                        tile.model_dump(mode="json", exclude={"tile_id", "strokes"}) !=
                        {k: v for k, v in meta.items() if k != "tile_id"}):
                    raise ReferenceError("diagnostic_tile_mismatch")
                tiles[batch["step"], meta["tile_id"]] = tile, file
        annotations = set()
        if arm == "B":
            for tile, _ in tiles.values():
                annotations.update(detect_dimensions(tile, base.proposals, None, 5 * snap).annotation_ids)
        elif {v["issue_id"] for v in result["review_trace"] if not v["skipped"] and v["initial"]} != set(first):
            raise ReferenceError("diagnostic_requires_shared_initial_issues")
        for view in result["review_trace"]:
            if view["skipped"]:
                continue
            issue = view["issue_id"]
            tile, file = tiles[1 if view["initial"] else 2, view["focus_id"]]
            if len(tile.strokes) != view["received_strokes"] or not view["coverage_complete"]:
                raise ReferenceError("incomplete_diagnostic_view")
            if arm == "B":
                first[issue] = view, tile, _initial(view, tile, annotations, base, bounds, source)
                continue
            if issue not in first:
                raise ReferenceError("diagnostic_requires_shared_initial_issues")
            prior, initial_tile, analysis = first[issue]
            if view["initial"]:
                if _signature(prior) != _signature(view) or initial_tile != tile:
                    raise ReferenceError("unequal_initial_diagnostics")
                continue
            previous_strokes = {s.id: s for s in initial_tile.strokes}
            if any(s.id in previous_strokes and previous_strokes[s.id] != s for s in tile.strokes):
                raise ReferenceError("diagnostic_tile_mismatch")
            followups.append(dict(arm=arm, issue_id=issue, detail=view["detail"],
                                  new_strokes=sum(s.id not in previous_strokes for s in tile.strokes),
                                  labels=len(tile.labels or []), strokes=len(tile.strokes), size=[tile.width, tile.height],
                                  zoom_support=_zoom_support(analysis["projections"], tile, file),
                                  changed=_signature(prior) != _signature(view)))
    views = [item[2] for item in first.values()]
    if len(base.proposals) != 1:
        raise ReferenceError("diagnostic_requires_single_exterior")
    _reanchor(views, base.proposals[0], [item[1] for item in first.values()], annotations, bounds, 5 * snap)
    return dict(pair_id=pair["pair_id"], case_id=pair["case_id"],
                reliable_edges=[[i for i, e in enumerate(p.edges) if reliable(e)] for p in base.proposals],
                skipped=sum(v["skipped"] for v in pair["arms"]["B"]["review_trace"]),
                views=views, followups=followups), base, snap


def _matches_label(ring, label):
    path = _extract(ring, label.scope)
    return any(_matches(path, target, label.tolerance_px) for target in label.acceptable)


def _compare(row, base, snap, ref, labels):
    # Only here do target coordinates enter the analysis. The probes have already finished.
    if len(base.proposals) != 1 or len(ref["rings"]) != 1:
        raise ReferenceError("diagnostic_requires_single_exterior")
    if any(not _matches(_extract(ref["rings"][0], label.scope), target, 1e-5)
           for label in labels for target in label.acceptable):
        raise ReferenceError("diagnostic_label_reference_mismatch")
    proposal = base.proposals[0]
    fitted = _points(proposal.points)
    truth = Polygon(ref["rings"][0]).exterior
    row["target_movement"] = _displacement(ref["rings"][0], _points(proposal.proposed_points), snap)
    problems = [label for label in labels if label.classification == "correction_required"
                and not _matches_label(fitted, label)]
    row["problems"] = [label.stretch_id for label in problems]
    # A complete inspection is not necessarily editable. A point outside the
    # tolerance of the entire reference cannot match if every span fixes it.
    movable = {i for view in row["views"] if view["blocker"] != "unstable_anchors"
               for i in view["indices"][1:-1]}
    row["fixed_misses"] = {}
    for label in problems:
        portion = _extract(fitted, label.scope)
        locked = [i for i, p in enumerate(fitted) if i not in movable and p in portion
                  and truth.distance(Point(p)) > label.tolerance_px]
        if locked:
            row["fixed_misses"][label.stretch_id] = locked
    for view in row["views"]:
        view["fixed_ends_px"] = [truth.distance(Point(fitted[i]))
                                 for i in (view["indices"][0], view["indices"][-1])]
        wider = [a for trial in view["wider_spans"] for a in trial["alternatives"]]
        for candidate in view["alternatives"] + view["projections"] + wider:
            candidate["matches_missing"] = [label.stretch_id for label in problems
                                            if _matches_label(candidate["ring"], label)]
            candidate["lost_matches"] = [label.stretch_id for label in labels if label.acceptable and
                                         _matches_label(fitted, label) and not _matches_label(candidate["ring"], label)]


def diagnose(directory: Path, protocol, pairs, refs, labels):
    """Compare shared initial searches once per pair, then account for every follow-up."""
    if (protocol["mode"] != "scripted" or protocol.get("checkpoint") != "evidence"
            or not protocol.get("isolate") or any(c["split"] != "development" for c in protocol["cases"])):
        raise ReferenceError("diagnostic_requires_isolated_development_replay")
    entries = Labels.model_validate(labels).stretches
    if (any(label.status != "confirmed" for label in entries) or len({s.tolerance_px for s in entries}) != 1
            or {s.case_id for s in entries} != set(refs)):
        raise ReferenceError("diagnostic_requires_confirmed_labels")
    rows = []
    for number, case in enumerate(protocol["cases"], 1):
        resources = _source(directory, number, case)
        cid = case["case_id"]
        for pair in pairs:
            if pair["case_id"] != cid:
                continue
            row, base, snap = _trace(directory, pair, *resources)
            _compare(row, base, snap, refs[cid], [s for s in entries if s.case_id == cid])
            rows.append(row)
        resources[0].gray.close()
    result = score_stretches(pairs, protocol["cases"], labels)
    initial = [v for r in rows for v in r["views"]]
    extra = [v for r in rows for v in r["followups"]]
    options = [c for v in initial for c in v["alternatives"]]
    probes = [p for v in initial for p in v["projections"]]
    spans = [s for v in initial for s in v["wider_spans"]]
    wider = [a for s in spans for a in s["alternatives"]]
    if sum(len(r["problems"]) for r in rows) != result["overall"]["confirmed"]["B"]["problems"]:
        raise ReferenceError("diagnostic_label_association_mismatch")
    summary = dict(pairs=len(rows), tolerance_px=entries[0].tolerance_px,
                   problems=sum(len(r["problems"]) for r in rows), initial_views=len(initial),
                   fixed_misses=sum(len(r["fixed_misses"]) for r in rows),
                   skipped_initial=sum(r["skipped"] for r in rows),
                   blockers=dict(Counter(v["blocker"] or "selectable" for v in initial)),
                   graph_paths=sum(v["raw_paths"] for v in initial),
                   anchor_counts=dict(Counter(sum(d > 0 for d in v["degrees"]) for v in initial)),
                   disconnected_with_both_anchors=sum(all(v["degrees"]) and not v["connected"] for v in initial),
                   alternatives=len(options), hidden=sum(c["hidden"] for c in options),
                   outcomes=dict(Counter(c["rejection"] or "selectable" for c in options)),
                   matching_alternatives=sum(bool(c["matches_missing"]) for c in options),
                   followups=len(extra), changed_searches=sum(v["changed"] for v in extra),
                   new_strokes=sum(v["new_strokes"] for v in extra),
                   wider_spans=len(spans), wider_complete=sum(s["covered"] and not s["limits"] for s in spans),
                   wider_alternatives=len(wider), wider_matches=sum(bool(c["matches_missing"]) for c in wider),
                   diagnostic_projections=len(probes),
                   matching_projections=sum(bool(c["matches_missing"]) for c in probes),
                   availability=result["overall"]["confirmed"]["B"]["availability"])
    return dict(schema_version="outline-failures-1", summary=summary, rows=rows)
