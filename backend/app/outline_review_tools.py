"""Run-scoped, offline outline review tools.

The service supplies the stored first pass and verified local evidence. A tool
never accepts drawing coordinates, mutates the fitted proposal or applies an edit.
The only publishable output is a checked finish_review result.

Create one OutlineReviewTools per frozen draft. Call initial_views() once,
execute typed ToolBatch requests as needed, then finish with a FinishReview.
Issue IDs are grouped section IDs. Inspecting an unflagged edge or corner
also makes its section ID available for a decision. All comparisons use the
two issued anchors in stored order. Keep image bytes separate from metadata.
"""
from contextlib import contextmanager
from dataclasses import dataclass, replace
from itertools import islice
from typing import Sequence

from . import outline_geometry as g
from .outline_models import OutlineResponse
from .outline_review_actions import (
    Candidate, ComparePaths, FindSnapTargets, FinishReview, InspectSection, PointChain,
    PreviewPolyline, ReviewScope, SelectRoute, ToolBatch,
)
from .outline_review_geometry import (
    Bounds, DimensionWitness, Path, PathEvidence, Section, audit_sections, follows_faces,
    identifier, inferred_routes, matches_witness, measure_path, window,
)
from .outline_review_graph import SnapTarget, StrokeGraph, StrokeIndex, build_graph
from .outline_review_models import (
    MAX_STROKES, OutlineReviewResult, OutlineReviewStart, ReviewedProposal, ReviewIdentity,
    ReviewIssue, ReviewStroke,
)
from .outline_review_splice import Edit, validate_edits
from .outline_review_views import SectionImages, render_section


MAX_PATHS = 4
MAX_TARGETS = 128
INITIAL_CONTEXT_PX = 24
# Dense hatching can produce thousands of coincident stroke IDs. Limit the
# references explicitly issued to the model while measuring all the strokes.
MAX_TARGET_REFERENCES = 8
MAX_PATH_REFERENCES = 32


@dataclass(frozen=True)
class Target(SnapTarget):
    point_id: str


@dataclass(frozen=True)
class SnapResult:
    section_id: str
    targets: tuple[Target, ...]
    truncated: bool


@dataclass(frozen=True)
class Route:
    candidate_id: str
    section_id: str
    edit: Edit
    original: bool
    evidence: PathEvidence
    conflicts: tuple[str, ...]
    rejection: str | None
    # A local preview only. Finalisation recomposes and checks all components.
    draft: ReviewedProposal | None


@dataclass(frozen=True)
class Comparison:
    section_id: str
    routes: tuple[Route, ...]
    ambiguous: bool
    truncated: bool


@dataclass(frozen=True)
class Inspection:
    view_id: str
    section: Section
    bounds: Bounds
    quality: str
    images: SectionImages | None
    snaps: SnapResult
    comparison: Comparison


@dataclass(frozen=True)
class Preview:
    route: Route
    images: SectionImages | None


@dataclass
class _View:
    id: str
    section: Section
    bounds: Bounds
    graph: StrokeGraph | None
    routes: dict[str, Route]
    points: dict[str, tuple[float, float]]
    evidence: set[str]
    truncated: bool
    has_evidence: bool


def _changed_span(section: Section, route: Route) -> Edit:
    """Leave common context edges outside the edit so independent edits compose."""
    original, path = section.path, route.edit.points
    first, last, end = 0, len(original) - 1, len(path) - 1
    while first < min(last, end) and original[first+1] == path[first+1]:
        first += 1
    while first < min(last, end) and original[last-1] == path[end-1]:
        last -= 1
        end -= 1
    if first == min(last, end):
        raise ValueError("unchanged_review_path")
    return Edit(section.proposal_id, section.indices[first], section.indices[last-1], path[first:end+1],
                tuple(i-first for i in route.edit.inferred_edges))


class OutlineReviewTools:
    def __init__(self, start: OutlineReviewStart, base: OutlineResponse, page_size: tuple[int, int], *,
                 source: g.SourceRaster | None = None, strokes: Sequence[ReviewStroke] | None = None,
                 witnesses: Sequence[DimensionWitness] = (), draft_revision: int = 0,
                 truncated: bool = False):
        self._identity = ReviewIdentity.from_start(start)
        self._scope = ReviewScope(review_id=start.request_id, draft_revision=draft_revision)
        request = start.outline
        if (base.request_id != request.request_id or base.roi_id != request.roi.id
                or base.roi_annotation_revision != request.roi.revision
                or any(getattr(base, key) != getattr(request, key) for key in (
                    "page_id", "source_image_hash", "roi_revision", "geometry_revision", "boundary_policy"))
                or source is not None and source.page_size != page_size):
            raise ValueError("review_context_mismatch")
        if not base.proposals:
            raise ValueError("no_reviewable_outline")
        self._proposals = tuple(p.model_copy(deep=True) for p in base.proposals)
        self._bounds = g._bounds(request.roi.box_2d, *page_size)
        self._source = None if source is None else g.SourceRaster(source.gray.copy(), source.origin, page_size)
        self._tiles: dict[tuple[str, Bounds], bytes] = {}
        self._incomplete: set[str] = set()
        self._snap = g._max_shift(self._bounds)
        self._key = identifier("review", self._identity.model_dump(), draft_revision)
        self._truncated = truncated
        # The first-pass list lacks native IDs and PDF clip metadata. A caller
        # supplying review vectors supplies the authoritative local set instead.
        if strokes is None:
            strokes = [ReviewStroke(id=f"base_{i}", **s.model_dump(), start_clipped=False, end_clipped=False)
                       for i, s in enumerate(request.vector_segments)]
        by_id = {s.id: s.model_copy(deep=True) for s in strokes}
        if len(by_id) != len(strokes):
            raise ValueError("duplicate_review_stroke")
        sizes = {p.id: len(p.points) for p in self._proposals}
        for w in witnesses:
            if w.stroke_id not in by_id or not 0 <= w.edge < sizes.get(w.proposal_id, 0):
                raise ValueError("invalid_dimension_witness")
        self._witnesses = {w.stroke_id: by_id[w.stroke_id] for w in witnesses}
        self._strokes = tuple(s for key, s in by_id.items() if key not in self._witnesses)
        self._index = StrokeIndex(self._strokes)
        self._originals = {p.id: p for p in self._validate([])}
        sections = audit_sections(self._key, self._proposals, self._bounds,
                                  StrokeIndex(tuple(by_id.values())) if witnesses else self._index, witnesses)
        self.sections = {s.section_id: s for s in sections}
        self.issues = tuple(s for s in sections if s.kind == "issue")
        self._views: dict[str, _View] = {}
        self._initial: tuple[Inspection, ...] | None = None
        self._actions = self._additional = 0

    def _validate(self, edits):
        return validate_edits(self._proposals, edits, self._bounds, self._strokes,
                              self._source, self._identity.boundary_policy)

    def _check_scope(self, turn):
        if (turn.review_id, turn.draft_revision) != (self._scope.review_id, self._scope.draft_revision):
            raise ValueError("stale_review_scope")

    def _images(self, view, draft=None):
        if self._source is None:
            return None
        labels = tuple(f"C{i}" for i in view.section.indices)
        return render_section(self._source, view.bounds, view.section.path, labels, draft,
                              tile_png=self._tiles.get((view.section.section_id, view.bounds)))

    @contextmanager
    def rendering(self, source: g.SourceRaster, tiles: dict[tuple[str, Bounds], bytes]):
        """Borrow verified pixels only for this HTTP transition."""
        previous = self._source, self._tiles
        self._source, self._tiles = source, tiles
        try:
            yield
        finally:
            self._source, self._tiles = previous
            if self._initial:
                self._initial = tuple(replace(view, images=None) for view in self._initial)

    def local_evidence(self, strokes: Sequence[ReviewStroke], incomplete: set[str]) -> None:
        """Replace the coarse audit vectors without changing any issued section IDs."""
        self._strokes = tuple(s for s in strokes if s.id not in self._witnesses)
        self._index = StrokeIndex(self._strokes)
        self._incomplete = incomplete.copy()

    def initial_views(self) -> tuple[Inspection, ...]:
        """Precompute the highest-ranked sections. Clean proposals cost no views."""
        if self._initial is None:
            self._initial = tuple(self._inspect(s, INITIAL_CONTEXT_PX, "source") for s in self.issues[:3])
        return self._initial

    def inspection_bounds(self, section: Section, context_px: int) -> Bounds:
        left, top, right, bottom = self._bounds
        # A zero-context request still needs enough width for the path corridor.
        x, y, u, v = window(section.path, max(5 * self._snap, context_px))
        return max(left, x), max(top, y), min(right, u), min(bottom, v)

    def _inspect(self, section, context_px, detail):
        radius = 5 * self._snap
        bounds = self.inspection_bounds(section, context_px)
        local = self._index.query(bounds)
        graph = build_graph(local[:MAX_STROKES], section.path, radius) if local else None
        truncated = (self._truncated or section.section_id in self._incomplete
                     or len(local) > MAX_STROKES or bool(graph and graph.truncated))
        quality = ("truncated" if truncated else "vector" if local else
                   "raster_only" if self._source else "unavailable")
        if detail == "high" and (section.section_id, bounds) not in self._tiles:
            # Only the browser bridge can turn this into a higher-resolution view.
            quality = "high_detail_unavailable"
        view_id = identifier("view", section.section_id, bounds, detail, self._additional)
        view = _View(view_id, section, bounds, graph, {}, {}, {view_id, *section.witness_ids}, truncated,
                     self._source is not None or bool(graph and graph.targets))
        self._views[section.section_id] = view
        snaps = self._targets(view)
        original = self._route(view, section.path, original=True)
        if graph and not truncated and section.anchor_ids[0] != section.anchor_ids[1]:
            hypotheses = inferred_routes(section, self._index,
                                        [self._witnesses[w] for w in section.witness_ids],
                                        graph.targets, 3 * self._snap, self._source)
            options = [(path, ()) for path in graph.paths() if path != original.edit.points]
            options.extend(islice(hypotheses, MAX_PATHS))
            for path, inferred in options:
                if not inferred and not self._eligible(view, path):
                    continue
                if len(view.routes) == MAX_PATHS:
                    view.truncated = True
                    break
                self._route(view, path, inferred=inferred)
        return Inspection(view.id, section, bounds, quality, self._images(view), snaps, self._comparison(view))

    def _targets(self, view, kinds=None):
        targets = []
        for t in view.graph.targets if view.graph else ():
            if kinds and t.kind not in kinds:
                continue
            if len(targets) == MAX_TARGETS:
                return SnapResult(view.section.section_id, tuple(targets), True)
            pid = identifier("point", self._key, tuple(round(float(v), 8) for v in t.point))
            ids = t.stroke_ids[:MAX_TARGET_REFERENCES]
            targets.append(Target(t.point, t.kind, ids, t.clipped, t.gap_px, pid))
            view.evidence.update((pid, *ids))
            if not t.clipped and t.kind in ("endpoint", "finite_crossing"):
                view.points[pid] = t.point
        return SnapResult(view.section.section_id, tuple(targets), view.truncated)

    @staticmethod
    def _comparison(view):
        return Comparison(view.section.section_id, tuple(view.routes.values()),
                          len(view.routes) > 1 or bool(view.section.reasons), view.truncated)

    def _eligible(self, view: _View, path: Path) -> bool:
        if view.graph is None or not view.graph.supports_path(path):
            return False
        endpoints = {t.point for t in view.graph.targets if not t.clipped and t.kind == "endpoint"}
        return follows_faces(view.section.path, path, endpoints, self._snap * 5)

    def _route(self, view: _View, path: Path, *, original=False, inferred=()) -> Route:
        section = view.section
        sid = section.section_id
        cid = identifier("path", view.id, path, inferred)
        if cid in view.routes:
            return view.routes[cid]
        if len(view.routes) >= MAX_PATHS:
            raise ValueError("review_path_limit")
        span = section.span
        edit = Edit(span.proposal_id, span.start_edge, span.end_edge, path, inferred)
        evidence = measure_path(path, self._index)
        evidence = replace(evidence, stroke_ids=evidence.stroke_ids[:MAX_PATH_REFERENCES])
        conflicts = set(section.reasons)
        rejection = None
        draft = self._originals[section.proposal_id].model_copy(deep=True)
        if not original:
            # The unchanged sides just outside the directed replacement anchor
            # the edit. Several unsupported sides cannot vouch for each other.
            edges = draft.edges
            anchors = (edges[span.start_edge-1], edges[(span.end_edge+1) % len(edges)])
            if any(e.source == "unsupported" or e.support < .55 or e.ambiguous for e in anchors):
                rejection = "unstable_anchors"
            elif any(not any(matches_witness(a, b, self._witnesses[w], 5 * self._snap)
                             for a, b in zip(path, path[1:])) for w in section.witness_ids):
                rejection = "unresolved_dimension_conflict"
            else:
                try:
                    draft = next(p for p in self._validate([edit]) if p.id == section.proposal_id)
                except ValueError as error:
                    rejection = str(error)
            if rejection:
                draft = None
            if inferred:
                conflicts.add("inferred_boundary_segments")
            if evidence.turns < next(iter(view.routes.values())).evidence.turns:
                conflicts.add("check_genuine_return")
        route = Route(cid, sid, edit, original, evidence, tuple(sorted(conflicts)), rejection, draft)
        view.routes[cid] = route
        view.evidence.update((cid, *evidence.stroke_ids))
        return route

    def _view(self, sid):
        if sid not in self._views:
            raise ValueError("unviewed_review_section")
        return self._views[sid]

    def _preview(self, request: Candidate | PointChain) -> Preview:
        if isinstance(request, Candidate):
            for view in self._views.values():
                if route := view.routes.get(request.candidate_id):
                    return Preview(route, self._images(view, route.edit.points))
            raise ValueError("unknown_review_candidate")
        view = self._view(request.section_id)
        start, *middle, end = request.point_ids
        if (start, end) != view.section.anchor_ids or any(pid not in view.points for pid in middle):
            raise ValueError("invalid_review_points")
        original = view.section.path
        path = (original[0], *(view.points[pid] for pid in middle), original[-1])
        if view.truncated or not self._eligible(view, path):
            raise ValueError("unverified_review_chain")
        route = self._route(view, path)
        return Preview(route, self._images(view, path))

    def check_batch(self, batch: ToolBatch) -> list[InspectSection]:
        """Validate run scope and dependencies before requesting any browser work."""
        self._check_scope(batch)
        inspecting = [a for a in batch.actions if isinstance(a, InspectSection)]
        if len(inspecting) + self._additional > 2 or self._actions + len(batch.actions) > 8:
            raise ValueError("review_tool_limit")
        if len({a.section_id for a in inspecting}) != len(inspecting):
            raise ValueError("duplicate_review_inspection")
        requested = {a.section_id for a in inspecting}
        for action in inspecting:
            section = self.sections.get(action.section_id)
            if not section or section.proposal_id != action.proposal_id:
                raise ValueError("unknown_review_section")
        for action in batch.actions:
            if isinstance(action, (ComparePaths, FindSnapTargets)):
                if action.section_id not in requested:
                    self._view(action.section_id)
                if isinstance(action, ComparePaths):
                    anchors = self.sections[action.section_id].anchor_ids
                    if (action.start_anchor_id, action.end_anchor_id) != anchors:
                        raise ValueError("invalid_review_anchors")
            if isinstance(action, PreviewPolyline):
                route = action.route
                if isinstance(route, Candidate):
                    if not any(route.candidate_id in view.routes and sid not in requested
                               for sid, view in self._views.items()):
                        raise ValueError("unknown_review_candidate")
                else:
                    view = self._view(route.section_id)
                    if ((route.point_ids[0], route.point_ids[-1]) != view.section.anchor_ids
                            or any(pid not in view.points for pid in route.point_ids[1:-1])):
                        raise ValueError("invalid_review_points")
        return inspecting

    def execute(self, batch: ToolBatch) -> tuple[Inspection | Comparison | SnapResult | Preview, ...]:
        """Resolve inspections before searches in the same model turn."""
        inspecting = self.check_batch(batch)
        self._actions += len(batch.actions)
        views = {}
        for action in inspecting:
            section = self.sections[action.section_id]
            self._additional += 1
            views[section.section_id] = self._inspect(section, action.context_px, action.detail)
        results = []
        for action in batch.actions:
            if isinstance(action, InspectSection):
                results.append(views[action.section_id])
            elif isinstance(action, FindSnapTargets):
                results.append(self._targets(self._view(action.section_id), action.kinds))
            elif isinstance(action, ComparePaths):
                view = self._view(action.section_id)
                results.append(self._comparison(view))
            elif isinstance(action, PreviewPolyline):
                results.append(self._preview(action.route))
        return tuple(results)

    def _resolve(self, decisions):
        """Accept evidence and paths only from the latest view of the same issue."""
        selected = []
        # Once the issue menu has been issued, an omitted decision is a
        # deferral. A more local edge/corner view cannot bypass that lock.
        locked = {(section.proposal_id, i)
                  for section in self.issues if self._initial is not None and section.section_id not in decisions
                  for i in section.disputed_edges}
        for decision in decisions.values():
            view = self._views.get(decision.issue_id)
            if decision.issue_id not in self.sections or (view is None and (
                    self.sections[decision.issue_id].kind != "issue" or decision.decision != "defer")):
                raise ValueError("unknown_review_issue")
            if not set(decision.evidence_ids) <= (view.evidence if view else set()):
                raise ValueError("unknown_review_evidence")
            if decision.decision != "defer" and not view.has_evidence:
                raise ValueError("evidence_unavailable")
            if isinstance(decision, SelectRoute):
                route = view.routes.get(decision.candidate_id)
                if route is None or route.original or route.rejection:
                    raise ValueError("invalid_review_selection")
                selected.append(route)
            else:
                section = self.sections[decision.issue_id]
                locked.update((section.proposal_id, i) for i in section.disputed_edges)
        # Different section IDs can refer to the same original side. A more
        # local selection cannot override a keep/defer elsewhere in this turn.
        for route in selected:
            section = self.sections[route.section_id]
            pairs = set(zip(route.edit.points, route.edit.points[1:]))
            if any((section.proposal_id, i) in locked and (a, b) not in pairs
                   for i, a, b in zip(section.indices, section.path, section.path[1:])):
                raise ValueError("conflicting_review_decisions")
        edits = [_changed_span(self.sections[r.section_id], r) for r in selected]
        proposals = self._validate(edits) if edits else []
        return proposals, {code for route in selected for code in route.conflicts}

    def finish(self, turn: FinishReview | None, *, request_id: str | None = None,
               duration_ms: float = 0., provider_attempts: int = 0) -> OutlineReviewResult:
        """No turn means skip a clean ring or defer the outstanding issues.

        Even prevalidated previews must pass together. A failed selection
        discards the entire batch, including otherwise successful edits.
        """
        if turn is not None:
            self._check_scope(turn)
        decisions = {d.issue_id: d for d in turn.decisions} if turn else {}
        failure, conflicts = None, set()
        try:
            proposals, conflicts = self._resolve(decisions)
        except ValueError as error:
            proposals, failure, decisions = [], str(error), {}
        # Addressed sections first, then ranked omissions. Compact overflow
        # by ring so even a pathological page never silently drops a roof.
        pending = [s for s in self.issues if s.section_id not in decisions]
        sections = [self.sections[key] for key in decisions] + pending
        omitted = [s.span for s in pending]
        if len(omitted) > 128:
            ids = {s.proposal_id for s in pending}
            omitted = [dict(proposal_id=p.id, start_edge=0, end_edge=len(p.edges)-1)
                       for p in self._proposals if p.id in ids]
        issues = []
        for section in sections[:128]:
            decision = decisions.get(section.section_id)
            if decision:
                fields = decision.model_dump(exclude={"candidate_id"})
            else:
                fields = dict(issue_id=section.section_id, decision="defer", evidence_ids=[],
                              reason_code=failure or "unreviewed_section",
                              explanation=section.explanation)
            issues.append(ReviewIssue(**section.span.model_dump(), **fields))

        unresolved = bool(pending) or any(i.decision == "defer" for i in issues)
        warnings = ["Check unresolved sections on the original drawing."] if unresolved else []
        if any(v.truncated for v in self._views.values()):
            warnings.append("Some drawing detail or candidate paths exceeded the review limits.")
        if proposals:
            status, code = "revised", "path_selected"
            explanation = "The selected paths passed the combined geometry checks. Check the changes before applying."
            if any(p.inferred_edges for p in proposals):
                warnings.append("Confirm inferred spans against the source drawing.")
            if "check_genuine_return" in conflicts:
                warnings.append("The selected path removes turns. Check the original returns before applying.")
            if "parallel_face" in conflicts:
                warnings.append("Check the selected face against the requested boundary convention.")
        elif failure or unresolved:
            status, code = "inconclusive", failure or "unresolved_sections"
            explanation = "Review could not confirm the boundary. The original proposal is unchanged."
        else:
            status, code = "unchanged", "original_supported" if issues else "no_detected_risks"
            explanation = ("The reviewed sections retain the original boundary." if issues
                           else "No disputed sections were detected. The original proposal is unchanged.")
        return OutlineReviewResult(
            schema_version="outline-review-1", request_id=request_id or self._identity.review_id,
            identity=self._identity.model_copy(deep=True), status=status, reason_code=code,
            explanation=explanation, proposals=proposals, issues=issues, omitted_sections=omitted,
            warnings=warnings, run=dict(duration_ms=duration_ms, provider_attempts=provider_attempts,
                                       tool_actions=self._actions, initial_views=len(self._initial or ()),
                                       additional_views=self._additional),
        )
