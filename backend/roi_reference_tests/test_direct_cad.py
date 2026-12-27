"""Synthetic, drawing-only regression checks. No provider or private drawings needed."""
import asyncio
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

from PIL import Image

from backend.app.config import Settings
from backend.roi_reference.direct_cad.agent import Agent, Limits, finish
from backend.roi_reference.direct_cad.benchmark import capture, verify_run
from backend.roi_reference.direct_cad.cad import Sketch, check_path, verify
from backend.roi_reference.direct_cad.exports import export_drafts
from backend.roi_reference.direct_cad.metrics import evaluate, summarize
from backend.roi_reference.direct_cad.provider import Budget, Live, Replay, request_hash
from backend.roi_reference.direct_cad.source import Drawing, frame, mapped, png


SQUARE = [[10, 10], [90, 10], [90, 90], [10, 90]]


def drawing():
    segments = list(zip(SQUARE, SQUARE[1:]+SQUARE[:1])) + [([12, 12], [12, 88]), ([30, 40], [80, 40])]
    vectors = [dict(start=dict(x=a, y=b), end=dict(x=c, y=d)) for (a, b), (c, d) in segments]
    return Drawing(png(Image.new("RGB", (100, 100), "white")), (100, 100), (0, 0, 1000, 1000), vectors)


def commands():
    return [dict(op="add" if i else "start", xy=p) for i, p in enumerate(SQUARE)] + [dict(op="close")]


DONE = dict(op="finish", evidence="Visible continuous faces", uncertain=[dict(edge=0, reason="Unclear join")])


class CadTests(unittest.TestCase):
    def setUp(self):
        self.drawing = drawing()
        self.sketch = Sketch(self.drawing)
        self.sketch.reveal(self.drawing.bounds)

    def test_fractional_non_square_roundtrip(self):
        f = frame([10.25, 20.4, 155.55, 65.1], 1244, 287)
        p = (107.443, 54.812)
        for a, b in zip(p, mapped(f["image_to_source"], mapped(f["source_to_image"], p))):
            self.assertAlmostEqual(a, b)

    def test_edits_after_closure_and_undo(self):
        for a in commands():
            self.sketch.apply(a)
        self.sketch.apply(dict(op="insert", index=1, xy=[44, 10]))
        self.assertEqual(verify(self.drawing, self.sketch.path, True)["redundant"], [1])
        self.sketch.apply(dict(op="move", index=1, xy=[44, 20]))
        self.sketch.apply(dict(op="remove", index=1))
        self.assertEqual(self.sketch.path, SQUARE)
        self.sketch.apply(dict(op="undo"))
        self.assertEqual(self.sketch.path[1], [44, 20])
        self.assertTrue(self.sketch.closed)

    def test_stroke_visibility_snap_and_extension(self):
        with self.assertRaisesRegex(ValueError, "inspect_line_first"):
            Sketch(self.drawing).apply(dict(op="start", snap="intersection", lines=[0, 3]))
        self.sketch.apply(dict(op="start", snap="intersection", lines=[0, 3]))
        self.sketch.apply(dict(op="add", xy=[88, 12], snap="endpoint", lines=[0]))
        self.sketch.apply(dict(op="add", xy=[87, 35], snap="nearest", lines=[1]))
        self.assertEqual(self.sketch.path[-1], [90, 35])
        with self.assertRaisesRegex(ValueError, "outside_segments"):
            self.sketch.apply(dict(op="move", index=2, snap="intersection", lines=[5, 1]))
        info = self.sketch.apply(dict(op="move", index=2, snap="extend", lines=[5, 1], why="wall gap"))
        self.assertEqual(info["extensions"], [10, 0])
        self.assertEqual(info["point"], [90, 40])
        self.assertEqual(self.sketch.apply(dict(op="measure", a=[1, 1], b=[4, 5]))["distance"], 5)

    def test_bad_geometry_rejected_without_mutation(self):
        self.sketch.apply(dict(op="start", xy=[10, 10]))
        self.sketch.apply(dict(op="add", xy=[90, 19], axis="x"))
        for p in ([90, 10], [10, float("nan")], [True, 10], [101, 2]):
            with self.assertRaises(ValueError):
                self.sketch.apply(dict(op="add", xy=p))
        self.assertEqual(self.sketch.path, SQUARE[:2])
        self.assertEqual(check_path([SQUARE[i] for i in (0, 2, 3, 1)], True), "crossing_or_backtrack")
        with self.assertRaises(ValueError):
            self.sketch.apply(dict(op="close"))

    def test_short_connector_is_a_warning_not_deleted(self):
        stepped = [[10, 10], [90, 10], [90, 45], [84, 45], [84, 90], [10, 90]]
        check = verify(self.drawing, stepped, True)
        self.assertIn("short_connector_check_face_change", check["edges"][2]["risks"])
        self.assertIn("competing_parallel", check["edges"][-1]["risks"])
        self.assertEqual(len(check["edges"]), 6)
        self.assertIn(2, [u["edge"] for u in finish(dict(DONE, uncertain=[]), check)])
        with self.assertRaises(ValueError):
            finish(dict(DONE, uncertain=[dict(edge=6, reason="invalid")]), check)


class LoopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)

    async def test_blank_to_overlay_and_exact_replay(self):
        saved = []

        async def model(system, state, images):
            self.assertNotIn("case_id", state)
            self.assertNotIn("reference", state)
            if state["turn"] == 1:
                self.assertFalse(state["vertices"])
                actions = commands()
            else:
                self.assertTrue(any(label.startswith("draft") for label, _ in images))
                self.assertEqual(state["checks"]["status"], "valid")
                actions = [DONE]
            reply = json.dumps(dict(actions=actions))
            saved.append(dict(slot=len(saved)+1, request_hash=request_hash(system, state, images), reply=reply))
            return reply

        run = await Agent(drawing(), "inner_parapet", Limits(), self.path).run(model)
        self.assertEqual(run["rings"], [SQUARE])
        self.assertEqual(run["status"], "needs_review")
        self.assertEqual(run["tools"], 6)
        for policy, expected in [("inner_parapet", [SQUARE]), ("outer_roof", [])]:
            replay = await Agent(drawing(), policy, Limits(), self.path).run(Replay(saved))
            self.assertEqual(replay["rings"], expected)

    async def test_loop_and_incomplete_draft_never_delivered(self):
        for why, calls, limit in [("turn_limit", commands()[:-1], Limits(turns=1)),
                                  ("tool_budget", commands(), Limits(tools=3))]:
            reply = AsyncMock(return_value=json.dumps(dict(actions=calls)))
            run = await Agent(drawing(), "roof_deck", limit, self.path).run(reply)
            self.assertEqual(run["reason"], why)
            self.assertFalse(run["rings"])

    async def test_duplicate_inspection_and_count_limit(self):
        agent = Agent(drawing(), "inner_parapet", Limits(inspections=2), self.path)
        request = dict(op="inspect", bounds=[0, 0, 80, 80])
        self.assertRaisesRegex(ValueError, "inspection_outside", agent.inspect, dict(bounds=[-10, 5, 10, 40]), [])
        agent.windows.add((0, 0, 40, 40))
        self.assertRaisesRegex(ValueError, "duplicate_inspection", agent.inspect, request, [])
        self.assertRaisesRegex(ValueError, "inspection_limit", agent.inspect, request, [])

    async def test_expiry_and_bad_reply_are_counted(self):
        for response in (AsyncMock(side_effect=asyncio.TimeoutError), AsyncMock(return_value='{"actions":[]}')):
            result = await Agent(drawing(), "roof_deck", Limits(), self.path).run(response)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["turns"], 1)
            self.assertFalse(result["rings"])

    async def test_no_dispatch_when_over_token_or_spend_budget(self):
        self.assertRaises(ValueError, Budget(60, .01).reserve)
        budget = Budget(1, 12)
        mock = AsyncMock()
        mock.count_tokens.return_value = SimpleNamespace(total_tokens=24001)
        client = SimpleNamespace(aio=SimpleNamespace(models=mock))
        actor = Live(client, Settings(max_output_tokens=8192), budget, self.path)
        with self.assertRaisesRegex(ValueError, "input_limit"):
            await actor("s", "test", [])
        self.assertRaises(ValueError, budget.reserve)
        self.assertEqual(budget.calls, 0)
        mock.generate_content.assert_not_called()

    async def test_live_opt_in_and_whole_experiment_reservations(self):
        options = SimpleNamespace(mode="live", allow_live=False, run=None, model="gemini-4-neon", thinking="low",
                                  seconds=180, tools=48, turns=4, inspections=6, max_calls=60,
                                  max_usd=12, input_rate=3, output_rate=15)
        with patch("backend.roi_reference.direct_cad.benchmark.prepare") as prepare:
            with self.assertRaisesRegex(ValueError, "explicit_live_opt_in"):
                await capture(options)
            options.allow_live = True
            for options.max_calls, options.max_usd in [(59, 12), (60, 11), (60, float("nan"))]:
                with self.assertRaisesRegex(ValueError, "insufficient_call_or_cost"):
                    await capture(options)
            prepare.assert_not_called()

    async def test_usage_count_thinking_and_never_return_thoughts(self):
        mock = AsyncMock()
        mock.count_tokens.return_value = SimpleNamespace(total_tokens=300)
        parts = [SimpleNamespace(text="hidden", thought=True), SimpleNamespace(text="answer", thought=False)]
        candidate = SimpleNamespace(finish_reason=SimpleNamespace(value="STOP"), content=SimpleNamespace(parts=parts))
        usage = SimpleNamespace(prompt_token_count=300, total_token_count=600, thoughts_token_count=200,
                                candidates_token_count=100)
        mock.generate_content.return_value = SimpleNamespace(usage_metadata=usage, candidates=[candidate])
        actor = Live(SimpleNamespace(aio=SimpleNamespace(models=mock)), Settings(max_output_tokens=8192),
                     Budget(1, 12), self.path)
        self.assertEqual(await actor("s", "test", []), "answer")
        self.assertAlmostEqual(actor.records[0]["estimated_usd"], .0054)
        self.assertNotIn("hidden", (self.path / "call-1.json").read_text())
        with self.assertRaisesRegex(ValueError, "budget_exhausted"):
            await actor("s", "again", [])
        mock.generate_content.assert_awaited_once()


class ScoreTests(unittest.TestCase):
    def test_incomplete_run_is_rejected_before_reading_answers(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            path = root / "partial"
            path.mkdir()
            (path / "complete.json").write_text('{"files":{}}')
            with patch("backend.roi_reference.direct_cad.benchmark.ROOT", root):
                self.assertRaisesRegex(ValueError, "incomplete_run", verify_run, path)

    def test_failed_and_invalid_attempts_lose_all_area_and_turns(self):
        rows = []
        for rings in ([], [[SQUARE[i] for i in (0, 2, 3, 1)]], [SQUARE]):
            rows.append(evaluate(dict(mode="live", rings=rings, duration_ms=10, status="proposed" if rings else "failed",
                                      draft=SQUARE[:2]), [SQUARE], []))
        total = summarize(rows)
        self.assertAlmostEqual(total["iou"], 1/3)
        self.assertEqual(total["missing_components"], 2)
        self.assertEqual(total["lost_turns_2"], 8)
        self.assertEqual(total["full_match_5"], 1)
        self.assertEqual(total["delivered"], 1)
        self.assertIsNone(rows[0]["score"]["hausdorff"])
        self.assertEqual(rows[0]["score"]["missing_area_px2"], 6400)
        json.dumps(rows, allow_nan=False)

    def test_real_return_must_match_even_if_entire_boundary_within_tolerance(self):
        step = [[10, 10], [90, 10], [90, 45], [89, 45], [89, 90], [10, 90]]
        label = SimpleNamespace(scope=step[1:5], tolerance_px=5, association_px=16, acceptable=[step[1:5]],
                                stretch_id="return", classification="genuine_return")
        row = evaluate(dict(mode="live", status="needs_review", rings=[SQUARE], duration_ms=100,
                            uncertain=[dict(edge=1, reason="Visible connector", risks=[])]), [step], [label])
        self.assertEqual(row["score"]["boundary_f1"]["5px"], 1)
        self.assertFalse(row["compare"]["5"]["stretches"][0]["ok"])
        self.assertEqual(summarize([row])["sections_5"]["mismatch_explicit"], 1)
        self.assertEqual(summarize([row])["full_match_5"], 0)

    def test_draft_export_excludes_answers_and_failed_attempts(self):
        row = evaluate(dict(mode="live", rings=[SQUARE], duration_ms=10, status="needs_review"), [SQUARE], [])
        attempts = [dict(v8=dict(valid=False), direct=row)]
        report = dict(mode="live", cases=dict(region=dict(size=[110, 120], attempts=attempts, reference="private")))
        with TemporaryDirectory() as d:
            links = export_drafts(Path(d), report)
            self.assertEqual(list(links), ["region-direct-1"])
            with ZipFile(BytesIO((Path(d) / "drafts.zip").read_bytes())) as z:
                data = z.read("region-direct-1.dxf").decode().splitlines()
                self.assertEqual(data.count("VERTEX"), 4)
                self.assertNotIn("$INSUNITS", data)
                self.assertIn("110", data)
                self.assertNotIn(b"private", z.read("region-direct-1.json"))
