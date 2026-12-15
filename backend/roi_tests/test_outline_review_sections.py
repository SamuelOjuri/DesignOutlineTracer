"""Physical ownership of disputed wall stretches, independent of ring order."""
from math import cos, dist, radians, sin
import unittest

from backend.app.outline_review_geometry import audit_sections, reliable
from backend.app.outline_review_graph import StrokeIndex
from backend.app.outline_review_tools import OutlineReviewTools
from test_outline_review_splice import proposal, strokes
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
