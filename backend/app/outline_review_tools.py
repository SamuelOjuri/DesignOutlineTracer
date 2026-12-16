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
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, replace
from itertools import islice
from time import monotonic
from typing import Callable, Sequence

from shapely import union_all
from shapely.geometry import LineString, box

from . import outline_geometry as g
from .outline_models import OutlineResponse
from .outline_review_actions import (
    Candidate, ComparePaths, FindSnapTargets, FinishReview, InspectSection, PointChain,
    PreviewPolyline, ReviewScope, SelectRoute, ToolBatch,
)
from .outline_review_boundary import BoundaryAssessment, assess_boundary
from .outline_review_dimensions import DimensionEvidence, Measurement
from .outline_review_geometry import (
    Bounds, DimensionWitness, Path, PathEvidence, Section, audit_sections, follows_faces,
    identifier, inferred_routes, measure_path, path_kind, reliable, supports_fixed_flanks, window,
)
from .outline_review_graph import SnapTarget, StrokeGraph, StrokeIndex, build_graph
from .outline_review_models import (
    OutlineReviewResult, OutlineReviewStart, ReviewedProposal, ReviewIdentity,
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
    kind: str
    required_evidence_ids: tuple[str, ...]
    assessment: BoundaryAssessment

    def summary(self):
        a = self.assessment
        return dict(original=self.original, joins=tuple(j["support"] for j in a.joins),
                    continuous_px=a.continuous_px, inferred_px=a.inferred_px,
                    turns=self.evidence.turns, face=a.face, measurement=a.measurement)


@dataclass(frozen=True)
class Comparison:
    section_id: str
    routes: tuple[Route, ...]
    ambiguous: bool
    truncated: bool
    menu_limited: bool


@dataclass(frozen=True)
class Inspection:
    view_id: str
    section: Section
    bounds: Bounds
    quality: str
    images: SectionImages | None
    snaps: SnapResult
    comparison: Comparison
    focus_id: str
    measurements: tuple[Measurement, ...]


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
    focus_id: str
    index: StrokeIndex
    coverage_missing: bool
    measurements: tuple[Measurement, ...]
    menu_limited: bool = False
    ambiguous_options: bool = False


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
                 truncated: bool = False, recorder: Callable[[dict], None] | None = None):
        started = monotonic()
        self._recorder = recorder
        self._statuses: dict[str, str] = {}
        self._received: dict[str, tuple[int, int]] = {}
        # Run-local, bound to this upload, source hash, revisions and calibration by check_request.
        self._coverage: dict[str, list[tuple[Bounds, set[str]]]] = {}
        self._dimensions: dict[str, list[DimensionEvidence]] = {}
        self._annotations: set[str] = set()
        self._version = start.schema_version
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
        self._windings = {p.id: 1 if g._area([(q.x, q.y) for q in p.points]) > 0 else -1 for p in self._proposals}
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
                                  StrokeIndex(tuple(by_id.values())) if witnesses else self._index,
                                  witnesses, policy=request.boundary_policy)
        self.sections = {s.section_id: s for s in sections}
        self.issues = tuple(s for s in sections if s.kind == "issue")
        self._owners = {(s.proposal_id, i): s for s in self.issues for i in s.disputed_edges}
        self._views: dict[str, _View] = {}
        self._initial: tuple[Inspection, ...] | None = None
        self._actions = self._additional = 0
        if self._recorder:
            for rank, section in enumerate(self.issues):
                self._record("audit", section, rank=rank, skipped_initial=rank >= 3,
                             reasons=section.reasons, elapsed_ms=(monotonic() - started) * 1000)

    def _outside(self, section):
        edges = self._originals[section.proposal_id].edges
        if section.stops:
            # The fixed portions outside the search are part of the two
            # flanks themselves. Both must pass the original reliability test.
            return edges[section.indices[0]], edges[section.indices[-2]]
        return edges[section.indices[0] - 1], edges[section.indices[-1]]

    def owner(self, section):
        """A zoom changes evidence, never the permission or the fixed corners."""
        if section.kind == "issue":
            return section
        owners = {self._owners.get((section.proposal_id, i)) for i in section.disputed_edges}
        return next((s for s in self.issues if s in owners), section)

    def add_coverage(self, sid, bounds, strokes, dimensions: DimensionEvidence):
        # Only called for complete, identity-checked native windows. A nearby
        # view of a different issue cannot make a partial batch authoritative.
        owner = self.owner(self.sections[sid])
        self._coverage.setdefault(owner.section_id, []).append((bounds, {s.id for s in strokes}))
        self._annotations.update(dimensions.annotation_ids)
        self._dimensions.setdefault(owner.section_id, []).append(dimensions)
        witnesses = {m.witness.stroke_id for m in dimensions.measurements if m.status == "verified"}
        self._witnesses.update((s.id, s) for s in strokes if s.id in witnesses)

    def record_tile(self, sid, strokes):
        """Count the native batch before removing annotations or incomplete coverage."""
        if self._recorder:
            self._received[sid] = len(strokes), sum(s.start_clipped + s.end_clipped for s in strokes)

    def _local_index(self, section, radius):
        if not self._statuses:  # Explicit offline fixtures provide their own complete stroke set.
            return self._index, False
        regions = self._coverage.get(section.section_id, [])
        ids = set().union(*(ids for _, ids in regions))
        index = StrokeIndex([s for s in self._strokes if s.id in ids])
        corridor = LineString(section.graph_path).buffer(radius).intersection(box(*self._bounds))
        covered = union_all([box(*bounds) for bounds, _ in regions])
        return index, not covered.covers(corridor)

    def _record(self, event, section, view=None, **fields):
        self._recorder(dict(event=event, proposal_id=section.proposal_id, issue_id=section.section_id,
                            view_id=view.id if view else None, section_indices=section.indices,
                            disputed_edges=section.disputed_edges, anchors=(section.path[0], section.path[-1]),
                            outside=[e.model_dump() for e in self._outside(section)], **fields))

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
                              tile_png=self._tiles.get((view.focus_id, view.bounds)))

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

    def local_evidence(self, strokes: Sequence[ReviewStroke], incomplete: set[str], *, statuses=None) -> None:
        """Replace the coarse audit vectors without changing any issued section IDs."""
        self._strokes = tuple(s for s in strokes if s.id not in self._witnesses and s.id not in self._annotations)
        self._index = StrokeIndex(self._strokes)
        self._incomplete = incomplete.copy()
        self._statuses = dict(statuses or {})

    def initial_views(self) -> tuple[Inspection, ...]:
        """Precompute the highest-ranked sections. Clean proposals cost no views."""
        if self._initial is None:
            self._initial = tuple(self._inspect(s, INITIAL_CONTEXT_PX, "source") for s in self.issues[:3])
        return self._initial

    def inspection_bounds(self, section: Section, context_px: int, *, cover_owner=False) -> Bounds:
        left, top, right, bottom = self._bounds
        # A zero-context request still needs enough width for the path corridor.
        if cover_owner:
            focus = self.owner(section).graph_path
        else:
            focus = section.path[1:2] if section.kind == "corner" else section.graph_path
        x, y, u, v = window(focus, max(5 * self._snap, context_px))
        return max(left, x), max(top, y), min(right, u), min(bottom, v)

    def _inspect(self, focus, context_px, detail):
        started = monotonic()
        section = self.owner(focus)
        radius = 5 * self._snap
        bounds = self.inspection_bounds(focus, context_px)
        index, missing = self._local_index(section, radius)
        dimensions = self._dimensions.get(section.section_id, ())
        missing |= any(d.incomplete for d in dimensions)
        if detail == "high" and self._statuses and self._statuses.get(focus.section_id) != "complete":
            missing = True
        local = index.query(self.inspection_bounds(section, 0))
        graph = build_graph(local, section.graph_path, radius) if local else None
        constructed = monotonic()
        losses = Counter()
        truncated = (self._truncated or focus.section_id in self._incomplete
                     or missing and bool(local) or bool(graph and graph.truncated))
        quality = ("truncated" if truncated else "vector" if local else
                   "raster_only" if self._source else "unavailable")
        if detail == "high" and (focus.section_id, bounds) not in self._tiles:
            # Only the browser bridge can turn this into a higher-resolution view.
            quality = "high_detail_unavailable"
        view_id = identifier("view", section.section_id, focus.section_id, bounds, detail, self._additional)
        measurements = {(m.witness, m.status): m for d in dimensions for m in d.for_section(section, view_id)}
        verified = {m.witness.stroke_id for m in measurements.values() if m.status == "verified"}
        if verified:
            section = replace(section, witness_ids=tuple(sorted(verified.union(section.witness_ids))))
        view = _View(view_id, section, bounds, graph, {}, {}, {view_id, *section.witness_ids}, truncated,
                     self._source is not None or bool(graph and graph.targets), focus.section_id, index, missing,
                     tuple(measurements.values()))
        view.evidence.update(m.evidence_id for m in measurements.values())
        snaps = self._targets(view)
        self._issue(view, self._route(view, section.path, original=True))
        considered = []
        if "unstable_anchors" in section.reasons:
            losses["unstable_anchors"] += 1
        elif graph and not truncated and section.anchor_ids[0] != section.anchor_ids[1]:
            considered = self._menu(view, losses)
        filtered = monotonic()
        images = self._images(view)
        # A timeout may request fallback during construction. Only publish a
        # complete menu, including its original route, to the finish handler.
        self._views[section.section_id] = view
        if self._recorder:
            self._trace_view(view, snaps, local, losses, considered, detail, quality, started, constructed, filtered)
        return Inspection(view.id, section, bounds, quality, images, snaps, self._comparison(view),
                          focus.section_id, view.measurements)

    def _menu(self, view, losses):
        """Validate bounded proposals first. Rejections cannot crowd out valid options."""
        section, graph = view.section, view.graph
        errors = []
        options = [(section.anchored(path), ()) for path in graph.paths() if path != section.graph_path]
        if not section.stops:
            hypotheses = inferred_routes(section, view.index, [self._witnesses[w] for w in section.witness_ids],
                                        graph.targets, 3 * self._snap, self._source, rejected=errors)
            options.extend(islice(hypotheses, MAX_PATHS))
        losses.update(errors)
        baseline = LineString(section.path)
        seen, considered = [baseline], []
        for path, inferred in options:
            shape = LineString(path)
            if any(shape.hausdorff_distance(other) <= g.EPS for other in seen):
                losses["duplicate_path"] += 1
                continue
            if not inferred and not self._eligible(view, path):
                losses["unsupported_face"] += 1
                continue
            seen.append(shape)
            route = self._route(view, path, inferred=inferred)
            if route.rejection:
                losses[route.rejection] += 1
            considered.append(route)

        def rank(route):
            path = route.edit.points
            return (bool(route.rejection), sum(j["support"] != "drawn" for j in route.assessment.joins),
                    route.assessment.measurement != "verified", not route.evidence.continuous,
                    -round(route.evidence.support, 6),
                    round(route.evidence.unsupported_px, 6), len(route.conflicts),
                    round(LineString(path).hausdorff_distance(baseline), 6), min(path, path[::-1]))

        # An equally plausible second reading is a reason to inspect, never
        # permission to select the shortest or smoothest path.
        def competing(route):
            return replace(route, rejection="competing_boundary", draft=route.draft if route.original else None,
                           conflicts=tuple(sorted({*route.conflicts, "competing_boundary"})))

        viable = [r for r in considered if not r.rejection]
        current = next(iter(view.routes.values()))
        if section.stops and len(graph.paths()) > 1:
            # A connected return or second face must not disappear just
            # because the fixed-flank search only accepts same-turn edits.
            losses["competing_boundary"] += 1
            view.ambiguous_options = True
            view.routes[current.candidate_id] = competing(current)
        if len(viable) > 1:
            view.ambiguous_options = True
            considered = [r if r.rejection else competing(r) for r in considered]
            losses["competing_boundary"] += len(viable)
        if current.rejection in (None, "ambiguous_return") and (viable or any(r.rejection in {
                "supported_return", "competing_boundary", "deck_face_uncertain"} for r in considered)):
            view.routes[current.candidate_id] = competing(current)
        # Preserve a representative of each valid interpretation first.
        ordered = sorted(considered, key=rank)
        first = {}
        for route in ordered:
            first.setdefault(route.kind, route.candidate_id)
        ordered.sort(key=lambda r: (bool(r.rejection), r.candidate_id not in first.values()))
        for route in ordered:
            if len(view.routes) < MAX_PATHS:
                self._issue(view, route)
            else:
                view.menu_limited = True
                losses["rejection_not_shown" if route.rejection else "valid_dropped_by_ranking"] += 1
        return considered

    def _trace_view(self, view, snaps, local, losses, considered, detail, quality, started, constructed, filtered):
        section, graph = view.section, view.graph
        reasons = []
        if section.anchor_ids[0] == section.anchor_ids[1]:
            reasons.append("coincident_anchors")
        if self._truncated or view.focus_id in self._incomplete:
            reasons.append("vectors_truncated")
        if view.coverage_missing:
            reasons.append("incomplete_coverage")
        if graph:
            reasons.extend(graph.limits)
        else:
            reasons.append("no_local_strokes")
        routes = list(view.routes.values())
        reasons.extend(losses)
        empty = not any(not r.rejection for r in routes[1:])
        if empty and not reasons:
            reasons.append("only_original" if graph.paths() else "no_connected_path")

        def describe(r):
            return dict(candidate_id=r.candidate_id, original=r.original, rejection=r.rejection,
                        points=r.edit.points, kind=r.kind, required_evidence_ids=r.required_evidence_ids,
                        boundary=r.assessment.summary())

        # Select the least supported disputed segment and inspect the weaker
        # of its two joins. Physical ties are independent of the ring order.
        i = min((j for j, edge in enumerate(section.indices[:-1]) if edge in section.disputed_edges),
                key=lambda j: (measure_path(section.path[j:j+2], view.index).support,
                               sorted(section.path[j:j+2])))
        ends = {t.point for t in graph.targets if t.kind == "endpoint" and not t.clipped} if graph else set()
        corner = min((i, i + 1), key=lambda j: (section.path[j] in ends, section.path[j]))
        received, clipped = self._received.get(view.focus_id, (None, None))
        self._record(
            "view", section, view, bounds=view.bounds, detail=detail, quality=quality,
            vector_status=self._statuses.get(view.focus_id, "source"), focus_id=view.focus_id,
            coverage_complete=not view.coverage_missing,
            received_strokes=received, received_clipped_ends=clipped,
            clipped_ends=sum(s.start_clipped + s.end_clipped for s in local),
            local_strokes=len(local), graph=graph.stats if graph else {}, limits=graph.limits if graph else (),
            fixed_flank_stops=section.stops,
            targets_shown=len(snaps.targets), snap_display_limited=bool(graph and len(graph.targets) > MAX_TARGETS),
            losses=dict(losses), reasons=reasons, blocking_reason=reasons[0] if empty else None,
            focus_corner=section.indices[corner], focus_edge=section.indices[i],
            candidates=[describe(r) for r in routes], distinct_paths=dict(Counter(r.kind for r in considered)),
            filtered_candidates=[describe(r) for r in considered if r.candidate_id not in view.routes],
            construction_ms=(constructed - started) * 1000, filtering_ms=(filtered - constructed) * 1000,
            rendering_ms=(monotonic() - filtered) * 1000)

    def _targets(self, view, kinds=None):
        targets = []
        for t in view.graph.targets if view.graph else ():
            if kinds and t.kind not in kinds:
                continue
            if len(targets) == MAX_TARGETS:
                return SnapResult(view.section.section_id, tuple(targets), True)
            pid = identifier("point", view.id, tuple(round(float(v), 8) for v in t.point))
            ids = t.stroke_ids[:MAX_TARGET_REFERENCES]
            targets.append(Target(t.point, t.kind, ids, t.clipped, t.gap_px, pid))
            view.evidence.update((pid, *ids))
            if not t.clipped and t.kind in ("endpoint", "finite_crossing"):
                view.points[pid] = t.point
        return SnapResult(view.section.section_id, tuple(targets), False)

    @staticmethod
    def _comparison(view):
        return Comparison(view.section.section_id, tuple(view.routes.values()),
                          len(view.routes) > 1 or bool(view.section.reasons), view.truncated, view.menu_limited)

    def _eligible(self, view: _View, path: Path) -> bool:
        section = view.section
        graph = view.graph
        if graph is None:
            return False
        local = path
        if section.stops:
            # Apply the same restrictions to point chains. Neither a free
            # turn at a stop nor an unenumerated path can move a fixed line.
            if len(graph.paths()) != 1 or graph.paths()[0][1:-1] != path[1:-1]:
                return False
            local = graph.paths()[0]
            if not supports_fixed_flanks(section, local, view.index, self._snap, self._windings[section.proposal_id]):
                return False
        if not graph.supports_path(local):
            return False
        endpoints = {t.point for t in graph.targets if not t.clipped and t.kind == "endpoint"}
        return follows_faces(view.section.path, path, endpoints, self._snap * 5)

    def _route(self, view: _View, path: Path, *, original=False, inferred=()) -> Route:
        section = view.section
        sid = section.section_id
        cid = identifier("path", view.id, path, inferred)
        if cid in view.routes:
            return view.routes[cid]
        span = section.span
        edit = Edit(span.proposal_id, span.start_edge, span.end_edge, path, inferred)
        evidence = measure_path(path, view.index)
        evidence = replace(evidence, stroke_ids=evidence.stroke_ids[:MAX_PATH_REFERENCES])
        conflicts = set(section.reasons)
        rejection = None
        draft = self._originals[section.proposal_id].model_copy(deep=True)
        if not original:
            # The unchanged sides just outside the directed replacement anchor
            # the edit. Several unsupported sides cannot vouch for each other.
            if "unstable_anchors" in section.reasons or not all(map(reliable, self._outside(section))):
                rejection = "unstable_anchors"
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
        assessment = assess_boundary(
            view, cid, path, evidence, inferred, evidence if original else next(iter(view.routes.values())).evidence,
            self._windings[section.proposal_id], self._identity.boundary_policy, 5 * self._snap, self._source,
            [self._witnesses[w] for w in section.witness_ids])
        rejection = rejection or assessment.rejection
        if rejection:
            conflicts.add(rejection)
        return Route(cid, sid, edit, original, evidence, tuple(sorted(conflicts)), rejection,
                     draft if original or not rejection else None, path_kind(section.path, path, inferred),
                     assessment.required_ids, assessment)

    @staticmethod
    def _issue(view, route):
        if route.candidate_id not in view.routes and len(view.routes) >= MAX_PATHS:
            raise ValueError("review_path_limit")
        view.routes[route.candidate_id] = route
        view.evidence.update((route.candidate_id, *route.evidence.stroke_ids, *route.required_evidence_ids))
        # Original joins are visible and citable, but only changed joins
        # are mandatory. Register them solely on the issuing view.
        view.evidence.update(join["evidence_id"] for join in route.assessment.joins)
        for transition in route.assessment.transitions:
            view.evidence.add(transition["evidence_id"])
            view.evidence.update(transition["stroke_ids"])

    def _view(self, sid):
        if sid in self.sections:
            sid = self.owner(self.sections[sid]).section_id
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
        if not route.rejection and (view.ambiguous_options or any(
                not r.original and not r.rejection and LineString(r.edit.points).hausdorff_distance(
                    LineString(path)) > g.EPS for r in view.routes.values())):
            route = replace(route, rejection="competing_boundary", draft=None)
        self._issue(view, route)
        return Preview(route, self._images(view, path))

    def check_batch(self, batch: ToolBatch) -> list[InspectSection]:
        """Validate run scope and dependencies before requesting any browser work."""
        self._check_scope(batch)
        inspecting = [a for a in batch.actions if isinstance(a, InspectSection)]
        if len(inspecting) + self._additional > 2 or self._actions + len(batch.actions) > 8:
            raise ValueError("review_tool_limit")
        if len({a.section_id for a in inspecting}) != len(inspecting):
            raise ValueError("duplicate_review_inspection")
        requested = set()
        for action in inspecting:
            section = self.sections.get(action.section_id)
            if not section or section.proposal_id != action.proposal_id:
                raise ValueError("unknown_review_section")
            requested.add(self.owner(section).section_id)
        for action in batch.actions:
            if isinstance(action, (ComparePaths, FindSnapTargets)):
                section = self.sections.get(action.section_id)
                if not section or self.owner(section).section_id not in requested:
                    self._view(action.section_id)
                if isinstance(action, ComparePaths):
                    anchors = self.owner(section).anchor_ids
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
                    if (view.section.section_id in requested
                            or (route.point_ids[0], route.point_ids[-1]) != view.section.anchor_ids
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
                if route is None or route.original:
                    raise ValueError("invalid_review_selection")
                self._check_decision(view, route, decision)
                selected.append(route)
            else:
                section = self.sections[decision.issue_id]
                if decision.decision == "keep":
                    self._check_decision(view, next(iter(view.routes.values())), decision)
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

    def _check_decision(self, view, route, decision):
        if route.rejection:
            raise ValueError(route.rejection)
        if view.truncated or view.coverage_missing:
            raise ValueError("incomplete_coverage")
        if not set(route.required_evidence_ids).issubset(decision.evidence_ids):
            raise ValueError("missing_transition_evidence")
        if self._annotations and self._annotations.intersection(measure_path(route.edit.points, view.index).stroke_ids):
            raise ValueError("stale_boundary_evidence")

    def finish(self, turn: FinishReview | None, *, request_id: str | None = None,
               duration_ms: float = 0., provider_attempts: int = 0, record: bool = True) -> OutlineReviewResult:
        """No turn means skip a clean ring or defer the outstanding issues.

        Even prevalidated previews must pass together. A failed selection
        discards the entire batch, including otherwise successful edits.
        """
        if turn is not None:
            self._check_scope(turn)
        decisions = {d.issue_id: d for d in turn.decisions} if turn else {}
        started = monotonic()
        attempted = decisions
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
            view = self._views.get(section.section_id)
            if view and self._version == "outline-review-2":
                original, *options = view.routes.values()
                fields["comparison"] = [original.summary()]
                if isinstance(decision, SelectRoute):
                    fields["comparison"].append(view.routes[decision.candidate_id].summary())
                elif options and fields["decision"] == "defer":
                    fields["comparison"].append(options[0].summary())
            if fields["decision"] == "defer" and view:
                original = next(iter(view.routes.values()))
                message = {
                    "conflicting_measurements": "The measured distance conflicts with the drawing. Check the scale and both faces.",
                    "competing_boundary": "Two paths may follow different faces. Check both joins on the original drawing.",
                    "ambiguous_return": "A wall line continues past a turn. Check whether the insulation follows the step or continues along the wall.",
                    "supported_return": "Visible connectors support the return. Check both turns before changing this wall.",
                    "incomplete_coverage": "The view does not establish both joins. Check this section on the original drawing.",
                    "missing_transition_evidence": "The review did not explain each change of face. Check both joins.",
                }.get(failure or original.rejection)
                if message:
                    fields["explanation"] = (message + " " + section.explanation)[:500]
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
        if record and self._recorder:
            displayed = {p.id: [(v.x, v.y) for v in p.points] for p in proposals or self._proposals}
            for sid in dict.fromkeys([*self._views, *(s.section_id for s in self.issues)]):
                decision = attempted.get(sid)
                section = self.sections[sid]
                self._record("decision", section, self._views.get(sid),
                             decision=decision.decision if decision else "defer", submitted=decision is not None,
                             candidate_id=getattr(decision, "candidate_id", None),
                             evidence_ids=decision.evidence_ids if decision else [],
                             validation_failure=failure, displayed_points=displayed[section.proposal_id],
                             elapsed_ms=(monotonic() - started) * 1000)
        return OutlineReviewResult(
            schema_version=self._version, request_id=request_id or self._identity.review_id,
            identity=self._identity.model_copy(deep=True), status=status, reason_code=code,
            explanation=explanation, proposals=proposals, issues=issues, omitted_sections=omitted,
            warnings=warnings, run=dict(duration_ms=duration_ms, provider_attempts=provider_attempts,
                                       tool_actions=self._actions, initial_views=len(self._initial or ()),
                                       additional_views=self._additional),
        )
