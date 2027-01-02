import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from google.genai import errors, types

from backend.roi_reference.contracts import ReferenceError
from backend.roi_reference.outline_model_trial import ARMS, capture, compare, markdown, score, settings_for
from test_outline_mask_trial import ROOF, roof_case


def reply(case, finish="STOP", text=None):
    crop = case.crop.crop
    points = [{"x": (x - crop["x"]) * 1000 / crop["width"], "y": (y - crop["y"]) * 1000 / crop["height"]} for x, y in ROOF]
    body = text if text is not None else json.dumps({"polygons": [{"points": points}], "roi_too_tight": False})
    return types.GenerateContentResponse.model_validate({
        "candidates": [{"finish_reason": finish, "content": {"role": "model", "parts": [{"text": body}]}}],
        "usage_metadata": {"prompt_token_count": 4000, "thoughts_token_count": 1500, "candidates_token_count": 500}})


class Client:
    def __init__(self, replies):
        self.replies = {model: list(items) for model, items in replies.items()}
        self.requests = []
        self.aio = self.models = self

    async def generate_content_stream(self, **request):
        self.requests.append(request)
        item = self.replies[request["model"]].pop(0)
        if isinstance(item, Exception):
            raise item

        async def stream():
            yield item
        return stream()


class ModelTrialTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root, self.case = Path(temporary.name), roof_case()
        key = patch.dict(os.environ, {"GOOGLE_API_KEY": "synthetic"})
        key.start()
        self.addCleanup(key.stop)

    def capture(self, neon, carbon, **changes):
        self.client = Client({"gemini-4-neon": neon, "gemini-4-carbon": carbon})
        return capture([self.case], ["neon", "carbon"], **{"allow_live": True, "max_calls": 4, "max_usd": 9., "root": self.root,
                                                           "client": self.client, "repeats": 1, **changes})

    def test_only_the_model_settings_differ(self):
        self.assertEqual(self.capture([reply(self.case)], [reply(self.case)])["calls"], 2)
        neon, carbon = sorted(self.client.requests, key=lambda request: request["model"], reverse=True)
        self.assertEqual(neon["contents"], carbon["contents"])
        self.assertEqual(neon["config"].thinking_config.thinking_level.value, "LOW")
        self.assertEqual(neon["config"].max_output_tokens, 32768)
        self.assertIsNone(carbon["config"].thinking_config)
        self.assertEqual(carbon["config"].max_output_tokens, 65536)
        same = {"thinking_config", "max_output_tokens"}
        self.assertEqual(neon["config"].model_dump(exclude=same), carbon["config"].model_dump(exclude=same))
        self.assertEqual(neon["config"].response_mime_type, "application/json")

    def test_neon_arm_matches_the_deployed_settings(self):
        from backend.app.config import Settings

        app, trial = Settings(), settings_for(ARMS["neon"])
        self.assertEqual(app.generation_settings, trial.generation_settings)
        self.assertEqual((app.model, app.max_attempts, app.timeout_seconds, app.json_mode, app.outline_cleanup),
                         (trial.model, trial.max_attempts, trial.timeout_seconds, trial.json_mode, trial.outline_cleanup))

    def test_cost_and_scores_include_retries(self):
        result = self.capture([reply(self.case)], [reply(self.case, text="not json"), reply(self.case)])
        self.assertEqual((result["calls"], result["failed"]), (3, 0))
        rows = {row["arm"]: row for row in score([self.case], self.root)}
        self.assertAlmostEqual(rows["neon"]["usd"], (4000 * 3 + 2000 * 15) / 1e6)
        self.assertAlmostEqual(rows["carbon"]["usd"], 2 * (4000 * 4 + 2000 * 20) / 1e6)
        self.assertEqual((rows["carbon"]["attempts"], rows["carbon"]["errors"]), (2, ["malformed_output"]))
        self.assertGreater(rows["carbon"]["f1_2px"], .99)
        self.assertIn("| carbon | 1 | 1 |", markdown(list(rows.values())))
        self.assertEqual(compare(list(rows.values()), samples=50)["iou"]["regions"], 1)

    def test_truncation_is_a_failure_without_retry(self):
        result = self.capture([reply(self.case, "MAX_TOKENS")], [errors.ServerError(503, {}), reply(self.case)])
        self.assertEqual((result["calls"], result["failed"]), (3, 1))
        rows = {row["arm"]: row for row in score([self.case], self.root)}
        self.assertEqual((rows["neon"]["iou"], rows["neon"]["errors"]), (0., ["truncated_output"]))
        self.assertGreater(rows["neon"]["usd"], 0)
        self.assertGreater(rows["carbon"]["iou"], .99)

    def test_authorization_caps_and_resume(self):
        with self.assertRaisesRegex(ReferenceError, "live_capture_not_authorized"):
            self.capture([], [], allow_live=False)
        self.assertEqual(self.capture([], [], max_usd=.5)["calls"], 0)
        self.capture([reply(self.case)], [reply(self.case)])
        self.assertEqual(self.capture([], [])["calls"], 0)


if __name__ == "__main__":
    unittest.main()
