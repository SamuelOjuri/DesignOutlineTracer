"""Single-pass wall fitting must respect real endpoints, locked sides and ROI bounds."""
import unittest

from backend.app.outline_models import ConstructionEvidence
from backend.app.outline_v9 import Evidence, _align, refine


RECT = [(100., 100.), (700., 100.), (700., 500.), (100., 500.)]
DRAFT = [(100., 104.), (700., 104.), (700., 500.), (100., 500.)]


def evidence(rings):
    vectors = [dict(start=dict(x=a[0], y=a[1]), end=dict(x=b[0], y=b[1]))
               for ring in rings for a, b in zip(ring, ring[1:]+ring[:1])]
    return Evidence([0, 0, 1000, 1000], (800, 600), vectors, ConstructionEvidence(version="v9"))


class SinglePassTests(unittest.TestCase):
    def test_unique_terminations_in_both_directions_and_at_any_ring_start(self):
        index = evidence([RECT])
        for reverse in [False, True]:
            for i in range(4):
                with self.subTest(reverse=reverse, start=i):
                    def reorder(ring):
                        points = ring[i:] + ring[:i]
                        return points[::-1] if reverse else points

                    draft = reorder(DRAFT)
                    flags = [dict(ambiguous=a[1] == b[1] == 104) for a, b in zip(draft, draft[1:]+draft[:1])]
                    self.assertEqual(_align(draft, flags, draft, index, 8), reorder(RECT))

    def test_no_move_for_tied_loops_gap_locked_face_or_excess_motion(self):
        uncertain = [dict(ambiguous=True)]*4
        gap = [[(100, 100), (300, 100)], [(312, 100), (700, 100)]]
        gap += [[a, b] for a, b in zip(RECT[1:], RECT[2:]+RECT[:1])]
        for index, flags, snap in [
            (evidence([RECT, [(x+4, y+4) for x, y in RECT]]), uncertain, 8),
            (evidence(gap), uncertain, 8), (evidence([RECT]), [dict(ambiguous=False)]*4, 8),
            (evidence([RECT]), uncertain, 2), (evidence([]), uncertain, 8),
        ]:
            self.assertEqual(_align(DRAFT, flags, DRAFT, index, snap), DRAFT)

    def test_other_boundary_conventions_and_continuity_decisions_are_preserved(self):
        index = evidence([RECT])
        fitted = DRAFT, [dict(ambiguous=True)]*4, ["ambiguous_parallel_edges"]
        for policy, fixed in [("roof_deck", {}), ("outer_roof", {}), ("inner_parapet", {0: True})]:
            self.assertEqual(refine(fitted, DRAFT, index, [], None, policy, fixed), fitted)
