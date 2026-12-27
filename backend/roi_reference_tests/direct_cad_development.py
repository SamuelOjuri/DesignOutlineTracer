"""Explicit offline regression with private Development drawings. Excluded from synthetic discovery."""
import asyncio
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from shapely.geometry import LineString, box

from backend.roi_reference.direct_cad.agent import Agent, Limits
from backend.roi_reference.direct_cad.benchmark import StrokeControl, verify_run
from backend.roi_reference.direct_cad.cad import verify
from backend.roi_reference.direct_cad.conditional import ConditionalAgent
from backend.roi_reference.direct_cad.metrics import stretch_metrics, uncertainty, warning_breakdown
from backend.roi_reference.direct_cad.provider import read
from backend.roi_reference.direct_cad.score import reassess, sections
from backend.roi_reference.direct_cad.source import REGIONS, ROOT, prepare
from backend.roi_reference.outline_metrics import score_outline
from backend.roi_reference.outline_review_validation import reviewed_development_references


class DevelopmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.drawings = {r.case_id: prepare(r, cls.folder) for r in REGIONS}
        # Complete the drawing-only exercise before loading any earlier drafts or references.
        for side in ("north", "south"):
            agent = ConditionalAgent(cls.drawings[f"tp17202-{side}"], "inner_parapet", Limits(), cls.folder)
            setattr(cls, side, asyncio.run(agent.run(StrokeControl())))

    def test_terrace_competing_faces_and_continuity(self):
        drawing = self.drawings["251004-terrace"]
        region = drawing.walls.evidence(drawing.bounds, 18)["items"]
        head = drawing.walls.evidence((1350, 1215, 1670, 1260))["items"]
        ashp = next(f for f in head if f["span"] == [1371.12, 1241.84, 1656, 1241.84])
        east = next(f for f in region if f["span"] == [1656, 1241.84, 1656, 2448.08])
        base = next(f for f in region if f["span"] == [385.92, 2448.08, 1656, 2448.08])
        for face in (ashp, east, base):
            self.assertTrue(any(5 < abs(pair[1]) < 6 for pair in face["parallel"]))
        self.assertIn([east["id"], 1656, 1241.84, 0, 0, 0, 0], ashp["joins"])
        self.assertIn([base["id"], 1656, 2448.08, 0, 0, 0, 0], east["joins"])
        self.assertTrue(any(j[1] == 1371.12 and j[6] > 400 for j in ashp["joins"]))
        compact = ConditionalAgent(drawing, "inner_parapet", Limits(), self.folder).walls(drawing.bounds, 18)
        spans = [[w["id"], *w["span"]] for w in compact["items"]] + compact["linked_spans"]
        for face in (ashp, east, base):
            self.assertIn([face["id"], *face["span"]], spans)

    def test_tp17221_supported_return(self):
        drawing = self.drawings["tp17221-roof"]
        region = drawing.walls.evidence(drawing.bounds, 18)["items"]
        lower = next(f for f in region if f["span"] == [1788.96, 2351.12, 3240.72, 2351.12])
        step = next(t for t in lower["transitions"] if t[2] == "return")
        detail = drawing.walls.evidence((1750, 2330, 1820, 2650))["items"]
        connector = next(f for f in detail if f["id"] == step[0])
        self.assertAlmostEqual(connector["span"][3], 2619, delta=4)
        self.assertTrue(any(j[0] == step[1] and not any(j[3:]) for j in connector["joins"]))
        compact = ConditionalAgent(drawing, "inner_parapet", Limits(), self.folder).walls(drawing.bounds, 18)
        self.assertIn(step, next(w for w in compact["items"] if w["id"] == lower["id"])["transitions"])
        self.assertIn([step[0], *connector["span"]], compact["linked_spans"])

    def test_external_labels_and_native_detail_views(self):
        for key, width in (("tp17202-north", 1494), ("tp17202-south", 1569)):
            drawing = self.drawings[key]
            agent = Agent(drawing, "inner_parapet", Limits(), self.folder)
            readings = agent.dimensions(drawing.bounds, region=True)["items"]
            self.assertCountEqual([r["value"] for r in readings], [width, 3136])
            self.assertEqual(drawing.dimensions.calibration["status"], "consistent")
            self.assertFalse(drawing.dimensions.calibration["physical_verified"])
            for r in readings:
                self.assertEqual(len(r["faces"]), 2)
                label = LineString(r["text"])
                self.assertFalse(label.intersects(box(*drawing.bounds)))
                view = agent.inspect(dict(bounds=list(label.buffer(15).bounds)), [])
                self.assertEqual(view["renderer"], "pdfium")
                self.assertIn(r["id"], [row["id"] for row in view["dimensions"]["items"]])
                self.assertTrue(view["strokes"])

    def test_continuous_hypothesis_and_signed_exteriors(self):
        refs = reviewed_development_references([r.metadata() for r in REGIONS])
        self.assertEqual(self.south["turns"], 2)
        self.assertEqual(self.south["status"], "needs_review")
        first = self.south["trace"][0]
        self.assertEqual(first["requested"][0]["op"], "perimeter")
        self.assertFalse(any("error" in e for e in first["events"]))
        self.assertEqual(sum(e["action"]["op"] == "construct_corner" for e in first["events"]), 5)
        runs = [e["result"].get("run", {}) for e in first["events"]]
        projected, = [r for r in runs if r.get("measured_projection")]
        self.assertAlmostEqual(projected["projection"], 33.15, delta=.01)
        section, = [s for s in self.south["checks"]["verification"]["sections"]
                    if max(s.get("projection", [0])) > 12]
        self.assertEqual(section["classification"], "unresolved")
        self.assertEqual(section["rule"], "B04")
        self.assertIn(section["at"], [item["at"] for item in self.south["uncertain"] if "at" in item])
        score = score_outline(self.south["rings"], refs["tp17202-south"]["rings"])
        self.assertGreaterEqual(score.iou, .99)
        self.assertEqual(score.boundary_f1["2px"], 1)
        self.assertEqual(score.false_turns["2px"] + score.lost_turns["2px"], 0)
        for key, drawing in self.drawings.items():
            checks = verify(drawing, refs[key]["rings"][0], True)
            self.assertEqual(checks["status"], "valid")
            self.assertFalse(checks.get("dimensions", {}).get("issues"), key)

    def test_north_stops_at_change_of_direction_without_extending_the_witness(self):
        self.assertEqual(self.north["status"], "abstained")
        self.assertFalse(self.north["draft"])
        state = self.north["trace"][0]["observation"]
        join, = state["walls"]["measured_junctions"]
        self.assertEqual(join["status"], "over_limit")
        self.assertAlmostEqual(max(join["projection"]), 91.473, places=2)
        self.assertEqual(max(join["limits"]), 48)
        self.assertIn("91.473", self.north["reason"])
        # The witnessed straight stroke ends where two differently headed
        # strokes begin. The far endpoint belongs to neither a gap nor a snap.
        strokes = state["region_lines"]["strokes"]
        self.assertTrue(any(s[1:] == [647.52, 694.3192, 650.4, 645.5992] for s in strokes))
        self.assertTrue(any(s[1:] == [644.88, 747.8392, 647.52, 694.3192] for s in strokes))
        drawing = self.drawings["tp17202-north"]
        agent = ConditionalAgent(drawing, "inner_parapet", Limits(), self.folder)
        agent.walls(drawing.bounds, 18)
        a, b = join["faces"]
        with self.assertRaisesRegex(ValueError, "measured_projection_over_limit"):
            agent.construction.apply(dict(op="construct_corner", face=a, other=b, why="Test the full span"))
        self.assertFalse(agent.sketch.path)

    def test_same_frozen_drafts_smaller_requests(self):
        """Hold the drawing decisions fixed. Count serialized text bytes, not estimated tokens."""
        archive = ROOT / "live-ygbvgza5"
        verify_run(archive)
        totals = Counter()
        for key, drawing in self.drawings.items():
            for n in range(1, 4):
                frozen = read(archive / f"{key}-{n}-direct" / "result.json")
                ring, = frozen["rings"]
                actions = [dict(op="add" if i else "start", xy=p) for i, p in enumerate(ring)]
                actions.append(dict(op="close"))
                doubts = [dict(edge=f["edge"], reason=f["reason"]) for f in frozen["uncertain"] if f["reason"]]
                submit = dict(op="finish", evidence=frozen["evidence"], uncertain=doubts)
                results = []
                for phase, agent in ((5, Agent), (6, ConditionalAgent), (7, ConditionalAgent)):
                    async def respond(system, state, images):
                        text = json.dumps(state, separators=(",", ":"), allow_nan=False)
                        totals[phase, "bytes"] += len((system+text).encode())
                        totals[phase, "images"] += len(images)
                        return json.dumps(dict(actions=actions if state["turn"] == 1 else [submit]))

                    actor = agent(drawing, "inner_parapet", Limits(), self.folder, phase7=phase == 7)
                    result = asyncio.run(actor.run(respond))
                    self.assertEqual(result["turns"], 2, (key, n))
                    self.assertEqual(result["rings"], [ring], (key, n))
                    if key == "tp17221-roof" and phase == 7:
                        confirm = result["trace"][1]["observation"]
                        check, = confirm["checks"]["verification"]["precision_checks"]
                        self.assertEqual(check["at"], [3240.72, 1773.2])
                        self.assertAlmostEqual(check["offset_px"], 4.32)
                        self.assertTrue(check["parallel"]["interrupted"])
                        self.assertAlmostEqual(abs(check["parallel"]["offset_px"]), 5.28)
                        self.assertIn(check["reason"], [d["why"] for d in confirm["details"]])
                    results.append((result["status"], result["checks"]["verification"]["sections"],
                                    result["uncertain"]))
                self.assertEqual(results[0], results[1], (key, n))
                self.assertEqual(results[0], results[2], (key, n))
        for field in ("bytes", "images"):
            self.assertLess(totals[6, field], totals[5, field])
            self.assertLess(totals[7, field], totals[5, field])
        print("Frozen draft request totals", dict(totals))

    def test_both_disputed_joins_in_each_frozen_direct_attempt(self):
        archive = ROOT / "live-ygbvgza5"
        verify_run(archive)
        for key, drawing in self.drawings.items():
            for n in range(1, 4):
                row = read(archive / f"{key}-{n}-direct" / "result.json")
                checks = verify(drawing, row["rings"][0], True)
                issues = checks.get("dimensions", {}).get("issues", [])
                expected = {1: "dimension_face_conflict", 5: "dimension_continuation_unresolved"}
                self.assertEqual({i["edge"]: i["risk"] for i in issues},
                                 expected if key == "tp17202-south" else {}, (key, n))

    def test_warning_coverage_on_frozen_geometry(self):
        """Measure the verifier separately from the original agent's explicit deferrals."""
        archive = ROOT / "live-ygbvgza5"
        protocol = verify_run(archive)
        drafts = []
        for key, drawing in self.drawings.items():
            for n in range(1, 4):
                row = read(archive / f"{key}-{n}-direct" / "result.json")
                for mode, checked in reassess(drawing, row, "inner_parapet").items():
                    precision = checked["checks"]["verification"].get("precision_checks", [])
                    drafts.append((key, mode, row["rings"], uncertainty(checked, row["rings"]), precision))
        labels, _ = sections(reviewed_development_references(protocol["cases"]))
        if not any(label.tolerance_px == 5 for label in labels):
            self.skipTest("Private 5 px section labels are unavailable")
        counts, combined, east = Counter(), [], []
        for key, mode, rings, flags, precision in drafts:
            for label in labels:
                if label.case_id == key:
                    score = stretch_metrics(rings, label, flags, precision)
                    counts[label.tolerance_px, mode, score["ok"], score["flagged"]] += 1
                    if mode == "combined" and label.tolerance_px == 5:
                        combined.append(score)
                    if mode == "automatic" and label.tolerance_px == 2 and score["name"] == "east-to-south-return":
                        east.append(score)
        for mode in ("automatic", "combined"):
            self.assertEqual(counts[5, mode, False, True], 11)
            self.assertEqual(counts[5, mode, False, False], 0)
            self.assertEqual(counts[5, mode, True, True]+counts[5, mode, True, False], 13)
        self.assertLessEqual(counts[5, "automatic", True, True], 3)
        self.assertLessEqual(counts[5, "combined", True, True], 7)
        summary = warning_breakdown(combined)
        self.assertEqual(summary["correct_warning_sources"], dict(automatic=1, both=2, model=4, none=6))
        self.assertEqual(summary["correct_model_only_midpoint_outside"], 3)
        self.assertEqual(summary["correct_precision_checks"], 3)
        if any(label.tolerance_px == 2 for label in labels):
            self.assertEqual(counts[2, "automatic", False, True], 14)
            self.assertEqual(counts[2, "combined", False, True], 15)
            self.assertEqual(len(east), 3)
            self.assertTrue(all(not s["ok"] and s["precision_check"] and not s["flagged"] for s in east))
