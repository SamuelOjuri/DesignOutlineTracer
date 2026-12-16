"""Physical ownership of disputed wall stretches, independent of ring order."""
from math import cos, dist, radians, sin
import unittest

from backend.app.outline_review_dimensions import DimensionEvidence
from backend.app.outline_review_geometry import audit_sections, reliable
from backend.app.outline_review_graph import StrokeIndex
from backend.app.outline_review_tools import OutlineReviewTools
from test_outline_review_splice import proposal, ring, strokes
from test_outline_review_tools import SIZE, STEP, batch, decide, finish, inspect, messages


WALLS = ((60, 60), (420, 60), (420, 210), (330, 210),
         (330, 390), (170, 390), (170, 300), (60, 300))


def orders(points):
    for path in (points, points[::-1]):
        for i in range(len(path)):
            yield path[i:] + path[:i]


def competing_ink(points):
    """A competing parallel fragment for every side, including the closing side."""
    faces = []
    for a, b in zip(points, points[1:] + points[:1]):
        d = 4 / dist(a, b)
        faces.append(tuple((x + d*(a[1]-b[1]), y + d*(b[0]-a[0])) for x, y in (a, b)))
    return strokes(points + points[:1], *faces)


def issues(roof, ink=()):
    sections = audit_sections("scope", [roof], (0, 0, *SIZE), StrokeIndex(ink))
    return [s for s in sections if s.kind == "issue"]


class ReviewSectionTests(unittest.TestCase):
    def check_ownership(self, roof, sections, disputed):
        self.assertCountEqual([i for s in sections for i in s.disputed_edges], disputed)
        for section in sections:
            self.assertTrue(set(section.disputed_edges) <= set(section.indices[:-1]))
            if "unstable_anchors" in section.reasons:
                continue
            self.assertNotEqual(*section.anchor_ids)
            self.assertNotEqual(section.path[0], section.path[-1])
            self.assertTrue(reliable(roof.edges[section.indices[0]-1]))
            self.assertTrue(reliable(roof.edges[section.indices[-1]]))
            for other in sections:
                if other != section:
                    self.assertTrue(set(section.indices[:-1]).isdisjoint(other.disputed_edges))

    def test_whole_ring_has_local_decisions_and_keeps_uncovered_risks(self):
        for angle in (0, 37, 90):
            c, s = .85*cos(radians(angle)), .85*sin(radians(angle))
            points = tuple((250 + c*(x-250) - s*(y-250), 250 + s*(x-250) + c*(y-250)) for x, y in WALLS)
            ink = competing_ink(points)
            physical = set()
            for path in orders(points):
                roof = proposal(path)
                sections = issues(roof, ink)
                self.check_ownership(roof, sections, range(len(path)))
                self.assertTrue(all(set(s.context_edges) == set(range(len(path))) for s in sections))
                self.assertTrue(any("unstable_anchors" not in s.reasons for s in sections))
                self.assertTrue(any("unstable_anchors" in s.reasons for s in sections))
                physical.add(tuple((s.section_id, min(s.path, s.path[::-1]), s.reasons) for s in sections))
            self.assertEqual(len(physical), 1)

    def test_weak_ring_keeps_every_risk_unresolved(self):
        for good_sides in (0, 1):
            roof = proposal(WALLS)
            for edge in roof.edges[good_sides:]:
                edge.support, edge.source = .1, "unsupported"
            sections = issues(roof, competing_ink(WALLS))
            self.check_ownership(roof, sections, range(len(WALLS)))
            self.assertTrue(all("unstable_anchors" in s.reasons for s in sections))

    def test_two_weak_sides_separated_by_one_good_side_do_not_claim_each_other(self):
        weak = {frozenset(WALLS[:2]), frozenset(WALLS[2:4])}
        ids = set()
        for path in orders(WALLS):
            roof = proposal(path)
            disputed = [i for i, a in enumerate(path) if frozenset((a, path[(i+1) % len(path)])) in weak]
            for i in disputed:
                roof.edges[i].ambiguous = True
            sections = issues(roof)
            self.check_ownership(roof, sections, disputed)
            section, = sections
            self.assertNotIn("unstable_anchors", section.reasons)
            self.assertEqual(len(section.context_edges), 3)
            ids.add(section.section_id)
        self.assertEqual(len(ids), 1)

    def test_long_group_keeps_both_legs_of_an_unpaired_face_change(self):
        points = ((60, 60), (330, 60), (330, 64), (420, 64), *WALLS[2:])
        ink = competing_ink(points)
        for path in orders(points):
            sections = issues(proposal(path), ink)
            owner, = [s for s in sections if "face_change" in s.reasons]
            self.assertNotIn("unstable_anchors", owner.reasons)
            self.assertTrue(set(points[:4]) <= set(owner.path))

    def test_whole_ring_short_return_is_owned_together_across_zero(self):
        ink = competing_ink(STEP)
        ids = set()
        for path in orders(STEP):
            roof = proposal(path)
            sections = issues(roof, ink)
            self.check_ownership(roof, sections, range(len(STEP)))
            owner, = [s for s in sections if "short_return" in s.reasons]
            self.assertNotIn("unstable_anchors", owner.reasons)
            self.assertTrue(set(STEP[1:7]) <= set(owner.path))
            ids.add(owner.section_id)
        self.assertEqual(len(ids), 1)

    def test_edge_and_corner_zoom_rebuild_the_owner_without_granting_new_decisions(self):
        review = OutlineReviewTools(*messages(proposal(STEP)), SIZE, strokes=competing_ink(STEP))
        initial = review.initial_views()[0]
        owner = initial.section
        self.assertIn("short_return", owner.reasons)
        for kind, indices in (("edge", (2, 3)), ("corner", (3, 4, 5))):
            focus = next(s for s in review.sections.values() if s.kind == kind and s.indices == indices)
            self.assertEqual(review.owner(focus), owner)
            close, = review.execute(batch(inspect(focus)))
            self.assertEqual(close.section, owner)
            self.assertNotEqual(close.view_id, initial.view_id)
            self.assertNotEqual(close.comparison.routes[0].candidate_id, initial.comparison.routes[0].candidate_id)
            self.assertNotEqual(close.bounds, initial.bounds)
        invalid = review.finish(finish(decide(close, issue_id=focus.section_id)))
        self.assertFalse(invalid.proposals)
        self.assertEqual(invalid.reason_code, "unknown_review_issue")
        stale = review.finish(finish(decide(initial)))
        self.assertEqual(stale.reason_code, "unknown_review_evidence")
        deferred = review.finish(finish(decide(close, decision="defer")))
        self.assertFalse(deferred.proposals)
        self.assertEqual({issue.issue_id for issue in deferred.issues}, {s.section_id for s in review.issues})


class FixedFlankTests(unittest.TestCase):
    # The top and right are wrong. Only the two long adjoining lines are
    # reliable. Separate parallel strokes make every side an audit risk.
    fitted = ((220, 80), (400, 80), (400, 400), (80, 400), (80, 220), (220, 220))
    target = ((220, 83), (397, 83), (397, 400), *fitted[3:])
    parallel = (((140, 406), (350, 406)), ((214, 100), (214, 200)))

    def setup_review(self, order=None, transform=lambda p: p, *, ink=None, policy="inner_parapet",
                     stable=(2, 5), truncated=False):
        path = order or self.fitted
        roof = proposal(tuple(map(transform, path)))
        fixed = {frozenset((self.fitted[i], self.fitted[(i+1) % len(self.fitted)])) for i in stable}
        for i, edge in enumerate(roof.edges):
            if frozenset((path[i], path[(i+1) % len(path)])) not in fixed:
                edge.ambiguous, edge.source, edge.support = True, "unsupported", 0.
        start, base = messages(roof)
        start.outline.boundary_policy = base.boundary_policy = policy
        if ink is None:
            ink = strokes(*(tuple(map(transform, line)) for line in (self.target + self.target[:1], *self.parallel)))
        return OutlineReviewTools(start, base, SIZE, strokes=ink, truncated=truncated)

    def test_finite_refit_keeps_both_flank_lines_and_all_other_vertices(self):
        for angle in (0, 23):
            c, s = cos(radians(angle)), sin(radians(angle))

            def rotate(p):
                x, y = p[0]-250, p[1]-250
                return (250+c*x-s*y, 250+s*x+c*y)

            for order in orders(self.fitted):
                with self.subTest(angle=angle, order=order):
                    tools = self.setup_review(order, rotate)
                    view = tools.initial_views()[0]
                    self.assertIsNotNone(view.section.stops)
                    self.assertCountEqual((i for section in tools.issues for i in section.disputed_edges), range(6))
                    original, alternative = view.comparison.routes
                    self.assertIsNone(alternative.rejection)
                    self.assertEqual(alternative.kind, "parallel_face")
                    self.assertEqual(alternative.assessment.face, "interior")
                    self.assertFalse(alternative.edit.inferred_edges)
                    self.assertEqual(alternative.assessment.changed_turns, 0)
                    self.assertEqual(original.edit.points[0], alternative.edit.points[0])
                    self.assertEqual(original.edit.points[-1], alternative.edit.points[-1])
                    result = tools.finish(finish(decide(view, alternative)))
                    self.assertEqual(result.status, "revised")
                    self.assertEqual(sum(i.decision == "defer" for i in result.issues), 2)
                    points = ring(result.proposals[0])
                    self.assertEqual(len(points), 6)
                    for point in self.target:
                        self.assertLess(min(dist(rotate(point), p) for p in points), 1e-6)

    def test_missing_clipped_or_ambiguous_support_cannot_move_a_corner(self):
        target = self.target + self.target[:1]
        clipped = strokes(target, *self.parallel)
        clipped[1].end_clipped = True
        # A second, stepped reading is real ink even though only the
        # simpler route would satisfy the unchanged turn count.
        recess = ((315, 83), (315, 88), (348, 88), (348, 83))
        for case in (dict(stable=(2,)), dict(truncated=True), dict(ink=clipped),
                     dict(ink=strokes(target[:2], target[2:], *self.parallel)),
                     dict(ink=strokes(target, recess, *self.parallel))):
            tools = self.setup_review(**case)
            self.assertFalse(any(not r.original and not r.rejection for v in tools.initial_views()
                                 for r in v.comparison.routes))
        for policy in ("roof_deck", "outer_roof"):
            self.assertFalse(any(s.stops for s in self.setup_review(policy=policy).issues))

    def test_fully_drawn_route_must_move_inward_and_stay_within_one_snap(self):
        # Each route has two exact joins. Even a small outward offset or
        # two individually small offsets with too large a combined shift fail.
        for top, right in ((77, 397), (83, 403), (85, 395)):
            with self.subTest(top=top, right=right):
                drawn = ((220, top), (right, top), (right, 400), *self.fitted[3:], (220, top))
                tools = self.setup_review(ink=strokes(drawn, *self.parallel))
                view = tools.initial_views()[0]
                self.assertIsNotNone(view.section.stops)
                self.assertFalse(view.comparison.truncated)
                self.assertEqual(len(view.comparison.routes), 1)
                self.assertTrue(view.comparison.routes[0].original)

    def test_partial_or_stale_native_evidence_does_not_authorise_a_refit(self):
        for failure in ("missing", "annotation", "incomplete", "short_flank"):
            tools = self.setup_review()
            section = tools.issues[0]
            ink = strokes(self.target + self.target[:1], *self.parallel)
            if failure == "short_flank":
                # The graph can reach the stop, but no ink continues beyond it.
                ink[2].end.x = 368
            annotations = frozenset({"s1"}) if failure == "annotation" else frozenset()
            if failure != "missing":
                tools.add_coverage(section.section_id, tools.inspection_bounds(section, 0), ink,
                                   DimensionEvidence(annotations, incomplete=failure == "incomplete"))
            tools.local_evidence(ink, set(), statuses={section.section_id: "complete"})
            view = tools.initial_views()[0]
            self.assertEqual(len(view.comparison.routes), 1, failure)
        tools = self.setup_review()
        first = tools.initial_views()[0]
        latest, = tools.execute(batch(inspect(first.section)))
        self.assertFalse(tools.finish(finish(decide(first, first.comparison.routes[1]))).proposals)
        option = latest.comparison.routes[1]
        omitted = decide(latest, option, evidence_ids=list(option.required_evidence_ids[:-1]))
        self.assertEqual(tools.finish(finish(omitted)).reason_code, "missing_transition_evidence")

    def test_point_chain_cannot_bypass_a_second_connected_reading(self):
        recessed = ((315, 83), (315, 88), (348, 88), (348, 83))
        ink = strokes(self.target + self.target[:1], recessed, *self.parallel)
        tools = self.setup_review(ink=ink)
        view = tools.initial_views()[0]
        self.assertIsNotNone(view.section.stops)
        self.assertEqual(view.comparison.routes[0].rejection, "competing_boundary")
        a, b = view.section.anchor_ids
        ids = {target.point: target.point_id for target in view.snaps.targets}
        chain = dict(section_id=view.section.section_id, point_ids=[a, *(ids[p] for p in self.target[:3]), b])
        with self.assertRaisesRegex(ValueError, "unverified_review_chain"):
            tools.execute(batch(dict(operation="preview_polyline", route=chain)))
