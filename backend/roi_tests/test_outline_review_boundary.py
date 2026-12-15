"""Paired input-only decisions, including attempts to bypass the menu."""
import unittest

from backend.app.outline_review_tools import OutlineReviewTools
from test_outline_review_dimensions import fixture, rotate
from test_outline_review_splice import proposal, ring, strokes
from test_outline_review_tools import FLAT, SIZE, STEP, batch, decide, finish, inspect, messages, tools_for


class BoundaryTests(unittest.TestCase):
    def test_ambiguous_returns_survive_selection_keep_and_point_chain(self):
        records = []
        review = tools_for(extra=(FLAT[1:3],), recorder=records.append)
        view, = review.initial_views()
        original, straight = view.comparison.routes
        self.assertEqual(original.rejection, "competing_boundary")
        self.assertEqual(straight.rejection, "supported_return")
        self.assertEqual(len(straight.assessment.transitions), 2)
        self.assertTrue(all(t["support"] == "drawn" for t in straight.assessment.transitions))
        a, b = view.section.anchor_ids
        points = {t.point: t.point_id for t in view.snaps.targets}
        chain = dict(section_id=view.section.section_id, point_ids=[a, points[FLAT[1]], points[FLAT[2]], b])
        preview, = review.execute(batch(dict(operation="preview_polyline", route=chain)))
        self.assertEqual(preview.route.rejection, "supported_return")
        for choice in (None, straight, preview.route):
            result = review.finish(finish(decide(view, choice)))
            self.assertEqual(result.status, "inconclusive")
            self.assertFalse(result.proposals)
            self.assertEqual(result.issues[0].decision, "defer")
        self.assertIn("supported_return", records[1]["reasons"])
        self.assertEqual(records[-1]["validation_failure"], "supported_return")
        self.assertEqual(tuple(records[-1]["displayed_points"]), STEP)

    def test_false_step_requires_both_transitions_and_latest_view(self):
        start, base = messages(proposal(STEP))
        start.schema_version = "outline-review-2"
        review = OutlineReviewTools(start, base, SIZE, strokes=strokes(FLAT + FLAT[:1]))
        first, = review.initial_views()
        corner = next(s for s in review.sections.values() if s.kind == "corner" and s.indices[1] == 2)
        latest, = review.execute(batch(inspect(corner)))
        option = latest.comparison.routes[1]
        self.assertEqual(option.kind, "continuous_side")
        self.assertEqual([t["support"] for t in option.assessment.transitions], ["missing", "missing"])
        for evidence in ([latest.view_id], list(option.required_evidence_ids[:-1]),
                         list(first.comparison.routes[1].required_evidence_ids)):
            rejected = review.finish(finish(decide(latest, option, evidence_ids=evidence)))
            self.assertFalse(rejected.proposals)
            self.assertIn(rejected.reason_code, ("missing_transition_evidence", "unknown_review_evidence"))
        result = review.finish(finish(decide(latest, option)))
        self.assertEqual(ring(result.proposals[0]), FLAT)
        before, after = result.issues[0].comparison
        self.assertEqual(before.turns - after.turns, 4)
        self.assertEqual(after.joins, ("drawn", "drawn"))
        self.assertEqual(result.schema_version, "outline-review-2")

    def test_one_surviving_connector_blocks_removal(self):
        for connector in (STEP[2:4], STEP[4:6]):
            review = OutlineReviewTools(*messages(proposal(STEP)), SIZE,
                                        strokes=strokes(FLAT + FLAT[:1], connector))
            view, = review.initial_views()
            self.assertEqual(view.comparison.routes[1].rejection, "supported_return")

    def test_parallel_interpretation_uses_winding_and_convention(self):
        for order in (FLAT, FLAT[::-1]):
            for policy, allowed in (("inner_parapet", True), ("outer_roof", False), ("roof_deck", False)):
                start, base = messages(proposal(order))
                start.outline.boundary_policy = base.boundary_policy = policy
                review = OutlineReviewTools(start, base, SIZE,
                                            strokes=strokes(FLAT + FLAT[:1], ((100, 104), (300, 104))))
                view, = review.initial_views()
                path = view.comparison.routes[1]
                self.assertEqual((path.kind, path.assessment.face), ("parallel_face", "interior"))
                result = review.finish(finish(decide(view, path)))
                self.assertEqual(result.status == "revised", allowed)

    def test_dense_diagonal_hatching_does_not_hide_native_step(self):
        hatch = [((278, 100+i), (320, 142+i)) for i in range(145)]
        review = OutlineReviewTools(*messages(proposal(FLAT)), SIZE, strokes=strokes(STEP + STEP[:1], *hatch))
        view, = review.initial_views()
        self.assertFalse(view.comparison.truncated)
        step = next(r for r in view.comparison.routes if r.kind == "real_return")
        self.assertEqual(ring(review.finish(finish(decide(view, step))).proposals[0]), STEP)

    def test_joined_corner_requires_two_supported_arms(self):
        roof = proposal((FLAT[0], (300, 102), *FLAT[2:]))
        roof.edges[0].ambiguous = True
        for end in (300, 298):
            ink = strokes((FLAT[0], (end, 100)), ((300, 80), FLAT[2], FLAT[3], FLAT[0]))
            review = OutlineReviewTools(*messages(roof), SIZE, strokes=ink)
            view, = review.initial_views()
            if end == 300:
                option = view.comparison.routes[1]
                self.assertEqual(option.kind, "joined_corner")
                self.assertEqual(ring(review.finish(finish(decide(view, option))).proposals[0]), FLAT)
            else:
                self.assertEqual(len(view.comparison.routes), 1)

    def test_verified_rotated_dimension_disambiguates_deck_face(self):
        from backend.app.outline_review_dimensions import detect_dimensions

        for mode in ("confirmed", "no_scale", "conflict", "missing_witness", "wrong_units", "moved"):
            tile, roof, calibration = fixture()
            # Shift only three pixels to remain inside the original 4% allowance.
            roof.points[1].x, roof.points[1].y = rotate(97, 0)
            roof.points[2].x, roof.points[2].y = rotate(97, 100)
            roof.proposed_points = [p.model_copy() for p in roof.points]
            roof.edges[1].ambiguous = True
            start, base = messages(roof)
            start.schema_version = "outline-review-2"
            start.outline.boundary_policy = base.boundary_policy = "roof_deck"
            if mode == "missing_witness":
                tile.strokes.pop(3)
            if mode == "wrong_units":
                tile.labels[0].unit = "m"
            if mode == "moved":
                tile.labels[0].start.y += 22
                tile.labels[0].end.y += 22
            if mode == "conflict":
                tile.labels[0].value += 25
            if mode == "no_scale":
                calibration = None
            for i, s in enumerate(strokes((rotate(0, 0), rotate(100, 0)),
                                           (rotate(0, 100), rotate(100, 100)),
                                           (rotate(97, 0), rotate(97, 100)))):
                s.id = f"side_{i}"
                tile.strokes.append(s)
            review = OutlineReviewTools(start, base, (350, 350))
            sid = review.issues[0].section_id
            dimensions = detect_dimensions(tile, [roof], calibration, 20)
            review.add_coverage(sid, (0., 0., 350., 350.), tile.strokes, dimensions)
            review.local_evidence(tile.strokes, set(), statuses={sid: "complete"})
            view, = review.initial_views()
            option = view.comparison.routes[1]
            with self.subTest(mode=mode):
                result = review.finish(finish(decide(view, option)))
                self.assertEqual(result.status == "revised", mode == "confirmed")
                if mode == "confirmed":
                    self.assertEqual(option.assessment.measurement, "verified")
                    self.assertTrue(all(m.evidence_id in option.required_evidence_ids for m in view.measurements))
                    self.assertFalse(dimensions.annotation_ids.intersection(option.evidence.stroke_ids))
                if mode == "conflict":
                    self.assertEqual(result.reason_code, "conflicting_measurements")
                    self.assertFalse(review.finish(finish(decide(view))).proposals)
