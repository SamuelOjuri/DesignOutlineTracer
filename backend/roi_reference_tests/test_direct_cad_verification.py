"""Phase 5. Synthetic pages, scripted replies and no provider access."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from PIL import Image

from backend.roi_reference.direct_cad.agent import Agent, CONSTRUCTION_SYSTEM, Limits, SYSTEM, finish
from backend.roi_reference.direct_cad.cad import verify
from backend.roi_reference.direct_cad.exports import export_drafts
from backend.roi_reference.direct_cad.metrics import evaluate
from backend.roi_reference.direct_cad.score import reassess
from backend.roi_reference.direct_cad.source import Drawing, png
from backend.roi_reference_tests.test_direct_cad_dimensions import FINISH, STEPPED, drawing, line, trace


ROOF = [[20, 20], [380, 20], [380, 180], [20, 180]]
RETURN = [[20, 20], [380, 20], [380, 80], [371, 80], [371, 180], [20, 180]]
RIVAL = line((372, 20), (372, 180))


def page(ring=ROOF, *, omit=(), extra=()):
    strokes = [line(p, q) for i, (p, q) in enumerate(zip(ring, ring[1:]+ring[:1])) if i not in omit]
    return Drawing(png(Image.new("RGB", (400, 200), "white")), (400, 200), (0, 0, 1000, 1000),
                   [*strokes, *extra])


class VerificationTests(unittest.TestCase):
    def test_incidental_parallel_and_unmeasured_wall(self):
        source = page(extra=[line((40, 30), (350, 30))])
        check = verify(source, ROOF, True)
        self.assertIn("competing_parallel", check["edges"][0]["risks"])
        result = check["verification"]
        self.assertEqual(result["classification"], "supported")
        self.assertEqual(result["sections"][0]["assessments"], dict(
            geometric_alignment="supported", construction_identification="supported",
            boundary_interpretation="supported", junction_validity="supported",
            dimensional_agreement="insufficient_evidence"))
        self.assertFalse(finish(FINISH, check))
        self.assertEqual([f["edge"] for f in finish(FINISH, verify(source, ROOF, True, policy=None))], [0])

    def test_credible_parallel_and_step_with_supported_elbows(self):
        for ring in (ROOF, ROOF[::-1]):
            check = verify(page(extra=[RIVAL]), ring, True, policy="roof_deck")
            conflict, = [s for s in check["verification"]["sections"] if "reason" in s]
            self.assertEqual(conflict["alternative"]["face"], 4)
            self.assertEqual(conflict["assessments"]["geometric_alignment"], "supported")
            self.assertEqual(conflict["assessments"]["construction_identification"], "conflicting_evidence")
            self.assertIn("deck edge", conflict["reason"])
        check = verify(page(RETURN), RETURN, True)
        self.assertIn("short_connector_check_face_change", check["edges"][2]["risks"])
        self.assertFalse(finish(FINISH, check))
        disputed = verify(page(RETURN, extra=[line((380, 80), (380, 132))]), RETURN, True)
        self.assertEqual(disputed["verification"]["sections"][2]["rule"], "B03")
        self.assertEqual(disputed["verification"]["sections"][2]["assessments"]["junction_validity"],
                         "conflicting_evidence")

    def test_local_gap_and_crossing_even_when_coverage_is_high(self):
        source = page(omit=[0], extra=[line((20, 20), (57, 20)), line((69, 20), (380, 20))])
        check = verify(source, ROOF, True)
        self.assertFalse(check["edges"][0]["risks"])
        section = check["verification"]["sections"][0]
        self.assertEqual(section["classification"], "insufficient_evidence")
        self.assertEqual(section["at"], [63, 20])
        self.assertEqual(section["gaps"], [[[57, 20], [69, 20]]])
        crossing = page(extra=[line((380, 20), (399, 20)), line((380, 0), (380, 20))])
        check = verify(crossing, ROOF, True)
        self.assertEqual(check["verification"]["sections"][0]["joins"], ["supported", "conflicting_evidence"])
        self.assertEqual({f["edge"] for f in finish(FINISH, check)}, {0, 1})

    def test_open_invalid_and_out_of_scope_cannot_finish(self):
        source = page()
        for path, closed in [(ROOF[:3], False), ([ROOF[i] for i in (0, 2, 1, 3)], True),
                             ([[float("nan"), 20], *ROOF[1:]], True),
                             ([[-4, 20], *ROOF[1:]], True), (ROOF+ROOF[:1], True)]:
            check = verify(source, path, closed)
            self.assertEqual(check["verification"]["classification"],
                             "invalid_geometry" if closed else "insufficient_evidence")
            with self.assertRaisesRegex(ValueError, "close_valid_path_first"):
                finish(FINISH, check)

    def test_dimension_conflicts_are_local_and_cannot_be_overridden(self):
        check = verify(drawing(), STEPPED, True)
        flags = finish(dict(FINISH, uncertain=[dict(edge=1, reason="Possible pier")]), check)
        self.assertEqual({f["edge"] for f in flags if "dimension_review" in f}, {1, 5})
        for i in (1, 5):
            section = check["verification"]["sections"][i]
            self.assertEqual(section["assessments"]["dimensional_agreement"], "conflicting_evidence")
            flag = next(f for f in flags if f["edge"] == i)
            self.assertIn("1000 mm", flag["designer_check"])
            self.assertIn("projection", flag["designer_check"])
        self.assertEqual(next(f for f in flags if f["edge"] == 1)["reason"], "Possible pier")

    def test_reassessment_is_separate_from_the_frozen_record(self):
        row = dict(rings=[ROOF], evidence="Recorded proposal", uncertain=[
            dict(edge=0, reason=None, risks=["competing_parallel"]),
            dict(edge=2, reason="Check the sill", risks=[])])
        frozen = json.dumps(row)
        checked = reassess(page(extra=[RIVAL]), row, "inner_parapet")
        self.assertEqual(json.dumps(row), frozen)
        self.assertEqual([f["edge"] for f in checked["automatic"]["uncertain"]], [1])
        self.assertEqual([f["edge"] for f in checked["combined"]["uncertain"]], [1, 2])
        self.assertEqual(checked["automatic"]["checks"]["verification"]["sections"][2]["classification"],
                         "supported")
        self.assertEqual(checked["combined"]["checks"]["verification"]["sections"][2]["classification"],
                         "unresolved")


class VerificationLoopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    async def test_prioritise_conflict_over_missing_line_and_preserve_deferrals(self):
        source = page(omit=[0], extra=[RIVAL])
        limits = Limits(inspections=1, tools=len(trace(ROOF))+3)

        async def respond(system, state, images):
            self.assertEqual(system, SYSTEM)
            if state["turn"] == 1:
                return json.dumps(dict(actions=trace(ROOF)+[FINISH]))
            events = state["previous_actions"]
            self.assertEqual(events[-2]["error"], "review_boundary_evidence_first")
            self.assertEqual(events[-1]["action"]["bounds"], [328, 48, 400, 152])
            self.assertEqual(state["remaining_tools"], 1)
            self.assertEqual(state["checks"]["verification"]["classification"], "conflicting_evidence")
            return json.dumps(dict(actions=[dict(FINISH, uncertain=[dict(edge=2, reason="Check the sill")])]))

        result = await Agent(source, "inner_parapet", limits, self.folder).run(respond)
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["inspections"], 1)
        self.assertEqual(result["rings"], [ROOF])
        self.assertEqual(result["checks"]["verification"]["classification"], "unresolved")
        self.assertEqual({f["edge"] for f in result["uncertain"]}, {0, 1, 2})
        self.assertEqual(result["checks"]["verification"]["sections"][2]["assessments"]
                         ["boundary_interpretation"], "unresolved")
        row = evaluate(dict(result, mode="live"), [ROOF], [])
        review = {f["edge"]: f for f in row["flags"]}
        self.assertTrue(review[2]["explicit"])
        self.assertFalse(review[1]["explicit"])
        self.assertIn("parallel", review[1]["reason"])
        self.assertNotIn("competing_parallel", review[1]["reason"])
        attempts = [dict(direct=row, v8=dict(valid=False))]
        export_drafts(self.folder, dict(mode="live", cases=dict(roof=dict(size=[400, 200], attempts=attempts))))
        with ZipFile(self.folder / "drafts.zip") as z:
            data = json.loads(z.read("roof-direct-1.json"))
            self.assertEqual(data["verification"], row["verification"])
            self.assertEqual(data["flags"], row["flags"])

    async def test_missing_face_inspected_once_then_resolved_by_edit(self):
        async def respond(system, state, images):
            if state["turn"] == 1:
                actions = trace([[20, 42], [380, 42], *ROOF[2:]])+[FINISH]
            else:
                self.assertEqual(state["checks"]["verification"]["classification"], "insufficient_evidence")
                self.assertIn("detail-1", dict(images))
                actions = [dict(op="move", index=i, xy=ROOF[i]) for i in (0, 1)]+[FINISH]
            return json.dumps(dict(actions=actions))

        result = await Agent(page(), "inner_parapet", Limits(), self.folder).run(respond)
        self.assertEqual(result["rings"], [ROOF])
        self.assertEqual(result["inspections"], 1)
        self.assertEqual(result["status"], "proposed")
        self.assertEqual(result["checks"]["verification"]["classification"], "supported")
        self.assertFalse(result["uncertain"])

    async def test_budget_cutoff_only_retains_valid_submitted_revision(self):
        for edit in (False, True):
            async def respond(system, state, images):
                if state["turn"] == 1:
                    actions = trace(ROOF)+[FINISH]
                elif edit:
                    actions = [dict(op="move", index=0, xy=[30, 20])]
                else:
                    actions = [dict(op="verify_boundary")]
                return json.dumps(dict(actions=actions))

            result = await Agent(page(extra=[RIVAL]), "inner_parapet", Limits(turns=2), self.folder).run(respond)
            self.assertEqual(result["reason"], "turn_limit")
            self.assertEqual(result["status"], "failed" if edit else "needs_review")
            self.assertEqual(result["rings"], [] if edit else [ROOF])

    async def test_single_turn_and_previous_protocol(self):
        for current in (True, False):
            async def respond(system, state, images):
                self.assertEqual(system, SYSTEM if current else CONSTRUCTION_SYSTEM)
                self.assertEqual("verification" in state["checks"], current)
                return json.dumps(dict(actions=trace(ROOF)+[dict(op="verify_boundary"), FINISH]))

            source = page(extra=[RIVAL])
            agent = Agent(source, "inner_parapet", Limits(turns=1), self.folder, verification=current)
            result = await agent.run(respond)
            self.assertEqual(result["status"], "needs_review")
            self.assertEqual(result["inspections"], 0)
            self.assertEqual("verification" in result["trace"][0]["events"][-2]["result"], current)
            flag, = result["uncertain"]
            self.assertEqual("designer_check" in flag, current)
            self.assertEqual(flag["edge"], 1)
