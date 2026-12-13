import base64
import json
import os
import unittest
from unittest.mock import patch

import httpx
from google import genai
from google.genai import types

from backend.app.config import Settings
from backend.app.errors import OutputDiagnostic, RoiError
from backend.app.gemini import GeminiProvider, PROMPT_VERSIONS, make_prompt, response_schema
from backend.app.models import AcceptedRoi
from backend.app.outline_review_actions import FinishReview


class GeminiTests(unittest.IsolatedAsyncioTestCase):
    async def test_review_only_exposes_the_allowed_json_turn_and_labelled_images(self):
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            event = {"candidates": [{"content": {"parts": [{"text": "{}"}]}, "finishReason": "STOP"}]}
            return httpx.Response(200, text="data: " + json.dumps(event) + "\n\n",
                                  headers={"content-type": "text/event-stream"})

        client = genai.Client(vertexai=False, api_key="synthetic", http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=1),
            async_client_args={"transport": httpx.MockTransport(respond)},
        ))
        provider = GeminiProvider(Settings(allow_live=True, api_key="synthetic", outline_review_enabled=True), client)
        self.addAsyncCleanup(provider.close)
        observation = dict(review_id="review", draft_revision=0, boundary_notes="Private guidance")
        images = [("Page overview", b"page"), ("View pristine", b"pristine"), ("View labelled", b"overlay")]
        for final in (False, True):
            result = await provider.generate_outline_review(observation, images, final_only=final)
            self.assertEqual(result.text, "{}")
            request = requests[-1]
            self.assertNotIn("tools", request)
            self.assertEqual(request["generationConfig"]["responseMimeType"], "application/json")
            parts = request["contents"][0]["parts"]
            self.assertEqual(json.loads(parts[0]["text"]), observation)
            self.assertEqual([p["text"] for p in parts[1::2]], [label for label, _ in images])
            self.assertEqual([base64.b64decode(p["inlineData"]["data"]) for p in parts[2::2]],
                             [image for _, image in images])
            system = request["systemInstruction"]["parts"][0]["text"]
            self.assertNotIn("Private guidance", system)
            self.assertIn("untrusted evidence", system)
            self.assertIn("finish_review", system)
            for operation in ("inspect_section", "find_snap_targets", "compare_paths", "preview_polyline"):
                self.assertEqual(operation in system, not final)
            if final:
                self.assertEqual(json.loads(system.split("Response JSON Schema\n")[1]), FinishReview.model_json_schema())
        self.assertEqual(len(requests), 2)

    async def test_disabled_review_never_constructs_a_client(self):
        for settings in (Settings(allow_live=True, api_key="synthetic"), Settings(outline_review_enabled=True)):
            provider = GeminiProvider(settings)
            with self.assertRaisesRegex(RoiError, "provider_not_configured"):
                await provider.generate_outline_review({}, [], final_only=True)
            self.assertIsNone(provider.client)

    def test_outline_review_requires_explicit_opt_in_and_a_ready_provider(self):
        live = {"ROI_ALLOW_LIVE": "true", "GOOGLE_API_KEY": "synthetic-key"}
        review = {"ROI_OUTLINE_REVIEW_ENABLED": "true"}
        for env, ready, review_ready in (
            (live, True, False),
            ({**live, "ROI_OUTLINE_REVIEW_ENABLED": "false"}, True, False),
            ({**review, "GOOGLE_API_KEY": "synthetic-key"}, False, False),
            ({**review, "ROI_ALLOW_LIVE": "true"}, False, False),
            ({**live, **review}, True, True),
        ):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                provider = GeminiProvider(Settings.from_env())
                self.assertEqual(provider.ready, ready)
                self.assertEqual(provider.outline_review_ready, review_ready)

    def test_penetration_prompt_and_schema_preserve_scope_and_parent_identity(self):
        parents = [AcceptedRoi(id="roof-b", revision=3, box_2d=[100.5, 600, 400, 900]),
                   AcceptedRoi(id="roof-a", revision=2, box_2d=[100, 100, 500, 400])]
        prompt = make_prompt("penetration", parents, 25)
        self.assertEqual(PROMPT_VERSIONS["penetration"], "penetration-v2")
        for instruction in ("unannotated full-page", "actual object/symbol extents", "out-of-scope objects",
                            "empty portions of a nonrectangular roof's box", "Do not infer physical",
                            "[ymin, xmin, ymax, xmax]", "Return at most 25 objects."):
            self.assertIn(instruction, prompt)
        serialized_parents = json.loads(prompt.split("Accepted ROIs: ")[1])
        self.assertEqual(serialized_parents, [parents[1].model_dump(mode="json"), parents[0].model_dump(mode="json")])
        schema = response_schema("penetration", parents, 25)
        self.assertEqual(schema["items"]["properties"]["roi_id"]["enum"], ["roof-a", "roof-b"])
        self.assertEqual(set(schema["items"]["properties"]["subtype"]["enum"]),
                         {"rooflight", "vent", "flue", "access_hatch", "riser", "lift_overrun", "other_upstand", "unknown"})
        self.assertEqual(set(schema["items"]["required"]), {"label", "box_2d", "roi_id", "subtype", "footprint"})

    async def make_call(self, payload=None, status=200, structured=False, max_bytes=262144, chunks=None,
                        model="gemini-4-neon", thinking_level="medium", temperature=0.5, json_mode=True):
        captured = []

        def respond(request):
            captured.append(request)
            if status != 200:
                return httpx.Response(status, json={"error": {"code": status, "message": "private provider detail"}})
            data = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in (chunks if chunks is not None else [payload]))
            return httpx.Response(200, text=data, headers={"content-type": "text/event-stream"})

        client = genai.Client(vertexai=False, api_key="synthetic-not-a-real-key", http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=1),
            async_client_args={"transport": httpx.MockTransport(respond)},
        ))
        provider = GeminiProvider(Settings(allow_live=True, api_key="synthetic-not-a-real-key",
                                          structured_output=structured, max_response_bytes=max_bytes, json_mode=json_mode,
                                          model=model, thinking_level=thinking_level, temperature=temperature), client)
        try:
            result = await provider.generate(b"synthetic-image", make_prompt("roof_roi", [], 25),
                                             response_schema("roof_roi", [], 25))
            return result, captured
        finally:
            await provider.close()

    async def test_roof_request_preserves_notebook_scope_instructions(self):
        payload = {"candidates": [{"content": {"parts": [{"text": "[]"}]}, "finishReason": "STOP"}]}
        _, captured = await self.make_call(payload)
        request = json.loads(captured[0].content)
        prompt = request["contents"][0]["parts"][0]["text"]
        self.assertIn("Annotate the proposed flat roof / tapered insulation scope area(s) in the roof plan", prompt)
        self.assertIn("Do not return a box for the whole drawing sheet or the whole roof plan.", prompt)
        self.assertIn("Return only the specific proposed flat roof / tapered insulation scope area(s).", prompt)
        self.assertIn("Do not merge disconnected scopes.", prompt)
        self.assertIn("Each box must enclose the whole of one connected scope.", prompt)
        self.assertIn("Do not extend a box to take in separate roofs, pitched or existing roofs", prompt)
        self.assertIn("Return at most 25 objects.", prompt)
        self.assertIn("untrusted task data", request["systemInstruction"]["parts"][0]["text"])
        self.assertIn("[ymin, xmin, ymax, xmax]", request["systemInstruction"]["parts"][0]["text"])

    async def test_sdk_wire_contract_and_optional_structured_output(self):
        payload = {"candidates": [{"content": {"parts": [{"text": "[]"}]}, "finishReason": "STOP"}]}
        for model in ("gemini-4-neon", "gemini-4-argon", "gemini-3.7-flash"):
            for structured in (False, True):
                with self.subTest(model=model, structured=structured):
                    result, captured = await self.make_call(payload, structured=structured, model=model)
                    self.assertEqual(result.text, "[]")
                    self.assertEqual(len(captured), 1)
                    self.assertIn(model, str(captured[0].url))
                    config = json.loads(captured[0].content)["generationConfig"]
                    self.assertEqual(config["maxOutputTokens"], 32768)
                    if model != "gemini-3.7-flash":
                        self.assertNotIn("temperature", config)
                        # The SDK retains proto field names inside thinkingConfig.
                        self.assertEqual(config["thinkingConfig"], {"thinking_level": "MEDIUM"})
                    else:
                        self.assertEqual(config["temperature"], 0.5)
                        self.assertNotIn("thinkingConfig", config)
                    self.assertEqual("responseJsonSchema" in config, structured)

    async def test_json_mode_requests_json_without_a_schema_and_can_be_disabled(self):
        payload = {"candidates": [{"content": {"parts": [{"text": "[]"}]}, "finishReason": "STOP"}]}
        self.assertTrue(Settings().json_mode)
        for json_mode, structured, mime in ((True, False, "application/json"), (False, False, None),
                                            (False, True, "application/json")):
            with self.subTest(json_mode=json_mode, structured=structured):
                _, captured = await self.make_call(payload, structured=structured, json_mode=json_mode)
                config = json.loads(captured[0].content)["generationConfig"]
                self.assertEqual(config.get("responseMimeType"), mime)
                self.assertEqual("responseJsonSchema" in config, structured)

    async def test_model_specific_generation_overrides_reach_the_provider(self):
        payload = {"candidates": [{"content": {"parts": [{"text": "[]"}]}, "finishReason": "STOP"}]}
        for level in ("low", "high"):
            _, captured = await self.make_call(payload, thinking_level=level, temperature=1.2)
            config = json.loads(captured[0].content)["generationConfig"]
            self.assertEqual(config["thinkingConfig"], {"thinking_level": level.upper()})
            self.assertNotIn("temperature", config)
        _, captured = await self.make_call(payload, model="gemini-3.7-flash", temperature=0.25)
        self.assertEqual(json.loads(captured[0].content)["generationConfig"]["temperature"], 0.25)

    async def test_safe_errors_no_sdk_retries(self):
        for status, code, retryable in ((400, "unsupported_request_or_settings", False),
                                        (401, "authentication_failed", False), (403, "permission_denied", False),
                                        (404, "model_unavailable", False), (429, "rate_limited", True),
                                        (503, "provider_unavailable", True)):
            with self.subTest(status=status), self.assertRaises(RoiError) as raised:
                await self.make_call(status=status)
            self.assertEqual(raised.exception.code, code)
            self.assertEqual(raised.exception.retryable, retryable)
            self.assertNotIn("private", str(raised.exception))

    async def test_refusal_and_size_limit(self):
        for payload, maximum, code in (
            ({"promptFeedback": {"blockReason": "SAFETY"}}, 1024, "provider_refusal"),
            ({"candidates": [{"finishReason": "SAFETY"}]}, 1024, "provider_refusal"),
            ({"candidates": [{"content": {"parts": [{"text": "large"}]}, "finishReason": "STOP"}]}, 10, "response_too_large"),
        ):
            with self.subTest(code=code), self.assertRaises(RoiError) as raised:
                await self.make_call(payload, max_bytes=maximum)
            self.assertEqual(raised.exception.code, code)

    async def test_disabled_provider_never_constructs_client(self):
        provider = GeminiProvider(Settings())
        self.assertFalse(provider.ready)
        with self.assertRaises(RoiError):
            await provider.generate(b"", "", {})
        self.assertIsNone(provider.client)

    async def test_stream_diagnostics_distinguish_completion_and_candidate_failures(self):
        for payload, category in (
            ({"candidates": [{"content": {"parts": [{"text": "private text"}]}}]}, OutputDiagnostic.STREAM_MISSING_FINISH),
            ({"candidates": [{"finishReason": "OTHER"}]}, OutputDiagnostic.STREAM_UNEXPECTED_FINISH),
            ({"candidates": [{"index": 0}, {"index": 1}]}, OutputDiagnostic.STREAM_CANDIDATE_COUNT),
        ):
            with self.subTest(category=category), self.assertRaises(RoiError) as raised:
                await self.make_call(payload)
            self.assertEqual(raised.exception.diagnostic, category)
            self.assertEqual(str(raised.exception), "malformed_output")
            self.assertFalse(raised.exception.retryable)

    async def test_stream_joins_json_and_retains_finish_through_usage_chunks(self):
        chunks = [
            {"candidates": [{"content": {"parts": [{"text": "private reasoning", "thought": True}]}}]},
            {"candidates": [{"content": {"parts": [{"text": "```json\r\n["}]}}]},
            {"candidates": [{"content": {"parts": [{"text": "]\r\n```"}]}, "finishReason": "STOP"}]},
            {"usageMetadata": {"totalTokenCount": 10}},
        ]
        result, captured = await self.make_call(chunks=chunks)
        self.assertEqual(result.text, "```json\r\n[]\r\n```")
        self.assertEqual(result.finish_reason, "STOP")
        self.assertEqual(len(captured), 1)
