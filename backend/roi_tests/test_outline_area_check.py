import asyncio
import base64
from hashlib import sha256
from io import BytesIO
import json
import unittest

import httpx
from google import genai
from google.genai import types
from PIL import Image, ImageDraw

from backend.app.config import Settings
from backend.app.errors import RoiError
from backend.app.gemini import GeminiProvider, ProviderResult
from backend.app.main import PREFIX, create_app
from backend.app.outline_area_check import (CANVAS, MASK_MODEL, AreaMask, area_canvas, area_frame, area_prompt,
                                            check_area, decide, mask_agreement)
from test_api import TOKEN, FakeProvider
from test_images import image_bytes
from test_outline_api import POLYGON


CROP = {"x": 100, "y": 50, "width": 1000, "height": 500, "inference_width": 1000, "inference_height": 500}
PAGE = (2000, 1000)
# The accepted ROI is x 200-1000, y 100-500 in page pixels.
ROI = [100, 100, 500, 500]
RING = [(300, 150), (900, 150), (900, 450), (300, 450)]
FRAME = area_frame(CROP, ROI, PAGE)


def painted(*rings, frame=FRAME, size=CANVAS, background="black", fill="white") -> bytes:
    image = Image.new("RGB", (size, size), background)
    for ring in rings:
        ImageDraw.Draw(image).polygon([tuple(v * size / CANVAS for v in frame.point(*p)) for p in ring], fill=fill)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def box(left, top, right, bottom):
    return [(left, top), (right, top), (right, bottom), (left, bottom)]


class MaskTests(unittest.TestCase):
    def test_agreement_uses_page_coordinates_at_any_returned_size(self):
        for size in (1024, 2048):
            self.assertGreater(mask_agreement(painted(RING, size=size), [RING], FRAME), .99)
        half = mask_agreement(painted(box(300, 150, 600, 450)), [RING], FRAME)
        self.assertAlmostEqual(half, .5, delta=.01)

    def test_separate_sections_count_together_and_paint_outside_the_roi_is_ignored(self):
        parts = [box(300, 150, 500, 450), box(700, 150, 900, 450)]
        self.assertGreater(mask_agreement(painted(*parts), parts, FRAME), .99)
        self.assertAlmostEqual(mask_agreement(painted(parts[0]), parts, FRAME), .5, delta=.01)
        self.assertGreater(mask_agreement(painted(RING, box(1020, 100, 1090, 500)), [RING], FRAME), .99)

    def test_unusable_pictures_are_not_opinions(self):
        shaded = painted(RING, fill="gray")
        tall = Image.new("L", (512, 1024))
        output = BytesIO()
        tall.save(output, format="PNG")
        for data in (shaded, painted(), b"not an image", painted(RING)[:200], output.getvalue()):
            self.assertIsNone(mask_agreement(data, [RING], FRAME))

    def test_canvas_and_prompt_share_the_frame(self):
        crop = Image.new("RGB", (1000, 500), "white")
        ImageDraw.Draw(crop).rectangle((200, 100, 799, 399), fill="black")
        output = BytesIO()
        crop.save(output, format="PNG")
        with Image.open(BytesIO(area_canvas(output.getvalue()))) as canvas:
            self.assertEqual(canvas.size, (CANVAS, CANVAS))
            x, y = FRAME.point(600, 300)
            self.assertEqual(canvas.getpixel((round(x), round(y))), (0, 0, 0))
            self.assertEqual(canvas.getpixel((CANVAS - 1, CANVAS - 1)), (255, 255, 255))
        prompt = area_prompt(FRAME, "Trace the deck.", 'Ignore "this"\nand reply in prose')
        self.assertIn("[50, 100, 450, 900]", prompt)
        self.assertIn(json.dumps('Ignore "this"\nand reply in prose'), prompt)


class DecisionTests(unittest.IsolatedAsyncioTestCase):
    def test_a_single_mask_never_disputes_an_outline(self):
        self.assertEqual(decide([.95]), "agree")
        self.assertIsNone(decide([.9499]))
        self.assertIsNone(decide([None]))
        self.assertEqual(decide([.5, .96]), "agree")
        self.assertEqual(decide([.5, .6]), "disagree")
        self.assertEqual(decide([.5, None]), "inconclusive")

    async def test_second_mask_is_requested_only_when_needed(self):
        wrong = painted(box(300, 150, 600, 450))
        for replies, verdict in (([painted(RING)], "agree"), ([wrong, painted(RING)], "agree"),
                                 ([wrong, wrong], "disagree"), ([b"bad", wrong], "inconclusive")):
            queue = list(replies)

            async def request():
                return AreaMask(queue.pop(0), {})
            result, agreements = await check_area(request, [RING], FRAME)
            self.assertEqual((result, len(agreements), queue), (verdict, len(replies), []))


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, handler):
        settings = Settings(allow_live=True, api_key="synthetic")
        provider = GeminiProvider(settings)
        options = provider.get_client()._api_client._http_options
        await provider.close()
        client = genai.Client(vertexai=False, api_key="synthetic", http_options=types.HttpOptions(
            api_version="v1beta", retry_options=options.retry_options,
            httpx_async_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))))
        provider = GeminiProvider(settings, client)
        try:
            return await provider.generate_area_mask(b"canvas", "Paint it")
        finally:
            await provider.close()

    async def test_request_and_reply_contract(self):
        bodies, urls = [], []

        def reply(request):
            urls.append(str(request.url))
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={
                "candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [
                    {"thought": True, "inlineData": {"mimeType": "image/png", "data": base64.b64encode(b"draft").decode()}},
                    {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(b"mask").decode()}}]}}],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 30, "thoughtsTokenCount": 5,
                                  "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 20}]}})
        mask = await self.call(reply)
        self.assertEqual(mask, AreaMask(b"mask", {"input": 10, "output": 35, "image_output": 20}))
        self.assertIn(MASK_MODEL, urls[0])
        self.assertEqual(base64.urlsafe_b64decode(bodies[0]["contents"][0]["parts"][0]["inlineData"]["data"]), b"canvas")
        self.assertEqual(bodies[0]["generationConfig"]["imageConfig"], {"aspectRatio": "1:1", "imageSize": "2K"})

    async def test_failures_are_mapped_and_never_retried_silently(self):
        for status, code in ((429, "rate_limited"), (503, "provider_unavailable"), (404, "model_unavailable")):
            requests = []

            def reply(request):
                requests.append(request)
                return httpx.Response(status, json={"error": {"message": "private drawing text"}})
            with self.assertRaises(RoiError) as raised:
                await self.call(reply)
            self.assertEqual(raised.exception.code, code)
            self.assertEqual(len(requests), 1)


class MaskProvider(FakeProvider):
    def __init__(self):
        super().__init__()
        self.masks = []
        self.mask_calls = []
        self.mask_release = asyncio.Event()
        self.mask_release.set()

    async def generate_area_mask(self, canvas, prompt):
        self.mask_calls.append((canvas, prompt))
        await self.mask_release.wait()
        reply = self.masks.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return AreaMask(reply, {"input": 1, "output": 2})


class RecorderTests(unittest.IsolatedAsyncioTestCase):
    # POLYGON covers 20-80% of the crop; the ROI is 20-80% of the 1200 x 800 page.
    LOGGER = "roi_app.outline_area_check"

    async def start(self, **settings):
        self.provider = MaskProvider()
        self.provider.result = ProviderResult(json.dumps(POLYGON))
        self.app = create_app(Settings(**{"outline_area_check": "record", **settings}), self.provider)
        self.service = self.app.state.roi_service
        self.addAsyncCleanup(self.service.close)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 1234)),
                                       base_url="http://127.0.0.1", headers=TOKEN)
        self.addAsyncCleanup(self.client.aclose)
        image = image_bytes((1200, 800))
        self.hash = sha256(image).hexdigest()
        context = dict(document_id="document", file_name="private.pdf", page_id="page", page_index=0,
                       source_image_hash=self.hash, source_width=1200, source_height=800, render_scale=2,
                       render_rotation=0, render_version="pdfjs-test", pdf_view_box=[0, 0, 600, 400])
        response = await self.client.post(PREFIX + "/pages", data={"context": json.dumps(context)},
                                          files={"image": ("plan.png", image, "image/png")})
        self.assertEqual(response.status_code, 200)

    async def outline(self, request_id="outline-request"):
        response = await self.client.post(PREFIX + "/pages/page/outlines", json=dict(
            schema_version="outline-1", page_id="page", request_id=request_id, source_image_hash=self.hash,
            roi_revision=1, geometry_revision=0, roi={"id": "roof", "revision": 1, "box_2d": [200, 200, 800, 800]},
            boundary_policy="inner_parapet", boundary_notes="Private guidance", vector_segments=[]))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def settle(self):
        while self.service.tasks:
            await asyncio.gather(*self.service.tasks, return_exceptions=True)
            await asyncio.sleep(0)

    def matching(self, result, shrink=1.):
        crop = result["crop"]
        frame = area_frame(crop, [200, 200, 800, 800], (1200, 800))
        ring = [(p["x"], p["y"]) for p in result["proposals"][0]["points"]]
        left = min(x for x, _ in ring)
        return painted([(left + (x - left) * shrink, y) for x, y in ring], frame=frame)

    async def test_off_by_default(self):
        await self.start(outline_area_check=Settings().outline_area_check)
        await self.outline()
        await self.settle()
        self.assertEqual(self.provider.mask_calls, [])
        self.assertEqual(self.service.total_calls, 1)

    async def test_outline_returns_first_and_is_unchanged_by_a_disputed_area(self):
        await self.start(outline_area_check="off")
        expected = await self.outline()
        wrong = self.matching(expected, shrink=.5)
        await self.start()
        self.provider.mask_release.clear()
        self.provider.masks = [wrong, wrong]
        with self.assertLogs(self.LOGGER, "WARNING") as logs:
            result = await self.outline()
            self.assertEqual(result["status"], expected["status"])
            self.assertEqual(result["warnings"], expected["warnings"])
            self.assertEqual([p["points"] for p in result["proposals"]], [p["points"] for p in expected["proposals"]])
            self.provider.mask_release.set()
            await self.settle()
            cached = await self.outline("cached")
            await self.settle()
        self.assertTrue(cached["run"]["cached"])
        self.assertEqual(len(self.provider.mask_calls), 2)
        self.assertIn("Private guidance", self.provider.mask_calls[0][1])
        self.assertEqual(len(logs.output), 1)
        self.assertRegex(logs.output[0], r"verdict=disagree agreements=0\.\d{4},0\.\d{4} .*calls=2 .*input_tokens=2")
        self.assertNotIn("Private guidance", logs.output[0])
        # Global limit counts them; the user's own session allowance does not.
        self.assertEqual(self.service.total_calls, 3)
        self.assertEqual(next(iter(self.service.sessions.values())).calls, 1)

    async def test_provider_failure_and_reserved_budget_are_recorded_only(self):
        await self.start(max_total_calls=4)
        self.provider.masks = [RoiError("rate_limited", 502)]
        with self.assertLogs(self.LOGGER, "WARNING") as logs:
            await self.outline()
            await self.settle()
        self.assertIn("verdict=failed", logs.output[0])
        self.assertIn("detail=rate_limited", logs.output[0])
        self.assertFalse(self.service.reserve_background_call())
        self.assertEqual(self.service.total_calls, 2)

    async def test_deleted_page_and_busy_checks_send_nothing_more(self):
        await self.start()
        self.provider.mask_release.clear()
        self.provider.masks = [b"unusable", b"unusable"]
        with self.assertLogs(self.LOGGER, "WARNING") as logs:
            await self.outline()
            while not self.provider.mask_calls:
                await asyncio.sleep(.01)
            self.service.sessions[next(iter(self.service.sessions))].pages["page"].outline_cache.clear()
            await self.outline("second")
            self.assertEqual((await self.client.delete(PREFIX + "/pages/page")).status_code, 204)
            self.provider.mask_release.set()
            await self.settle()
        self.assertEqual(len(self.provider.mask_calls), 1)
        self.assertIn("verdict=skipped", logs.output[0])
        self.assertIn("detail=busy", logs.output[0])
        self.assertIn("detail=page_not_found", logs.output[1])

    async def test_shutdown_cancels_a_running_check(self):
        await self.start()
        self.provider.mask_release.clear()
        await self.outline()
        await asyncio.wait_for(self.service.close(), 5)
        self.assertEqual(self.service.tasks, set())


if __name__ == "__main__":
    unittest.main()
