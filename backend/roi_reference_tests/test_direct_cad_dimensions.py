"""Source-only, synthetic checks for the experimental direct CAD dimension tools."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image
from shapely.geometry import Polygon
from backend.app.outline_models import ConstructionEvidence
from backend.app.outline_v9 import Evidence, refine

from backend.roi_reference.direct_cad.agent import Agent, Limits, finish
from backend.roi_reference.direct_cad.benchmark import StrokeControl
from backend.roi_reference.direct_cad.cad import verify
from backend.roi_reference.direct_cad.source import Drawing, png


STRAIGHT = [[50, 60], [150, 60], [150, 160], [50, 160]]
STEPPED = [[50, 60], [138, 60], [138, 70], [150, 70], [150, 135], [145, 135], [145, 160], [50, 160]]
FINISH = dict(op="finish", evidence="Traced the visible faces", uncertain=[])


def line(a, b, **extra):
    return dict(start=dict(x=a[0], y=a[1]), end=dict(x=b[0], y=b[1]), **extra)


def sheet(*, arrows=False):
    # Both baselines and both text runs lie outside the accepted roof. The
    # right face ends before the lower corner. No polygon is supplied here.
    strokes = [line((50, 60), (50, 160)), line((150, 60), (150, 135)),
               line((50, 60), (138, 60)), line((50, 160), (145, 160)),
               line((45, 30), (155, 30)), line((20, 60), (20, 160))]
    labels = [line((90, 22), (110, 22), id="pdf_text_1", value=1000, unit="mm"),
              line((14, 120), (14, 100), id="pdf_text_2", value=1, unit="m")]
    for x, direction in [(50, 1), (150, -1)]:
        strokes.extend([line((x, 30), (x, 52)), line((x, 30), (x, 22))])
        if arrows:
            strokes.extend(line((x, 30), (x+direction*7, 30+dy)) for dy in (-3, 3))
        else:
            strokes.extend(line((x, 30), (x+d, 30-d)) for d in (-4, 4))
    for y in (60, 160):
        strokes.extend([line((15, y), (42, y)), line((16, y-4), (24, y+4))])
    return dict(strokes=strokes, labels=labels)


def drawing(native=None):
    return Drawing(png(Image.new("RGB", (200, 200), "white")), (200, 200), (250, 200, 850, 800),
                   [], native=sheet() if native is None else native)


def trace(points):
    return [dict(op="add" if i else "start", xy=p) for i, p in enumerate(points)] + [dict(op="close")]


class DimensionTests(unittest.TestCase):
    def test_single_pass_uses_witnessed_faces_and_marks_only_the_disputed_join(self):
        native = sheet()
        index = Evidence([250, 200, 850, 800], (200, 200), native["strokes"],
                         ConstructionEvidence(version="v9", **native))
        self.assertEqual(len(index.faces), 4)
        prompt = index.prompt(dict(x=0, y=0, width=200, height=200))
        self.assertNotIn("pdf_text_", prompt)
        self.assertEqual(json.loads(prompt.splitlines()[-1])["witnessed"][0][2], [250, 300, 250, 800])
        points = [(50, 60), (146, 60), (150, 160), (50, 160)]
        edges = [dict(ambiguous=False)]*4
        result, updated, warnings = refine((points, edges, []), points, index, [], None, "inner_parapet", {})
        self.assertEqual(result, points)
        self.assertEqual(warnings, ["dimension_face_conflict"])
        self.assertEqual([e["ambiguous"] for e in updated], [False, True, False, False])
        self.assertFalse(any(e["ambiguous"] for e in edges))

    def test_overshoot_split_ticks_and_gapped_witnesses_without_a_draft(self):
        page = drawing()
        index = page.dimensions
        self.assertEqual([r.faces for r in index.local], [(0, 1), (2, 3)])
        self.assertEqual([r.span.length for r in index.local], [100, 100])
        self.assertEqual(index.annotations, set(range(4, 18)))
        self.assertEqual(index.calibration["status"], "consistent")
        self.assertEqual(index.calibration["units_per_px"], 10)
        self.assertEqual(index.calibration["checks"]["pdf_text_1"]["using"], "pdf_text_2")
        self.assertFalse(index.calibration["physical_verified"])
        self.assertEqual(index.evidence((80, 15, 120, 25))["items"][0]["faces"][1][0], 1)
        self.assertEqual(index.evidence(page.bounds, region=True, limit=1)["omitted"], 1)
        self.assertFalse(verify(page, [[50, 30], [150, 30]], False)["edges"][0]["lines"])

    def test_arrow_pair_and_single_dimension_never_self_calibrate(self):
        native = sheet(arrows=True)
        native["labels"].pop()
        index = drawing(native).dimensions
        self.assertEqual(index.local[0].span.ends[0].style, "arrow_in")
        self.assertEqual(index.local[0].faces, (0, 1))
        self.assertEqual(index.calibration["status"], "insufficient")
        native["strokes"].pop(9)
        self.assertFalse(drawing(native).dimensions.local)

    def test_ambiguous_clipped_and_incomplete_evidence_cannot_verify_a_face(self):
        for case in ("second_face", "clipped", "missing_mark", "duplicate_text", "truncated", "no_text"):
            with self.subTest(case=case):
                native = sheet()
                native["labels"].pop()
                if case == "second_face":
                    native["strokes"].append(line((51, 60), (51, 150)))
                elif case == "clipped":
                    native["strokes"][6]["end_clipped"] = True
                elif case == "missing_mark":
                    native["strokes"].pop(9)
                elif case == "duplicate_text":
                    native["labels"].append(dict(native["labels"][0], id="pdf_text_3"))
                elif case == "truncated":
                    native["vector_status"] = "truncated"
                else:
                    native["text_status"] = "unavailable"
                self.assertFalse(drawing(native).dimensions.local)

    def test_unknown_units_and_conflicting_spans(self):
        native = sheet()
        native["labels"][0]["unit"] = "unknown"
        self.assertEqual(drawing(native).dimensions.calibration["status"], "mixed_units")
        native["labels"][1].update(unit="unknown", value=1000)
        self.assertEqual(drawing(native).dimensions.calibration["unit"], "unknown")
        native["labels"][1]["value"] = 1200
        page = drawing(native)
        self.assertEqual(page.dimensions.calibration["status"], "conflict")
        self.assertNotIn("units_per_px", page.dimensions.calibration)
        checks = verify(page, STRAIGHT, True)
        self.assertTrue(any("dimension_scale_conflict" in e["risks"] for e in checks["edges"]))

    def test_reversed_repeat_on_opposite_side_is_not_independent(self):
        native = sheet()
        native["strokes"][1] = line((150, 60), (150, 160))
        native["strokes"].append(line((150, 190), (50, 190)))
        for x in (50, 150):
            native["strokes"].extend([line((x, 190), (x, 168)), line((x-4, 186), (x+4, 194))])
        native["labels"][1] = line((110, 196), (90, 196), id="pdf_text_3", value=1000, unit="mm")
        index = drawing(native).dimensions
        self.assertEqual([r.faces for r in index.local], [(0, 1), (1, 0)])
        self.assertEqual(index.calibration["status"], "insufficient")
        native["labels"][1]["value"] = 1010
        self.assertEqual(drawing(native).dimensions.calibration["status"], "conflict")

    def test_skewed_wall_does_not_inherit_the_opposite_width(self):
        native = sheet()
        native["strokes"][1] = line((150, 60), (146, 160))
        ring = [[50, 60], [150, 60], [146, 160], [50, 160]]
        checks = verify(drawing(native), ring, True)["dimensions"]
        self.assertFalse(checks["issues"])
        top, bottom = [c for c in checks["comparisons"] if c["id"] == "pdf_text_1"]
        self.assertEqual(top["residual_px"], 0)
        self.assertEqual(bottom["face_span_px"], 96)
        self.assertNotIn("residual_px", bottom)

    def test_both_joins_checked_in_either_direction_without_rewriting_geometry(self):
        page = drawing()
        for ring in (STEPPED, STEPPED[::-1]):
            before = json.dumps(ring)
            check = verify(page, ring, True)
            issues = check["dimensions"]["issues"]
            widths = [c for c in check["dimensions"]["comparisons"] if c["id"] == "pdf_text_1"]
            self.assertEqual([c["residual_px"] for c in widths if "residual_px" in c], [-12])
            self.assertEqual({tuple(i["join"]) for i in issues}, {(138, 60), (145, 160)})
            self.assertEqual({i["risk"] for i in issues},
                             {"dimension_face_conflict", "dimension_continuation_unresolved"})
            self.assertEqual(sum("dimension_review" in f for f in finish(FINISH, check)), 2)
            self.assertEqual(json.dumps(ring), before)
        self.assertFalse(verify(page, STRAIGHT, True)["dimensions"]["issues"])
        self.assertNotIn("dimensions", verify(page, STEPPED, False))
        inside = [[60, 70], [140, 70], [140, 150], [60, 150]]
        self.assertFalse(verify(page, inside, True)["dimensions"]["comparisons"])


class AgentDimensionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def test_inspect_anywhere_but_draw_only_inside_the_roi(self):
        agent = Agent(drawing(), "inner_parapet", Limits(), self.folder)
        detail = agent.inspect(dict(bounds=[0, 0, 200, 45]), [])
        self.assertIn("walls", detail)
        previous = Agent(agent.drawing, "inner_parapet", Limits(), self.folder, walls=False)
        self.assertNotIn("walls", previous.inspect(dict(bounds=[0, 0, 200, 45]), []))
        self.assertIn(4, [row[0] for row in detail["strokes"]])
        self.assertEqual(detail["dimensions"]["items"][0]["value"], 1000)
        self.assertEqual(detail["bounds"], [0, 0, 200, 45])
        with self.assertRaisesRegex(ValueError, "inspection_outside_page"):
            agent.inspect(dict(bounds=[0, 0, 200.1, 45]), [])
        with self.assertRaisesRegex(ValueError, "outside_roi"):
            agent.sketch.apply(dict(op="start", xy=[50, 30], snap="nearest", lines=[4]))
        with self.assertRaisesRegex(ValueError, "outside_roi"):
            agent.sketch.apply(dict(op="start", xy=[50, 30]))
        self.assertFalse(agent.sketch.path)

    async def test_offline_control_can_test_continuity_from_visible_evidence(self):
        result = await Agent(drawing(), "inner_parapet", Limits(), self.folder).run(StrokeControl())
        self.assertEqual(result["status"], "needs_review")
        self.assertTrue(Polygon(result["rings"][0]).equals(Polygon(STRAIGHT)))
        self.assertEqual(len(result["uncertain"]), 4)
        self.assertFalse(result["checks"]["dimensions"]["issues"])
        views = [e["result"] for e in result["trace"][0]["events"]]
        self.assertEqual(len(views), 2)
        self.assertTrue(all(view["dimensions"]["items"] for view in views))
        self.assertLess(views[0]["bounds"][1], 50)
        self.assertLess(views[1]["bounds"][0], 40)

    async def test_same_agent_sees_conflicting_joins_even_after_early_finish(self):
        async def respond(system, state, images):
            self.assertEqual(state["inspection_bounds"], (0, 0, 200, 200))
            self.assertTrue(state["walls"]["items"])
            self.assertEqual(state["roi"], (40, 50, 160, 170))
            self.assertEqual(len(state["dimensions"]["items"]), 2)
            if state["turn"] == 1:
                self.assertFalse(state["vertices"])
                return json.dumps(dict(actions=trace(STEPPED)+[FINISH]))
            self.assertEqual(len(state["checks"]["dimensions"]["issues"]), 2)
            self.assertEqual([name for name, _ in images if name.startswith("detail")], ["detail-1", "detail-2"])
            self.assertEqual(state["previous_actions"][-3]["error"], "review_dimension_conflicts_first")
            return json.dumps(dict(actions=[FINISH]))

        result = await Agent(drawing(), "inner_parapet", Limits(), self.folder).run(respond)
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["inspections"], 2)
        self.assertEqual(result["rings"], [STEPPED])
        self.assertEqual(result["tools"], len(trace(STEPPED))+4)
        self.assertEqual({f["edge"] for f in result["uncertain"] if f.get("dimension_review")}, {1, 5})

    async def test_recheck_after_edit_and_preserve_last_turn_uncertainties(self):
        async def respond(system, state, images):
            if state["turn"] == 1:
                return json.dumps(dict(actions=trace(STEPPED)+[FINISH]))
            return json.dumps(dict(actions=[*[dict(op="remove", index=i) for i in (6, 5, 2, 1)],
                                            dict(op="move", index=1, xy=STRAIGHT[1]),
                                            dict(op="move", index=2, xy=STRAIGHT[2]), FINISH]))

        for turns in (1, 2):
            limits = Limits(turns=turns, inspections=1)
            result = await Agent(drawing(), "roof_deck", limits, self.folder).run(respond)
            self.assertEqual(result["inspections"], turns-1)
            self.assertEqual(result["rings"], [STEPPED if turns == 1 else STRAIGHT])
            self.assertEqual(bool(result["checks"]["dimensions"]["issues"]), turns == 1)
            self.assertEqual(bool([u for u in result["uncertain"] if u.get("dimension_review")]), turns == 1)


class ConstructionTests(unittest.TestCase):
    def setUp(self):
        native = dict(strokes=[line((50, 60), (95, 60)), line((105, 60), (150, 60)),
                               line((150, 60), (150, 160)), line((50, 160), (150, 160)),
                               line((50, 60), (50, 160)), line((50, 68), (150, 68))])
        self.agent = Agent(drawing(native), "inner_parapet", Limits(), None)
        self.agent.walls(self.agent.drawing.bounds)

    def command(self, op, **kwargs):
        events = []
        self.agent.execute([dict(op=op, **kwargs)], [], events)
        return events[0]

    def test_inspection_and_validation(self):
        face = self.command("inspect_wall_face", face=0)["result"]["items"][0]
        self.assertEqual(face["gaps"], [[45, 55]])
        pair = self.command("compare_wall_faces", face=0, other=5)["result"]
        self.assertEqual(pair["offset"], 8)
        join = self.command("inspect_junction", face=0, other=2)["result"]
        self.assertEqual(join["point"], [150, 60])
        self.assertEqual(self.command("construct_corner", face=0, other=5)["error"], "unsupported_junction")
        self.assertEqual(self.command("trace_wall", face=True, end="start")["error"], "inspect_wall_first")
        self.assertEqual(self.agent.sketch.revision, 0)

    def test_gap_closure_and_undo(self):
        self.command("construct_corner", face=4, other=0)
        self.assertEqual(self.command("trace_wall", face=5, other=2)["error"], "unsupported_wall_run")
        self.assertEqual(self.command("continue_boundary", face=0, other=2)["error"], "explain_wall_inference")
        self.assertEqual(self.agent.sketch.revision, 1)
        self.command("continue_boundary", face=0, other=2, why="drain")
        for face, other in [(2, 3), (3, 4), (4, 0)]:
            self.command("trace_wall", face=face, other=other)
        self.assertEqual(self.agent.sketch.path, STRAIGHT)
        result = self.command("verify_boundary", edge=0, face=0)["result"]
        self.assertEqual(result["status"], "valid")
        self.assertEqual(result["selection"]["ink"], 90)
        self.assertFalse(self.command("verify_boundary", edge=0, face=5)["result"]["selection"]["supported"])
        self.command("undo")
        self.assertFalse(self.agent.sketch.closed)

    def test_dimension_link_and_projected_corner(self):
        self.agent = Agent(drawing(), "inner_parapet", Limits(), None)
        self.agent.walls(self.agent.drawing.bounds)
        self.assertTrue(self.command("read_dimensions", face=0)["result"]["items"])
        self.assertEqual(self.command("construct_corner", face=2, other=1)["error"], "explain_wall_inference")
        corner = self.command("construct_corner", face=2, other=1, why="witness confirms")["result"]
        self.assertEqual(corner["projection"], [12, 0])
        self.assertEqual(corner["point"], [150, 60])
