"""Source-only tests for the optional measured interpretation and finite joins."""
from io import BytesIO
from math import cos, sin
import unittest

from PIL import Image

from backend.app import outline_geometry as g
from backend.app.outline_abutment import measured_alternative
from backend.app.outline_models import ConstructionEvidence, MeasuredAlternative
from backend.app.outline_v9 import Evidence, _align, refine


STEPPED = [(50, 60), (144, 60), (144, 67), (150, 67), (150, 136), (146, 136), (146, 160), (50, 160)]
RETURN = [(50, 60), (150, 60), (150, 136), (146, 136), (146, 160), (50, 160)]
ROI = [0, 0, 1000, 1000]


def segments(points):
    return list(zip(points, points[1:] + points[:1]))


def line(a, b, **fields):
    return dict(start=dict(x=a[0], y=a[1]), end=dict(x=b[0], y=b[1]), **fields)


def measured_sheet(*, faces=None, transform=lambda p: p):
    # Two outside labels with ticks, extension lines and four actual wall runs.
    strokes = faces or [((50, 60), (50, 160)), ((150, 60), (150, 136)),
                        ((50, 60), (144, 60)), ((50, 160), (146, 160))]
    strokes = strokes + [((45, 30), (155, 30)), ((20, 60), (20, 160))]
    for x in (50, 150):
        strokes.extend([((x, 30), (x, 52)), ((x-4, 34), (x+4, 26))])
    for y in (60, 160):
        strokes.extend([((15, y), (42, y)), ((16, y-4), (24, y+4))])
    labels = [line(transform(a), transform(b), id=f"pdf_text_{i}", value=1000, unit="unknown")
              for i, (a, b) in enumerate([((90, 22), (110, 22)), ((14, 120), (14, 100))])]
    return dict(version="v9", strokes=[line(transform(a), transform(b)) for a, b in strokes], labels=labels)


def index(data, vectors=None, size=200):
    return Evidence(ROI, (size, size), data["strokes"] if vectors is None else vectors,
                    ConstructionEvidence.model_validate(data))


def alternative(points, source, *, original=None, policy="inner_parapet", locked=None):
    return measured_alternative((points, [], []), original or points, source, policy, locked or {})


def fitted(points, vectors, data, extra=None, size=200):
    stream = BytesIO()
    Image.new("RGB", (size, size), "white").save(stream, format="PNG")
    png = stream.getvalue()
    rings = [points] + ([extra] if extra else [])
    return g.refine_outline_polygons(png, ROI, g.prepare_outline_crop(png, ROI).crop,
                                     [[dict(x=x*1000/size, y=y*1000/size) for x, y in ring] for ring in rings],
                                     vectors, cleanup="shapely", construction=index(data, vectors, size))


class AbutmentTests(unittest.TestCase):
    def test_both_joins_winding_start_rotation_and_inferred_lengths(self):
        def rotate(p):
            x, y = p[0]-100, p[1]-100
            return 110+x*cos(.4)-y*sin(.4), 110+x*sin(.4)+y*cos(.4)

        source = index(measured_sheet(transform=rotate), size=220)
        ring = list(map(rotate, STEPPED))
        for i in range(len(ring)):
            for path in [ring[i:]+ring[:i], (ring[i:]+ring[:i])[::-1]]:
                with self.subTest(i=i, reversed=g._area(path) < 0):
                    result = MeasuredAlternative.model_validate(alternative(path, source))
                    points = [(p.x, p.y) for p in result.points]
                    self.assertGreater(g._area(points)*g._area(path), 0)
                    self.assertEqual(sorted(round(p.length_px, 3) for p in result.projections), [4, 6, 24])
                    wall = result.wall_edge
                    self.assertEqual({p.vertex for p in result.projections}, {wall, (wall+1) % 4})
                    self.assertFalse(source.dimensions.compare(points)["issues"])
                    self.assertTrue(all(result.edges[p.edge].ambiguous for p in result.projections))

    def test_through_strokes_offer_a_choice_without_replacing_the_original(self):
        data = measured_sheet()
        vectors = data["strokes"] + [line((144, 54), (144, 67)), line((144, 67), (150, 67)),
                                    line((146, 136), (158, 136)), line((146, 136), (146, 168))]
        result = fitted(STEPPED, vectors, data)
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(len(result["proposals"]), 1)
        self.assertEqual(len(result["proposals"][0]["points"]), 8)
        self.assertEqual(len(result["measured_alternative"]["points"]), 4)
        self.assertNotIn("measured_alternative", fitted(STEPPED, vectors, data,
                         extra=[(165, 70), (185, 70), (185, 110), (165, 110)]))

    def test_genuine_4_by_24_return_survives_even_with_consistent_overall_dimensions(self):
        data = measured_sheet(faces=segments(RETURN))
        source = index(data)
        self.assertEqual(source.dimensions.calibration["status"], "consistent")
        self.assertTrue(source.terminating_detail(RETURN, 2))
        self.assertIsNone(alternative(RETURN, source))
        self.assertIsNone(alternative(RETURN, index(data, vectors=[])))
        result = fitted(RETURN, data["strokes"], data)
        self.assertNotIn("measured_alternative", result)
        self.assertEqual(len(result["proposals"][0]["points"]), 6)

    def test_missing_conflicting_or_unrelated_dimensions_and_unsafe_rings_are_rejected(self):
        for case in ("one", "mixed", "conflict", "duplicate", "missing_mark"):
            data = measured_sheet()
            if case == "one":
                data["labels"].pop()
            elif case == "mixed":
                data["labels"][0]["unit"] = "mm"
            elif case == "conflict":
                data["labels"][0]["value"] = 2000
            elif case == "duplicate":
                data["labels"].append(dict(data["labels"][0], id="pdf_text_5"))
            else:
                data["strokes"].pop()
            self.assertIsNone(alternative(STEPPED, index(data)), case)
        source = index(measured_sheet())
        self.assertIsNone(alternative(STEPPED, source, locked={1: True}))
        self.assertIsNone(alternative(STEPPED, source, policy="outer_roof"))
        self.assertIsNone(alternative(STEPPED, source, original=[(x-12, y) for x, y in STEPPED]))
        self.assertIsNone(alternative(STEPPED, source, original=[(50, 60), (145, 60), (145, 160), (50, 160)]))
        source.bounds = (40, 50, 149, 170)
        self.assertIsNone(alternative(STEPPED, source))

    def test_far_join_over_limit_is_marked_without_extrapolation(self):
        data = measured_sheet()
        data["strokes"][1] = line((150, 60), (150, 105))
        source = index(data)
        self.assertIsNone(alternative(STEPPED, source))
        path, edges, warnings = refine((STEPPED, [dict(ambiguous=False)]*8, []), STEPPED,
                                       source, [], None, "inner_parapet", {})
        self.assertEqual(path, STEPPED)
        self.assertTrue(edges[5]["ambiguous"])
        self.assertIn("dimension_projection_limit", warnings)

    def test_short_drawn_chamfer_is_not_squared_off(self):
        ring = [(100, 100), (690, 100), (700, 110), (700, 500), (100, 500)]
        vectors = [line(a, b) for a, b in segments(ring)]
        result = fitted(ring, vectors, dict(version="v9", strokes=[]), size=800)
        self.assertEqual(len(result["proposals"][0]["points"]), 5)
        self.assertIn("drawn_return_retained", result["warnings"])

    def test_skewed_hip_requires_both_independent_tie_ins(self):
        # Both walls continue beyond the far ends, so neither three-face
        # search can resolve this junction by itself.
        draft = [(100, 104), (696, 104), (676, 500), (100, 500)]
        flags = [dict(ambiguous=i < 2) for i in range(4)]
        strokes = [((80, 100), (700, 100)), ((700, 100), (679, 520)),
                   ((680, 500), (100, 500)), ((100, 500), (100, 100))]
        def align(lines):
            source = index(dict(version="v9", strokes=[]), [line(a, b) for a, b in lines], size=800)
            return _align(draft, flags, draft, source, 8)

        corrected = align(strokes)
        for actual, expected in zip(corrected, [(100, 100), (700, 100), (680, 500), (100, 500)]):
            self.assertLess(g._distance(actual, expected), 1e-6)
        self.assertEqual(align(strokes[:-1]), draft)
        self.assertEqual(align([((80, 100), (690, 100))] + strokes[1:]), draft)
        # Two different intersections with the same two anchored far ends.
        self.assertEqual(align(strokes + [((80, 99.866), (696, 104)), ((696, 104), (679.19, 520))]), draft)
        # Competing parallels run through the junction and cannot supply
        # tie-ins. Exercise the full fitter, including its final support audit.
        parallels = [((80, 108), (730, 108)), ((692, 100), (671, 520))]
        result = fitted(draft, [line(a, b) for a, b in strokes + parallels], dict(version="v9", strokes=[]), size=800)
        self.assertIn("wall_face_aligned", result["warnings"])
        self.assertEqual(result["status"], "needs_review")
        for point, expected in zip(result["proposals"][0]["points"], corrected):
            self.assertLess(g._distance((point["x"], point["y"]), expected), 1e-6)
