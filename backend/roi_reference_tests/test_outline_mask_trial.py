from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cv2
import numpy as np
from PIL import Image, ImageDraw

from backend.app.gemini import ProviderResult
from backend.app.outline_area_check import CANVAS, AreaMask, area_canvas
from backend.roi_reference.contracts import ReferenceError
from backend.roi_reference.outline_mask_trial import (MaskCase, capture, decode_mask, evaluate, ideal_mask, import_mask,
                                                      mask_rings, registration, score_mask, summary)


ROOF = [(200., 200.), (800., 200.), (800., 500.), (500., 500.), (500., 800.), (200., 800.)]
GUIDANCE = json.dumps({"include": ["Main roof"], "exclude": ["Stair"], "edges": ["Top: inner line"]})


def png(image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def roof_case(**changes) -> MaskCase:
    page = Image.new("RGB", (1000, 1000), "white")
    draw = ImageDraw.Draw(page)
    draw.line(ROOF + ROOF[:1], fill="black", width=2)
    rng = np.random.default_rng(4)
    for x, y in rng.integers(110, 880, (220, 2)):
        draw.line((x, y, x + int(rng.integers(5, 40)), y + int(rng.integers(-30, 30))), fill="black", width=2)
    vectors = [{"start": {"x": a[0], "y": a[1]}, "end": {"x": b[0], "y": b[1]}} for a, b in zip(ROOF, ROOF[1:] + ROOF[:1])]
    return MaskCase(**{"id": "roof", "group": "development", "png": png(page), "size": (1000, 1000),
                       "roi": [100, 100, 900, 900], "policy": "roof_deck", "notes": "Keep the notch", "vectors": vectors,
                       "reference": [ROOF], "neon": {"v8": [[ROOF]], "v9": [[ROOF]]}, **changes}).prepare()


def picture(case, ring=ROOF, fill="white", background=None, move=0) -> bytes:
    image = background or Image.new("RGB", (CANVAS, CANVAS), "black")
    ImageDraw.Draw(image).polygon([tuple(v + move for v in case.frame.point(*p)) for p in ring], fill=fill)
    return png(image)


class Painter:
    ready = True

    def __init__(self, case, text=GUIDANCE):
        self.case, self.text, self.prompts, self.canvases = case, text, [], []

    async def generate_area_mask(self, canvas, prompt):
        self.prompts.append(prompt)
        self.canvases.append(canvas)
        return AreaMask(picture(self.case), {"input": 1000, "output": 3000, "image_output": 1680})

    async def _generate(self, *_args, **_options):
        return ProviderResult(self.text)

    async def close(self):
        pass


class ConversionTests(unittest.TestCase):
    def test_painted_roof_becomes_the_fitted_polygon(self):
        case = roof_case()
        result = score_mask(decode_mask(picture(case), "binary"), case)
        self.assertEqual(len(result["rings"][0]), 6)
        for stage in ("mask", "polygon", "outline"):
            self.assertGreater(result["stages"][stage]["iou"], .99)
            self.assertGreater(result["stages"][stage]["f1_2px"], .99)

    def test_low_resolution_does_not_shrink_the_shape(self):
        case = roof_case()
        for size in (288, 1024):
            xs = [x for x, _ in mask_rings(ideal_mask(case, size), case, 3.)[0]]
            half_cell = case.crop.crop["width"] / size / 2 + .1
            self.assertAlmostEqual(min(xs), 200, delta=half_cell)
            self.assertAlmostEqual(max(xs), 800, delta=half_cell)

    def test_magenta_is_separated_from_line_work_and_gaps_are_filled(self):
        case = roof_case()
        canvas = Image.open(BytesIO(area_canvas(case.crop.png))).convert("RGB")
        data = picture(case, fill=(250, 8, 245), background=canvas)
        image = Image.open(BytesIO(data))
        ImageDraw.Draw(image).line([case.frame.point(300, 300), case.frame.point(400, 400)], fill="black", width=6)
        self.assertGreater(score_mask(decode_mask(png(image), "magenta"), case)["stages"]["mask"]["iou"], .99)

    def test_unusable_and_paint_outside_the_region(self):
        case = roof_case()
        self.assertEqual(score_mask(None, case)["stages"]["outline"]["iou"], 0)
        outside = [(910., 100.), (950., 100.), (950., 900.), (910., 900.)]
        self.assertEqual(score_mask(decode_mask(picture(case, outside), "binary"), case)["status"], "unusable")

    def test_registration_detects_a_moved_drawing(self):
        case = roof_case()
        sent = area_canvas(case.crop.png)
        plain = Image.open(BytesIO(sent)).convert("RGB")
        small = [(210., 210.), (300., 210.), (300., 300.), (210., 300.)]
        still = registration(picture(case, small, (255, 0, 255), plain.copy()), sent)
        self.assertTrue(still["aligned"])
        self.assertLess(still["worst_px"], .5)
        moved = Image.new("RGB", plain.size, "white")
        moved.paste(plain, (9, 0))
        shifted = registration(picture(case, small, (255, 0, 255), moved), sent)
        self.assertFalse(shifted["aligned"])
        self.assertAlmostEqual(shifted["median_px"], 9, delta=1)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.case = roof_case(reference=[[(211.125, 200.), (800., 200.), (800., 800.)]])

    def capture(self, painter, arms=("magenta", "guided", "refine"), **changes):
        return capture([self.case], list(arms), 1, **{"allow_live": True, "max_calls": 9, "max_usd": 5., "root": self.root,
                                                      "provider": painter, **changes})

    def test_requires_authorization_and_known_arms(self):
        with self.assertRaisesRegex(ReferenceError, "live_capture_not_authorized"):
            self.capture(Painter(self.case), allow_live=False)
        with self.assertRaisesRegex(ReferenceError, "unknown_mask_arm"):
            self.capture(Painter(self.case), arms=("direct",))

    def test_each_arm_adds_only_its_own_guidance(self):
        painter = Painter(self.case)
        result = self.capture(painter)
        self.assertEqual((result["status"], result["calls"], result["failed"]), ("complete", 4, 0))
        magenta, guided, refine = painter.prompts
        self.assertIn("#FF00FF", magenta)
        self.assertNotIn("#FFFFFF", magenta)
        self.assertIn("Top: inner line", guided)
        self.assertIn("cyan", refine)
        self.assertEqual(painter.canvases[0], painter.canvases[1])
        difference = np.any(cv2.imdecode(np.frombuffer(painter.canvases[0], np.uint8), 1)
                            != cv2.imdecode(np.frombuffer(painter.canvases[2], np.uint8), 1), axis=2)
        self.assertGreater(difference.sum(), 1000)
        for prompt in painter.prompts:
            self.assertIn("Keep the notch", prompt)
            self.assertNotIn("211", prompt)
        self.assertEqual(self.capture(Painter(self.case))["calls"], 0)

    def test_caps_and_failed_guidance(self):
        self.assertEqual(self.capture(Painter(self.case), arms=("guided",), max_calls=1)["status"], "partial")
        painter = Painter(self.case, text='{"include": []}')
        result = self.capture(painter, arms=("guided",))
        self.assertEqual((result["calls"], result["failed"], painter.prompts), (1, 1, []))
        rows = [row for row in evaluate([self.case], self.root) if row["arm"] == "guided"]
        self.assertEqual(rows[0]["stages"]["outline"]["iou"], 0)


class SummaryTests(unittest.TestCase):
    def test_failures_count_as_zero_and_regions_weigh_equally(self):
        with TemporaryDirectory() as folder:
            case = roof_case()
            import_mask("roof", "direct", 1, picture(case), root=Path(folder))
            import_mask("roof", "direct", 2, b"broken", root=Path(folder))
            with self.assertRaisesRegex(ReferenceError, "mask_already_saved"):
                import_mask("roof", "direct", 1, b"", root=Path(folder))
            value = summary(evaluate([case], Path(folder)), "development")["direct"]
        self.assertEqual((value["attempts"], value["failed"]), (2, 1))
        self.assertAlmostEqual(value["stages"]["outline"]["iou"], .5, delta=.01)


if __name__ == "__main__":
    unittest.main()
