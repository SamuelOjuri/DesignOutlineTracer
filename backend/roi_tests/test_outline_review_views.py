from io import BytesIO
import unittest

from PIL import Image, ImageDraw

from backend.app.outline_geometry import SourceRaster
from backend.app.outline_review_models import MAX_TILE_SIDE
from backend.app.outline_review_views import render_section


PATH = ((150, 225), (150, 310), (230, 310))
LABELS = ("A", "B", "C")
BOUNDS = (120, 205, 280, 345)


def transform(matrix, point):
    a, b, c, d, e, f = matrix
    x, y = point
    return a * x + c * y + e, b * x + d * y + f


class ReviewViewTests(unittest.TestCase):
    def setUp(self):
        gray = Image.new("L", (480, 320), "white")
        self.addCleanup(gray.close)
        ImageDraw.Draw(gray).line([(x - 100, y - 200) for x, y in PATH], fill=0)
        self.source = SourceRaster(gray, (100, 200), (1200, 800))

    def test_pristine_pixels_separate_overlay_and_repeatable_locator(self):
        before = self.source.gray.tobytes()
        view = render_section(self.source, BOUNDS, PATH, LABELS)
        with Image.open(BytesIO(view.pristine_png)) as clean, Image.open(BytesIO(view.overlay_png)) as overlay:
            self.assertEqual(clean.size, (160, 140))
            self.assertEqual(clean.size, overlay.size)
            self.assertEqual(clean.tobytes(), self.source.gray.crop((20, 5, 180, 145)).tobytes())
            self.assertEqual(clean.getpixel((30, 50)), 0)
            self.assertNotEqual(overlay.getpixel((30, 50)), (0, 0, 0))
        with Image.open(BytesIO(view.locator_png)) as locator:
            self.assertEqual(locator.size, (384, 256))
            self.assertNotEqual(locator.getpixel((16, 35)), (255, 255, 255))
            self.assertEqual(locator.getpixel((8, 35)), (255, 255, 255))
        relabelled = render_section(self.source, BOUNDS, PATH, ("D", "E", "F"))
        self.assertNotEqual(relabelled.overlay_png, view.overlay_png)
        self.assertEqual(relabelled.pristine_png, view.pristine_png)
        self.assertEqual(view, render_section(self.source, BOUNDS, PATH, LABELS))
        self.assertEqual(self.source.gray.tobytes(), before)

    def test_preview_enlarges_pixels_without_inventing_strokes(self):
        draft = (PATH[0], PATH[-1])
        view = render_section(self.source, BOUNDS, PATH, LABELS, draft)
        with Image.open(BytesIO(view.pristine_png)) as clean, Image.open(BytesIO(view.overlay_png)) as overlay:
            self.assertEqual(clean.size, (480, 420))
            self.assertEqual(clean.size, overlay.size)
            self.assertEqual(set(clean.tobytes()), {0, 255})
            self.assertEqual(clean.getpixel((210, 188)), 255)
            self.assertNotEqual(overlay.getpixel((210, 188)), (255, 255, 255))
            self.assertNotEqual(overlay.getpixel((210, 188)), overlay.getpixel((90, 188)))

    def test_fractional_view_maps_actual_rounded_size_in_both_directions(self):
        with Image.new("L", (3012, 1032), "white") as gray:
            source = SourceRaster(gray, (100, 200), (4000, 2000))
            bounds = (120.125, 205.5, 3020.875, 1194.1)
            view = render_section(source, bounds, PATH, LABELS)
        with Image.open(BytesIO(view.pristine_png)) as image:
            self.assertEqual(max(image.size), MAX_TILE_SIDE)
            for point, expected in ((bounds[:2], (0, 0)), (bounds[2:], image.size)):
                for actual, target in zip(transform(view.source_to_tile, point), expected):
                    self.assertAlmostEqual(actual, target)
            for point in (*PATH, bounds[:2], bounds[2:]):
                restored = transform(view.tile_to_source, transform(view.source_to_tile, point))
                for actual, target in zip(restored, point):
                    self.assertAlmostEqual(actual, target)

    def test_rejects_missing_source_pixels_or_mislabelled_path(self):
        for bounds in ((0, 0, 80, 90), (100, 210, 580.1, 400), (120, 205, 120, 345)):
            with self.subTest(bounds=bounds), self.assertRaisesRegex(ValueError, "section_outside_source"):
                render_section(self.source, bounds, PATH, LABELS)
        with self.assertRaisesRegex(ValueError, "invalid_section_path"):
            render_section(self.source, BOUNDS, PATH, LABELS[:1])
