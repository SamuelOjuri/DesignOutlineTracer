"""Synthetic wall evidence checks independent of private PDFs."""
from types import SimpleNamespace
import unittest

from shapely.geometry import LineString
from shapely.strtree import STRtree

from backend.roi_reference.direct_cad.walls import WallIndex


def index(*segments, annotations=()):
    lines = [LineString([(a, b), (c, d)]) for a, b, c, d in segments]
    return WallIndex(SimpleNamespace(lines=lines, tree=STRtree(lines), bounds=(0, 0, 200, 200),
                                     dimensions=SimpleNamespace(annotations=annotations)))


def rows(walls, bounds=(0, 0, 200, 200)):
    return {row["id"]: row for row in walls.evidence(bounds)["items"]}


class WallTests(unittest.TestCase):
    def test_skew_gaps_offsets_and_panning(self):
        walls = index((90, 10.9, 0, 10), (100, 11, 180, 11.8), (0, 20, 180, 21.8),
                      (0, 30, 180, 31.8), (95, 0, 95, 60), annotations={3})
        full = rows(walls)
        self.assertEqual(set(full), {0, 2, 4})
        face = full[0]
        self.assertEqual(face["strokes"], [0, 1])
        self.assertEqual(face["roof_side_hint"], 1)
        self.assertEqual(face["parallel"][0][:2], (2, 10))
        self.assertEqual(len(face["gaps"]), 1)
        self.assertAlmostEqual(face["joins"][0][3], 5, places=2)
        self.assertEqual(rows(walls, (125, 0, 150, 50))[0]["span"], face["span"])

    def test_step_crossing_and_projection(self):
        for gap, kind in [(0, "return"), (3, "possible")]:
            walls = index((0, 10, 80, 10), (80, 10+gap, 80, 25), (80, 25, 180, 25),
                          (30, 1, 30, 40))
            face = rows(walls)[0]
            self.assertEqual(face["transitions"], [[1, 2, kind]])
            cross = next(j for j in face["joins"] if j[0] == 3)
            self.assertEqual(cross[3:], [0, 0, 30, 9])

    def test_long_gap_and_unconnected_neighbour(self):
        walls = index((0, 10, 60, 10), (90, 10, 160, 10), (60, 16, 120, 16))
        self.assertEqual(len(rows(walls)), 3)
        self.assertFalse(rows(walls)[0]["transitions"])
