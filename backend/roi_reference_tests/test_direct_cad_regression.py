"""Exercise the offline regression gates without access to the Development pack."""
from copy import deepcopy
import unittest
from unittest.mock import AsyncMock, patch

from backend.roi_reference.direct_cad import regression as suite
from backend.roi_reference.direct_cad import regression_replay as replay
from backend.roi_reference.direct_cad.provider import Replay, request_hash


RECT = [[100, 100], [300, 100], [300, 300], [100, 300]]
STEP = [[100, 100], [296, 100], [296, 110], [300, 110],
        [300, 266.85], [296, 266.85], [296, 300], [100, 300]]
BOUNDS = (0, 0, 400, 400)


def proposal(ring, flagged=()):
    return dict(points=[dict(x=x, y=y) for x, y in ring], proposed_points=[dict(x=x, y=y) for x, y in ring],
                edges=[dict(index=i, support=1., source="vector", ambiguous=i in flagged) for i in range(len(ring))],
                checks=[], warnings=[])


def row(cid, ring):
    return dict(batch=suite.SINGLE, arm="v9", attempt=1, case_id=cid, baseline=[ring],
                result=dict(proposals=[proposal(ring)], status="needs_review"))


def south():
    item = row("tp17202-south", STEP)
    original = proposal(STEP, (1, 5))
    for edge, vertex, code, category in [(1, 1, "dimension_face_conflict", "construction"),
                                         (5, 6, "dimension_continuation_unresolved", "continuation")]:
        original["checks"].append(dict(edge=edge, vertex=vertex, start=0., end=1., source="dimension",
                                       code=code, category=category, reason="Disputed face", action="Check join"))
        original["warnings"].append(code)
    measured = proposal(RECT, (1,))
    item["result"].update(proposals=[original], measured_alternative=dict(
        points=measured["points"], edges=measured["edges"], wall_edge=1,
        projections=[dict(edge=1, vertex=2, length_px=33.15)],
        dimensions=[dict(value=2000., unit="unknown")]*2))
    return item


class RegressionTests(unittest.TestCase):
    def test_a_good_option_or_explicit_selection_never_rescores_the_original(self):
        item = south()
        initial = suite.assess(item, BOUNDS, [RECT], [], {})
        self.assertFalse(initial["errors"])
        self.assertIsNone(initial["chosen"])
        # A 4 px return evades the 5 px distance check. Turn matching must catch it.
        self.assertEqual(initial["original"]["score"]["boundary_f1"]["5px"], 1)
        self.assertFalse(suite.complete(initial["original"]["score"], 5))
        self.assertTrue(suite.complete(initial["measured"]["score"], 2))
        for choice in ("original", "measured"):
            choices = {initial["choice_id"]: choice}
            result = suite.assess(item, BOUNDS, [RECT], [], choices)
            self.assertFalse(choices)
            self.assertEqual(result["original"], initial["original"])
            self.assertEqual(result["chosen"]["rings"], initial[choice]["rings"])
        item["attempt"] += 1
        self.assertNotEqual(suite.assess(item, BOUNDS, [RECT], [], {})["choice_id"], initial["choice_id"])

    def test_nearby_whole_edge_or_wrong_join_cannot_cover_either_end(self):
        for i in (0, 1):
            for change in ({"source": "geometry"}, {"vertex": 0}, {"action": " "}):
                item = south()
                check = item["result"]["proposals"][0]["checks"][i]
                check.update(change)
                assessment = suite.assess(item, BOUNDS, [RECT], [], {})
                self.assertIn("missing_local_"+check["code"], assessment["errors"])
        north = row("tp17202-north", RECT)
        self.assertIn("missing_local_dimension_projection_limit", suite.assess(north, BOUNDS, [RECT], [], {})["errors"])

    def test_lost_component_return_and_unsafe_change_fail_even_with_review(self):
        item = row("fixture", RECT)
        item["result"]["proposals"].clear()
        self.assertIn("invalid_or_missing_component", suite.assess(item, BOUNDS, [RECT], [], {})["errors"])
        item = row("fixture", RECT)
        item["baseline"] = [STEP]
        self.assertIn("lost_turns_5px", suite.assess(item, BOUNDS, [STEP], [], {})["errors"])
        item["result"]["proposals"][0]["proposed_points"].reverse()
        self.assertIn("unsafe_fitted_ring", suite.assess(item, BOUNDS, [RECT], [], {})["errors"])
        self.assertIn("terrace_geometry", suite.assess(row("251004-terrace", RECT), BOUNDS, [RECT], [], {})["errors"])

    def test_historical_geometry_digest_excludes_warnings_but_detects_coordinate_drift(self):
        original = dict(south(), batch="review")
        changed = deepcopy(original)
        changed["result"]["proposals"][0]["checks"].clear()
        self.assertEqual(suite.historical_fingerprints([original]), suite.historical_fingerprints([changed]))
        changed["result"]["proposals"][0]["points"][0]["x"] += .1
        self.assertNotEqual(suite.historical_fingerprints([original]), suite.historical_fingerprints([changed]))

    def test_missing_controls_or_changed_slots_are_fatal(self):
        primary = dict(settings={}, pages={}, repeats=3, mode="live")
        with patch.object(replay, "verify_run", return_value=primary):
            with self.assertRaisesRegex(ValueError, "unpaired_capture"):
                replay.verify_inputs()
        receipt = dict(slot=1, finish="STOP", dispatched=True, reply="saved")
        wrong = dict(records=[dict(dispatched=False, source_slot=2)])
        with patch.object(replay, "read", side_effect=[dict(records=[receipt]), receipt, wrong]):
            with self.assertRaisesRegex(ValueError, "wrong_control_reply"):
                replay.saved_reply(suite.PHASE8, "fixture", 1, "v8_prompt_v9_fit")


class OfflineTests(unittest.IsolatedAsyncioTestCase):
    async def test_replay_is_one_shot_and_rejects_different_prompt_or_pixels(self):
        images = [("", b"crop"), (replay.CONTEXT, b"overview")]
        key = request_hash(replay.OUTLINE_SYSTEM_PROMPT, "prompt", images)
        provider = replay.OfflineProvider()
        record = dict(slot=1, request_hash=key, reply="saved")
        for args in [(b"new", "prompt", {}, b"overview"), (b"crop", "edited", {}, b"overview"),
                     (b"crop", "prompt", {}, b"new")]:
            provider.start(Replay([record]))
            with self.assertRaisesRegex(ValueError, "replay_input_changed"):
                await provider.generate_with_context(*args)
        saved = AsyncMock(return_value="saved")
        provider.start(saved)
        result = await provider.generate_with_context(b"crop", "prompt", {}, b"overview")
        self.assertEqual(result.text, "saved")
        with self.assertRaisesRegex(ValueError, "duplicate_generation"):
            await provider.generate_with_context(b"crop", "prompt", {}, b"overview")
        saved.assert_awaited_once()
