from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from backend.app.errors import RoiError
from backend.app.outline_area_check import AreaMask
from backend.roi_reference import outline_refine_trial as trial
from backend.roi_reference.contracts import ReferenceError
from test_outline_mask_trial import roof_case


# The true wall face is x=800; v8 followed the outer face at x=806.
TRUE = [(200., 200.), (800., 200.), (800., 800.), (200., 800.)]
V8 = [(200., 200.), (806., 200.), (806., 800.), (200., 800.)]


def segment(a, b):
    return {"start": {"x": a[0], "y": a[1]}, "end": {"x": b[0], "y": b[1]}}


def sides(ring):
    return [segment(a, b) for a, b in zip(ring, ring[1:] + ring[:1])]


def attempt(rings=(V8,), flags=((False, True, False, False),), truth=TRUE, vectors=None):
    case = roof_case(vectors=vectors if vectors is not None else sides(TRUE) + sides(V8), reference=[truth])
    return trial.Attempt(case, 1, [list(r) for r in rings], [list(f) for f in flags], [truth])


def painted(window, ring, colour=(255, 255, 255)):
    image = np.zeros((trial.CANVAS, trial.CANVAS, 3), np.uint8)
    cv2.fillPoly(image, [np.array([window.point(*p) for p in ring]).round().astype(np.int32)], colour)
    return cv2.imencode(".png", image)[1].tobytes()


class GeometryTests(unittest.TestCase):
    def test_lines_must_run_beside_most_of_the_side(self):
        vectors = [segment((806, 200), (806, 800)), segment((800, 220), (800, 500)), segment((800, 480), (800, 790)),
                   segment((790, 200), (790, 300)), segment((700, 400), (900, 400))]
        self.assertEqual(trial.nearby_lines((806., 200.), (806., 800.), vectors), [0., 6.])

    def test_correct_choice_moves_only_the_flagged_edge_onto_the_drawn_line(self):
        item = attempt()
        rings, log = trial.refine(item, trial.perfect(item))
        self.assertEqual(len(log), 1)
        self.assertEqual(sorted(rings[0]), sorted(TRUE))
        self.assertEqual([p for p in rings[0] if p[0] == 200.], [p for p in V8 if p[0] == 200.])

    def test_unflagged_errors_and_missing_lines_are_left_alone(self):
        for item in (attempt(flags=((True, False, True, True),)), attempt(vectors=sides(V8))):
            self.assertEqual(trial.refine(item, trial.perfect(item))[0], [V8])
        blind = attempt(flags=((True, False, True, True),))
        self.assertEqual(sorted(trial.refine(blind, trial.perfect(blind), "all")[0][0]), sorted(TRUE))

    def test_false_step_is_removed_and_a_real_one_is_kept(self):
        step = [(200., 200.), (800., 200.), (800., 500.), (790., 500.), (790., 530.), (800., 530.), (800., 800.), (200., 800.)]
        flags = ((False, False, True, True, True, False, False, False),)
        false_step = attempt((step,), flags, TRUE, sides(TRUE))
        self.assertEqual(len(trial.refine(false_step, trial.perfect(false_step))[0][0]), 4)
        real_step = attempt((step,), flags, step, sides(TRUE))
        self.assertEqual(trial.refine(real_step, trial.perfect(real_step))[0], [step])

    def test_audit_separates_wrong_and_flagged(self):
        edges = trial.audit(attempt(), 2.)["edges"]
        self.assertEqual([(e["wrong"], e["flagged"]) for e in edges], [(False, False), (True, True), (False, False), (False, False)])


class Provider:
    ready = True

    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    async def generate_area_mask(self, _canvas, prompt):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        self.prompt = prompt
        return AreaMask(self.reply, {"input": 1000, "output": 3000, "image_output": 1680})

    async def close(self):
        pass


class WindowTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.item = attempt()
        blank = patch.object(trial, "render", lambda *_: np.full((trial.CANVAS, trial.CANVAS, 3), 255, np.uint8))
        blank.start()
        self.addCleanup(blank.stop)

    def capture(self, provider, arms=("dense",), **changes):
        return trial.capture([self.item], list(arms), **{"allow_live": True, "max_calls": 5, "max_usd": 2., "root": self.root,
                                                        "provider": provider, **changes})

    def test_one_window_per_problem_and_none_without_an_alternative(self):
        found = trial.windows(self.item)
        self.assertEqual([(r, i, offsets) for w in found for r, i, offsets in w.edges], [(0, 1, [0., 6.])])
        self.assertEqual(trial.windows(attempt(vectors=sides(V8))), [])
        self.assertEqual(trial.windows(attempt(flags=((False,) * 4,))), [])

    def test_painted_window_selects_the_drawn_line_even_when_slightly_off(self):
        window = trial.windows(self.item)[0]
        off = [(200., 200.), (801.5, 200.), (801.5, 800.), (200., 800.)]
        provider = Provider(painted(window, off))
        self.assertEqual(self.capture(provider)["calls"], 1)
        self.assertNotIn("800", provider.prompt.split("Boundary convention")[1])
        rings, _ = trial.by_mask(self.item, trial.saved(self.item, "dense", self.root))
        self.assertEqual(sorted(rings[0]), sorted(TRUE))
        self.assertEqual(self.capture(provider)["calls"], 0)

    def test_failed_call_keeps_v8_and_caps_hold(self):
        with self.assertRaisesRegex(ReferenceError, "live_capture_not_authorized"):
            self.capture(Provider(b""), allow_live=False)
        self.assertEqual(self.capture(Provider(b""), max_usd=.1)["status"], "partial")
        result = self.capture(Provider(RoiError("rate_limited", 502)))
        self.assertEqual((result["failed"], result["usd"]), (1, trial.RESERVE_USD))
        self.assertEqual(trial.by_mask(self.item, trial.saved(self.item, "dense", self.root)), ([V8], []))

    def test_choice_letters_map_to_offered_lines(self):
        window = trial.windows(self.item)[0]
        for letter, ring in (("B", TRUE), ("E1-B", TRUE), ("A", V8), ("none", V8), ("Z", V8)):
            rings, _ = trial.by_choice(self.item, [(window, {"choices": {"E1": letter}}, None)])
            self.assertEqual(sorted(rings[0]), sorted(ring))
        for letter, correct, harmful in (("B", True, False), ("A", False, False)):
            row, = trial.decisions(self.item, [(window, {"choices": {"E1": letter}}, None)], "choice")
            self.assertEqual((row["correct"], row["harmful"], row["needed"]), (correct, harmful, True))
        marked, wide = trial.choice_picture(self.item, window, trial.render())
        self.assertNotEqual(marked, trial._png(trial.render()))
        self.assertTrue(wide)

    def test_scores_compare_with_v8_and_skip_missing_arms(self):
        self.item.case.neon["v9"] = [[TRUE]]
        rows = trial.evaluate([self.item], self.root)
        table = trial.markdown(rows)
        self.assertIn("| perfect local choice | 1.000 | 1.000 | 1.000 | 1 | 1 / 0 | 1 / 0 |", table)
        self.assertNotIn("dense", table)

    def test_corridor_covers_every_offered_line(self):
        window = trial.windows(self.item)[0]
        band = trial.corridor(self.item, window)
        y = (window.box[1] + window.box[3]) / 2
        for x in (800, 806):
            px, py = window.point(x, min(max(y, 210), 790))
            self.assertEqual(band[round(py), round(px)], 255)
        self.assertLess(band.mean(), 128)


if __name__ == "__main__":
    unittest.main()
