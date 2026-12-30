"""The v9 audit is local, independent of prior fitting movement and read-only."""
from copy import deepcopy
from math import dist
import unittest

from PIL import Image, ImageDraw
from pydantic import ValidationError

from backend.app.outline_models import OutlineProposal
from backend.app.outline_warnings import assess
from test_outline_abutment import STEPPED, fitted, index, line, measured_sheet, segments


RECT = [(100, 100), (700, 100), (700, 500), (100, 500)]


def audit(points, strokes, *, data=None, image=None, locked=None, warnings=()):
    vectors = [line(a, b) for a, b in strokes]
    evidence = index(data or dict(version="v9", strokes=[]), vectors, size=800)
    gray = image or Image.new("L", (800, 800), 255)
    old = [dict(index=i, ambiguous=True, support=0., source="unsupported") for i in range(len(points))]
    before = deepcopy((points, old))
    result = assess(points, old, warnings, evidence, (gray.load(), (0, 0), *gray.size),
                    "inner_parapet", locked or {})
    assert before == (points, old)
    ring = [dict(x=x, y=y) for x, y in points]
    OutlineProposal.model_validate(dict(id="roof", points=ring, proposed_points=ring, **result))
    return result


class WarningTests(unittest.TestCase):
    def test_final_terminations_override_stale_flags_without_moving_either_ring(self):
        strokes = segments(RECT) + [((50, 104), (750, 104))]
        for delta in (0, .01):
            for reverse in (False, True):
                for i in range(4):
                    path = [(x+delta, y+delta) for x, y in RECT[i:]+RECT[:i]]
                    if reverse:
                        path.reverse()
                    result = audit(path, strokes, warnings=["ambiguous_parallel_edges", "boundary_connections_unverified",
                                                           "unsupported_boundary_segments"])
                    self.assertEqual(result["checks"], [])
                    self.assertEqual(result["warnings"], [])
                    self.assertTrue(all(e["source"] == "vector" and not e["ambiguous"] for e in result["edges"]))

    def test_two_supported_loops_and_locked_continuity_are_still_disputed(self):
        rival = [(x+4, y+4) for x, y in RECT]
        result = audit(RECT, segments(RECT) + segments(rival))
        self.assertEqual({c["edge"] for c in result["checks"] if c["code"] == "ambiguous_parallel_edges"},
                         set(range(4)))
        self.assertTrue(all(e["support"] == 1 and e["ambiguous"] for e in result["edges"]))
        same_stations = audit(RECT, segments(RECT) + [((100, 104), (700, 104))])
        self.assertIn("ambiguous_parallel_edges", same_stations["warnings"])
        locked = audit(RECT, segments(RECT), locked={1: True}, warnings=["boundary_continuity_ambiguous"])
        check, = locked["checks"]
        self.assertEqual((check["edge"], check["category"]), (1, "construction"))

    def test_split_line_marks_only_the_real_gap_even_on_the_closing_edge(self):
        strokes = segments(RECT)[1:] + [((100, 100), (250, 100)), ((310, 100), (700, 100))]
        for points, expected in ((RECT[1:]+RECT[:1], (.25, .35)), (RECT[:2][::-1]+RECT[2:][::-1], (.65, .75))):
            result = audit(points, strokes)
            gap, = result["checks"]
            self.assertEqual((gap["start"], gap["end"]), expected)
            self.assertEqual(gap["edge"], 3 if points[0] == RECT[1] and points[1] == RECT[2] else 0)
            self.assertNotIn("vertex", gap)
            self.assertEqual((gap["category"], gap["source"]), ("continuation", "vector"))
            self.assertIn("60.00 px", gap["reason"])
            self.assertEqual(result["edges"][gap["edge"]]["support"], .9)

    def test_positioning_has_its_own_action_and_does_not_cover_the_whole_run(self):
        result = audit(RECT, [((101.5, 100), (700, 100))] + segments(RECT)[1:])
        check, = result["checks"]
        self.assertEqual((check["category"], check["edge"], check["vertex"]), ("positioning", 0, 0))
        self.assertEqual((check["start"], check["end"]), (0, 1.5/600))
        self.assertIn("position", check["action"])

    def test_nearby_termination_on_another_wall_layer_marks_the_corner(self):
        strokes = segments(RECT)
        strokes[1] = ((700, 96), (700, 500))
        strokes.append(((75, 96), (720, 96)))
        result = audit(RECT, strokes)
        check = next(c for c in result["checks"] if c.get("vertex") == 1)
        self.assertEqual((check["category"], check["edge"]), ("construction", 1))
        self.assertIn("4.00 px", check["reason"])
        self.assertAlmostEqual(check["end"], 4/400)

    def test_scan_gap_is_local_even_when_average_support_is_high(self):
        scan = Image.new("L", (800, 800), 255)
        draw = ImageDraw.Draw(scan)
        draw.line(RECT+RECT[:1], fill=0)
        draw.line([(340, 100), (410, 100)], fill=255)
        result = audit(RECT, [], image=scan)
        check, = result["checks"]
        self.assertEqual((check["edge"], check["source"]), (0, "raster"))
        self.assertTrue(.35 < check["start"] < .45 and .48 < check["end"] < .55)
        self.assertGreater(result["edges"][0]["support"], .8)

    def test_witnessed_disputes_survive_perfect_ink_at_both_joins_in_either_direction(self):
        for i in range(len(STEPPED)):
            for path in [STEPPED[i:]+STEPPED[:i], (STEPPED[i:]+STEPPED[:i])[::-1]]:
                result = audit(path, segments(STEPPED), data=measured_sheet())
                checks = [c for c in result["checks"] if c["source"] == "dimension"]
                self.assertEqual({path[c["vertex"]]: c["code"] for c in checks},
                                 {(144, 60): "dimension_face_conflict", (146, 160): "dimension_continuation_unresolved"})
                self.assertTrue(all(c["action"] and c["reason"] and result["edges"][c["edge"]]["ambiguous"]
                                    for c in checks))

    def test_projected_join_without_lateral_conflict_and_excessive_extension(self):
        ring = [(50, 60), (150, 60), (150, 160), (50, 160)]
        for end_y, code in [(136, "dimension_continuation_unresolved"), (105, "dimension_projection_limit")]:
            data = measured_sheet()
            data["strokes"][1] = line((150, 60), (150, end_y))
            result = audit(ring, segments(ring), data=data)
            check = next(c for c in result["checks"] if c["code"] == code and c["edge"] == 1)
            self.assertEqual(check["vertex"], 2)
            self.assertAlmostEqual(check["end"], 1)
            self.assertAlmostEqual(check["start"], (end_y-60)/dist(*ring[1:3]))
            self.assertIn(f"{160-end_y:.2f} px", check["reason"])
            if end_y == 105:
                self.assertIn("15.75 px", check["reason"])

    def test_unrelated_geometry_and_inconsistent_check_metadata_are_rejected(self):
        data = measured_sheet()
        proposal = fitted(STEPPED, data["strokes"], data)["proposals"][0]
        valid = dict(id="roof", **proposal)
        OutlineProposal.model_validate(valid)
        for mismatch in (dict(edge=8), dict(vertex=7), dict(start=.5, end=.5), dict(code="unknown"),
                         dict(start=-.01), dict(end=1.01), dict(action="")):
            invalid = deepcopy(valid)
            invalid["checks"][0].update(mismatch)
            with self.assertRaises(ValidationError):
                OutlineProposal.model_validate(invalid)
        with self.assertRaises(ValidationError):
            OutlineProposal.model_validate(dict(valid, checks=[]))
