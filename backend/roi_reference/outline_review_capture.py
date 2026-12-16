"""Run a paired experiment using isolated copies of the production operation ledger.

Only this adapter knows about the fixed policies. The production controller
issues all IDs, builds every menu and validates every selected route.
"""
from copy import copy, deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import dist
from pathlib import Path
from time import monotonic
from uuid import uuid4

from backend.app import outline_geometry as g
from backend.app.config import Settings
from backend.app.errors import RoiError
from backend.app.gemini import OUTLINE_SYSTEM_PROMPT, ProviderResult
from backend.app.images import prepare_image
from backend.app.outline_models import OutlineInput, OutlineResponse
from backend.app.outline_review_actions import FinishReview
from backend.app.outline_review_models import OutlineReviewNeedsEvidence, OutlineReviewStart, ReviewTile
from backend.app.outline_review_parser import parse_review_turn
from backend.app.outline_review_service import OutlineReviewRunState
from backend.app.outline_service import OutlineService, parse_model_outline
from backend.app.service import RoiService, digest

from .contracts import ReferenceError
from .runner import read_bounded_json, write_json


class ReviewTrace:
    """Private issue history. Audit-only rows account for issues skipped by the view budget."""

    def __init__(self, pair_id: str, arm: str):
        self.pair_id = pair_id
        self.arm = arm
        self.audits = {}
        self.views = {}
        self.latest = {}
        self.decisions = {}
        self.dispatched = False

    def __call__(self, event: dict):
        key = event["proposal_id"], event["issue_id"]
        data = {k: v for k, v in event.items() if k != "event"}
        if event["event"] == "audit":
            data["audit_reasons"] = data.pop("reasons", [])
            self.audits[key] = data
        elif event["event"] == "view":
            previous = self.latest.get(key)
            self.latest[key] = event["view_id"]
            self.views[event["view_id"]] = dict(data, previous_view_id=previous, initial=not self.dispatched)
        elif event["event"] == "decision":
            self.decisions[key] = data

    def records(self):
        rows = []
        for view in [*self.views.values(), *(v for k, v in self.audits.items() if k not in self.latest)]:
            key = view["proposal_id"], view["issue_id"]
            current = self.latest.get(key) == view.get("view_id")
            row = dict(self.audits.get(key, {}), **view)
            row.update(pair_id=self.pair_id, arm=self.arm, latest=current,
                       skipped=key not in self.latest, decision_result=self.decisions.get(key) if current else None)
            rows.append(row)
        return rows

    def target(self, observation):
        """One follow-up, like the shortest-edge control. Use only issued section IDs."""
        for view in observation["views"]:
            trace = self.views[view["view_id"]]
            reason = trace["blocking_reason"]
            if not reason:
                continue
            proposal = next(p for p in observation["proposals"] if p["proposal_id"] == view["proposal_id"])
            face = any(term in reason for term in ("face", "parallel", "stroke", "vector", "limit", "graph_"))
            for kind in (("edge", "corner") if face else ("corner", "edge")):
                focus = trace.get(f"focus_{kind}")
                ids = proposal[f"{kind}_ids"]
                owners = proposal.get(f"{kind}_owners")
                if (focus is not None and 0 <= focus < len(ids)
                        and (owners is None or owners[focus] == view["section_id"])):
                    return _closer(dict(observation, views=[dict(view, section_id=ids[focus])]), 1)
        return _closer(observation, 1)


class OptionTrials:
    """Post-run diagnostic. Snapshot each menu before a new view can invalidate it.

    Never run validation inside the timed provider turn. The controller's
    image is borrowed only until the transition ends, so reconstruct the
    original raster once the arm has completed.
    """

    def __init__(self, state):
        self.state = state
        self.pending = {}

    def observe(self, observation, trace):
        tools = self.state.tools
        for view in observation["views"]:
            record = trace.views[view["view_id"]]
            for path in view["paths"]:
                cid = path["candidate_id"]
                if path["original"] or cid in self.pending:
                    continue
                candidate = next(c for c in record["candidates"] if c["candidate_id"] == cid)
                # A follow-up replaces the index and may update the view map
                # and add preview IDs. Freeze those containers for this menu.
                snapshot = copy(tools)
                snapshot._source, snapshot._recorder, snapshot._tiles = None, None, {}
                snapshot._views = {key: replace(v, routes=v.routes.copy(), evidence=v.evidence.copy(),
                                                points=v.points.copy()) for key, v in tools._views.items()}
                snapshot.sections = tools.sections.copy()
                snapshot._witnesses = tools._witnesses.copy()
                snapshot._annotations = tools._annotations.copy()
                snapshot._dimensions = {k: v.copy() for k, v in tools._dimensions.items()}
                snapshot._coverage = {k: v.copy() for k, v in tools._coverage.items()}
                self.pending[cid] = snapshot, candidate, view["section_id"]

    def run(self):
        if not self.pending:
            return
        source = self.state._source()
        with source.gray:
            for cid, (snapshot, candidate, sid) in self.pending.items():
                tools = deepcopy(snapshot)
                turn = FinishReview(
                    **tools._scope.model_dump(), operation="finish_review",
                    decisions=[dict(issue_id=sid, decision="select", candidate_id=cid,
                                    reason_code="isolated_option", explanation="Independent offline option check.",
                                    evidence_ids=candidate["required_evidence_ids"])],
                )
                with tools.rendering(source, {}):
                    result = tools.finish(turn)
                proposal = next((p for p in result.proposals if p.id == tools.sections[sid].proposal_id), None)
                candidate["isolation"] = dict(
                    accepted=result.status == "revised", reason=result.reason_code,
                    points=[(p.x, p.y) for p in proposal.points] if proposal else None,
                )


@dataclass
class CallBudget:
    maximum: int
    spent: int = 0

    def reserve(self):
        if self.spent >= self.maximum:
            raise RoiError("call_budget_exceeded", 429)
        self.spent += 1


def _closer(observation: dict, limit: int) -> ProviderResult:
    return ProviderResult(json.dumps(dict(
        review_id=observation["review_id"], draft_revision=observation["draft_revision"],
        actions=[dict(operation="inspect_section", section_id=v["section_id"],
                      proposal_id=v["proposal_id"], detail="high", context_px=48)
                 for v in observation["views"][:limit]],
    )))


class ScriptedProvider:
    """Exercise route selection even when it makes the answer worse. Never reads a reference."""

    def __init__(self, metadata: dict, text: str):
        self.metadata = metadata
        self.text = text

    async def generate_with_context(self, image, prompt, schema, context_image):
        if self.metadata["prompt_sha256"] != sha256((OUTLINE_SYSTEM_PROMPT + prompt).encode()).hexdigest():
            raise RoiError("replay_prompt_mismatch")
        if self.metadata["outcome"] == "provider_error":
            raise RoiError(self.metadata["error"]["code"])
        return ProviderResult(self.text, self.metadata.get("finish_reason", "STOP"))

    async def generate_outline_review(self, observation, images, *, final_only):
        if not final_only:
            # Probe a genuinely different window on dense pages. The fixed
            # diagnostic always re-inspects the top spans, even if truncated.
            first = observation["views"][0]
            if first["truncated"]:
                proposal = next(p for p in observation["proposals"] if p["proposal_id"] == first["proposal_id"])
                issue = next(i for i in observation["issues"] if i["section_id"] == first["section_id"])
                ring = proposal["points"]
                edge = min(issue["disputed_edges"], key=lambda i: dist(ring[i], ring[(i+1) % len(ring)]))
                window = dict(first, section_id=proposal["edge_ids"][edge])
                return _closer(dict(observation, views=[window]), 1)
            return _closer(observation, 1)
        decisions = []
        for view in observation["views"]:
            option = next((p for p in view["paths"] if not p["original"] and not p["rejection"]), None)
            decision = dict(issue_id=view["section_id"], decision="select" if option else "defer",
                            reason_code="scripted_probe", explanation="Offline candidate availability test.",
                            evidence_ids=[view["view_id"]])
            if option:
                decision["candidate_id"] = option["candidate_id"]
                decision["evidence_ids"] = option.get("required_evidence_ids") or [view["view_id"]]
            decisions.append(decision)
        return ProviderResult(json.dumps(dict(operation="finish_review", decisions=decisions,
                                             review_id=observation["review_id"], draft_revision=0)))

    async def close(self):
        pass


class Recorder:
    """One directory per pair. Each paid dispatch, including retries, has its own receipt."""

    ready = True
    outline_review_ready = True

    def __init__(self, provider, directory: Path, budget: CallBudget, settings: Settings):
        self.provider = provider
        self.directory = directory
        self.budget = budget
        self.settings = settings
        self.arm = "A"
        self.calls = []
        self.initial_digest = None
        self.initial_digests = {}
        self.mismatched = False
        self.provisional = None
        self.trace = None
        self.trials = None

    async def _call(self, request, dispatch):
        call_id = f"{self.directory.name}-{self.arm}-{len(self.calls) + 1}"
        event = dict(arm=self.arm, call_id=call_id, started_at=datetime.now(timezone.utc).isoformat(),
                     request=request)
        write_json(self.directory / f"{call_id}-request.json", event)
        if not isinstance(self.provider, ScriptedProvider):
            self.budget.reserve()
        self.calls.append(event)
        started = monotonic()
        try:
            result = await dispatch()
            event.update(text=result.text, finish_reason=result.finish_reason)
            return result
        except RoiError as error:
            event["error"] = error.code
            raise
        finally:
            event["duration_ms"] = (monotonic() - started) * 1000
            write_json(self.directory / f"{call_id}-response.json",
                       {key: value for key, value in event.items() if key != "request"})

    async def generate_with_context(self, image, prompt, schema, context_image):
        request = dict(prompt_sha256=sha256((OUTLINE_SYSTEM_PROMPT + prompt).encode()).hexdigest(),
                       crop_sha256=sha256(image).hexdigest(), overview_sha256=sha256(context_image).hexdigest())
        return await self._call(request, lambda: self.provider.generate_with_context(
            image, prompt, schema, context_image))

    async def generate_outline_review(self, observation, images, *, final_only):
        if self.trace:
            self.trace.dispatched = True
            if self.trials:
                self.trials.observe(observation, self.trace)
        # D is a preplanned two-look diagnostic. The first judgement can inform
        # the second but cannot choose the windows or apply any geometry.
        fixed = self.arm == "D"
        if fixed and self.provisional is not None:
            observation = dict(observation, provisional_decisions=self.provisional)
        request = dict(observation=observation, images=[(k, sha256(v).hexdigest()) for k, v in images])
        if not any(event["arm"] == self.arm for event in self.calls):
            fingerprint = digest(request)
            self.initial_digests[self.arm] = fingerprint
            if self.initial_digest is None:
                self.initial_digest = fingerprint
            elif self.initial_digest != fingerprint:
                self.mismatched = True
                raise RoiError("unequal_initial_evidence")
        request["final_only"] = fixed or final_only

        async def dispatch():
            if self.arm == "T" and not final_only:
                return self.trace.target(observation)
            return await self.provider.generate_outline_review(observation, images, final_only=request["final_only"])

        raw = await self._call(request, dispatch)
        if fixed and not final_only:
            turn = parse_review_turn(raw, final_only=True, max_bytes=self.settings.max_response_bytes)
            if (turn.review_id, turn.draft_revision) != (observation["review_id"], observation["draft_revision"]):
                raise RoiError("stale_review_scope")
            self.provisional = [d.model_dump(include={"issue_id", "decision", "reason_code"}) for d in turn.decisions]
            return _closer(observation, 2)
        return raw

    async def close(self):
        # The outer experiment owns the provider, shared by isolated arms.
        pass


def _diagnostics(events, response):
    views, candidates, selections, rejected, truncated = set(), set(), set(), set(), set()
    for event in events:
        obs = event["request"]["observation"]
        for view in obs["views"]:
            views.add(view["section_id"])
            if view["truncated"]:
                truncated.add(view["view_id"])
            candidates.update(p["candidate_id"] for p in view["paths"] if not p["original"] and not p["rejection"])
            rejected.update(p["candidate_id"] for p in view["paths"] if not p["original"] and p["rejection"])
        for result in obs["tool_results"]:
            if (path := result.get("path")) and not path["original"] and not path["rejection"]:
                candidates.add(path["candidate_id"])
        try:
            turn = json.loads(event.get("text", ""))
            if isinstance(turn, dict) and isinstance(turn.get("decisions"), list):
                selections = {d["candidate_id"] for d in turn["decisions"] if isinstance(d, dict)
                              and d.get("decision") == "select" and isinstance(d.get("candidate_id"), str)}
        except (ValueError, RecursionError):
            pass
    result = dict(inspected_sections=len(views), candidates=len(candidates), selected=len(selections),
                  rejected_candidates=len(rejected), truncated_views=len(truncated))
    if response:
        result.update(response.run.model_dump(include={"tool_actions", "initial_views", "additional_views"}),
                      validated=sum(i.decision == "select" for i in response.issues),
                      deferrals=sum(i.decision == "defer" for i in response.issues))
    return result


def _arm(base, status, reason, calls, duration, *, review=None, diagnostics=None):
    proposals = base.proposals if base else []
    displayed = review.proposals if review and review.status == "revised" else proposals
    warnings = [*(base.warnings if base else []), *(review.warnings if review else [])]
    issues = [i.model_dump() for i in review.issues] if review else []
    return dict(
        rings=[[[p.x, p.y] for p in proposal.points] for proposal in displayed],
        proposal_ids=[p.id for p in proposals], status=status, reason_code=reason,
        omitted_sections=[s.model_dump() for s in review.omitted_sections] if review else [],
        inferred_edges=[list(getattr(p, "inferred_edges", [])) for p in displayed],
        warnings=warnings + [w for proposal in displayed for w in proposal.warnings], issues=issues,
        deferred=(not displayed or status in ("failed", "inconclusive")
                  or any(i["decision"] == "defer" for i in issues) or bool(review and review.omitted_sections)),
        calls=len(calls), call_ids=[c["call_id"] for c in calls], cost_usd=None,
        duration_ms=duration, diagnostics=diagnostics or {},
    )


async def _review(arm, original, owner, start, renderer, recorder, base_finished, isolate):
    # Each arm sees the same immutable operation, upload and review ID. Copy
    # the session so neither retries nor continuation claims affect a peer.
    recorder.arm = arm
    settings = original.settings
    if arm == "B":
        settings = settings.model_copy(update={"outline_review_max_calls": 1})
    page_id = start.outline.page_id
    source = original.sessions[owner]
    # Elapsed time in the preceding arm cannot expire this arm's page.
    offset = base_finished - monotonic()
    service = RoiService(settings, recorder, clock=lambda: monotonic() + offset)
    recorder.trace = trace = ReviewTrace(recorder.directory.name, arm)
    recorder.trials = None
    service.reviews.recorder = trace
    service.sessions[owner] = replace(source, operations=source.operations.copy(), pages=source.pages.copy())
    service.call_times = original.call_times.copy()
    started = service.clock()
    response, error, batches = None, None, []
    try:
        result = await service.reviews.start(owner, page_id, start)
        if isolate and isinstance(result, OutlineReviewNeedsEvidence):
            recorder.trials = OptionTrials(service.reviews._runs[start.upload_id, start.request_id].state)
        while isinstance(result, OutlineReviewNeedsEvidence):
            # Exclude local Node/Chromium startup. Re-used batches still pay
            # the browser's original measured rendering time in each arm.
            before = monotonic()
            continuation, parts = renderer.evidence(result)
            offset += renderer.last_render_ms / 1000 - (monotonic() - before)
            batches.append(dict(step=result.step, render_ms=renderer.last_render_ms,
                                tiles=[t.model_dump() for t in result.tiles],
                                evidence=[e.model_dump(exclude={"strokes"}) for e in continuation.evidence]))
            result = await service.reviews.resume(owner, page_id, continuation, parts)
        response = result
    except (RoiError, ReferenceError, ValueError, OSError) as exc:
        error = getattr(exc, "code", "evidence_failed")
    finally:
        duration = (service.clock() - started) * 1000
        await service.close()
    if recorder.mismatched:
        raise ReferenceError("unequal_initial_evidence")
    if recorder.trials:
        recorder.trials.run()
    write_json(recorder.directory / f"{arm}.json",
               dict(batches=batches, response=response.model_dump() if response else None, error=error))
    return response, error, duration, trace.records()


async def run_pair(case: dict, renderer, provider, directory: Path, settings: Settings, budget: CallBudget,
                   *, equal_budget: bool, targeted=False, isolate=False, schema_version="outline-review-1") -> dict:
    """Only input fields belong in case. Reference geometry is held outside the execution path."""
    if (targeted or isolate) and not isinstance(provider, ScriptedProvider):
        raise ReferenceError("scripted_diagnostic_only")
    directory.mkdir()
    recorder = Recorder(provider, directory, budget, settings)
    owner = "benchmark"
    if settings.resolved_storage_backend != "memory":
        raise ReferenceError("benchmark_requires_memory_store")
    service = RoiService(settings, recorder)
    started = monotonic()
    base, failure = None, None
    try:
        try:
            image = prepare_image(renderer.png, settings)
            upload = service.upload(owner, renderer.context, image)
            request = OutlineInput(
                schema_version="outline-1", page_id=renderer.context.page_id, request_id=uuid4().hex,
                source_image_hash=image.source_hash, roi_revision=1, geometry_revision=0,
                roi=dict(id="region", revision=1, box_2d=case["roi_box"]),
                boundary_policy=case["boundary_policy"], boundary_notes=case.get("boundary_notes", ""),
                vector_segments=renderer.vectors,
            )
            if len(request.model_dump_json().encode()) > 512 * 1024:
                raise RoiError("outline_input_too_large")
            write_json(directory / "input.json", request.model_dump())
            base = await OutlineService(service).generate(owner, request)
        except RoiError as exc:
            if exc.code == "replay_prompt_mismatch":
                raise ReferenceError(exc.code) from exc
            failure = exc.code
        base_finished = monotonic()
        duration = (base_finished - started) * 1000
        write_json(directory / "A.json", dict(response=base.model_dump() if base else None, error=failure))
        base_calls = recorder.calls.copy()
        status = base.status if base else "failed"
        arms = {"A": _arm(base, status, failure or status, base_calls, duration)}
        if base and base.proposals:
            start = OutlineReviewStart(schema_version=schema_version, request_id=uuid4().hex,
                                       upload_id=upload["upload_id"], outline=request)
        for arm in ("BCD" if equal_budget else "BC") + ("T" if targeted else ""):
            if not base or not base.proposals:
                arms[arm] = _arm(base, "skipped", failure or status, base_calls, duration)
                arms[arm]["review_trace"] = []
                continue
            review, error, elapsed, trace = await _review(
                arm, service, owner, start, renderer, recorder, base_finished, isolate)
            events = [e for e in recorder.calls if e["arm"] == arm]
            reason = error or review.reason_code
            outcome = "failed" if error else "skipped" if reason == "no_detected_risks" else review.status
            arms[arm] = _arm(base, outcome, reason, base_calls + events, duration + elapsed,
                             review=review, diagnostics=_diagnostics(events, review))
            arms[arm]["review_trace"] = trace
    finally:
        await service.close()
    pair = {key: case[key] for key in ("case_id", "job_id", "split", "tags")}
    pair.update(pair_id=directory.name, arms=arms, initial_evidence_sha256=recorder.initial_digest,
                initial_evidence_by_arm=recorder.initial_digests,
                mode="scripted" if isinstance(provider, ScriptedProvider) else "live",
                render_version=renderer.context.render_version, source_image_hash=renderer.context.source_image_hash)
    if isinstance(provider, ScriptedProvider):
        pair["base_captured_at"] = provider.metadata["captured_at"]
    write_json(directory / "pair.json", pair)
    return pair


async def _review_archived(renderer, overview, request, base, key):
    # The Phase 6 controller accepts v1 and has no diagnostic recorder.
    diagnostics = "labels" in ReviewTile.model_fields
    start = OutlineReviewStart(schema_version="outline-review-2" if diagnostics else "outline-review-1",
                               request_id="review", upload_id="archive", outline=request)
    trace = ReviewTrace(key, "B")
    state = OutlineReviewRunState(start, base, renderer.png, overview, expires_at_ms=1,
                                  max_calls=1, max_response_bytes=Settings().max_response_bytes,
                                  **({"recorder": trace} if diagnostics else {}))
    trials = OptionTrials(state) if diagnostics else None
    views = []

    async def choose(observation, images, *, final_only):
        if not final_only:
            raise ReferenceError("archive_requires_fixed_review")
        if trials:
            trials.observe(observation, trace)
        views.extend(observation["views"])
        return await ScriptedProvider({}, "").generate_outline_review(observation, images, final_only=True)

    result = await state.advance("review", None, {}, choose)
    if isinstance(result, OutlineReviewNeedsEvidence):
        evidence, parts = renderer.evidence(result)
        result = await state.advance(evidence.request_id, evidence, parts, choose)
    if isinstance(result, OutlineReviewNeedsEvidence):
        raise ReferenceError("unexpected_second_review_window")
    if result.reason_code not in {"no_detected_risks", "path_selected", "unresolved_sections"}:
        raise ReferenceError(f"archive_review_failed_{result.reason_code}")
    if trials:
        trials.run()
    arm = _arm(base, result.status, result.reason_code, [], result.run.duration_ms, review=result)
    arm["review_trace"] = trace.records()
    arm["menus"] = [{k: v[k] for k in ("section_id", "indices", "truncated", "paths")} for v in views]
    return arm


async def replay_archive(case, directory, date):
    """Refit archived raw replies in their original crop, without emulating a current model call."""
    from .outline_benchmark import PRIVATE
    from .outline_review_renderer import PdfJsRenderer

    renderer = PdfJsRenderer(Path(case["document"]), case["source_sha256"], case["page_index"],
                             case["roi_box"], directory)
    image = prepare_image(renderer.png, Settings())
    prepared = g.prepare_outline_crop(renderer.png, case["roi_box"])
    common = dict(page_id=renderer.context.page_id, request_id="base", source_image_hash=image.source_hash,
                  roi_revision=1, geometry_revision=0, boundary_policy=case["boundary_policy"])
    request = OutlineInput(schema_version="outline-1", **common, vector_segments=renderer.vectors,
                           roi=dict(id="region", revision=1, box_2d=case["roi_box"]))
    rows = []
    for file in sorted((PRIVATE / "captures" / case["case_id"]).glob("*.json")):
        record = read_bounded_json(file)
        if not record["captured_at"].startswith(date + "T"):
            continue
        if record["case_id"] != case["case_id"] or record["crop"] != prepared.crop:
            raise ReferenceError("archive_crop_mismatch")
        row = dict(capture=file.stem, captured_at=record["captured_at"], model=record["model"],
                   metadata_sha256=sha256(file.read_bytes()).hexdigest())
        rows.append(row)
        if record.get("finish_reason") != "STOP":
            row["failure"] = "incomplete_reply"
            continue
        raw = file.with_suffix(".txt").read_bytes()
        row["reply_sha256"] = sha256(raw).hexdigest()
        try:
            reply = parse_model_outline(raw.decode("utf-8"), Settings().max_response_bytes)
        except RoiError as error:
            row["failure"] = error.code
            continue
        if reply.roi_too_tight:
            row["failure"] = "roi_too_tight"
            continue
        polygons = [[p.model_dump() for p in polygon.points] for polygon in reply.polygons]
        fit = g.refine_outline_polygons(renderer.png, case["roi_box"], prepared.crop, polygons, renderer.vectors,
                                        source=prepared.source, cleanup="shapely", boundary_policy=request.boundary_policy)
        base = OutlineResponse(**common, roi_id="region", roi_annotation_revision=1, crop=prepared.crop,
                               status=fit["status"], warnings=fit["warnings"],
                               proposals=[dict(id=f"outline_{i}", **p) for i, p in enumerate(fit["proposals"])],
                               run=dict(model=record["model"], algorithm_version=g.ALGORITHM_VERSION,
                                        prompt_version=record["prompt_version"], settings={}, duration_ms=0,
                                        provider_attempts=0, cached=True))
        row["base"] = base.model_dump()
        row["A"] = _arm(base, base.status, base.status, [], 0)
        row["B"] = await _review_archived(renderer, image.png, request, base, file.stem)
    prepared.source.gray.close()
    if not rows:
        raise ReferenceError("missing_archive_captures")
    return dict(case_id=case["case_id"], input_sha256=case["source_sha256"], page_sha256=image.source_hash,
                render_version=renderer.context.render_version, paid_attempts=0, rows=rows,
                request_sha256=sha256(request.model_dump_json().encode()).hexdigest(),
                source_hashes={p.name: sha256(p.read_bytes()).hexdigest()
                               for p in sorted(Path(g.__file__).parent.glob("outline*.py"))})
