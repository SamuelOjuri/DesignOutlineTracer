"""Phase 6 interaction, construction, replay and spend checks. No external provider."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from backend.app.config import Settings
from backend.roi_reference.direct_cad.agent import Limits
from backend.roi_reference.direct_cad.benchmark import capture
from backend.roi_reference.direct_cad.conditional import CONDITIONAL_SYSTEM, ConditionalAgent
from backend.roi_reference.direct_cad.metrics import evaluate, summarize
from backend.roi_reference.direct_cad.provider import Budget, Live, Replay, request_hash
from backend.roi_reference_tests.test_direct_cad_dimensions import FINISH, STEPPED, STRAIGHT, drawing, trace
from backend.roi_reference_tests.test_direct_cad_verification import RETURN, RIVAL, ROOF, page


def perimeter(count=4):
    return dict(op="perimeter", faces=list(range(count)), why="Follow the inner upstand through both elbows")


DETAIL = dict(edge=1, bounds=[350, 80, 400, 120], why="Read the layer between the parallel faces")
REQUEST = dict(FINISH, investigate=DETAIL)


def reply(*actions):
    return json.dumps(dict(actions=actions))


class ConditionalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def agent(self, source, **limits):
        return ConditionalAgent(source, "inner_parapet", Limits(**limits), self.folder)

    async def test_ordered_faces_preserve_real_return_and_replay_two_observations(self):
        saved = []

        async def respond(system, state, images):
            self.assertEqual(system, CONDITIONAL_SYSTEM)
            self.assertNotIn("case_id", state)
            self.assertNotIn("reference", state)
            if not saved:
                self.assertEqual(state["stage"], "interpret")
                self.assertEqual([k for k, _ in images], ["sheet", "region"])
                self.assertFalse(state["vertices"])
                self.assertEqual(len(state["walls"]["items"]), 6)
                text = reply(perimeter(6))
            else:
                self.assertEqual(state["stage"], "confirm")
                self.assertEqual(state["intent"], [perimeter(6)])
                self.assertEqual(state["vertices"], RETURN)
                self.assertEqual(state["checks"]["verification"]["classification"], "supported")
                self.assertEqual([k for k, _ in images], ["draft-2"])
                self.assertFalse({"region_lines", "walls", "previous_actions"} & state.keys())
                text = reply(FINISH)
            saved.append(dict(slot=len(saved)+1, request_hash=request_hash(system, state, images), reply=text))
            return text

        result = await self.agent(page(RETURN)).run(respond)
        self.assertEqual(result["status"], "proposed")
        self.assertEqual(result["rings"], [RETURN])
        self.assertEqual((result["turns"], result["tools"], result["inspections"]), (2, 8, 0))
        self.assertEqual(len(result["checks"]["verification"]["sections"][0]["assessments"]), 5)
        replay = await self.agent(page(RETURN)).run(Replay(saved))
        self.assertEqual(replay["trace"], result["trace"])
        saved[1]["request_hash"] = "changed"
        mismatch = await self.agent(page(RETURN)).run(Replay(saved))
        self.assertEqual(mismatch["reason"], "replay_input_changed")
        self.assertFalse(mismatch["rings"])

    async def test_early_finish_requires_confirmation_and_failed_edits_do_not_submit(self):
        first = reply(*trace(ROOF), FINISH)
        for second, status in ((reply(FINISH), "proposed"),
                               (reply(dict(op="abstain", why="No visible insulation")), "abstained"),
                               (reply(dict(op="move", index=0, xy=[-1, 40]), FINISH), "failed"),
                               (reply(dict(op="verify_boundary")), "failed"),
                               (asyncio.TimeoutError(), "failed")):
            model = AsyncMock(side_effect=[first, second])
            result = await self.agent(page()).run(model)
            self.assertEqual(model.await_count, 2)
            self.assertEqual(result["status"], status)
            self.assertEqual(bool(result["rings"]), status == "proposed")

    async def test_dimension_conflicts_are_shown_and_corrected_in_confirmation(self):
        edits = [dict(op="remove", index=i) for i in (6, 5, 2, 1)]
        edits += [dict(op="move", index=i, xy=STRAIGHT[i]) for i in (1, 2)]
        model = AsyncMock(side_effect=[reply(*trace(STEPPED)), reply(*edits, FINISH)])
        result = await self.agent(drawing()).run(model)
        first, second = (t["observation"] for t in result["trace"])
        self.assertEqual(len(first["dimensions"]["items"]), 2)
        self.assertEqual(second["vertices"], STEPPED)
        self.assertEqual([v["image"] for v in second["images"]], ["draft-2", "detail-1", "detail-2"])
        self.assertEqual({i["edge"] for i in second["checks"]["dimensions"]["issues"]}, {1, 5})
        self.assertEqual(result["rings"], [STRAIGHT])
        self.assertFalse(result["checks"]["dimensions"]["issues"])
        self.assertEqual(model.await_count, 2)
        self.assertEqual(result["status"], "needs_review")  # Projection still requires confirmation.

    async def test_conditional_last_view_has_new_evidence_and_no_fourth_request(self):
        model = AsyncMock(side_effect=[reply(perimeter()), reply(REQUEST), reply(REQUEST)])
        result = await self.agent(page(extra=[RIVAL])).run(model)
        self.assertEqual(model.await_count, 3)
        last = result["trace"][2]["observation"]
        self.assertEqual(last["stage"], "investigate")
        self.assertEqual(last["intent"], [REQUEST])
        self.assertEqual([v["image"] for v in last["images"]], ["draft-3", "detail-2"])
        self.assertEqual(last["images"][1]["bounds"], DETAIL["bounds"])
        self.assertEqual(last["details"][0]["why"], DETAIL["why"])
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual([f["edge"] for f in result["uncertain"]], [1])
        self.assertEqual(result["inspections"], 2)

    async def test_no_optional_call_without_fresh_relevant_detail_and_budget(self):
        for request, limits in [(FINISH, {}), (REQUEST, {"turns": 2}), (REQUEST, {"inspections": 1}),
                                (REQUEST, {"tools": 8}), (dict(FINISH, investigate=dict(DETAIL, edge=True)), {}),
                                (dict(FINISH, investigate=dict(DETAIL, edge=2)), {}),
                                (dict(FINISH, investigate=dict(DETAIL, bounds=[0, 0, 50, 50])), {}),
                                (dict(FINISH, investigate=dict(DETAIL, bounds=[328, 48, 400, 152])), {})]:
            with self.subTest(request=request, limits=limits):
                model = AsyncMock(side_effect=[reply(perimeter()), reply(request)])
                result = await self.agent(page(extra=[RIVAL]), **limits).run(model)
                self.assertEqual(model.await_count, 2)
                self.assertEqual(result["status"], "needs_review")
                self.assertEqual(result["rings"], [ROOF])
        model = AsyncMock(side_effect=[reply(perimeter()), reply(REQUEST)])
        result = await self.agent(page()).run(model)
        self.assertEqual(result["status"], "proposed")
        self.assertEqual(result["inspections"], 0)

    async def test_only_confirmed_unchanged_draft_survives_optional_exhaustion(self):
        for last, expected in [(ValueError("budget_exhausted"), [ROOF]),
                               (ValueError("input_limit_or_stopped"), [ROOF]),
                               (asyncio.TimeoutError(), [ROOF]),
                               (reply(dict(op="move", index=0, xy=[21, 20])), [])]:
            model = AsyncMock(side_effect=[reply(perimeter()), reply(REQUEST), last])
            result = await self.agent(page(extra=[RIVAL])).run(model)
            self.assertEqual(result["rings"], expected)
            self.assertEqual(result["status"], "needs_review" if expected else "failed")

    async def test_last_view_can_resolve_a_specific_missing_face(self):
        initial = [[20, 40], [380, 40], *ROOF[2:]]
        detail = dict(edge=0, bounds=[100, 0, 300, 60], why="Check the interruption above the sketch")
        edits = [dict(op="move", index=i, xy=ROOF[i]) for i in (0, 1)]
        model = AsyncMock(side_effect=[reply(*trace(initial)), reply(dict(FINISH, investigate=detail)),
                                       reply(*edits, FINISH)])
        result = await self.agent(page()).run(model)
        self.assertEqual(result["turns"], 3)
        self.assertEqual(result["status"], "proposed")
        self.assertEqual(result["rings"], [ROOF])
        self.assertFalse(result["uncertain"])
        self.assertEqual(result["checks"]["verification"]["classification"], "supported")

    async def test_perimeter_obeys_visibility_type_and_tool_guards(self):
        for faces, tools in [([0, 1, 2, 3], 4), ([0, 1, 2, True], 10), ([0, 1, 2, 99], 10)]:
            model = AsyncMock(side_effect=[reply(dict(perimeter(), faces=faces)), reply(FINISH)])
            result = await self.agent(page(), tools=tools).run(model)
            self.assertEqual(result["status"], "failed")
            self.assertFalse(result["rings"])
            self.assertLessEqual(result["tools"], tools)

    async def test_preflights_and_generation_timing_match_the_two_billed_slots(self):
        models = AsyncMock()
        models.count_tokens.return_value = SimpleNamespace(total_tokens=500)

        def response(text):
            part = SimpleNamespace(text=text, thought=False)
            candidate = SimpleNamespace(finish_reason=SimpleNamespace(value="STOP"),
                                        content=SimpleNamespace(parts=[part]))
            usage = SimpleNamespace(prompt_token_count=500, total_token_count=600,
                                    candidates_token_count=80, thoughts_token_count=20)
            return SimpleNamespace(usage_metadata=usage, candidates=[candidate])

        models.generate_content.side_effect = [response(reply(perimeter())), response(reply(FINISH))]
        budget = Budget(3, 1)
        actor = Live(SimpleNamespace(aio=SimpleNamespace(models=models)), Settings(max_output_tokens=8192),
                     budget, self.folder)
        result = await self.agent(page()).run(actor)
        self.assertEqual((budget.calls, budget.checks), (2, 2))
        self.assertEqual([r["stage"] for r in actor.records], ["interpret", "confirm"])
        row = evaluate(dict(result, records=actor.records, mode="live"), [ROOF], [])
        total = summarize([row])
        self.assertEqual(total["stages"], {"interpret": 1, "confirm": 1})
        self.assertEqual(total["preflights"], 2)
        self.assertGreaterEqual(total["preflight_ms"], 0)
        self.assertGreaterEqual(total["generation_ms"], 0)
        self.assertAlmostEqual(total["estimated_usd_per_attempt"], .006)

    async def test_capture_reserves_for_every_allowed_turn_including_optional(self):
        options = SimpleNamespace(mode="live", allow_live=True, run=None, model="gemini-4-neon",
                                  thinking="low", seconds=180, tools=48, inspections=6,
                                  input_rate=3, output_rate=15)
        # Stop at directory allocation. No drawings, credentials or live client are needed.
        with patch("backend.roi_reference.direct_cad.benchmark.ROOT") as root:
            root.mkdir.side_effect = RuntimeError("passed_budget_guard")
            for options.turns, slots, ceiling in [(2, 36, 7.01568), (3, 48, 9.35424)]:
                for options.max_calls, options.max_usd in [(slots-1, ceiling), (slots, ceiling-.01)]:
                    with self.assertRaisesRegex(ValueError, "insufficient_call_or_cost_ceiling"):
                        await capture(options)
                options.max_calls, options.max_usd = slots, ceiling
                with self.assertRaisesRegex(RuntimeError, "passed_budget_guard"):
                    await capture(options)
