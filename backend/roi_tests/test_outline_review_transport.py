"""HTTP boundaries for review requests, independently of provider and geometry work."""
from hashlib import sha256
import json
import unittest
from unittest.mock import AsyncMock

import httpx

from backend.app.config import Settings
from backend.app.main import PREFIX, create_app
from test_api import FakeProvider, TOKEN
from test_outline_review_contracts import VALID, changed, parse


PAGE = PREFIX + "/pages/page-1"
START = PAGE + "/outline-reviews"
REVIEW = START + "/review-1"
CONTINUE = REVIEW + "/continue"
OWNER = sha256(TOKEN["Authorization"][7:].encode()).hexdigest()


def metadata(payload):
    return "metadata", (None, json.dumps(payload))


class OutlineReviewTransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = create_app(Settings(outline_review_enabled=True), FakeProvider())
        service = app.state.roi_service
        self.addAsyncCleanup(service.close)
        self.reviews = service.reviews
        self.reviews.start = AsyncMock(return_value=parse("needs_evidence", VALID["needs_evidence"]))
        self.reviews.resume = AsyncMock(return_value=parse("unchanged", VALID["unchanged"]))
        self.reviews.cancel = AsyncMock(return_value=None)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 8080)),
                                        base_url="http://127.0.0.1", headers=TOKEN)
        self.addAsyncCleanup(self.client.aclose)

    async def test_multipart_forwards_typed_metadata_and_separate_png_by_field_name(self):
        data = b"binary\x00\xff"
        reply = await self.client.post(CONTINUE, files=[
            ("tile-1", ("arbitrary.png", data, "image/png")), metadata(VALID["available"]),
        ])
        self.assertEqual(reply.json(), VALID["unchanged"])
        self.assertEqual(reply.headers["cache-control"], "no-store")
        self.reviews.resume.assert_awaited_once_with(
            OWNER, "page-1", parse("available", VALID["available"]), {"tile-1": data})
        deleted = await self.client.delete(REVIEW)
        self.assertEqual(deleted.status_code, 204)
        self.reviews.cancel.assert_awaited_once_with(OWNER, "page-1", "review-1")

    async def test_rejects_missing_extra_duplicate_or_mistyped_parts_before_service(self):
        meta = metadata(VALID["available"])
        image = "tile-1", ("detail.png", b"pixels", "image/png")
        cases = {
            "no metadata": [image],
            "metadata as file": [("metadata", ("metadata.json", json.dumps(VALID["available"]))), image],
            "duplicate metadata": [meta, meta, image],
            "no PNG": [meta],
            "two PNGs for one tile": [meta, image, image],
            "wrong part ID": [meta, ("other", image[1])],
            "extra part": [meta, image, ("other", image[1])],
            "PNG for unavailable tile": [metadata(VALID["unavailable"]), image],
            "incorrect content type": [meta, ("tile-1", ("detail.png", b"pixels", "image/jpeg"))],
            "invalid bounds": [metadata(changed("available", "evidence.0.source_bounds.right", 12)), image],
            "invalid transform": [metadata(changed("available", "evidence.0.tile_to_source.0", 2)), image],
        }
        for name, files in cases.items():
            with self.subTest(name=name):
                reply = await self.client.post(CONTINUE, files=files)
                self.assertIn(reply.status_code, {400, 422}, reply.text)
        self.assertEqual((await self.client.post(CONTINUE, json=VALID["unavailable"])).status_code, 422)
        self.reviews.resume.assert_not_awaited()

    async def test_path_identity_and_authorization_precede_dispatch(self):
        other_page = START.replace("page-1", "other")
        self.assertEqual((await self.client.post(other_page, json=VALID["start"])).status_code, 409)
        for path in (CONTINUE.replace("page-1", "other"), CONTINUE.replace("review-1", "other")):
            reply = await self.client.post(path, files=[metadata(VALID["unavailable"])])
            self.assertEqual(reply.status_code, 409)
        self.assertEqual((await self.client.delete(START + "/invalid.id")).status_code, 422)
        for path, method in ((START, "POST"), (CONTINUE, "POST"), (REVIEW, "DELETE")):
            reply = await self.client.request(method, path, headers={"Authorization": ""})
            self.assertEqual(reply.status_code, 401)
        self.reviews.start.assert_not_awaited()
        self.reviews.resume.assert_not_awaited()
        self.reviews.cancel.assert_not_awaited()

    async def test_exact_http_limits_include_multipart_envelope_and_streamed_bytes(self):
        # JSON whitespace lets the exact boundary pass validation, even for a
        # continuation whose text field alone exceeds Starlette's default 1 MiB.
        prefix = b'--test\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n'
        suffix = b'\r\n--test--\r\n'
        body = json.dumps(VALID["unavailable"]).encode()
        multipart = prefix + body.ljust(12 * 1024**2 - len(prefix) - len(suffix)) + suffix
        cases = (
            (PAGE + "/outlines", json.dumps(VALID["start"]["outline"]).encode().ljust(512 * 1024),
             "application/json", 404),  # parser reaches service, no page uploaded
            (START, json.dumps(VALID["start"]).encode().ljust(1024**2), "application/json", 200),
            (CONTINUE, multipart, "multipart/form-data; boundary=test", 200),
        )
        for path, data, content_type, expected in cases:
            with self.subTest(path=path):
                headers = {"Content-Type": content_type}
                reply = await self.client.post(path, headers=headers, content=data)
                self.assertEqual(reply.status_code, expected, reply.text)

                async def too_large():
                    yield data
                    yield b" "

                for content in (data + b" ", too_large()):
                    rejected = await self.client.post(path, headers=headers, content=content)
                    self.assertEqual(rejected.status_code, 413)
                    self.assertEqual(rejected.json()["error"]["code"], "request_too_large")
        self.reviews.start.assert_awaited_once_with(OWNER, "page-1", parse("start", VALID["start"]))
        self.reviews.resume.assert_awaited_once_with(
            OWNER, "page-1", parse("unavailable", VALID["unavailable"]), {})
