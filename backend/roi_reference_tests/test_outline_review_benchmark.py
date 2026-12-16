"""End-to-end policy and artifact tests with synthetic first passes. No credentials or browser."""
from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from PIL import Image
from shapely.geometry import LineString, box

from backend.app.config import Settings
from backend.app.errors import RoiError
from backend.app.gemini import ProviderResult
from backend.app.models import PageContext
from backend.app.outline_review_models import OutlineReviewContinue
from backend.roi_reference import outline_review_archive as archive, outline_review_benchmark as benchmark
from backend.roi_reference.__main__ import main
from backend.roi_reference.contracts import ReferenceError
from backend.roi_reference.outline_review_capture import CallBudget, ReviewTrace, ScriptedProvider, run_pair
from backend.roi_reference.outline_review_stretches import score_stretches


STEP = [(100, 100), (300, 100), (300, 140), (296, 140), (296, 250), (300, 250), (300, 300), (100, 300)]
FLAT = [STEP[0], STEP[1], STEP[-2], STEP[-1]]
CASE = dict(case_id="private_case", job_id="private_job", split="development", tags=["test"],
            document="private.pdf", page_index=0, source_sha256="a"*64,
            boundary_policy="inner_parapet", roi_box=[0, 0, 1000, 1000])


def png(w, h):
    data = BytesIO()
    Image.new("RGB", (w, h), "white").save(data, format="PNG")
    return data.getvalue()


def segment(a, b):
    return dict(start=dict(x=a[0], y=a[1]), end=dict(x=b[0], y=b[1]))


class Renderer:
    def __init__(self, *args, points=STEP, visible="flat"):
        self.png = png(500, 500)
        self.visible = visible
        self.vectors = [segment(a, b) for a, b in zip(points, points[1:] + points[:1])]
        self.context = PageContext(document_id="doc", file_name="mock.pdf", page_id="page", page_index=0,
                                   source_image_hash=sha256(self.png).hexdigest(), source_width=500, source_height=500,
                                   render_scale=2, render_rotation=0, render_version="test", pdf_view_box=[0, 0, 250, 250])
        self.last_render_ms = 12.

    def evidence(self, pending):
        evidence, parts = [], {}
        for tile in pending.tiles:
            bounds = tile.source_bounds
            x, y, r, b = bounds.left, bounds.top, bounds.right, bounds.bottom
            scale = tile.max_side_px / max(r-x, b-y)
            w, h = round((r-x)*scale), round((b-y)*scale)
            sx, sy = w/(r-x), h/(b-y)
            # A raster-only first window has no authoritative local strokes.
            # On zoom the reviewer sees the straight wall, both paths or a genuine recess.
            lines = []
            if pending.step > 1:
                if self.visible in ("step", "both"):
                    lines.extend(self.vectors)
                if self.visible in ("flat", "both"):
                    lines.extend(segment(a, b) for a, b in zip(FLAT, FLAT[1:] + FLAT[:1]))
            strokes = [dict(id=f"s{i}", start_clipped=False, end_clipped=False, **line)
                       for i, line in enumerate(lines)
                       if LineString([(p["x"], p["y"]) for p in line.values()]).intersects(box(x, y, r, b))]
            data = parts[tile.tile_id] = png(w, h)
            evidence.append(dict(tile_id=tile.tile_id, status="available", source_bounds=bounds, width=w, height=h,
                                 source_to_tile=[sx, 0, 0, sy, -sx*x, -sy*y],
                                 tile_to_source=[1/sx, 0, 0, 1/sy, x, y], png_sha256=sha256(data).hexdigest(),
                                 png_bytes=len(data), vector_status="complete" if lines else "raster_only",
                                 strokes=strokes))
        return OutlineReviewContinue(request_id=uuid4().hex, schema_version=pending.schema_version, step=pending.step,
                                     identity=pending.identity, continuation_id=pending.continuation_id,
                                     evidence=evidence), parts


class Provider:
    def __init__(self, points=STEP, retry=False):
        self.points = points
        self.retry = retry
        self.outlines = 0
        self.turns = []

    async def generate_with_context(self, image, prompt, schema, context_image):
        self.outlines += 1
        if self.retry and self.outlines == 1:
            raise RoiError("provider_transport_error", 502, True)
        return ProviderResult(json.dumps(dict(roi_too_tight=False, polygons=[
            dict(points=[dict(x=2*x, y=2*y) for x, y in self.points])] if self.points else [])))

    async def generate_outline_review(self, observation, images, *, final_only):
        self.turns.append((observation, final_only))
        return await ScriptedProvider({}, "").generate_outline_review(observation, images, final_only=final_only)

    async def close(self):
        pass


class OfflineFixture(ScriptedProvider):
    def __init__(self):
        super().__init__(dict(captured_at="2026-12-08"), "")

    async def generate_with_context(self, *args):
        return await Provider().generate_with_context(*args)


class PairTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.settings = Settings(outline_review_enabled=True)

    def test_archived_gain_needs_the_same_reply_empty_control_and_delivered_correction(self):
        match = dict(arm="B", pair_id="first", stretch_id="wall", problem=True, initial=True, delivered=True)
        report = dict(case_id="case", input_sha256="input", page_sha256="page", request_sha256="request",
                      render_version="renderer", reference={}, rows=[
                          dict(capture="first", reply_sha256="reply", base=dict(points=STEP),
                               B=dict(menus=[dict(paths=[dict(original=True, rejection=None)])])),
                          dict(capture="second", failure="malformed_output")],
                      stretches={"5px": dict(labels_sha256="labels", rows=[match])})
        control = deepcopy(report)
        self.assertEqual(archive.compare(report, control), {"5px": [("first", "wall")]})
        for field in ("initial", "delivered", "problem"):
            with patch.dict(match, {field: False}):
                self.assertEqual(archive.compare(report, control), {"5px": []})
        for field in ("reply_sha256", "base"):
            with patch.dict(control["rows"][0], {field: "changed"}):
                with self.assertRaisesRegex(ReferenceError, "archive_first_pass_mismatch"):
                    archive.compare(report, control)
        with patch.dict(control["stretches"]["5px"], labels_sha256="changed"):
            with self.assertRaisesRegex(ReferenceError, "archive_label_mismatch"):
                archive.compare(report, control)
        control["rows"][0]["B"]["menus"][0]["paths"].append(dict(original=False, rejection=None))
        with self.assertRaisesRegex(ReferenceError, "archive_control_already_offered_options"):
            archive.compare(report, control)

    async def test_archive_reparses_saved_text_and_refuses_changed_crop_without_using_answers(self):
        folder = self.root / "captures" / CASE["case_id"]
        folder.mkdir(parents=True)
        crop = dict(x=0, y=0, width=500, height=500, inference_width=500, inference_height=500)
        meta = dict(case_id=CASE["case_id"], captured_at="2026-01-01T12:00", crop=crop, model="gemini-4-neon",
                    prompt_version="old", finish_reason="STOP")
        raw = await Provider().generate_with_context(b"", "", {}, b"")
        for name, text in (("first", raw.text), ("second", "bad")):
            (folder / f"{name}.json").write_text(json.dumps(meta))
            (folder / f"{name}.txt").write_text(text)
        with (patch("backend.roi_reference.outline_benchmark.PRIVATE", self.root),
              patch("backend.roi_reference.outline_review_renderer.PdfJsRenderer", Renderer),
              patch.object(archive, "reviewed_development_references") as references):
            report = await archive.replay_archive(CASE, self.root, "2026-01-01")
            self.assertEqual(report["paid_attempts"], 0)
            first, second = report["rows"]
            self.assertEqual(len(first["A"]["rings"][0]), 8)
            self.assertTrue(first["B"]["menus"])
            self.assertEqual(first["A"]["rings"], first["B"]["rings"])
            self.assertEqual(second["failure"], "malformed_output")
            crop["width"] -= 1
            (folder / "first.json").write_text(json.dumps(meta))
            with self.assertRaisesRegex(ReferenceError, "archive_crop_mismatch"):
                await archive.replay_archive(CASE, self.root, "2026-01-01")
            references.assert_not_called()

    async def test_fixed_agent_and_preplanned_diagnostic_share_one_proposal_and_the_exact_menu(self):
        provider = Provider()
        budget = CallBudget(6)
        pair = await run_pair(CASE, Renderer(), provider, self.root / "test", self.settings, budget, equal_budget=True)
        self.assertEqual(provider.outlines, 1)
        self.assertEqual(budget.spent, 6)
        self.assertEqual([t[1] for t in provider.turns], [True, False, True, True, True])
        self.assertEqual(provider.turns[0][0], provider.turns[1][0])
        self.assertEqual(provider.turns[0][0], provider.turns[3][0])
        self.assertIn("provisional_decisions", provider.turns[-1][0])
        self.assertNotIn("private_", json.dumps(provider.turns))
        a, b, c, d = pair["arms"].values()
        self.assertEqual([arm["calls"] for arm in (a, b, c, d)], [1, 2, 3, 3])
        self.assertEqual(a["rings"], b["rings"])
        self.assertTrue(b["deferred"])
        self.assertEqual(len(a["rings"][0]), 8)
        self.assertEqual(len(c["rings"][0]), 4)
        self.assertEqual(c["rings"], d["rings"])
        self.assertEqual(c["diagnostics"]["validated"], 1)
        self.assertEqual(c["diagnostics"]["additional_views"], 1)
        # A mechanically valid change can be right for a straight wall and
        # wrong for a genuine return. Score both against the same capture.
        for reference, lost in ((FLAT, 0), (STEP, 4)):
            refs = {"private_case": dict(rings=[reference], approved=False)}
            report = benchmark.score_pairs([pair], refs)
            self.assertEqual(report["overall"]["C"]["lost_turns_2px"], lost)
            if lost:
                self.assertGreater(report["overall"]["C"]["iou"], .98)
                self.assertTrue(any(r["arm"] == "C" and "lost_turns_2px" in r["metrics"]
                                    for r in report["regressions"]))

    async def test_same_ambiguous_drawing_defers_independently_of_hidden_answer(self):
        for visible in ("both", "step", "flat"):
            pair = await run_pair(CASE, Renderer(visible=visible), OfflineFixture(), self.root / visible,
                                  self.settings, CallBudget(0), equal_budget=True, isolate=True,
                                  schema_version="outline-review-2")
            for arm in ("C", "D"):
                result = pair["arms"][arm]
                self.assertEqual(len(result["rings"][0]), 4 if visible == "flat" else 8)
                if visible == "both":
                    self.assertTrue(result["deferred"])
                    route = result["review_trace"][-1]["candidates"][1]
                    self.assertEqual(route["rejection"], "supported_return")
                    self.assertFalse(route["isolation"]["accepted"])
            for answer in (STEP, FLAT):
                report = benchmark.score_pairs([pair], {CASE["case_id"]: dict(rings=[answer], approved=False)})
                if visible == "both" or visible == "step":
                    self.assertEqual(report["overall"]["C"]["lost_turns_2px"],
                                     report["overall"]["A"]["lost_turns_2px"])

    async def test_script_only_changes_window_on_truncated_evidence(self):
        provider = ScriptedProvider({}, "")
        observation = dict(review_id="review", draft_revision=0,
                           proposals=[dict(proposal_id="proposal", edge_ids=list("abcdefgh"), points=STEP)],
                           issues=[dict(section_id="span", disputed_edges=[1, 2, 3])],
                           views=[dict(truncated=True, section_id="span", proposal_id="proposal")])
        response = await provider.generate_outline_review(observation, [], final_only=False)
        self.assertEqual(json.loads(response.text)["actions"][0]["section_id"], "c")

    async def test_targeted_policy_uses_recorded_join_or_face_and_one_window(self):
        trace = ReviewTrace("pair", "T")
        observation = dict(review_id="review", draft_revision=0,
                           proposals=[dict(proposal_id="p", edge_ids=["x", "edge"], corner_ids=["corner", "y"])],
                           views=[dict(view_id="view", section_id="span", proposal_id="p")])
        for cause, expected in [("parallel_face", "edge"), ("missing_connector", "corner")]:
            trace(dict(event="view", proposal_id="p", issue_id="span", view_id="view", blocking_reason=cause,
                       focus_edge=1, focus_corner=0))
            actions = json.loads(trace.target(observation).text)["actions"]
            self.assertEqual([a["section_id"] for a in actions], [expected])

    async def test_isolated_option_survives_and_labels_enter_only_at_scoring(self):
        pair = await run_pair(CASE, Renderer(), OfflineFixture(), self.root / "offline", self.settings,
                              CallBudget(0), equal_budget=True, targeted=True, isolate=True)
        self.assertEqual(set(pair["arms"]), set("ABCDT"))
        self.assertEqual(pair["arms"]["C"]["calls"], pair["arms"]["T"]["calls"])
        traces = pair["arms"]["C"]["review_trace"]
        self.assertEqual(traces[1]["previous_view_id"], traces[0]["view_id"])
        self.assertFalse(traces[0]["latest"])
        self.assertTrue(traces[1]["latest"])
        self.assertTrue(traces[1]["candidates"][1]["isolation"]["accepted"])
        labels = dict(schema_version="outline-review-stretches-1", stretches=[dict(
            case_id=CASE["case_id"], source_sha256=CASE["source_sha256"], stretch_id="s", reviewer="designer",
            status="draft", classification="correction_required", face="inner_parapet", tolerance_px=1.,
            association_px=8., scope=[list(p) for p in STEP[1:-1]], acceptable=[[list(p) for p in FLAT[1:-1]]],
        )])
        report = score_stretches([pair], [CASE], labels)
        row = report["overall"]["draft"]["C"]
        self.assertEqual((row["initial"], row["follow_up_gain"], row["displayed"]), (0, 1, 1))
        self.assertEqual(row["availability"]["fraction"], 1)
        self.assertIsNone(report["overall"]["confirmed"]["C"]["availability"]["fraction"])
        self.assertEqual(report["by_tag"]["test"], report["overall"])
        self.assertEqual(report["by_job"][CASE["job_id"]], report["overall"])
        self.assertEqual(benchmark.score_pairs([pair], {CASE["case_id"]: dict(
            rings=[FLAT], approved=False)})["overall"]["C"]["menus"]["counts"]["accepted"], 1)
        labels["stretches"][0]["source_sha256"] = "b"*64
        with self.assertRaisesRegex(ReferenceError, "stretch_source_mismatch"):
            score_stretches([pair], [CASE], labels)

    async def test_retries_reduce_review_allowance_and_never_overrun_global_cap(self):
        provider = Provider(retry=True)
        budget = CallBudget(4)
        pair = await run_pair(CASE, Renderer(), provider, self.root / "test", self.settings, budget, equal_budget=False)
        self.assertEqual(provider.outlines, 2)
        self.assertEqual([t[1] for t in provider.turns], [True, True])
        self.assertEqual(budget.spent, 4)
        self.assertEqual(pair["arms"]["C"]["calls"], 3)
        with self.assertRaises(RoiError):
            budget.reserve()

    async def test_no_outline_and_clean_outlines_are_included_without_review_dispatches(self):
        for name, points in (("empty", []), ("clean", FLAT)):
            provider = Provider(points)
            pair = await run_pair(CASE, Renderer(points=points), provider, self.root / name, self.settings,
                                  CallBudget(4), equal_budget=False)
            self.assertEqual(provider.turns, [])
            self.assertEqual(pair["arms"]["B"]["status"], "skipped")
            self.assertEqual(pair["arms"]["C"]["deferred"], not points)
            self.assertEqual(pair["arms"]["A"]["rings"], pair["arms"]["C"]["rings"])

    async def test_compare_frozen_replays_across_new_ids_and_reject_first_pass_drift(self):
        folders = []
        with patch.object(benchmark, "RUNS", self.root), patch(
                "backend.roi_reference.outline_review_renderer.PdfJsRenderer", Renderer):
            for name in ("control", "replay"):
                folder = self.root / name
                folder.mkdir()
                folders.append(folder)
                protocol = benchmark._protocol(self.settings, [CASE], "ABC", 1, "scripted", {}, 0)
                benchmark.write_json(folder / "protocol.json", protocol)
                benchmark.write_json(folder / "references.json", {"private_case": dict(rings=[FLAT], approved=False)})
                await benchmark._execute(folder, [CASE], self.settings, CallBudget(0), "ABC", 1,
                                         {CASE["case_id"]: [OfflineFixture()]}, None)
            protocol, _, pairs, _ = benchmark._read_run(folders[1])
            delta = benchmark._compare_replays(folders[1], protocol, pairs, folders[0])
            self.assertEqual(delta["pairs"], 1)
            self.assertFalse(any(sum(row.values()) for row in delta["by_arm"].values()))
            args = SimpleNamespace(command="outline-review-score", run=folders[1], assessments=None,
                                   costs=None, development_review=True)
            reviewed = {"private_case": dict(rings=[STEP], approved=True)}
            with patch.object(benchmark, "reviewed_development_references", return_value=reviewed):
                scored = benchmark.run_command(args)
            self.assertEqual(scored["overall"]["A"]["iou"], 1.)
            self.assertFalse(benchmark._read_run(folders[1])[1]["private_case"]["approved"])
            self.assertNotIn("private_case", Path(scored["report"]).with_suffix(".md").read_text(encoding="utf-8"))
            pairs[0]["arms"]["A"]["rings"] = []
            with self.assertRaisesRegex(ReferenceError, "replay_first_pass_mismatch"):
                benchmark._compare_replays(folders[1], protocol, pairs, folders[0])

    async def test_offline_study_scoring_billing_and_tamper_detection(self):
        protocol = benchmark._protocol(self.settings, [CASE], "ABC", 1, "live", {}, 4)
        benchmark.write_json(self.root / "protocol.json", protocol)
        benchmark.write_json(self.root / "references.json", {"private_case": dict(rings=[FLAT], approved=False)})
        with patch("backend.roi_reference.outline_review_renderer.PdfJsRenderer", Renderer):
            await benchmark._execute(self.root, [CASE], self.settings, CallBudget(4), "ABC", 1, {}, Provider())
        args = SimpleNamespace(command="outline-review-score", run=self.root, assessments=None, costs=None)
        with patch.object(benchmark, "RUNS", self.root), patch("backend.app.gemini.GeminiProvider") as provider:
            args.development_review = True
            with self.assertRaisesRegex(ReferenceError, "development_review_requires_scripted_run"):
                benchmark.run_command(args)
            args.development_review = False
            report = benchmark.run_command(args)
            self.assertEqual(report["overall"]["C"]["iou"], 1)
            self.assertIsNone(report["overall"]["A"]["mean_cost_usd"])
            self.assertFalse(report["gates"]["eligible_for_pilot_review"])
            args.costs = self.root / "costs-template.json"
            with self.assertRaisesRegex(ReferenceError, "incomplete_cost"):
                benchmark.run_command(args)
            keys = json.loads(args.costs.read_text())
            args.costs.write_text(json.dumps(dict.fromkeys(keys, .1)))
            report = benchmark.run_command(args)
            self.assertAlmostEqual(report["total_billed_usd"], .4)
            self.assertAlmostEqual(report["overall"]["C"]["cost_usd"], .3)
            args.command, args.designers, args.seed = "outline-review-study", ["one", "two", "three"], 42
            self.assertEqual(benchmark.run_command(args)["tasks"], 3)
            tasks = json.loads((self.root / "study/tasks.json").read_text())
            self.assertEqual(tasks[0]["roi_box"], CASE["roi_box"])
            self.assertNotIn("document", tasks[0])
            self.assertNotIn("private_job", json.dumps(tasks))
            self.assertNotIn("private_case", Path(report["report"]).with_suffix(".md").read_text(encoding="utf-8"))
            next(self.root.glob("*/pair.json")).write_text("{}")
            with self.assertRaisesRegex(ReferenceError, "pair_changed"):
                benchmark.run_command(args)
            provider.assert_not_called()


class OptInTests(unittest.TestCase):
    def test_development_sign_off_and_targets_stay_out_of_generation(self):
        cases, refs = benchmark._development(["tp17202-north", "tp17202-south"])
        for case in cases:
            ref = refs[case["case_id"]]
            self.assertTrue(ref["approved"])
            self.assertIsNone(ref["mm_per_px"])
            self.assertIsNone(ref["tolerance_mm"])
            self.assertEqual(set(case), {"case_id", "job_id", "tags", "split", "document", "source_sha256",
                                         "page_index", "roi_box", "boundary_policy"})
            self.assertNotIn(ref["registration"]["reference_sha256"], json.dumps(case))
            self.assertNotIn(json.dumps(ref["rings"]), json.dumps(case))
        self.assertNotEqual(refs["tp17202-north"]["registration"]["roof_id"],
                            refs["tp17202-south"]["registration"]["roof_id"])

    def test_fail_closed_before_rendering_loading_secrets_or_creating_provider(self):
        for options, code in [([], "live_capture_not_authorized"),
                              (["--allow-live"], "live_capture_not_authorized"),
                              (["--allow-live", "--max-calls", "3"], "insufficient_call_cap_for_complete_pairs")]:
            out = StringIO()
            with redirect_stdout(out), patch.object(benchmark, "read_env_file") as env, patch(
                    "backend.app.gemini.GeminiProvider") as provider:
                self.assertEqual(main(["outline-review-capture", "--case", "tp17202-south",
                                       "--env-file", "missing", *options]), 2)
            self.assertEqual(json.loads(out.getvalue())["error"], code)
            env.assert_not_called()
            provider.assert_not_called()
