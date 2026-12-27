"""Offline HTTP, operation ledger and durability tests for the review controller."""
import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from shapely.geometry import LineString, box

from backend.app.config import Settings
from backend.app.errors import RoiError
from backend.app.gemini import ProviderResult
from backend.app.main import PREFIX, create_app
from test_api import FakeProvider, TOKEN
from test_images import image_bytes
from test_outline_review_splice import strokes
from test_outline_review_tools import FLAT, STEP
from test_remote_service import DeferredStore


PAGE = PREFIX + "/pages/page"
REVIEWS = PAGE + "/outline-reviews"
OTHER = {"Authorization": "Bearer " + "b" * 64}


class Reviewer(FakeProvider):
    def __init__(self):
        super().__init__()
        self.turns = []
        self.actions = []
        self.reviewing = asyncio.Event()
        self.done = asyncio.Event()
        self.done.set()

    async def generate_outline_review(self, observation, images, *, final_only):
        self.turns.append((observation, final_only))
        self.reviewing.set()
        await self.done.wait()
        view = observation["views"][0]
        scope = dict(review_id=observation["review_id"], draft_revision=observation["draft_revision"])
        action = self.actions.pop(0) if self.actions else "keep"
        if isinstance(action, Exception):
            raise action
        if action == "inspect":
            reply = dict(**scope, actions=[
                dict(operation="inspect_section", proposal_id=view["proposal_id"],
                     section_id=view["section_id"], context_px=37, detail="high"),
                dict(operation="compare_paths", section_id=view["section_id"],
                     start_anchor_id=view["anchor_ids"][0], end_anchor_id=view["anchor_ids"][1]),
            ])
        elif action == "invalid":
            reply = dict(**scope, actions=[dict(operation="edit", x=123, y=456)])
        else:
            decision = dict(issue_id=view["section_id"], decision=action, reason_code="visible_face",
                            explanation="Checked the face at both corners.",
                            evidence_ids=list(view["paths"][0]["required_evidence_ids"]))
            if action == "select":
                choice = next(p for p in view["paths"] if not p["original"] and not p["rejection"])
                decision.update(candidate_id=choice["candidate_id"], evidence_ids=list(choice["required_evidence_ids"]))
            reply = dict(**scope, operation="finish_review", decisions=[decision])
        return ProviderResult(json.dumps(reply))


def evidence(pending, request_id="resume", *, alternate=False, unavailable=False):
    """Use the issued bounds, including any endpoints beyond the requested rectangle."""
    meta = {key: pending[key] for key in ("schema_version", "identity", "step", "continuation_id")}
    meta.update(request_id=request_id, evidence=[])
    pngs = {}
    for tile in pending["tiles"]:
        tid = tile["tile_id"]
        if unavailable:
            meta["evidence"].append(dict(tile_id=tid, status="unavailable", reason="file_unavailable"))
            continue
        bounds = tile["source_bounds"]
        x, y, r, b = (bounds[k] for k in ("left", "top", "right", "bottom"))
        scale = tile["max_side_px"] / max(r-x, b-y)
        width, height = round((r-x)*scale), round((b-y)*scale)
        sx, sy = width/(r-x), height/(b-y)
        ring = FLAT if alternate else STEP
        ink = strokes(ring + ring[:1])
        local = [s.model_dump() for s in ink if LineString([(s.start.x, s.start.y), (s.end.x, s.end.y)])
                 .intersects(box(x, y, r, b))]
        png = pngs[tid] = image_bytes((width, height))
        meta["evidence"].append(dict(
            status="available", tile_id=tid, source_bounds=bounds, width=width, height=height,
            source_to_tile=[sx, 0, 0, sy, -x*sx, -y*sy], tile_to_source=[1/sx, 0, 0, 1/sy, x, y],
            png_sha256=sha256(png).hexdigest(), png_bytes=len(png), vector_status="complete", strokes=local,
        ))
    return meta, pngs


class OutlineReviewApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 100.
        self.settings = Settings(outline_review_enabled=True, cache_ttl_seconds=1)
        self.image = image_bytes((500, 500))
        self.context = dict(document_id="document", file_name="private.pdf", page_id="page", page_index=0,
                            source_image_hash=sha256(self.image).hexdigest(), source_width=500, source_height=500,
                            render_scale=2, render_rotation=0, render_version="pdfjs-test", pdf_view_box=[0, 0, 250, 250])
        self.open()

    def open(self):
        self.provider = Reviewer()
        app = create_app(self.settings, self.provider, lambda: self.now)
        self.service = app.state.roi_service
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 8080)),
                                        base_url="http://127.0.0.1", headers=TOKEN)

    async def asyncTearDown(self):
        self.provider.done.set()
        await self.client.aclose()
        await self.service.close()

    async def restart(self, **settings):
        await self.client.aclose()
        await self.service.close()
        self.settings = self.settings.model_copy(update=settings)
        self.open()

    async def upload(self, headers=None):
        response = await self.client.post(PREFIX + "/pages", data={"context": json.dumps(self.context)},
                                          files={"image": ("plan.png", self.image, "image/png")}, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["upload_id"]

    async def generate(self, points=STEP, *, construction=None):
        upload = await self.upload()
        self.provider.result = ProviderResult(json.dumps({
            "polygons": [{"points": [dict(x=2*x, y=2*y) for x, y in points]}] if points else [],
            "roi_too_tight": not points,
        }))
        outline = dict(schema_version="outline-1", request_id="base", page_id="page",
                       source_image_hash=self.context["source_image_hash"], roi_revision=1, geometry_revision=2,
                       roi=dict(id="roof", revision=1, box_2d=[0, 0, 1000, 1000]),
                       boundary_policy="inner_parapet", boundary_notes="Private boundary guidance",
                       vector_segments=[s.model_dump(include={"start", "end"}) for s in strokes(points + points[:1])])
        if construction:
            outline["construction"] = construction
        response = await self.client.post(PAGE + "/outlines", json=outline)
        self.assertEqual(response.status_code, 200, response.text)
        self.base = response.json()
        self.start = dict(schema_version="outline-review-1", request_id="review", upload_id=upload, outline=outline)

    def assert_ok(self, response, status):
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    async def pause(self, name="review"):
        return self.assert_ok(await self.client.post(REVIEWS, json=dict(self.start, request_id=name)), "needs_evidence")

    async def resume(self, meta, pngs, headers=None):
        files = {"metadata": (None, json.dumps(meta)), **{tid: (tid+".png", png, "image/png") for tid, png in pngs.items()}}
        return await self.client.post(f"{REVIEWS}/{meta['identity']['review_id']}/continue", files=files, headers=headers)

    async def test_manual_review_is_bound_to_the_v9_input(self):
        await self.restart(outline_v9_enabled=True)
        await self.generate(construction=dict(version="v9", labels=[], strokes=[]))
        self.assertEqual(self.base["run"]["algorithm_version"], "source-supported-outline-v9")
        self.assertEqual(self.service.total_calls, 1)
        self.start.update(schema_version="outline-review-2")
        changed = dict(self.start, outline={k: v for k, v in self.start["outline"].items() if k != "construction"})
        self.assertEqual((await self.client.post(REVIEWS, json=changed)).status_code, 409)
        pending = await self.pause()
        self.assertEqual(pending["identity"]["base_request_id"], "base")
        self.assertEqual(self.service.total_calls, 1)

    async def test_calibration_is_bound_to_both_start_and_resume(self):
        await self.generate()
        calibration = dict(page_id="page", source_image_hash=self.context["source_image_hash"], roi_revision=1,
                           roi_id="roof", roi_annotation_revision=1, unit="mm", distance=200, tolerance_mm=5,
                           confirmed_single_scale=True, start=dict(x=100, y=100), end=dict(x=600, y=100))
        self.start.update(schema_version="outline-review-2", calibration=calibration)
        self.assertEqual((await self.client.post(REVIEWS, json=self.start)).status_code, 422)
        calibration["end"]["x"] = 120
        pending = await self.pause()
        self.assertEqual(pending["schema_version"], "outline-review-2")
        self.assertIn("calibration_hash", pending["identity"])
        calibration["distance"] = 300
        self.assertEqual((await self.client.post(REVIEWS, json=self.start)).status_code, 409)
        meta, pngs = evidence(pending)
        stale = dict(meta, identity=dict(meta["identity"], calibration_hash="c"*64))
        self.assertEqual((await self.resume(stale, pngs)).status_code, 409)
        self.assertFalse(self.provider.turns)
        response = await self.resume(meta, pngs)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["identity"], pending["identity"])
        self.assertEqual(response.json()["schema_version"], pending["schema_version"])

    async def test_tool_chosen_window_changes_turn_count_and_only_the_reviewed_proposal(self):
        await self.generate()
        self.assertEqual(self.base["status"], "complete")
        self.now += 2  # original outlives the short cache
        self.provider.actions = ["inspect", "select"]
        first = await self.pause()
        self.assertEqual(self.service.active_calls, 0)
        self.assertEqual(self.service.total_calls, 1)
        self.assertEqual(await self.pause(), first)
        body = evidence(first, unavailable=True)
        second = self.assert_ok(await self.resume(*body), "needs_evidence")
        self.assertEqual(second["step"], 2)
        self.assertEqual(second["expires_at_ms"], first["expires_at_ms"])
        self.assertNotEqual(second["continuation_id"], first["continuation_id"])
        self.assertGreater(second["tiles"][0]["max_side_px"], first["tiles"][0]["max_side_px"])
        self.assertEqual(self.service.active_calls, 0)
        self.assertEqual(self.assert_ok(await self.resume(*body), "needs_evidence"), second)
        result = self.assert_ok(await self.resume(*evidence(second, "finish", alternate=True)), "revised")
        self.assertEqual([last for _, last in self.provider.turns], [False, True])
        self.assertEqual([len(obs["views"][0]["paths"]) for obs, _ in self.provider.turns], [1, 2])
        self.assertEqual(result["run"]["provider_attempts"], 2)
        self.assertEqual(result["run"]["tool_actions"], 2)
        self.assertEqual(result["run"]["additional_views"], 1)
        self.assertEqual(len(result["proposals"][0]["points"]), 4)
        self.assertEqual(result["proposals"][0]["area_vs_fitted"]["added_px2"], 440)
        self.assertEqual(len(self.base["proposals"][0]["points"]), 8)
        self.assertEqual((await self.client.post(PAGE + "/outlines", json=self.start["outline"])).json(), self.base)
        self.assertEqual(self.service.total_calls, 3)
        self.assertEqual(next(iter(self.service.sessions.values())).pages["page"].follow_ups, 0)

    async def test_flags_exact_original_ownership_and_reupload(self):
        await self.generate()
        self.service.settings = self.settings.model_copy(update={"outline_review_enabled": False})
        self.assertEqual((await self.client.post(REVIEWS, json=self.start)).status_code, 404)
        self.service.settings = self.settings
        await self.upload(OTHER)
        self.assertEqual((await self.client.post(REVIEWS, json=self.start, headers=OTHER)).status_code, 409)
        for change in [dict(boundary_notes="Different"), dict(vector_segments=[]), dict(geometry_revision=3),
                       dict(boundary_policy="roof_deck"), dict(roi=dict(id="roof", revision=1, box_2d=[1, 0, 999, 999]))]:
            invalid = dict(self.start, outline=self.start["outline"] | change)
            self.assertEqual((await self.client.post(REVIEWS, json=invalid)).status_code, 409)
        paused = await self.pause()
        self.assertEqual((await self.resume(*evidence(paused), headers=OTHER)).status_code, 409)
        await self.client.delete(PAGE)
        await self.upload()
        self.assertEqual((await self.client.post(REVIEWS, json=self.start)).status_code, 409)
        self.assertEqual((await self.resume(*evidence(paused))).status_code, 409)
        self.assertFalse(self.provider.turns)

    async def test_no_outline_cannot_start(self):
        await self.generate(())
        self.assertEqual((await self.client.post(REVIEWS, json=self.start)).status_code, 409)
        self.assertFalse(self.provider.turns)

    async def test_clean_skip_and_unavailable_evidence_with_distinct_run_ids(self):
        await self.generate(FLAT)
        result = self.assert_ok(await self.client.post(REVIEWS, json=self.start), "unchanged")
        self.assertEqual(result["reason_code"], "no_detected_risks")
        self.assertFalse(self.provider.turns)
        await self.client.delete(PAGE)
        await self.restart()
        await self.generate()
        for action in ("keep", "defer", "invalid"):
            self.provider.actions = [action]
            meta, parts = evidence(await self.pause(action), "reply-" + action, unavailable=True)
            result = self.assert_ok(await self.resume(meta, parts), "inconclusive")
            self.assertFalse(result["proposals"])
            self.assertEqual(result["run"]["provider_attempts"], 1)
        self.assertEqual(len(self.provider.turns), 3)

    async def test_image_and_step_rejection_before_consuming_token(self):
        await self.generate()
        meta, pngs = evidence(await self.pause())
        tile = meta["evidence"][0]
        tid, = pngs
        for changed in [dict(meta, step=2), dict(meta, continuation_id="unknown"),
                        dict(meta, identity=dict(meta["identity"], roi_revision=3))]:
            self.assertEqual((await self.resume(changed, pngs)).status_code, 409)
        self.assertEqual((await self.resume(meta, {tid: pngs[tid]+b"x"})).status_code, 422)
        for data in [b"not an image", image_bytes((1, 1)), image_bytes((tile["width"], tile["height"]), "JPEG"),
                     pngs[tid][:50]]:
            bad = deepcopy(meta)
            bad["evidence"][0].update(png_bytes=len(data), png_sha256=sha256(data).hexdigest())
            self.assertEqual((await self.resume(bad, {tid: data})).status_code, 422)
        self.assertFalse(self.provider.turns)
        self.assert_ok(await self.resume(meta, pngs), "unchanged")

    async def test_concurrent_replay_joins_only_identical_multipart(self):
        await self.generate()
        pending = await self.pause()
        meta, parts = evidence(pending)
        self.provider.done.clear()
        first = asyncio.create_task(self.resume(meta, parts))
        await asyncio.wait_for(self.provider.reviewing.wait(), 5)
        duplicate = asyncio.create_task(self.resume(meta, parts))
        self.assertEqual(await self.pause(), pending)
        self.assertEqual((await self.resume(dict(meta, request_id="competitor"), parts)).status_code, 409)
        tid, = parts
        self.assertEqual((await self.resume(meta, {tid: parts[tid]+b"x"})).status_code, 409)
        self.assertEqual((await self.resume(dict(meta, continuation_id="other"), parts)).status_code, 409)
        self.provider.done.set()
        a, b = await asyncio.gather(first, duplicate)
        self.assertEqual(self.assert_ok(a, "unchanged"), b.json())
        self.assertEqual((await self.resume(meta, parts)).json(), a.json())
        self.assertEqual(len(self.provider.turns), 1)

    async def test_cancel_paused_and_inflight_releases_state_but_keeps_base(self):
        await self.generate()
        paused = await self.pause()
        self.assertEqual((await self.client.delete(REVIEWS + "/review")).status_code, 204)
        self.assertEqual((await self.resume(*evidence(paused))).status_code, 409)
        active = await self.pause("active")
        self.provider.done.clear()
        task = asyncio.create_task(self.resume(*evidence(active)))
        await asyncio.wait_for(self.provider.reviewing.wait(), 5)
        self.assertEqual((await self.client.delete(REVIEWS + "/active")).status_code, 204)
        self.assertEqual((await task).status_code, 409)
        self.assertEqual((await self.resume(*evidence(active))).status_code, 409)
        self.assertEqual(self.service.total_calls, 2)
        self.assertFalse(self.service.reviews._runs)
        self.assertEqual((await self.client.post(PAGE + "/outlines", json=self.start["outline"])).json(), self.base)

    async def test_expired_browser_wait_keeps_unresolved_original(self):
        await self.generate()
        paused = await self.pause()
        self.now += 91
        result = self.assert_ok(await self.resume(*evidence(paused)), "inconclusive")
        self.assertEqual(result["reason_code"], "review_expired")
        self.assertTrue(result["issues"])
        self.assertFalse(result["proposals"] or self.service.reviews._runs or self.provider.turns)
        self.assertEqual((await self.resume(*evidence(paused, "late"))).status_code, 409)
        replay = self.assert_ok(await self.client.post(REVIEWS, json=self.start), "inconclusive")
        self.assertEqual(replay["reason_code"], "review_expired")

    async def test_expiry_before_publication_discards_a_valid_selection(self):
        await self.generate()
        body = evidence(await self.pause(), alternate=True)
        self.provider.actions = ["select"]
        self.provider.done.clear()
        request = asyncio.create_task(self.resume(*body))
        await asyncio.wait_for(self.provider.reviewing.wait(), 5)
        self.now += 91
        self.provider.done.set()
        result = self.assert_ok(await request, "inconclusive")
        self.assertEqual(result["reason_code"], "review_expired")
        self.assertEqual(result["run"]["provider_attempts"], 1)
        self.assertFalse(result["proposals"])

    async def test_page_deletion_invalidates_pending_and_inflight_reviews(self):
        await self.generate()
        paused = await self.pause()
        body = evidence(await self.pause("other"))
        self.provider.done.clear()
        request = asyncio.create_task(self.resume(*body))
        await asyncio.wait_for(self.provider.reviewing.wait(), 5)
        await self.client.delete(PAGE)
        self.assertEqual((await request).status_code, 404)
        self.assertEqual((await self.resume(*evidence(paused, "late"))).status_code, 404)
        self.assertFalse(self.service.reviews._runs)
        snapshot, images = self.service.state_snapshot()
        self.assertFalse(images)
        self.assertNotIn("boundary_notes_hash", json.dumps(snapshot))

    async def test_paused_runs_are_bounded_independently_of_execution_and_provider_slots(self):
        await self.restart(max_concurrent_requests=1, max_provider_calls=1, max_pending_outline_reviews=2)
        await self.generate()
        await self.pause()
        await self.pause("second")
        self.assertFalse(self.service.provider_slots.locked())
        self.assertEqual(self.service.active_calls, 0)
        self.assertEqual((await self.client.post(REVIEWS, json=dict(self.start, request_id="third"))).status_code, 429)
        self.now += 91
        await self.pause("third")
        self.assertEqual(len(self.service.reviews._runs), 1)

    async def test_only_identical_start_joins_and_delete_can_stop_the_first_step(self):
        await self.generate()
        entered = asyncio.Event()

        async def wait_for_cancel(*args, **kwargs):
            entered.set()
            await asyncio.Event().wait()

        with patch("backend.app.outline_review_service.OutlineReviewRunState.advance", wait_for_cancel):
            first = asyncio.create_task(self.client.post(REVIEWS, json=self.start))
            await asyncio.wait_for(entered.wait(), 5)
            retry = asyncio.create_task(self.client.post(REVIEWS, json=self.start))
            changed = dict(self.start, outline=dict(self.start["outline"], roi_revision=2))
            self.assertEqual((await self.client.post(REVIEWS, json=changed)).status_code, 409)
            self.assertEqual((await self.client.delete(REVIEWS + "/review")).status_code, 204)
            self.assertEqual([r.status_code for r in await asyncio.gather(first, retry)], [409, 409])
        self.assertFalse(self.provider.turns or self.service.reviews._runs)

    async def test_paid_retry_and_session_limits_force_decision_only(self):
        await self.generate()
        self.provider.actions = [RoiError("provider_transport_error", 502, True), "keep"]
        result = self.assert_ok(await self.resume(*evidence(await self.pause())), "unchanged")
        self.assertEqual([final for _, final in self.provider.turns], [False, True])
        self.assertEqual(result["run"]["provider_attempts"], 2)
        self.assertEqual(self.service.total_calls, 3)
        self.service.settings = self.settings.model_copy(update={"max_calls_per_session": 4})
        result = self.assert_ok(await self.resume(*evidence(await self.pause("limited"), "final")), "unchanged")
        self.assertEqual(result["run"]["provider_attempts"], 1)
        self.assertTrue(self.provider.turns[-1][1])
        skip = self.assert_ok(await self.client.post(REVIEWS, json=dict(self.start, request_id="skip")), "inconclusive")
        self.assertEqual(skip["reason_code"], "call_budget_exceeded")
        self.assertEqual(self.service.total_calls, 4)

    async def test_two_base_attempts_leave_one_and_final_turn_cannot_request_tools(self):
        self.provider.errors = [RoiError("provider_transport_error", 502, True)]
        await self.generate()
        self.provider.actions = ["inspect"]
        result = self.assert_ok(await self.resume(*evidence(await self.pause())), "inconclusive")
        self.assertEqual(self.base["run"]["provider_attempts"], 2)
        self.assertEqual(result["run"]["provider_attempts"], 1)
        self.assertTrue(self.provider.turns[0][1])
        self.assertEqual(self.service.total_calls, 3)

    async def test_daily_budget_rechecked_after_renderer_wait_and_before_dispatch(self):
        await self.restart(max_total_calls=2)
        await self.generate()
        first, second = await self.pause(), await self.pause("another")
        self.assert_ok(await self.resume(*evidence(first)), "unchanged")
        self.assertTrue(self.provider.turns[0][1])
        result = self.assert_ok(await self.resume(*evidence(second, "different")), "inconclusive")
        self.assertEqual(result["reason_code"], "call_budget_exceeded")
        self.assertEqual(result["run"]["provider_attempts"], 0)
        self.assertEqual(self.service.total_calls, 2)

    async def test_sqlite_restart_replays_terminal_and_retires_pending_without_calls(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        await self.restart(state_path=str(Path(directory.name) / "review.sqlite3"))
        await self.generate()
        self.provider.actions = ["select"]
        finished = evidence(await self.pause(), alternate=True)
        saved = self.assert_ok(await self.resume(*finished), "revised")
        self.provider.actions = ["inspect"]
        paused = self.assert_ok(await self.resume(*evidence(await self.pause("pending"), "step")), "needs_evidence")
        await self.restart()
        self.assertEqual(self.assert_ok(await self.resume(*finished), "revised"), saved)
        original_start = dict(self.start, request_id="pending")
        replay = self.assert_ok(await self.client.post(REVIEWS, json=original_start), "inconclusive")
        self.assertEqual(replay["reason_code"], "review_interrupted")
        self.assertEqual(replay["request_id"], "pending")
        interrupted = self.assert_ok(await self.resume(*evidence(paused, "end")), "inconclusive")
        self.assertEqual(interrupted["reason_code"], "review_interrupted")
        self.assertEqual(interrupted["run"]["provider_attempts"], 1)
        self.assertEqual(self.service.total_calls, 3)
        self.assertFalse(self.provider.turns)

    async def test_storage_wait_cannot_publish_expired_evidence_request(self):
        store = DeferredStore()
        with patch("backend.app.service.StateStore", return_value=store):
            await self.restart(state_path="unused.sqlite3")
        await self.generate()
        store.entered.clear()
        store.release.clear()
        request = asyncio.create_task(self.client.post(REVIEWS, json=self.start))
        try:
            self.assertTrue(await asyncio.to_thread(store.entered.wait, 3))
            self.now += 91
        finally:
            store.release.set()
        result = self.assert_ok(await request, "inconclusive")
        self.assertEqual(result["reason_code"], "review_expired")
        self.assertFalse(self.service.reviews._runs or self.provider.turns)

    async def test_remote_reservation_precedes_dispatch_and_interrupted_call_is_not_reissued(self):
        store = DeferredStore()
        with patch("backend.app.service.StateStore", return_value=store):
            await self.restart(state_path="unused.sqlite3")
        await self.generate()
        body = evidence(await self.pause())
        self.provider.done.clear()
        task = asyncio.create_task(self.resume(*body))
        await asyncio.wait_for(self.provider.reviewing.wait(), 5)
        snapshot = store.database["payload"]
        self.assertEqual(snapshot["total_calls"], 2)
        self.assertNotIn("Private boundary guidance", json.dumps(snapshot))
        self.assertNotIn("png_sha256", json.dumps(snapshot))
        restored = DeferredStore(deepcopy(store.database))
        with patch("backend.app.service.StateStore", return_value=restored):
            await self.restart()
        await asyncio.gather(task, return_exceptions=True)
        result = self.assert_ok(await self.resume(*body), "inconclusive")
        self.assertEqual(result["reason_code"], "review_interrupted")
        self.assertEqual(result["run"]["provider_attempts"], 1)
        self.assertFalse(self.provider.turns)

    async def test_failed_remote_reservation_never_dispatches_the_provider(self):
        store = DeferredStore()
        with patch("backend.app.service.StateStore", return_value=store):
            await self.restart(state_path="unused.sqlite3")
        await self.generate()
        paused = await self.pause()
        store.failures = 1
        reply = await self.resume(*evidence(paused))
        self.assertEqual(reply.status_code, 503)
        self.assertEqual(reply.json()["error"]["code"], "storage_unavailable")
        self.assertFalse(self.provider.turns)
