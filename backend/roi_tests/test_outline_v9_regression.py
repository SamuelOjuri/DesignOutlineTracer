"""Phase 12. Exercise cleanup, fitting and the final audit together without private files."""
from io import BytesIO
from math import cos, dist, sin
import unittest

from PIL import Image, ImageDraw
from shapely.geometry import Polygon

from backend.app import outline_geometry as geometry
from backend.app.errors import RoiError
from backend.app.outline_models import ConstructionEvidence, MeasuredAlternative, OutlineProposal
from backend.app.outline_v9 import Evidence
from backend.app.outline_verification import _safe
from test_outline_abutment import RETURN, ROI, STEPPED, line, measured_sheet, segments
from test_outline_corners import rounded


RECT = [(100, 100), (700, 100), (700, 500), (100, 500)]


def measured_strokes(data, *, through):
    strokes = [((s["start"]["x"], s["start"]["y"]), (s["end"]["x"], s["end"]["y"])) for s in data["strokes"]]
    if through:
        strokes.extend([((144, 54), (144, 67)), ((144, 67), (150, 67)),
                        ((146, 136), (158, 136)), ((146, 136), (146, 168))])
    return strokes


def fit(rings, strokes, *, size=800, roi=ROI, data=None, scan=False):
    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    for a, b in strokes:
        draw.line([a, b], fill="black")
    stream = BytesIO()
    image.save(stream, format="PNG")
    png = stream.getvalue()
    prepared = geometry.prepare_outline_crop(png, roi)
    crop = prepared.crop
    polygons = [[dict(x=(x-crop["x"])*1000/crop["width"], y=(y-crop["y"])*1000/crop["height"])
                 for x, y in ring] for ring in rings]
    vectors = [] if scan else [line(a, b) for a, b in strokes]
    evidence = Evidence(roi, image.size, vectors, ConstructionEvidence(**(data or dict(version="v9"))))
    return geometry.refine_outline_polygons(png, roi, crop, polygons, vectors, source=prepared.source,
                                            cleanup="shapely", construction=evidence)


def points(proposal):
    return [(p["x"], p["y"]) for p in proposal["points"]]


class OutlineRegressionTests(unittest.TestCase):
    def assert_ring(self, proposal, expected, tolerance=1e-5):
        OutlineProposal(id="roof", **proposal)
        actual = points(proposal)
        self.assertTrue(Polygon(actual).is_valid)
        self.assertEqual(len(actual), len(expected))
        # The starting vertex may move. Preserve winding, order and even short returns.
        self.assertTrue(any(all(dist(p, q) <= tolerance for p, q in zip(actual, expected[i:]+expected[:i]))
                            for i in range(len(expected))), actual)

    def test_terrace_retains_the_head_base_and_return_between_parallel_faces(self):
        # All six competing strokes run through the joins. Only the inner loop terminates there.
        roof = [(520, 100), (700, 100), (700, 700), (100, 700), (100, 350), (520, 350)]
        draft = [(516, 96), (704, 96), (704, 704), (96, 704), (96, 354), (516, 354)]
        through = [((480, 94), (730, 94)), ((706, 60), (706, 730)), ((70, 706), (730, 706)),
                   ((94, 320), (94, 730)), ((70, 356), (550, 356)), ((514, 60), (514, 380))]
        strokes = segments(roof)+through
        for reverse in (False, True):
            expected = roof[::-1] if reverse else roof
            path = draft[::-1] if reverse else draft
            aligned, = fit([path], strokes)["proposals"]
            unchanged, = fit([expected], strokes)["proposals"]
            self.assert_ring(aligned, expected)
            self.assert_ring(unchanged, expected)
            self.assertIn("wall_face_aligned", aligned["warnings"])
            self.assertNotIn("wall_face_aligned", unchanged["warnings"])
            self.assertEqual(aligned["checks"], unchanged["checks"])
            self.assertNotEqual(aligned["points"], aligned["proposed_points"])

    def test_two_overall_measurements_never_authorise_removing_a_return(self):
        for genuine in (True, False):
            ring = RETURN if genuine else STEPPED
            data = measured_sheet(faces=segments(ring) if genuine else None)
            strokes = measured_strokes(data, through=not genuine)
            for path in (ring, (ring[3:]+ring[:3])[::-1]):
                with self.subTest(genuine=genuine, path=path):
                    result = fit([path], strokes, size=200, data=data)
                    proposal, = result["proposals"]
                    self.assert_ring(proposal, path)
                    if genuine:
                        self.assertNotIn("measured_alternative", result)
                        continue
                    self.assertEqual(result["status"], "needs_review")
                    joins = {points(proposal)[c["vertex"]] for c in proposal["checks"] if c["source"] == "dimension"}
                    self.assertEqual(joins, {(144, 60), (146, 160)})
                    option = MeasuredAlternative.model_validate(result["measured_alternative"])
                    self.assertEqual({(p.x, p.y) for p in option.points}, {(50, 60), (150, 60), (150, 160), (50, 160)})
                    self.assertEqual(sorted(p.length_px for p in option.projections), [4, 6, 24])

    def test_inadequate_dimensions_cannot_supply_a_replacement(self):
        for mode in ("missing", "one_span", "missing_tick", "conflict"):
            data = measured_sheet()
            if mode == "missing":
                data["labels"].clear()
            elif mode == "one_span":
                data["labels"].pop()
            elif mode == "missing_tick":
                data["strokes"].pop()
            else:
                data["labels"][1]["value"] *= 2
            with self.subTest(mode=mode):
                result = fit([STEPPED], measured_strokes(data, through=True), size=200, data=data)
                self.assert_ring(result["proposals"][0], STEPPED)
                self.assertNotIn("measured_alternative", result)
                if mode == "conflict":
                    self.assertIn("dimension_scale_conflict", result["warnings"])

    def test_parallel_faces_stay_disputed_but_a_through_line_can_resolve_a_thickness_change(self):
        rival = [(x+4, y+4) for x, y in RECT]
        result = fit([RECT], segments(RECT)+segments(rival))
        self.assert_ring(result["proposals"][0], RECT)
        self.assertEqual(result["status"], "needs_review")
        self.assertIn("ambiguous_parallel_edges", result["warnings"])

        # The horizontal stroke continues into the roof. It is not a finite connector.
        step = [(108, 100), (700, 100), (700, 500), (100, 500), (100, 300), (108, 300)]
        strokes = segments(RECT) + [((108, 100), (108, 300)), ((100, 300), (350, 300))]
        result = fit([step], strokes)
        self.assert_ring(result["proposals"][0], RECT)
        self.assertIn("boundary_steps_straightened", result["warnings"])
        result = fit([step], segments(step))
        self.assert_ring(result["proposals"][0], step)

    def test_skew_diagonal_and_split_faces_survive_rotation_and_winding(self):
        shape = [(180, 200), (500, 200), (620, 320), (612, 600), (180, 600)]
        strokes = segments(shape)[1:] + [((180, 200), (300, 200)), ((300, 200), (500, 200))]
        for angle in (0, .47):
            def rotate(p):
                x, y = p[0]-400, p[1]-400
                return 400+x*cos(angle)-y*sin(angle), 400+x*sin(angle)+y*cos(angle)

            walls = [(rotate(a), rotate(b)) for a, b in strokes]
            ring = list(map(rotate, shape))
            for path in (ring, (ring[2:]+ring[:2])[::-1]):
                with self.subTest(angle=angle, path=path):
                    result = fit([path], walls)
                    self.assert_ring(result["proposals"][0], path)
                    self.assertTrue(all(e["source"] == "vector" for e in result["proposals"][0]["edges"]))

    def test_incidental_rounding_and_a_drawn_curve_have_different_outcomes(self):
        trace = rounded(RECT, 1, 12, 5)
        self.assert_ring(fit([trace], segments(RECT))["proposals"][0], RECT)
        curve = rounded(RECT, 1, 140, 8)
        self.assert_ring(fit([curve], segments(curve))["proposals"][0], curve)

    def test_raster_only_gap_is_local_and_cannot_create_a_measured_wall(self):
        ink = segments(RECT)[1:] + [((100, 100), (340, 100)), ((410, 100), (700, 100))]
        result = fit([RECT], ink, scan=True)
        proposal, = result["proposals"]
        self.assert_ring(proposal, RECT, tolerance=1)
        self.assertNotIn("measured_alternative", result)
        self.assertEqual(result["status"], "needs_review")
        self.assertTrue(all(e["source"] == "raster" for e in proposal["edges"]))
        self.assertTrue(any(c["source"] == "raster" and c["edge"] == 0
                            and .35 < c["start"] < .45 and .48 < c["end"] < .55 for c in proposal["checks"]))

    def test_component_collision_cannot_merge_roofs_or_erase_the_other_return(self):
        left = [(100, 100), (398, 100), (398, 500), (100, 500)]
        right = [(402, 100), (700, 100), (700, 350), (650, 350), (650, 500), (402, 500)]
        ink = segments([(400 if x == 398 else x, y) for x, y in left])
        ink += segments([(400 if x == 402 else x, y) for x, y in right])
        for rings in ([left, right], [right, left]):
            result = fit(rings, ink)
            self.assertNotIn("measured_alternative", result)
            self.assertIn("component_conflict", result["warnings"])
            for proposal, path in zip(result["proposals"], rings, strict=True):
                self.assert_ring(proposal, path)
                self.assertTrue(any(c["code"] == "component_conflict" for c in proposal["checks"]))
        with self.assertRaisesRegex(RoiError, "invalid_outline_geometry"):
            fit([left, [(x-4, y) for x, y in right]], ink)

    def test_clipping_only_within_the_snap_limit_and_never_without_review(self):
        roi = [125, 125, 750, 930]
        for overshoot in (1, 20):
            path = [(x-overshoot, y) for x, y in RECT]
            result = fit([path], segments(path), roi=roi)
            self.assertNotIn("measured_alternative", result)
            if overshoot == 1:
                self.assertEqual(result["status"], "needs_review")
                self.assertIn("clipped_to_roi", result["warnings"])
                self.assertGreaterEqual(min(x for x, _ in points(result["proposals"][0])), 100)
            else:
                self.assertEqual(result["status"], "roi_too_tight")
                self.assertEqual(result["proposals"], [])

    def test_area_displacement_winding_and_topology_are_independent_limits(self):
        bounds = (0, 0, 800, 800)
        self.assertTrue(_safe(RECT, RECT, bounds, 40))
        for bad in (RECT[::-1], [RECT[i] for i in (0, 2, 1, 3)],
                    [(x+15, y) for x, y in RECT],  # Same net area, 5% changed scope.
                    [(x, y+20 if y == 500 else y) for x, y in RECT],
                    RECT[:2] + [(700, 250), (650, 250), (650, 270), (700, 270)] + RECT[2:]):
            with self.subTest(bad=bad):
                self.assertFalse(_safe(bad, RECT, bounds, 40))
