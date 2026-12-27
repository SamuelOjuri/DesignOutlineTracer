"""Phase 7 synthetic controls. No private input or model access."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from backend.roi_reference.direct_cad.agent import Limits, finish
from backend.roi_reference.direct_cad.benchmark import StrokeControl
from backend.roi_reference.direct_cad.cad import verify
from backend.roi_reference.direct_cad.conditional import ConditionalAgent, PHASE6_SYSTEM
from backend.roi_reference.direct_cad.metrics import stretch_metrics, uncertainty, warning_breakdown
from backend.roi_reference.direct_cad.score import reassess
from backend.roi_reference_tests.test_direct_cad_conditional import reply
from backend.roi_reference_tests.test_direct_cad_dimensions import FINISH, STRAIGHT, drawing, line, sheet, trace
from backend.roi_reference_tests.test_direct_cad_verification import ROOF, page


def tee():
    # The right wall runs 6 px past the corner, stopping on a second horizontal.
    return page(extra=[line((380, 14), (380, 20)), line((10, 14), (394, 14))])


class PreBenchmarkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def agent(self, source, **kwargs):
        return ConditionalAgent(source, "inner_parapet", Limits(), self.folder, **kwargs)

    async def test_measured_corner_as_start_end_and_closing_run_both_directions(self):
        source = drawing()
        for order in ([2, 1, 3, 0], [3, 0, 2, 1], [1, 2, 0, 3], [0, 3, 1, 2]):
            actions = dict(op="perimeter", faces=order, why="Continue between the witnessed returns")
            model = AsyncMock(side_effect=[reply(actions), reply(FINISH)])
            result = await self.agent(source).run(model)
            self.assertEqual(result["status"], "needs_review", order)
            self.assertCountEqual(result["rings"][0], STRAIGHT)
            self.assertEqual(result["turns"], 2)
            first = result["trace"][0]
            join, = first["observation"]["walls"]["measured_junctions"]
            self.assertEqual(join["projection"], [25, 5])
            self.assertEqual(join["limits"], [26.25, 33.25])
            self.assertEqual(join["status"], "projected")
            events = first["events"]
            self.assertFalse(any("error" in e for e in events))
            self.assertTrue(any(e["result"].get("run", {}).get("measured_projection") for e in events))
            section = result["checks"]["verification"]["sections"][order.index(1)]
            self.assertEqual(section["face"], 1)
            self.assertEqual(section["at"], [150, 160])
            self.assertEqual(section["classification"], "unresolved")
            self.assertEqual(section["rule"], "B04")

    def test_only_the_exact_junction_allows_extra_projection(self):
        agent = self.agent(drawing())
        tool = agent.construction
        corner = dict(op="construct_corner", face=3, other=1)
        with self.assertRaisesRegex(ValueError, "inspect_wall_first"):
            tool.apply(corner)
        agent.walls(agent.drawing.bounds)
        with self.assertRaisesRegex(ValueError, "explain_wall_inference"):
            tool.apply(corner)
        self.assertFalse(agent.sketch.path)
        self.assertEqual(tool.apply(dict(corner, op="inspect_junction"))["projection"], [5, 25])
        agent.sketch.apply(dict(op="start", xy=[150, 159]))
        with self.assertRaisesRegex(ValueError, "unsupported_wall_run"):
            tool.apply(dict(op="trace_wall", face=1, other=2, why="Not an authorised endpoint"))
        self.assertEqual(agent.sketch.path, [[150, 159]])
        agent.sketch.apply(dict(op="move", index=0, xy=[150, 160]))
        tool.apply(dict(op="continue_boundary", face=1, other=2, why="Both dimensions support this join"))
        result = tool.apply(dict(op="verify_boundary", face=1, edge=0))
        self.assertTrue(result["selection"]["measured_projection"])
        agent.sketch.apply(dict(op="undo"))
        self.assertEqual(agent.sketch.path, [[150, 160]])

    async def test_over_limit_is_diagnostic_only_even_with_consistent_dimensions(self):
        native = sheet()
        native["strokes"][1] = line((150, 60), (150, 130))
        agent = self.agent(drawing(native))
        result = await agent.run(StrokeControl())
        self.assertEqual(result["status"], "abstained")
        self.assertFalse(result["draft"])
        self.assertIn("24.5", result["reason"])
        self.assertIn("30", result["reason"])
        with self.assertRaisesRegex(ValueError, "measured_projection_over_limit"):
            agent.construction.apply(dict(op="construct_corner", face=1, other=3, why="Try an extension"))

    def test_no_long_projection_with_missing_conflicting_or_unrelated_evidence(self):
        for mode in ("missing", "conflict", "unrelated"):
            native = sheet()
            if mode == "missing":
                native["labels"].pop()
            elif mode == "conflict":
                native["labels"][0]["value"] = 1400
            else:
                native["strokes"].append(line((50, 164), (150, 164)))
            agent = self.agent(drawing(native))
            agent.walls(agent.drawing.bounds)
            with self.assertRaisesRegex(ValueError, "unsupported_junction"):
                agent.construction.apply(dict(op="construct_corner", face=1, other=18 if mode == "unrelated" else 3,
                                              why="Try a longer projection"))

    async def test_precision_detail_on_a_supported_tee_is_separate_from_designer_deferrals(self):
        for ring in (ROOF, ROOF[::-1]):
            model = AsyncMock(side_effect=[reply(*trace(ring)), reply(FINISH)])
            result = await self.agent(tee()).run(model)
            self.assertEqual(result["rings"], [ring])
            self.assertEqual(result["status"], "proposed")
            confirm = result["trace"][1]["observation"]
            item, = confirm["checks"]["verification"]["precision_checks"]
            self.assertEqual(item["at"], [380, 20])
            self.assertEqual(item["alternative_join"], [380, 14])
            self.assertEqual(item["offset_px"], 6)
            self.assertEqual(confirm["details"][0]["why"], item["reason"])
            self.assertEqual(result["inspections"], 1)
            action = dict(FINISH, uncertain=[dict(edge=item["edge"], reason="Which layer stops the boards?")])
            flag, = finish(action, verify(tee(), ring, True))
            self.assertEqual(flag["reason"], action["uncertain"][0]["reason"])

    async def test_previous_protocol_and_incidental_lines_do_not_add_inspections(self):
        for source, previous in [(tee(), True), (page(extra=[line((10, 14), (394, 14))]), False),
                                 (page(extra=[line((380, 14), (380, 20)), line((210, 14), (394, 14))]), False)]:
            model = AsyncMock(side_effect=[reply(*trace(ROOF)), reply(FINISH)])
            result = await self.agent(source, phase7=not previous).run(model)
            self.assertEqual(result["status"], "proposed")
            self.assertEqual(result["inspections"], 0)
            self.assertNotIn("precision_checks", result["checks"]["verification"])
            self.assertEqual(model.await_args.args[0] == PHASE6_SYSTEM, previous)

    async def test_optional_precision_view_requires_a_doubt_on_the_same_edge(self):
        detail = dict(edge=1, bounds=[360, 4, 399, 44], why="Check the lining at the tee")
        for edge in (0, 1):
            submit = dict(FINISH, uncertain=[dict(edge=edge, reason="Which layer?")], investigate=detail)
            model = AsyncMock(side_effect=[reply(*trace(ROOF)), reply(submit), reply(submit)])
            result = await self.agent(tee()).run(model)
            self.assertEqual(result["turns"], 3 if edge == 1 else 2)
            self.assertEqual(result["status"], "needs_review")
            self.assertEqual(result["uncertain"][0]["edge"], edge)

    def test_warning_attribution_preserves_whole_edge_overlap_and_original_doubts(self):
        row = dict(rings=[ROOF], evidence="Recorded", uncertain=[dict(edge=0, reason="Check eaves")])
        frozen = json.dumps(row)
        scope = [[360, 20], [380, 20], [380, 180]]
        label = SimpleNamespace(scope=scope, association_px=16, acceptable=[scope], tolerance_px=5,
                                stretch_id="corner", classification="genuine_return")
        scores = []
        for source in (tee(), page(omit=[1])):
            for checked in reassess(source, row, "inner_parapet").values():
                flags = uncertainty(checked, row["rings"])
                checks = checked["checks"]["verification"].get("precision_checks", [])
                scores.append(stretch_metrics(row["rings"], label, flags, checks))
        self.assertTrue(all(s["ok"] for s in scores))
        self.assertEqual([s["flagged"] for s in scores], [False, True, True, True])
        summary = warning_breakdown(scores)
        self.assertEqual(summary["correct_warning_sources"], dict(none=1, model=1, automatic=1, both=1))
        self.assertEqual(summary["correct_precision_checks"], 2)
        self.assertEqual(summary["correct_model_only_midpoint_outside"], 1)
        self.assertEqual(json.dumps(row), frozen)
