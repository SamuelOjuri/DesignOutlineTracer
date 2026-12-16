"""Script a complete model exchange against real geometry and synthetic local linework."""
from hashlib import sha256
from io import BytesIO
import json
import unittest

from PIL import Image

from backend.app.gemini import ProviderResult
from backend.app.outline_review_models import OutlineReviewContinue
from backend.app.outline_review_service import OutlineReviewRunState
from test_images import image_bytes
from test_outline_review_splice import proposal, ring, strokes
from test_outline_review_tools import FLAT, SCOPE, SIZE, STEP, messages


def run_state(points=STEP, *, allowance=2, size=SIZE, ambiguous_edge=None, recorder=None):
    start, base = messages(proposal(points))
    if ambiguous_edge is not None:
        base.proposals[0].edges[ambiguous_edge].ambiguous = True
    start.outline.boundary_notes = "Exclude the adjoining lower roof."
    return OutlineReviewRunState(start, base, image_bytes(size), image_bytes((80, 80)),
                                 expires_at_ms=100000, max_calls=allowance, max_response_bytes=256 * 1024,
                                 recorder=recorder)


def reply(**turn):
    return ProviderResult(json.dumps({**SCOPE, **turn}))


def finish(view, decision, **extra):
    route = next((p for p in view["paths"] if p["candidate_id"] == extra.get("candidate_id")), view["paths"][0])
    return reply(operation="finish_review", decisions=[dict(
        issue_id=view["section_id"], decision=decision, reason_code="check_face",
        explanation="Check the line where the two faces meet.", evidence_ids=list(route["required_evidence_ids"]), **extra,
    )])


def inspect(view, *, detail="high", context_px=40):
    return dict(operation="inspect_section", proposal_id=view["proposal_id"],
                section_id=view["section_id"], context_px=context_px, detail=detail)


def continuation(pending, ink=None, status="complete"):
    tile, = pending.tiles
    sid = tile.tile_id
    parts = {}
    if ink is None:
        item = dict(status="unavailable", tile_id=sid, reason="file_unavailable")
    else:
        box = tile.source_bounds
        w, h = box.right - box.left, box.bottom - box.top
        scale = tile.max_side_px / max(w, h)
        width, height = max(1, round(w * scale)), max(1, round(h * scale))
        sx, sy = width / w, height / h
        png = parts[sid] = image_bytes((width, height))
        item = dict(status="available", tile_id=sid, source_bounds=box, width=width, height=height,
                    source_to_tile=(sx, 0, 0, sy, -box.left*sx, -box.top*sy),
                    tile_to_source=(1/sx, 0, 0, 1/sy, box.left, box.top), png_bytes=len(png),
                    png_sha256=sha256(png).hexdigest(), vector_status=status, strokes=ink)
    payload = OutlineReviewContinue(
        schema_version=pending.schema_version, request_id=f"step{pending.step}", identity=pending.identity,
        continuation_id=pending.continuation_id, step=pending.step, evidence=[item])
    return payload.request_id, payload, parts


class ReviewControllerTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, state):
        return await state.advance("review", None, {}, self.fail)

    async def test_first_source_corner_requests_native_ink_for_both_arms(self):
        for available in (True, False):
            records = []
            state = run_state(recorder=records.append)
            pending = await self.start(state)
            ink = strokes(STEP + STEP[:1])

            async def provider(observation, images, *, final_only):
                roof, = observation["proposals"]
                corner = roof["corner_ids"][0]
                if not final_only:
                    return reply(actions=[inspect(dict(roof, section_id=corner), detail="source", context_px=40)])
                initial, zoom = observation["views"]
                self.assertEqual(zoom["focus_id"], corner)
                self.assertEqual(zoom["source_bounds"], (60., 60., 140., 140.))
                self.assertEqual(zoom["image_source"], "source_page")
                if available:
                    self.assertEqual((zoom["tile_status"], zoom["quality"]), ("complete", "vector"))
                    self.assertIsNone(zoom["paths"][0]["rejection"])
                else:
                    self.assertEqual(zoom["paths"][0]["rejection"], "incomplete_coverage")
                return finish(initial, "defer")

            second = await state.advance(*continuation(pending, ink), provider)
            self.assertEqual(second.step, 2)
            tile, = second.tiles
            self.assertEqual((tile.source_bounds.right, tile.source_bounds.bottom), (340, 340))
            self.assertLessEqual(tile.max_side_px, 1024)
            result = await state.advance(*continuation(second, ink if available else None), provider)
            self.assertEqual((result.run.provider_attempts, result.run.additional_views), (2, 1))
            _, zoom = [event for event in records if event["event"] == "view"]
            self.assertEqual(zoom["coverage_complete"], available)

    async def test_model_requests_new_tile_and_selects_new_route_from_second_observation(self):
        state = run_state()
        pending = await self.start(state)
        self.assertEqual(pending.status, "needs_evidence")
        seen = []

        async def provider(observation, images, *, final_only):
            json.dumps(observation, allow_nan=False)
            self.assertEqual(observation["boundary_notes"], state.start.outline.boundary_notes)
            view, = observation["views"]
            self.assertEqual(view["section_id"], observation["issues"][0]["issue_id"])
            self.assertEqual(view["tile_status"], "complete" if final_only else "raster_only")
            pristine, = [png for name, png in images if name.endswith("pristine")]
            labelled, = [png for name, png in images if name.endswith("labelled")]
            self.assertEqual(pristine, parts[view["section_id"]])
            with Image.open(BytesIO(pristine)) as clean, Image.open(BytesIO(labelled)) as overlay:
                self.assertEqual(clean.size, overlay.size)
                self.assertNotEqual(clean.tobytes(), overlay.tobytes())
                self.assertEqual(max(clean.size), pending.tiles[0].max_side_px)
            seen.append(view)
            if not final_only:
                self.assertEqual(len(view["paths"]), 1)
                a, b = view["anchor_ids"]
                return reply(actions=[
                    dict(operation="compare_paths", section_id=view["section_id"],
                         start_anchor_id=a, end_anchor_id=b),
                    dict(operation="find_snap_targets", section_id=view["section_id"], kinds=["endpoint"]),
                    inspect(view),
                ])
            comparison, targets, inspection = observation["tool_results"]
            self.assertEqual(comparison["paths"], view["paths"])
            self.assertEqual(inspection["view_id"], view["view_id"])
            self.assertTrue(targets["targets"])
            original, alternative = view["paths"]
            self.assertEqual(original["turns"] - alternative["turns"], 4)
            self.assertIsNone(alternative["rejection"])
            return finish(view, "select", candidate_id=alternative["candidate_id"])

        first = continuation(pending, [], "raster_only")
        parts = first[2]
        pending = await state.advance(*first, provider)
        self.assertEqual(pending.step, 2)
        self.assertEqual(pending.tiles[0].max_side_px, 1536)
        second = continuation(pending, strokes(FLAT + FLAT[:1]))
        parts = second[2]
        result = await state.advance(*second, provider)
        self.assertNotEqual(seen[0]["view_id"], seen[1]["view_id"])
        self.assertEqual(result.status, "revised")
        self.assertEqual(ring(result.proposals[0]), FLAT)
        self.assertEqual(ring(state.base.proposals[0]), STEP)
        self.assertEqual(result.proposals[0].area_vs_fitted.added_px2, 440.)
        self.assertEqual((result.run.provider_attempts, result.run.tool_actions), (2, 3))
        self.assertEqual((result.run.initial_views, result.run.additional_views), (1, 1))

    async def test_script_cannot_remove_drawn_return_by_id_or_point_chain(self):
        for preview in (False, True):
            with self.subTest(preview=preview):
                state = run_state()
                pending = await self.start(state)

                async def provider(observation, images, *, final_only):
                    view, = observation["views"]
                    if preview and not final_only:
                        points = {tuple(t["point"]): t["point_id"] for t in view["targets"]}
                        a, b = view["anchor_ids"]
                        chain = [a, points[FLAT[1]], points[FLAT[2]], b]
                        return reply(actions=[dict(operation="preview_polyline", route=dict(
                            section_id=view["section_id"], point_ids=chain))])
                    option = observation["tool_results"][0]["path"] if preview else view["paths"][1]
                    self.assertEqual(option["rejection"], "supported_return")
                    return finish(view, "select", candidate_id=option["candidate_id"])

                ink = strokes(STEP + STEP[:1], FLAT[1:3])
                result = await state.advance(*continuation(pending, ink), provider)
                self.assertEqual((result.status, result.reason_code), ("inconclusive", "supported_return"))
                self.assertEqual(result.issues[0].decision, "defer")
                self.assertFalse(result.proposals)
                self.assertEqual(ring(state.base.proposals[0]), STEP)

    async def test_complete_closeup_cannot_certify_a_truncated_parent(self):
        records = []
        state = run_state(recorder=records.append)
        pending = await self.start(state)
        ink = strokes(FLAT[1:3])

        async def provider(observation, images, *, final_only):
            view, = observation["views"]
            if not final_only:
                corner = observation["proposals"][0]["corner_ids"][2]
                return reply(actions=[inspect(dict(view, section_id=corner), context_px=10)])
            self.assertEqual(view["tile_status"], "complete")
            original, = view["paths"]
            self.assertEqual(original["rejection"], "incomplete_coverage")
            return finish(view, "keep")

        zoom = await state.advance(*continuation(pending, ink, "truncated"), provider)
        result = await state.advance(*continuation(zoom, ink), provider)
        self.assertEqual(result.reason_code, "incomplete_coverage")
        first, second = [event for event in records if event["event"] == "view"]
        self.assertEqual((first["received_strokes"], first["local_strokes"]), (1, 0))
        self.assertEqual((second["received_strokes"], second["local_strokes"]), (1, 1))
        self.assertFalse(second["coverage_complete"])
        self.assertEqual(second["issue_id"], first["issue_id"])

    async def test_preview_is_local_and_receives_a_final_only_turn(self):
        state = run_state()
        pending = await self.start(state)

        async def provider(observation, images, *, final_only):
            view, = observation["views"]
            route = view["paths"][1]
            if not final_only:
                return reply(actions=[dict(operation="preview_polyline",
                                           route=dict(candidate_id=route["candidate_id"]))])
            preview, = observation["tool_results"]
            self.assertEqual(preview["path"], route)
            png, = [part for name, part in images if route["candidate_id"] in name]
            with Image.open(BytesIO(png)) as enlarged:
                self.assertGreater(max(enlarged.size), pending.tiles[0].max_side_px)
            return finish(view, "select", candidate_id=route["candidate_id"])

        result = await state.advance(*continuation(pending, strokes(FLAT + FLAT[:1])), provider)
        self.assertEqual((result.status, result.run.tool_actions), ("revised", 1))

    async def test_large_initial_window_uses_native_strokes_but_sharper_page_pixels(self):
        points = tuple((6*x, y) for x, y in STEP)
        state = run_state(points, allowance=1, size=(3000, 500))
        pending = await self.start(state)
        tile, = pending.tiles

        async def provider(observation, images, *, final_only):
            view, = observation["views"]
            self.assertEqual(view["image_source"], "source_page")
            self.assertEqual(view["tile_status"], "complete")
            self.assertTrue(view["targets"])
            pristine, = [png for name, png in images if name.endswith("pristine")]
            with Image.open(BytesIO(pristine)) as clean:
                self.assertGreater(clean.width, tile.max_side_px)
                self.assertEqual(clean.width, round(tile.source_bounds.right - tile.source_bounds.left))
            return finish(view, "keep")

        result = await state.advance(*continuation(pending, strokes(points + points[:1])), provider)
        self.assertEqual(result.status, "unchanged")

    async def test_local_edge_choice_cannot_modify_an_omitted_grouped_issue(self):
        state = run_state(FLAT, ambiguous_edge=1)
        pending = await self.start(state)

        async def provider(observation, images, *, final_only):
            proposal_menu, = observation["proposals"]
            side = proposal_menu["edge_ids"][1]
            if not final_only:
                return reply(actions=[inspect(dict(proposal_id="roof", section_id=side), detail="source")])
            edge, = observation["views"]
            self.assertEqual(edge["focus_id"], side)
            self.assertEqual(edge["section_id"], proposal_menu["edge_owners"][1])
            route = next(p for p in edge["paths"] if not p["original"] and p["rejection"] is None)
            return finish(dict(edge, section_id=side), "select", candidate_id=route["candidate_id"])

        ink = strokes(STEP + STEP[:1])
        result = await state.advance(*continuation(pending, ink), provider)
        self.assertEqual(result.reason_code, "unknown_review_issue")
        self.assertEqual(result.status, "inconclusive")
        self.assertTrue(result.omitted_sections)
        self.assertFalse(result.proposals)

    async def test_original_raster_fallback_keep_and_defer(self):
        for decision in ("keep", "defer"):
            state = run_state(allowance=1)
            pending = await self.start(state)

            async def provider(observation, images, *, final_only):
                self.assertTrue(final_only)
                view, = observation["views"]
                self.assertEqual(view["quality"], "raster_only")
                self.assertEqual(view["tile_status"], "file_unavailable")
                self.assertEqual(view["targets"], [])
                self.assertTrue(any("pristine" in name for name, png in images if png))
                return finish(view, decision)

            result = await state.advance(*continuation(pending), provider)
            self.assertEqual(result.status, "inconclusive")
            self.assertEqual(result.issues[0].decision, "defer")
            self.assertFalse(result.proposals)

    async def test_long_deferral_is_recorded_separately_from_validation_fallback(self):
        for decision, expected in (("defer", "unresolved_sections"), ("keep", "invalid_review_action")):
            records = []
            state = run_state(allowance=1, recorder=records.append)
            pending = await self.start(state)

            async def provider(observation, images, *, final_only):
                view, = observation["views"]
                joins = [j["evidence_id"] for j in view["paths"][0]["boundary"]["joins"]]
                return reply(operation="finish_review", decisions=[dict(
                    issue_id=view["section_id"], decision=decision, reason_code="check_face",
                    evidence_ids=joins, explanation="x" * 535)])

            result = await state.advance(*continuation(pending, strokes(STEP + STEP[:1])), provider)
            self.assertEqual(result.reason_code, expected)
            self.assertEqual(result.issues[0].decision, "defer")
            self.assertEqual(records[-1]["submitted"], decision == "defer")
            self.assertFalse(result.proposals)

    async def test_clean_skip_and_exhausted_allowance_do_not_request_views(self):
        clean = await self.start(run_state(FLAT))
        self.assertEqual((clean.status, clean.reason_code), ("unchanged", "no_detected_risks"))
        exhausted = await self.start(run_state(allowance=0))
        self.assertEqual((exhausted.status, exhausted.reason_code), ("inconclusive", "call_budget_exceeded"))
        self.assertTrue(exhausted.omitted_sections)
        self.assertEqual(exhausted.run.provider_attempts, 0)

    async def test_repeated_window_fabricated_id_invalid_action_and_final_only_tool_use(self):
        for case in ("repeat", "unknown", "coordinates", "last_turn", "stale"):
            with self.subTest(case=case):
                state = run_state(allowance=1 if case == "last_turn" else 2)
                pending = await self.start(state)

                async def provider(observation, images, *, final_only):
                    view, = observation["views"]
                    if case == "repeat":
                        return reply(actions=[inspect(view, context_px=24, detail="source")])
                    if case == "unknown":
                        return reply(actions=[dict(inspect(view), section_id="invented")])
                    if case == "coordinates":
                        return reply(actions=[dict(inspect(view), x=2)])
                    return reply(actions=[inspect(view)], draft_revision=int(case == "stale"))

                result = await state.advance(*continuation(pending), provider)
                self.assertEqual((result.status, result.reason_code), ("inconclusive", "invalid_review_action"))
                self.assertEqual((result.run.provider_attempts, result.issues[0].decision), (1, "defer"))
                self.assertFalse(result.proposals)

    async def test_truncated_graph_and_inconsistent_overlapping_strokes(self):
        state = run_state()
        pending = await self.start(state)
        ink = strokes(STEP + STEP[:1], FLAT[1:3])

        async def provider(observation, images, *, final_only):
            view, = observation["views"]
            self.assertTrue(view["truncated"])
            self.assertEqual(len(view["paths"]), 1)
            return reply(actions=[inspect(view)])

        next_step = await state.advance(*continuation(pending, ink, "truncated"), provider)
        other = strokes(STEP + STEP[:1], FLAT[1:3])
        other[0].start_clipped = True
        result = await state.advance(*continuation(next_step, other), self.fail)
        self.assertEqual(result.reason_code, "invalid_review_evidence")
        self.assertEqual(result.run.provider_attempts, 1)

    async def test_reject_strokes_outside_the_requested_tile_before_dispatch(self):
        state = run_state()
        pending = await self.start(state)
        ink = strokes(((0, 0), (20, 50)))
        result = await state.advance(*continuation(pending, ink), self.fail)
        self.assertEqual(result.reason_code, "invalid_review_evidence")
        self.assertEqual(result.run.provider_attempts, 0)
