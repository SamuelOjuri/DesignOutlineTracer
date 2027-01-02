from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw

from backend.app.errors import RoiError
from backend.app.outline_area_check import CANVAS, AreaMask, area_frame
from backend.app.outline_geometry import prepare_outline_crop
from backend.roi_reference.contracts import ReferenceError
from backend.roi_reference.outline_area_trial import RESERVE_USD, capture, cost, markdown, score


ROI = [100, 100, 900, 900]
RIGHT = [(200, 200), (800, 200), (800, 800), (200, 800)]
HALF = [(200, 200), (500, 200), (500, 800), (200, 800)]
USAGE = {"input": 1000, "output": 3000, "image_output": 1000}


class Painter:
    ready = True

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    async def generate_area_mask(self, _canvas, prompt):
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return AreaMask(reply, dict(USAGE))

    async def close(self):
        pass


class AreaTrialTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.run_dir, self.output = Path(temporary.name, "trial"), Path(temporary.name, "masks")
        self.run_dir.mkdir()
        buffer = BytesIO()
        Image.new("RGB", (1000, 1000), "white").save(buffer, format="PNG")
        self.page = buffer.getvalue()
        request = {"roi": {"id": "region", "revision": 1, "box_2d": ROI}, "boundary_policy": "roof_deck",
                   "boundary_notes": "Include the link"}
        files = {
            "0.png": self.page,
            "0.json": json.dumps({"context": {"source_width": 1000, "source_height": 1000}, "request": request}).encode(),
            "protocol.json": json.dumps({"cases": [{"case_id": "region-01", "cohort": "marked"}],
                                         "blocks": [{"index": 0, "repeat": n} for n in (1, 2, 3)]}).encode(),
            "references.json": json.dumps({"region-01": {"rings": [RIGHT]}}).encode(),
        }
        # Two repeats cover half the roof; the last covers all of it but carries a warning.
        for index, (ring, status) in enumerate(((HALF, "complete"), (HALF, "complete"), (RIGHT, "needs_review"))):
            files[f"pair-{index}.json"] = json.dumps({"A": {"status": status, "proposals": [
                {"points": [{"x": x, "y": y} for x, y in ring]}]}}).encode()
        for name, data in files.items():
            (self.run_dir / name).write_bytes(data)
        hashes = {name: sha256(data).hexdigest() for name, data in files.items()}
        (self.run_dir / "frozen.json").write_text(json.dumps(hashes))
        (self.run_dir / "complete.json").write_text(json.dumps({"files": hashes}))

    def mask(self, ring):
        frame = area_frame(prepare_outline_crop(self.page, ROI).crop, ROI, (1000, 1000))
        image = Image.new("L", (CANVAS, CANVAS))
        ImageDraw.Draw(image).polygon([frame.point(*point) for point in ring], fill=255)
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def capture(self, replies, **changes):
        self.provider = Painter(replies)
        return capture(self.run_dir, **{"allow_live": True, "max_calls": 2, "max_usd": 1., "output": self.output,
                                        "provider": self.provider, **changes})

    def test_capture_needs_authorization_and_never_reads_references(self):
        for changes in ({"allow_live": False}, {"max_calls": 0}, {"max_usd": 0}):
            with self.assertRaisesRegex(ReferenceError, "live_capture_not_authorized"):
                self.capture([], **changes)
        (self.run_dir / "references.json").unlink()
        result = self.capture([self.mask(RIGHT)] * 2)
        self.assertEqual((result["status"], result["calls"]), ("complete", 2))
        self.assertAlmostEqual(result["usd"], round(2 * cost(USAGE), 4))
        self.assertIn("Include the link", self.provider.prompts[0])

    def test_caps_stop_before_a_call_and_resuming_skips_saved_masks(self):
        right = self.mask(RIGHT)
        self.assertEqual(self.capture([right], max_calls=1)["status"], "partial")
        self.assertEqual(self.capture([], max_usd=RESERVE_USD / 2)["calls"], 0)
        self.assertEqual(self.capture([right])["calls"], 1)
        self.assertEqual(self.capture([])["calls"], 0)

    def test_failed_call_costs_the_full_reserve(self):
        result = self.capture([RoiError("rate_limited", 502), self.mask(RIGHT)])
        self.assertEqual((result["failed"], result["status"]), (1, "complete"))
        self.assertGreater(result["usd"], RESERVE_USD)
        self.assertEqual({row["verdict"] for row in score(self.run_dir, output=self.output)["rows"][:2]}, {"inconclusive"})

    def test_scoring_compares_signals_on_real_errors(self):
        self.assertEqual(score(self.run_dir, output=self.output)["pending_regions"], ["region-01"])
        self.capture([self.mask(RIGHT)] * 2)
        report = score(self.run_dir, output=self.output)
        self.assertEqual((report["outlines"], report["wrong"]), (3, 2))
        self.assertEqual(report["signals"], {
            "area_check": {"wrong_flagged": 2, "right_flagged": 0},
            # The first wrong outline repeats itself exactly, so a second Neon call misses it.
            "neon_repeat": {"wrong_flagged": 1, "right_flagged": 1},
            "v8_warning": {"wrong_flagged": 0, "right_flagged": 1}})
        self.assertEqual(report["only_area_check"], 1)
        self.assertIn("| Area check (Nano Banana 3) | 2/2 | 0/1 |", markdown(report))

    def test_changed_inputs_are_rejected(self):
        self.capture([self.mask(RIGHT)] * 2)
        (self.run_dir / "references.json").write_text("{}")
        with self.assertRaisesRegex(ReferenceError, "frozen_run_changed"):
            score(self.run_dir, output=self.output)


if __name__ == "__main__":
    unittest.main()
