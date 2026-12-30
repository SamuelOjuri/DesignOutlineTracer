"""Synthetic Phase 13 pack through production fitting and reference-only scoring."""
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image
from pydantic import ValidationError

from backend.app.models import PageContext
from backend.roi_reference.direct_cad import phase13_capture as trial
from backend.roi_reference.direct_cad import phase13_plan as plan
from backend.roi_reference.direct_cad import phase13_score as scoring
from backend.roi_reference.direct_cad.provider import read, write
from backend.roi_reference.outline_review_validation import audit_validation


RING = [[40, 40], [160, 40], [160, 160], [40, 160]]


def pack(root, i, cohort="blind", split="held_out_candidate", approved=True):
    folder = root / str(i)
    (folder / "inputs").mkdir(parents=True)
    (folder / "references").mkdir()
    pdf = f"sample {i}".encode()
    (folder / "inputs/source.pdf").write_bytes(pdf)
    sample = dict(schema_version="1.1", sample_id=f"sample-{i}", project_id=f"project-{i}", split=split,
                  designer_approval="approved" if approved else "pending",
                  benchmark_eligible=approved, benchmark_status="approved" if approved else "pending_designer_review",
                  input=dict(file="source.pdf", sha256=sha256(pdf).hexdigest(), rotation_deg=0,
                             pre_marked_scope=cohort == "marked", page_index=0, page_count=1, media_box_pt=[0, 0, 100, 100]),
                  coordinates=dict(page_px=dict(unit="px", order=["x", "y"], axes=["right", "down"],
                                                pdfjs_scale=2, viewport_size_px=[200, 200])),
                  roofs=[dict(id="secret-roof", exterior=dict(page_px=RING))])
    if cohort == "existing_scheme":
        sample["benchmark_category"] = "existing_tapered_scheme"
    if approved:
        sample["blind_architectural_benchmark_eligible"] = cohort == "blind"
    path = folder / "references/test_reference.json"
    write(path, sample)
    return path


def configured(samples):
    data = plan.template(samples)
    for case in data["cases"]:
        case.update(roi_box=[0, 0, 1000, 1000], input_only_roi=True, boundary_policy="inner_parapet")
    return data


def renderer(document, source_sha256, page_index, roi_box, output, *, dimension_evidence):
    buffer = BytesIO()
    Image.new("RGB", (200, 200), "white").save(buffer, "PNG")
    png = buffer.getvalue()
    ctx = PageContext(document_id="document_"+source_sha256, file_name=document.name, page_id="page",
                      page_index=page_index, source_image_hash=sha256(png).hexdigest(), source_width=200,
                      source_height=200, render_version="pdfjs-test", render_scale=2, render_rotation=0,
                      pdf_view_box=[0, 0, 100, 100])
    vectors = [dict(start=dict(x=x, y=y), end=dict(x=u, y=v)) for (x, y), (u, v) in zip(RING, RING[1:]+RING[:1])]
    return SimpleNamespace(context=ctx, png=png, vectors=vectors,
                           native=dict(construction=dict(version="v9", strokes=vectors)) if dimension_evidence else None)


def response(*, model, contents, config):
    points = [dict(x=x*5, y=y*5) for x, y in RING]
    text = json.dumps(dict(polygons=[dict(points=points)], roi_too_tight=False))
    part = SimpleNamespace(text=text, thought=False)
    candidate = SimpleNamespace(finish_reason=SimpleNamespace(value="STOP"), content=SimpleNamespace(parts=[part]))
    usage = SimpleNamespace(prompt_token_count=500, total_token_count=600,
                            candidates_token_count=80, thoughts_token_count=20)
    return SimpleNamespace(usage_metadata=usage, candidates=[candidate])


class PackTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_eight_pinned_references_work_without_extra_approvals_or_cohort_overrides(self):
        paths = [pack(self.root, i, cohort, approved=False) for i, cohort in
                 enumerate(["blind"]*4 + ["marked"]*3 + ["existing_scheme"])]
        for i in (8, 9):
            pack(self.root, i, split="reference_only")
        with patch.object(plan, "APPROVED", {trial.fingerprint(p) for p in paths}):
            samples = plan.approved_pack(self.root)
            report = plan.audit(samples)
            self.assertEqual([report[k] for k in ("total", "jobs", "approved_samples", "reference_only")],
                             [10, 10, 8, 2])
            self.assertEqual(audit_validation(self.root)["eligible"], 0)
            data = configured(samples)
            self.assertEqual(len(data["cases"]), 8)
            self.assertNotIn("designers", data)
            self.assertNotIn("reviewer", data["cases"][0])
            cases, refs = plan.select(samples, plan.Plan.model_validate(data))
            self.assertEqual(Counter(c["cohort"] for c in cases), dict(unclassified=4, marked=3, existing_scheme=1))
            self.assertNotIn("secret", json.dumps(cases))
            self.assertEqual(len(refs), 8)
            self.assertTrue(all(r["rings"] == [RING] for r in refs.values()))
            with patch.dict(data["cases"][4], cohort="blind"), self.assertRaises(ValidationError):
                plan.Plan.model_validate(data)
            paths[0].write_bytes(paths[0].read_bytes()+b" ")
            (self.root / "1/inputs/source.pdf").write_bytes(b"changed")
            changed = plan.approved_pack(self.root)
            self.assertEqual(plan.audit(changed)["approved_samples"], 6)
            with self.assertRaisesRegex(ValueError, "ineligible"):
                plan.select(changed, plan.Plan.model_validate(data))

    def test_no_silent_omissions_unverified_inputs_or_duplicate_scopes(self):
        pack(self.root, 1)
        pack(self.root, 2)
        samples = plan.approved_pack(self.root)
        data = configured(samples)
        case = data["cases"][0]
        for changes in [dict(input_only_roi=False),
                        dict(reference_sha256="a"*64), dict(tags=["cohort:blind"])]:
            with patch.dict(case, **changes), self.assertRaisesRegex(ValueError, "unconfirmed"):
                plan.select(samples, plan.Plan.model_validate(data))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            plan.select(samples, plan.Plan.model_validate(dict(data, cases=[*data["cases"], case])))
        data["cases"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            plan.select(samples, plan.Plan.model_validate(data))
        data["excluded"] = {"sample-2": "Calibration unresolved"}
        self.assertEqual(len(plan.select(samples, plan.Plan.model_validate(data))[0]), 1)
        with patch.dict(case, mm_per_px=10), self.assertRaises(ValidationError):
            plan.Plan.model_validate(data)

    def test_assembled_reference_takes_precedence_over_internal_roof_sections(self):
        path = pack(self.root, 1)
        sample = read(path)
        exterior = [[10, 10], [180, 10], [180, 190], [10, 190]]
        write(path, dict(sample, combined_footprint=dict(exterior=dict(page_px=exterior))))
        samples = plan.approved_pack(self.root)
        data = configured(samples)
        case, = data["cases"]
        self.assertTrue(case["combined_footprint"])
        self.assertEqual(case["roof_ids"], [])
        inputs, refs = plan.select(samples, plan.Plan.model_validate(data))
        self.assertEqual(refs[case["case_id"]]["rings"], [exterior])
        self.assertNotIn(json.dumps(exterior), json.dumps(inputs))

    def test_optional_geometry_never_changes_the_score_and_reference_edges_supply_the_warning_proxy(self):
        def proposal(ring):
            return dict(points=[dict(x=x, y=y) for x, y in ring],
                        edges=[dict(index=i, ambiguous=i == 0, source="vector") for i in range(len(ring))])

        case = dict(case_id="roof", job_id="job", tags=[])
        ref = dict(rings=[RING], mm_per_px=10, tolerance_mm=50)
        wrong = [*RING[:2], [160, 150], [40, 150]]
        result = dict(proposals=[proposal(wrong)], measured_alternative=proposal(RING), status="needs_review",
                      calls=0, slot=1, cost_usd=.04, duration_ms=2000)
        row = scoring.evaluate(case, ref, "pair-1", 1, "B", result)
        self.assertLess(row["iou"], 1)
        self.assertEqual(row["measured"]["iou"], 1)
        summary = scoring.summarize([row])
        self.assertEqual(summary["corridor_5px"]["total"], 4)
        self.assertEqual(summary["corridor_5px"]["correct_flagged"], 1)
        self.assertIn("physical_tolerance", scoring.missed_targets(summary, None))
        self.assertEqual(summary["outside_tolerance"], 1)
        two = dict(ref, rings=[RING, [[200, 40], [250, 40], [250, 90], [200, 90]]])
        self.assertEqual(scoring.geometry([RING], two)["missing_component_ids"], [1])


class TrialTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(trial, "RUNS", root / "runs"))
        self.render = self.enterContext(patch.object(trial, "PdfJsRenderer", side_effect=renderer))
        self.models = AsyncMock()
        self.models.count_tokens.return_value = SimpleNamespace(total_tokens=500)
        self.models.generate_content.side_effect = response
        client = Mock(aio=SimpleNamespace(models=self.models, aclose=AsyncMock()))
        self.client = self.enterContext(patch.object(trial, "live_client", return_value=client))
        pack(root, 0)
        pack(root, 1)
        pack(root, 2, "marked")
        self.samples = plan.approved_pack(root)
        self.data = configured(self.samples)
        self.data["cases"][0]["check_hybrid"] = True

    async def freeze(self):
        info = await trial.freeze(self.samples, plan.Plan.model_validate(self.data))
        self.client.assert_not_called()
        self.assertEqual(info["max_calls"], 19)
        self.assertEqual(self.render.call_count, 3)
        return Path(info["directory"])

    async def test_service_rejects_changed_frozen_request_before_sending(self):
        provider = AsyncMock()
        bridge = trial.ServiceProvider(provider, {"request_hash": "different"})
        with self.assertRaisesRegex(ValueError, "request_changed"):
            await bridge.generate_with_context(b"crop", "prompt", {}, b"overview")
        provider.assert_not_awaited()

    async def test_blocked_before_dispatch_or_unfreezing(self):
        directory = await self.freeze()
        for allow, calls, usd in [(False, 19, 5), (True, 18, 5), (True, 19, 3), (True, 19, float("nan"))]:
            with self.assertRaises(ValueError):
                await trial.capture(directory, allow_live=allow, max_calls=calls, max_usd=usd)
        with self.assertRaises(FileNotFoundError):
            scoring.score(directory)
        (directory / "0.png").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "frozen"):
            await trial.capture(directory, allow_live=True, max_calls=19, max_usd=5)
        self.client.assert_not_called()

    async def test_service_pairing_and_automatic_reference_scoring(self):
        directory = await self.freeze()
        await trial.capture(directory, allow_live=True, max_calls=19, max_usd=5)
        protocol, results = trial.verified(directory)
        self.assertEqual(self.models.count_tokens.await_count, 19)
        prompts = [c.kwargs["contents"][0].text for c in self.models.generate_content.await_args_list]
        self.assertEqual(len(prompts), 19)
        self.assertEqual(sum("B08" in text for text in prompts), 9)
        self.assertNotIn("secret", str(prompts))
        self.assertNotIn("project-", str(prompts))
        for i, case in enumerate(protocol["cases"]):
            self.assertEqual(case["observations"]["A"], case["observations"]["B"])
            order = [b["live"] for b in protocol["blocks"] if b["index"] == i]
            self.assertEqual(order, [order[0], order[0][::-1], order[0]])
        for n in range(9):
            pair = results[f"pair-{n}"]
            self.assertEqual(pair["A"]["slot"], pair["B"]["slot"])
            self.assertNotEqual(pair["A"]["slot"], pair["C"]["slot"])
            self.assertNotIn("checks", pair["A"]["proposals"][0])
            self.assertIn("checks", pair["B"]["proposals"][0])
        self.assertNotIn("designers", protocol)
        self.assertNotIn("secret-roof", json.dumps(protocol))
        output = scoring.score(directory)
        report = read(Path(output["report"]))
        self.assertEqual(report["generations"], 19)
        self.assertAlmostEqual(report["estimated_usd"], 19*.003)
        main, marked = (report["cohorts"][name] for name in ("blind", "marked"))
        self.assertEqual(main["overall"]["B"]["attempts"], 6)
        self.assertEqual(main["hybrid_service_checks"]["attempts"], 1)
        self.assertEqual(main["overall"]["B"]["iou"], 1)
        self.assertEqual(main["overall"]["C"]["complete_2px"], 6)
        self.assertEqual(main["overall"]["A"]["calibrated_attempts"], 0)
        self.assertIsNone(main["overall"]["A"]["physical_f1"])
        self.assertEqual(main["comparisons"]["B-A"]["interval_95"]["iou"], [0., 0.])
        self.assertEqual(main["missed_targets"]["B"], [])
        self.assertEqual(marked["overall"]["C"]["attempts"], 3)
        for field in ("unassessed", "designers", "elapsed_saving_pct", "manual_rebuild", "unnecessary_rate"):
            self.assertNotIn(field, json.dumps(report))
        with self.assertRaises(FileExistsError):
            await trial.capture(directory, allow_live=True, max_calls=19, max_usd=5)
        self.assertEqual(self.models.generate_content.await_count, 19)
        (directory / "pair-1-A/call-1.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "capture_changed"):
            scoring.score(directory)

    async def test_failed_generation_counts_against_reference_and_tampering_blocks_rescoring(self):
        directory = await self.freeze()
        self.models.generate_content.side_effect = TimeoutError
        await trial.capture(directory, allow_live=True, max_calls=19, max_usd=5)
        output = scoring.score(directory)
        report = read(Path(output["report"]))
        self.assertEqual(report["generations"], 19)
        self.assertIsNone(report["estimated_usd"])
        for name, row in report["cohorts"]["blind"]["overall"].items():
            self.assertEqual(row["failed"], 6)
            self.assertEqual(row["missing_components"], 6)
            self.assertEqual(row["lost_turns_2px"], 24)
            self.assertEqual(row["iou"], 0)
            self.assertIsNone(row["estimated_usd_per_valid"])
        self.assertIn("missing_components", output["missed_targets"]["blind"]["B"])
        (directory / "references.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "frozen"):
            scoring.score(directory)
