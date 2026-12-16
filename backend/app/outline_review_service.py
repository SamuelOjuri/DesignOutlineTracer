"""Bounded, application-controlled review of one immutable outline.

RoiService owns the HTTP transitions, deadlines and paid-call ledger. This
state is disposable. Only the original operation and typed transition results
go into snapshots. No provider turn directly creates or edits a polygon.
"""
from functools import partial
from math import ceil, dist
from time import monotonic
from uuid import uuid4

from . import outline_geometry as g
from .errors import RoiError
from .outline_models import OutlineResponse
from .outline_review_actions import FinishReview, ToolBatch
from .outline_review_dimensions import detect_dimensions, validate_calibration
from .outline_review_geometry import Bounds, Section
from .outline_review_graph import StrokeIndex, segment
from .outline_review_models import (
    MAX_CONTINUATION_BYTES, MAX_STROKES, MAX_TILE_SIDE, OutlineReviewContinue,
    OutlineReviewNeedsEvidence, OutlineReviewResponse, OutlineReviewResult, OutlineReviewStart,
    ReviewIdentity, ReviewStroke, ReviewTile, ReviewTileRequest,
)
from .outline_review_parser import parse_review_turn
from .outline_review_tools import (
    INITIAL_CONTEXT_PX, Comparison, Inspection, OutlineReviewTools, Preview, Route, SnapResult,
)
from .outline_review_views import render_region
from .outline_service import bounded_cpu


def _path(route: Route) -> dict:
    """A path menu describes a validation result, never a model-editable ring."""
    evidence = route.evidence
    draft = route.draft
    return dict(
        candidate_id=route.candidate_id, original=route.original, points=route.edit.points,
        kind=route.kind, required_evidence_ids=route.required_evidence_ids,
        boundary=route.assessment.summary(),
        inferred_edges=route.edit.inferred_edges, turns=evidence.turns, support=round(evidence.support, 4),
        unsupported_px=round(evidence.unsupported_px, 3), continuous=evidence.continuous,
        stroke_ids=evidence.stroke_ids, conflicts=route.conflicts, rejection=route.rejection,
        area_vs_fitted=draft.area_vs_fitted.model_dump() if draft else None,
        area_vs_proposed=draft.area_vs_proposed.model_dump() if draft else None,
        warnings=draft.warnings if draft else [],
    )


def _targets(snaps: SnapResult) -> list[dict]:
    return [dict(point_id=t.point_id, point=t.point, kind=t.kind, clipped=t.clipped,
                 gap_px=round(t.gap_px, 3), stroke_ids=t.stroke_ids) for t in snaps.targets]


def _view(view: Inspection, status: str, native_image: bool) -> dict:
    section = view.section
    return dict(
        view_id=view.view_id, proposal_id=section.proposal_id, section_id=section.section_id,
        anchor_ids=section.anchor_ids, indices=section.indices, source_bounds=view.bounds,
        quality=view.quality, tile_status=status, image_source="pdf_tile" if native_image else "source_page",
        ambiguous=view.comparison.ambiguous,
        source_to_tile=view.images.source_to_tile, tile_to_source=view.images.tile_to_source,
        paths=[_path(route) for route in view.comparison.routes], targets=_targets(view.snaps),
        focus_id=view.focus_id, truncated=view.comparison.truncated,
        measurements=[m.summary() for m in view.measurements],
        targets_truncated=view.snaps.truncated, menu_limited=view.comparison.menu_limited,
    )


class OutlineReviewRunState:
    def __init__(self, start: OutlineReviewStart, base: OutlineResponse, original: bytes, overview: bytes, *,
                 expires_at_ms: int, max_calls: int, max_response_bytes: int, recorder=None):
        self._recorder = recorder
        self.start = start.model_copy(deep=True)
        self.base = base.model_copy(deep=True)
        self.identity = ReviewIdentity.from_start(self.start)
        self.original = original
        self.overview = overview
        self.expires_at_ms = expires_at_ms
        self.max_calls = min(max_calls, 2, 3 - base.run.provider_attempts)
        self.max_response_bytes = max_response_bytes
        self.provider_attempts = 0
        self._started = monotonic()
        self.tools: OutlineReviewTools | None = None
        self._pending: OutlineReviewNeedsEvidence | None = None
        self._batch: ToolBatch | None = None
        self._strokes: dict[str, ReviewStroke] = {}
        self._labels = {}
        self._tile_status: dict[str, str] = {}
        self._views: dict[str, dict] = {}
        self._actions: set[str] = set()
        self._step = 0

    def _audit(self):
        self._size = g._page_size(self.original)
        self._bounds = g._bounds(self.start.outline.roi.box_2d, *self._size)
        validate_calibration(self.start, self._bounds)
        self.tools = OutlineReviewTools(self.start, self.base, self._size, recorder=self._recorder)

    def _source(self) -> g.SourceRaster:
        # Decode only on a transition that will run tools. Keep the raster
        # margin used by fitting, without downsampling to the inference crop.
        region = g._raster_region(self._bounds, *self._size)
        with g._rgb(self.original, region) as image:
            return g.SourceRaster(image.convert("L"), region[:2], self._size)

    def _duration(self):
        return (monotonic() - self._started) * 1000

    def fallback(self, request_id: str, reason_code: str) -> OutlineReviewResult:
        if self.tools is not None:
            result = self.tools.finish(None, request_id=request_id, duration_ms=self._duration(),
                                       provider_attempts=self.provider_attempts, record=reason_code != "review_interrupted")
            result.status = "inconclusive"
            result.reason_code = reason_code
            result.explanation = "Review did not finish. Check the original proposal and any unresolved sections."
            return result
        return OutlineReviewResult(
            schema_version=self.start.schema_version, request_id=request_id, identity=self.identity,
            status="inconclusive", reason_code=reason_code,
            explanation="Review was unavailable. The first-pass result has been preserved.",
            proposals=[], issues=[], omitted_sections=[], warnings=["Review incomplete."],
            run=dict(duration_ms=self._duration(), provider_attempts=self.provider_attempts,
                     tool_actions=0, initial_views=0, additional_views=0),
        )

    def _window(self, section: Section, context: int, *, high: bool = False,
                cover_owner: bool = False) -> ReviewTileRequest:
        left, top, right, bottom = self.tools.inspection_bounds(section, context, cover_owner=cover_owner)
        # Initial windows recover locally filtered PDF strokes, including
        # short connectors missing from the length-limited first-pass list.
        # Keep the 1536 px render in reserve for a model-chosen closer look.
        side = MAX_TILE_SIDE if high else min(1024, ceil(max(right - left, bottom - top)))
        return ReviewTileRequest(
            tile_id=section.section_id, source_bounds=dict(left=left, top=top, right=right, bottom=bottom),
            max_side_px=side, max_png_bytes=MAX_CONTINUATION_BYTES // 4, max_strokes=MAX_STROKES,
        )

    def _pause(self, request_id: str, requests: list[ReviewTileRequest]) -> OutlineReviewNeedsEvidence:
        self._step += 1
        self._pending = OutlineReviewNeedsEvidence(
            schema_version=self.start.schema_version, request_id=request_id, identity=self.identity,
            status="needs_evidence", step=self._step, continuation_id=uuid4().hex,
            expires_at_ms=self.expires_at_ms, tiles=requests,
        )
        return self._pending.model_copy(deep=True)

    def _accept(self, payload: OutlineReviewContinue, parts: dict[str, bytes]) -> dict[tuple[str, Bounds], bytes]:
        """Parts, transforms and sizes are checked before the service claims a step.

        Endpoints may lie outside a window. The finite stroke must still cross
        it and have the same source coordinates and clipping flags on each view.
        """
        if self._pending is None:
            raise ValueError("no_pending_review")
        payload.check_request(self._pending)
        tiles = {}
        width, height = self._size
        for tile in payload.evidence:
            sid = tile.tile_id
            if not isinstance(tile, ReviewTile):
                self._tile_status[sid] = tile.reason
                self.tools.record_tile(sid, ())
                continue
            box = tile.source_bounds
            bounds = box.left, box.top, box.right, box.bottom
            # Never replace a sharper original page crop with a lower-detail
            # browser render. Its native vector IDs still inform the graph.
            source_side = min(MAX_TILE_SIDE, round(max(box.right - box.left, box.bottom - box.top)))
            if max(tile.width, tile.height) >= source_side:
                tiles[sid, bounds] = parts[sid]
            self._tile_status[sid] = tile.vector_status
            if len(StrokeIndex(tile.strokes).query(bounds)) != len(tile.strokes):
                raise ValueError("stroke_outside_review_tile")
            for stroke in tile.strokes:
                points = segment(stroke)
                if (dist(*points) <= g.EPS or any(x > width or y > height for x, y in points)
                        or self._strokes.setdefault(stroke.id, stroke) != stroke):
                    raise ValueError("invalid_review_stroke")
            for label in tile.labels or ():
                if self._labels.setdefault(label.id, label) != label or label.id in self._strokes:
                    raise ValueError("invalid_review_label")
            if any(s.id in self._labels for s in tile.strokes):
                raise ValueError("invalid_review_stroke")
            self.tools.record_tile(sid, tile.strokes)
            if tile.vector_status == "complete":
                dimensions = detect_dimensions(tile, self.base.proposals, self.start.calibration,
                                               5 * g._max_shift(self._bounds))
                self.tools.add_coverage(sid, bounds, tile.strokes, dimensions)
        self.tools.local_evidence(tuple(self._strokes.values()),
                                  {sid for sid, status in self._tile_status.items() if status == "truncated"},
                                  statuses=self._tile_status)
        self._pending = None
        return tiles

    def _menu(self, source: g.SourceRaster):
        sections = self.tools.sections.values()
        proposals, rings = [], []
        for i, proposal in enumerate(self.base.proposals):
            component = [s for s in sections if s.proposal_id == proposal.id]
            ring = [(p.x, p.y) for p in proposal.points]
            rings.append(ring)
            proposals.append(dict(
                proposal_id=proposal.id, label=f"P{i}", points=ring,
                proposed_points=[(p.x, p.y) for p in proposal.proposed_points],
                edge_ids=[s.section_id for s in component if s.kind == "edge"],
                corner_ids=[s.section_id for s in component if s.kind == "corner"],
                edge_owners=[self.tools.owner(s).section_id for s in component if s.kind == "edge"],
                corner_owners=[self.tools.owner(s).section_id for s in component if s.kind == "corner"],
                warnings=proposal.warnings,
            ))
        issues = [dict(issue_id=s.section_id, section_id=s.section_id, proposal_id=s.proposal_id,
                       reasons=s.reasons, disputed_edges=s.disputed_edges, context_edges=s.context_edges, indices=s.indices,
                       anchor_ids=s.anchor_ids, impact_px2=round(s.impact_px2, 2)) for s in self.tools.issues]
        menu = dict(review_id=self.identity.review_id, draft_revision=0, boundary_policy=self.identity.boundary_policy,
                    boundary_notes=self.start.outline.boundary_notes, roi_bounds=self._bounds,
                    proposals=proposals, issues=issues)
        return menu, render_region(source, self._bounds, rings)

    def _observe(self, menu: dict, region: bytes, tiles: dict) -> tuple[dict, list[tuple[str, bytes]]]:
        images = [("Page overview", self.overview), ("Labelled accepted region", region)]
        results = []
        outputs = self.tools.execute(self._batch) if self._batch else self.tools.initial_views()
        for output in outputs:
            if isinstance(output, Inspection):
                sid = output.section.section_id
                status = self._tile_status.get(output.focus_id, "source")
                view = self._views[sid] = _view(output, status, (output.focus_id, output.bounds) in tiles)
                caption = f"{sid} {output.view_id}"
                images.extend([(f"{caption} pristine", output.images.pristine_png),
                               (f"{caption} labelled", output.images.overlay_png),
                               (f"{caption} locator", output.images.locator_png)])
                results.append(dict(operation="inspect_section", section_id=sid, focus_id=output.focus_id,
                                    view_id=view["view_id"]))
            elif isinstance(output, Comparison):
                results.append(dict(operation="compare_paths", section_id=output.section_id,
                                    paths=[_path(route) for route in output.routes], truncated=output.truncated))
            elif isinstance(output, SnapResult):
                results.append(dict(operation="find_snap_targets", section_id=output.section_id,
                                    targets=_targets(output), truncated=output.truncated))
            elif isinstance(output, Preview):
                route = output.route
                images.append((f"{route.section_id} preview {route.candidate_id}", output.images.overlay_png))
                results.append(dict(operation="preview_polyline", section_id=route.section_id,
                                    path=_path(route), source_to_tile=output.images.source_to_tile))
        return dict(**menu, views=list(self._views.values()), tool_results=results if self._batch else []), images

    def _plan(self, batch: ToolBatch) -> list[ReviewTileRequest]:
        inspecting = self.tools.check_batch(batch)
        for action in batch.actions:
            value = action.model_dump_json()
            if value in self._actions:
                raise ValueError("repeated_review_action")
            self._actions.add(value)
        self._batch = batch
        requests = []
        seen = set()
        for action in inspecting:
            section = self.tools.sections[action.section_id]
            window = self.tools.owner(section).section_id, self.tools.inspection_bounds(section, action.context_px)
            if window in seen:
                raise ValueError("repeated_review_window")
            seen.add(window)
            if action.detail == "high":
                requests.append(self._window(section, action.context_px, high=True))
            elif previous := self._views.get(window[0]):
                if previous["source_bounds"] == window[1]:
                    raise ValueError("repeated_review_window")
            else:
                # A first source-resolution look still needs native ink for
                # both joins. Cover the entire owner even for a corner zoom.
                # The focus ID and requested image window stay unchanged.
                requests.append(self._window(section, action.context_px, cover_owner=True))
        return requests

    async def advance(self, request_id: str, evidence: OutlineReviewContinue | None,
                      parts: dict[str, bytes], call_provider) -> OutlineReviewResponse:
        if evidence is None:
            if not self.base.proposals:
                return self.fallback(request_id, "no_reviewable_outline")
            await bounded_cpu(self._audit)
            if not self.tools.issues:
                return self.tools.finish(None, request_id=request_id, duration_ms=self._duration())
            if not self.max_calls:
                return self.fallback(request_id, "call_budget_exceeded")
            return self._pause(request_id, [self._window(s, INITIAL_CONTEXT_PX) for s in self.tools.issues[:3]])

        if self.provider_attempts >= self.max_calls:
            return self.fallback(request_id, "call_budget_exceeded")
        try:
            tiles = await bounded_cpu(self._accept, evidence, parts)
        except ValueError:
            return self.fallback(request_id, "invalid_review_evidence")

        source = await bounded_cpu(self._source)
        with source.gray, self.tools.rendering(source, tiles):
            menu, region = await bounded_cpu(self._menu, source)
            while self.provider_attempts < self.max_calls:
                try:
                    observation, images = await bounded_cpu(self._observe, menu, region, tiles)
                except ValueError:
                    return self.fallback(request_id, "invalid_review_action")
                raw = await call_provider(observation, images, final_only=self.provider_attempts + 1 >= self.max_calls)
                self.provider_attempts += 1
                # The ledger can reduce the allowance on a paid retry.
                try:
                    turn = parse_review_turn(raw, final_only=self.provider_attempts >= self.max_calls,
                                             max_bytes=self.max_response_bytes)
                    if isinstance(turn, FinishReview):
                        result = await bounded_cpu(partial(self.tools.finish, turn, request_id=request_id,
                                                          duration_ms=self._duration(),
                                                          provider_attempts=self.provider_attempts))
                        if len(result.model_dump_json().encode()) >= 1024 * 1024:
                            return self.fallback(request_id, "review_result_too_large")
                        return result
                    if requests := self._plan(turn):
                        return self._pause(request_id, requests)
                except (RoiError, ValueError):
                    return self.fallback(request_id, "invalid_review_action")
            return self.fallback(request_id, "call_budget_exceeded")
