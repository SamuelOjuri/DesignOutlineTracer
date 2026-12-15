"""Exercise the same issued IDs, geometry and final validation as a scripted reviewer."""
from hashlib import sha256
from math import cos, radians, sin
import unittest

from PIL import Image, ImageDraw

from backend.app.outline_geometry import SourceRaster
from backend.app.outline_models import OutlineResponse
from backend.app.outline_review_actions import FinishReview, ToolBatch
from backend.app.outline_review_geometry import DimensionWitness
from backend.app.outline_review_models import OutlineReviewContinue, OutlineReviewStart, ReviewTileRequest
from backend.app.outline_review_tools import OutlineReviewTools
from fake_outline_reviewer import FakeOutlineReviewer
from test_images import image_bytes
from test_outline_review_splice import proposal, ring, strokes


STEP = ((100, 100), (300, 100), (300, 140), (296, 140), (296, 250),
        (300, 250), (300, 300), (100, 300))
FLAT = (STEP[0], STEP[1], STEP[6], STEP[7])
SCOPE = dict(review_id="review", draft_revision=0)
SIZE = (500, 500)


def messages(*proposals):
    common = dict(page_id="page", request_id="base", source_image_hash="a" * 64,
                  roi_revision=1, geometry_revision=2, boundary_policy="inner_parapet")
    start = OutlineReviewStart(
        schema_version="outline-review-1", request_id="review", upload_id="upload",
        outline=dict(schema_version="outline-1", **common,
                     roi=dict(id="roi", revision=1, box_2d=(0, 0, 1000, 1000))))
    response = OutlineResponse(
        **common, roi_id="roi", roi_annotation_revision=1, status="complete", proposals=list(proposals),
        warnings=[], crop=dict(x=0, y=0, width=500, height=500, inference_width=500, inference_height=500),
        run=dict(model="gemini-4-neon", prompt_version="v1", algorithm_version="v8", settings={},
                 duration_ms=0, cached=True, provider_attempts=0))
    return start, response


def tools_for(points=STEP, *, extra=(), **kwargs):
    ink = strokes(points + points[:1], *extra)
    return OutlineReviewTools(*messages(proposal(points)), SIZE, strokes=ink, **kwargs)


def decide(view, route=None, **changes):
    references = (route or view.comparison.routes[0]).required_evidence_ids
    decision = dict(issue_id=view.section.section_id, decision="keep", reason_code="visible_turn",
                    explanation="The visible returns meet both sides.", evidence_ids=list(references))
    if route:
        decision.update(decision="select", candidate_id=route.candidate_id, reason_code="continuous_face",
                        explanation="The continuous face connects both adjoining sides.")
    return {**decision, **changes}


def finish(*decisions):
    return FinishReview(**SCOPE, operation="finish_review", decisions=list(decisions))


def batch(*actions):
    return ToolBatch(**SCOPE, actions=list(actions))


def compare(section):
    start, end = section.anchor_ids
    return dict(operation="compare_paths", section_id=section.section_id, start_anchor_id=start, end_anchor_id=end)


def inspect(section):
    return dict(operation="inspect_section", section_id=section.section_id,
                proposal_id=section.proposal_id, context_px=12, detail="source")


class ReviewToolsTests(unittest.TestCase):
    def test_clean_skip_and_frozen_context(self):
        start, response = messages(proposal(FLAT))
        start.outline.vector_segments = []
        review = OutlineReviewTools(start, response, SIZE, strokes=strokes(FLAT + FLAT[:1]))
        self.assertEqual(len(review.sections), 8)
        self.assertEqual(review.initial_views(), ())
        self.assertEqual(review.finish(None).reason_code, "no_detected_risks")
        start.outline.roi.revision = 2
        response.proposals[0].points[0].x = 90
        self.assertEqual(review.finish(None).identity.roi_annotation_revision, 1)
        self.assertTrue(all((90, 100) not in s.path for s in review.sections.values()))
        with self.assertRaisesRegex(ValueError, "review_context_mismatch"):
            OutlineReviewTools(start, response, SIZE)

    def test_reviewer_pauses_then_previews_and_selects_a_different_turn_count(self):
        start, response = messages(proposal(STEP))
        saved = response.model_copy(deep=True)
        bounds = dict(left=0, top=0, right=500, bottom=500)
        request = ReviewTileRequest(tile_id="local", source_bounds=bounds, max_side_px=500,
                                    max_png_bytes=100_000, max_strokes=4000)
        reviewer = FakeOutlineReviewer(start.outline, start.upload_id, request)
        paused = reviewer.start(start, 1000)
        png = image_bytes(SIZE)
        transform = (1, 0, 0, 1, 0, 0)
        continuation = OutlineReviewContinue(
            schema_version=start.schema_version, request_id="continue", identity=paused.identity,
            step=paused.step, continuation_id=paused.continuation_id,
            evidence=[dict(status="available", tile_id="local", source_bounds=bounds,
                           width=500, height=500, source_to_tile=transform, tile_to_source=transform,
                           png_sha256=sha256(png).hexdigest(), png_bytes=len(png), vector_status="complete",
                           strokes=strokes(FLAT + FLAT[:1]))])

        def script(tools):
            view, = tools.initial_views()
            self.assertIn("short_return", view.section.reasons)
            self.assertTrue(view.comparison.ambiguous)
            original, alternate = view.comparison.routes
            self.assertTrue(original.original)
            self.assertEqual(original.evidence.turns - alternate.evidence.turns, 4)
            self.assertTrue(alternate.evidence.continuous)
            self.assertIsNone(alternate.rejection)
            preview, = tools.execute(batch(dict(operation="preview_polyline",
                                                route=dict(candidate_id=alternate.candidate_id))))
            self.assertEqual(preview.route.draft.area_vs_fitted.added_px2, 440)
            # The final result must be reconstructed, never copied from the preview.
            preview.route.draft.points[0].x = 99
            return finish(decide(view, alternate))

        result = reviewer.resume(continuation, {"local": png}, 1040, fitted=response, page_size=SIZE, script=script)
        self.assertEqual(result.status, "revised")
        self.assertEqual(result.request_id, "continue")
        self.assertEqual(ring(result.proposals[0]), FLAT)
        self.assertEqual(result.proposals[0].proposed_points, saved.proposals[0].proposed_points)
        self.assertEqual(result.run.provider_attempts, 0)
        self.assertEqual(result.run.tool_actions, 1)
        self.assertTrue(any("removes turns" in message for message in result.warnings))
        self.assertEqual(response, saved)

    def test_real_returns_have_no_shortcut_without_a_finite_face(self):
        for extra in ((), (((300, 158), (300, 230)),), (((305, 50), (305, 340)),)):
            tools = tools_for(extra=extra)
            view, = tools.initial_views()
            self.assertEqual(len(view.comparison.routes), 1)
            self.assertEqual(tools.finish(finish(decide(view))).status, "unchanged")
            deferred = tools.finish(None)
            self.assertEqual(deferred.status, "inconclusive")
            self.assertEqual(deferred.issues[0].decision, "defer")
            self.assertFalse(deferred.proposals)

    def test_oblique_wraparound_and_winding_give_the_same_choices(self):
        c, s = cos(radians(37)), sin(radians(37))
        rotated = tuple((220 + c*x - s*y, 30 + s*x + c*y) for x, y in STEP)
        ids = set()
        for order in (rotated, rotated[::-1]):
            for shift in (0, 3, 5):
                points = order[shift:] + order[:shift]
                visible = (rotated[0], rotated[1], rotated[6], rotated[7], rotated[0])
                tools = OutlineReviewTools(*messages(proposal(points)), SIZE, strokes=strokes(visible))
                view, = tools.initial_views()
                ids.add(view.section.section_id)
                route = view.comparison.routes[1]
                result = tools.finish(finish(decide(view, route)))
                self.assertEqual(result.status, "revised")
                self.assertAlmostEqual(result.proposals[0].area_vs_fitted.added_px2, 440)
                self.assertEqual(len(result.proposals[0].points), 4)
        self.assertEqual(len(ids), 1)

    def test_missing_return_can_be_added_using_only_issued_points(self):
        tools = OutlineReviewTools(*messages(proposal(FLAT)), SIZE, strokes=strokes(STEP + STEP[:1]))
        edge = next(s for s in tools.sections.values() if s.kind == "edge" and s.indices == (1, 2))
        owner = tools.owner(edge)
        with self.assertRaisesRegex(ValueError, "unviewed"):
            tools.execute(batch(compare(edge)))
        menu, view, snaps = tools.execute(batch(compare(owner), inspect(edge), dict(
            operation="find_snap_targets", section_id=edge.section_id, kinds=["endpoint"])))
        self.assertEqual(menu, view.comparison)
        self.assertEqual(view.section, owner)
        by_point = {t.point: t.point_id for t in snaps.targets}
        a, b = owner.anchor_ids
        ids = [a, *(by_point[p] for p in STEP[1:7]), b]
        chain = dict(operation="preview_polyline", route=dict(section_id=edge.section_id, point_ids=ids))
        preview, = tools.execute(batch(chain))
        self.assertEqual(ring(preview.route.draft), STEP)
        for invalid, code in (([a, "made_up", b], "invalid_review_points"),
                              ([a, ids[2], b], "unverified_review_chain")):
            chain["route"]["point_ids"] = invalid
            with self.assertRaisesRegex(ValueError, code):
                tools.execute(batch(chain))
        result = tools.finish(finish(decide(view, preview.route)))
        self.assertEqual(ring(result.proposals[0]), STEP)

    def test_missing_evidence_and_invalid_or_stale_ids_cannot_select(self):
        tools = tools_for(extra=(FLAT[1:3],))
        view, = tools.initial_views()
        route = view.comparison.routes[1]
        for change in (dict(evidence_ids=["fake"]), dict(candidate_id="fake"), dict(issue_id="wrong"),
                       dict(candidate_id=view.comparison.routes[0].candidate_id)):
            result = tools.finish(finish(decide(view, route, **change)))
            self.assertEqual(result.status, "inconclusive")
            self.assertFalse(result.proposals)
        for change in (dict(draft_revision=1), dict(review_id="another")):
            with self.assertRaisesRegex(ValueError, "stale_review_scope"):
                tools.execute(batch(compare(view.section)).model_copy(update=change))
            with self.assertRaisesRegex(ValueError, "stale_review_scope"):
                tools.finish(finish(decide(view)).model_copy(update=change))
        with self.assertRaisesRegex(ValueError, "invalid_review_anchors"):
            tools.execute(batch(dict(compare(view.section), start_anchor_id="other")))
        tools.execute(batch(inspect(view.section)))
        self.assertFalse(tools.finish(finish(decide(view, route))).proposals)

    def test_ranked_issues_include_every_component_and_missing_decisions_defer(self):
        def review(reverse):
            roofs, paths = [], []
            for i in range(4):
                points = tuple((x + i*125, y) for x, y in ((10, 20), (100, 20), (100, 110), (10, 110)))
                paths.append(points + points[:1])
                order = (points[1], points[0], points[3], points[2]) if reverse else points
                roof = proposal(order, str(i))
                roof.edges[0].ambiguous = True
                roofs.append(roof)
            return OutlineReviewTools(*messages(*(roofs[::-1] if reverse else roofs)), SIZE, strokes=strokes(*paths))
        for reverse in (False, True):
            tools = review(reverse)
            self.assertEqual([s.proposal_id for s in tools.issues], ["0", "1", "2", "3"])
            views = tools.initial_views()
            self.assertEqual(len(views), 3)
            result = tools.finish(finish(decide(views[0])))
            self.assertEqual(result.status, "inconclusive")
            self.assertEqual(len(result.omitted_sections), 3)
            self.assertEqual([i.decision for i in result.issues], ["keep", "defer", "defer", "defer"])

    def test_overlapping_corner_decision_cannot_override_a_keep_or_deferral(self):
        tools = tools_for(extra=(FLAT[1:3],))
        first, = tools.initial_views()
        other = next(s for s in tools.sections.values() if s.kind == "corner" and s.indices[1] == 2)
        second, = tools.execute(batch(inspect(other)))
        self.assertEqual(first.section, second.section)
        self.assertNotEqual(first.view_id, second.view_id)
        invalid = tools.finish(finish(decide(first, first.comparison.routes[1])))
        self.assertEqual(invalid.status, "inconclusive")
        self.assertFalse(invalid.proposals)
        for decision in ("keep", "defer"):
            with self.assertRaisesRegex(ValueError, "duplicate_review_reference"):
                finish(decide(first, first.comparison.routes[1]), decide(second, decision=decision))

    def test_truncation_raster_and_all_weak_edges_do_not_invent_nodes(self):
        limited = tools_for(extra=(FLAT[1:3],), truncated=True)
        view, = limited.initial_views()
        self.assertTrue(view.comparison.truncated)
        self.assertEqual(len(view.comparison.routes), 1)
        weak = proposal(STEP)
        for edge in weak.edges:
            edge.source, edge.support, edge.ambiguous = "unsupported", 0., True
        with Image.new("L", SIZE, 255) as gray:
            tools = OutlineReviewTools(*messages(weak), SIZE, source=SourceRaster(gray, (0, 0), SIZE))
            view, = tools.initial_views()
            self.assertEqual(view.quality, "raster_only")
            self.assertTrue(view.images.pristine_png)
            self.assertFalse(view.snaps.targets)
            self.assertEqual(len(view.comparison.routes), 1)
            self.assertEqual(tools.finish(None).status, "inconclusive")

    def test_dimension_witness_corroborates_short_gap_but_does_not_supply_geometry(self):
        ink = strokes(STEP[:3], STEP[5:] + STEP[:1], ((300, 140), (300, 190)), ((300, 194), (300, 250)),
                      ((300, 85), (300, 99)))
        start, base = messages(proposal(STEP))
        tools = OutlineReviewTools(start, base, SIZE, strokes=ink)
        self.assertEqual(len(tools.initial_views()[0].comparison.routes), 1)
        witness = DimensionWitness("roof", 1, ink[-1].id)
        tools = OutlineReviewTools(start, base, SIZE, strokes=ink, witnesses=[witness])
        view, = tools.initial_views()
        inferred = view.comparison.routes[1]
        self.assertEqual(inferred.evidence.unsupported_px, 4)
        self.assertNotIn(witness.stroke_id, inferred.evidence.stroke_ids)
        result = tools.finish(finish(decide(view, inferred)))
        self.assertEqual(result.proposals[0].inferred_edges, [1])
        self.assertTrue(result.proposals[0].edges[1].ambiguous)
        self.assertTrue(result.warnings)
        ink[-1].start.x = ink[-1].end.x = 304
        tools = OutlineReviewTools(start, base, SIZE, strokes=ink, witnesses=[witness])
        self.assertIn("dimension_conflict", tools.issues[0].reasons)
        self.assertFalse(any(r.draft for r in tools.initial_views()[0].comparison.routes[1:]))

    def test_obscured_corner_requires_an_independent_witness_on_the_extended_side(self):
        fitted = (FLAT[0], (300, 102), *FLAT[2:])
        ink = strokes((FLAT[0], (298, 100)), FLAT[1:] + FLAT[:1], ((85, 100), (98, 100)))
        roof = proposal(fitted)
        roof.edges[0].ambiguous = True
        start, base = messages(roof)
        tools = OutlineReviewTools(start, base, SIZE, strokes=ink)
        self.assertEqual(len(tools.initial_views()[0].comparison.routes), 1)
        tools = OutlineReviewTools(start, base, SIZE, strokes=ink, witnesses=[DimensionWitness("roof", 0, ink[-1].id)])
        view, = tools.initial_views()
        self.assertIn("extension", {target.kind for target in view.snaps.targets})
        route = view.comparison.routes[1]
        result = tools.finish(finish(decide(view, route)))
        self.assertEqual(result.status, "revised")
        self.assertEqual(ring(result.proposals[0]), FLAT)
        self.assertEqual(result.proposals[0].inferred_edges, [0])

    def test_long_visible_legs_cannot_corroborate_their_own_gap(self):
        ink = strokes(STEP[:3], STEP[5:] + STEP[:1], ((300, 140), (300, 190)), ((300, 194), (300, 250)))
        with Image.new("L", SIZE, 255) as gray:
            draw = ImageDraw.Draw(gray)
            draw.line((300, 100, 300, 190), fill=0)
            draw.line((300, 194, 300, 300), fill=0)
            source = SourceRaster(gray, (0, 0), SIZE)
            tools = OutlineReviewTools(*messages(proposal(STEP)), SIZE, strokes=ink, source=source)
            self.assertEqual(len(tools.initial_views()[0].comparison.routes), 1)
            draw.line((300, 190, 300, 194), fill=0)
            tools = OutlineReviewTools(*messages(proposal(STEP)), SIZE, strokes=ink, source=source)
            view, = tools.initial_views()
            self.assertEqual(view.comparison.routes[1].draft.inferred_edges, [1])

    def test_supported_but_excessive_parallel_displacement_is_explained_only(self):
        tools = tools_for(FLAT, extra=(((100, 112), (300, 112)),))
        view, = tools.initial_views()
        original, moved = view.comparison.routes
        self.assertTrue(original.original)
        self.assertEqual(moved.rejection, "review_area_limit")
        self.assertIsNone(moved.draft)
        self.assertTrue(moved.evidence.continuous)
        result = tools.finish(finish(decide(view, moved)))
        self.assertEqual(result.status, "inconclusive")
        self.assertFalse(result.proposals)

    def test_independent_previews_share_one_final_allowance_and_only_lock_changed_sides(self):
        for displacement in (4, 8):
            top = ((130, 100), (130, 100 - displacement), (270, 100 - displacement), (270, 100))
            bottom = ((130, 300), (130, 300 + displacement), (270, 300 + displacement), (270, 300))
            ink = strokes((FLAT[0], *top, FLAT[1], FLAT[2], *bottom[::-1], FLAT[3], FLAT[0]))
            tools = OutlineReviewTools(*messages(proposal(FLAT)), SIZE, strokes=ink)
            first, second = tools.initial_views()
            a, b = first.comparison.routes[1], second.comparison.routes[1]
            self.assertIsNone(a.rejection)
            self.assertIsNone(b.rejection)
            single = tools.finish(finish(decide(first, a), decide(second, decision="defer")))
            self.assertEqual(single.status, "revised")
            self.assertEqual(single.proposals[0].area_vs_fitted.added_px2, 140*displacement)
            both = tools.finish(finish(decide(first, a), decide(second, b)))
            if displacement == 4:
                self.assertEqual(both.status, "revised")
                self.assertEqual(both.proposals[0].area_vs_fitted.added_px2, 1120)
            else:
                self.assertEqual(both.status, "inconclusive")
                self.assertEqual(both.reason_code, "review_area_limit")
                self.assertFalse(both.proposals)
                self.assertTrue(all(issue.decision == "defer" for issue in both.issues))

    def test_no_evidence_is_not_support_and_a_closed_issue_can_still_be_inspected(self):
        tools = OutlineReviewTools(*messages(proposal(STEP)), SIZE)
        view, = tools.initial_views()
        self.assertEqual(tools.finish(finish(decide(view))).reason_code, "evidence_unavailable")
        roof = proposal(FLAT)
        for edge in roof.edges:
            edge.ambiguous = True
        tools = OutlineReviewTools(*messages(roof), SIZE, strokes=strokes(FLAT + FLAT[:1]))
        view, = tools.initial_views()
        self.assertEqual(set(FLAT), {target.point for target in view.snaps.targets})
        self.assertEqual(len(view.comparison.routes), 1)

    def test_same_side_is_bounded_and_only_anchored_faces_are_selectable(self):
        # Oblique leader reaches both anchors but does not follow the local sides.
        leader = ((140, 100), (180, 86), (220, 100))
        parallels = [((100, y), (300, y)) for y in (102, 104, 106, 108)]
        tools = tools_for(FLAT, extra=(*parallels, leader))
        view, = tools.initial_views()
        self.assertTrue(view.comparison.menu_limited)
        self.assertFalse(view.comparison.truncated)
        self.assertEqual(len(view.comparison.routes), 4)
        for route in view.comparison.routes:
            self.assertNotIn(leader[1], route.edit.points)
        edge = next(s for s in tools.sections.values() if s.kind == "edge")
        tools.execute(batch(inspect(edge)))
        tools.execute(batch(inspect(edge)))
        with self.assertRaisesRegex(ValueError, "review_tool_limit"):
            tools.execute(batch(inspect(edge)))
        with self.assertRaisesRegex(ValueError, "review_tool_limit"):
            tools.execute(batch(*([compare(edge)] * 7)))
