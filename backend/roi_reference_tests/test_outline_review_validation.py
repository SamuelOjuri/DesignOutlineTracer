"""Synthetic validation bundles. The private job pack is never needed in CI."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from backend.roi_reference.contracts import ReferenceError
from backend.roi_reference.outline_benchmark import OutlineManifest
from backend.roi_reference.outline_review_validation import (audit_validation, load_validation,
                                                             reviewed_development_references)


class ValidationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.selection = self.root / "selection.json"
        self.ring = [[4, 7], [94, 7], [94, 45], [4, 45]]
        self.sample = dict(
            sample_id="A_01.02", project_id="A", schema_version="1.1", split="held_out_candidate",
            designer_approval="approved", benchmark_eligible=True, benchmark_status="approved",
            blind_architectural_benchmark_eligible=True,
            input=dict(file="plan.pdf", sha256=sha256(b"pdf").hexdigest(), rotation_deg=90,
                       page_index=0, page_count=1, media_box_pt=[-15, 0, 15.4, 50.1]),
            coordinates=dict(page_px=dict(unit="px", order=["x", "y"], axes=["right", "down"],
                                          pdfjs_scale=2, viewport_size_px=[100.2, 60.8])),
            roofs=[dict(id="R1", exterior=dict(cad_mm=[[5000, 3000]], page_px=self.ring),
                        penetrations=["secret"], net_exterior=dict(page_px=[]))],
            provenance=dict(notes="secret"), project_title="secret",
        )
        self.area = dict(case_id="area-1", sample_id=self.sample["sample_id"], roi_box=[0, 0, 990, 900],
                         boundary_policy="roof_deck", mm_per_px=10, tolerance_mm=50, reviewer="secret",
                         reviewed_on="2026-12-15", roof_ids=["R1"])
        self.save()

    def save(self, name="package", **updates):
        package = self.root / name
        for path in ("inputs", "references"):
            (package / path).mkdir(parents=True, exist_ok=True)
        (package / "inputs/plan.pdf").write_bytes(b"pdf")
        (package / "references/test_reference.json").write_text(json.dumps(self.sample | updates))

    def load(self, cohort="blind", **changes):
        selection = dict(schema_version="outline-review-validation-1", cohort=cohort, cases=[self.area | changes])
        self.selection.write_text(json.dumps(selection))
        return load_validation(self.root, self.selection)

    def test_read_rotated_fractional_frame_and_keep_reference_out_of_case(self):
        cases, refs = self.load()
        self.assertEqual(cases[0]["source_size"], [100, 60])
        self.assertEqual(cases[0]["source_rotation"], 90)
        self.assertEqual(cases[0]["job_id"], "A")
        self.assertEqual(cases[0]["roi_box"], self.area["roi_box"])  # even when clipped
        self.assertEqual(refs["area-1"]["rings"], [self.ring])
        self.assertEqual(refs["area-1"]["mm_per_px"], 10)
        self.assertTrue(refs["area-1"]["approved"])
        for private in ("secret", "roof_ids", "R1", "tolerance_mm", "page_px", json.dumps(self.ring)):
            self.assertNotIn(private, json.dumps(cases))

    def test_missing_flags_pending_and_reference_only_never_reach_capture(self):
        for updates in [dict(designer_approval="pending"), dict(benchmark_status="review_required"),
                        dict(benchmark_eligible=False), dict(blind_architectural_benchmark_eligible=False),
                        dict(split="reference_only")]:
            with self.subTest(updates=updates):
                self.save(**updates)
                self.assertEqual(audit_validation(self.root)["eligible"], 0)
                with self.assertRaisesRegex(ReferenceError, "ineligible"):
                    self.load()
        del self.sample["benchmark_eligible"]
        self.save(schema_version="1.0", roofs=[])  # audit does not examine holdout geometry
        report = audit_validation(self.root)
        self.assertEqual((report["pending"], report["eligible"]), (1, 0))

    def test_marked_and_existing_scheme_are_exclusive_cohorts(self):
        self.save(input=self.sample["input"] | dict(pre_marked_scope=True))
        with self.assertRaisesRegex(ReferenceError, "ineligible"):
            self.load()
        self.assertIn("cohort:marked", self.load("marked")[0][0]["tags"])
        self.save(benchmark_category="existing_tapered_scheme")
        with self.assertRaisesRegex(ReferenceError, "ineligible"):
            self.load("marked")
        self.assertIn("cohort:existing_scheme", self.load("existing_scheme")[0][0]["tags"])

    def test_unsupported_frame_hash_or_path_fails_closed(self):
        self.save(input=self.sample["input"] | dict(rotation_deg=0))
        with self.assertRaisesRegex(ReferenceError, "invalid_validation_frame"):
            self.load()
        self.save(input=self.sample["input"] | dict(file="../references/answer.pdf"))
        with self.assertRaisesRegex(ReferenceError, "invalid_validation_pdf_path"):
            self.load()
        self.save(input=self.sample["input"] | dict(sha256="a"*64))
        self.assertEqual(audit_validation(self.root)["hash_mismatches"], 1)
        with self.assertRaisesRegex(ReferenceError, "ineligible"):
            self.load()

    def test_approved_reference_requires_explicit_scope_units_and_valid_geometry(self):
        for changes in [dict(roi_box=[]), dict(tolerance_mm=0), dict(mm_per_px=-2),
                        dict(roof_ids=[]), dict(combined_footprint=True), dict(roof_ids=["R1", "R1"])]:
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.load(**changes)
        with self.assertRaisesRegex(ReferenceError, "roof_ids"):
            self.load(roof_ids=["R2"])
        a, b, c, d = self.ring
        self.save(roofs=[dict(id="R1", exterior=dict(page_px=[a, c, b, d]))])
        with self.assertRaisesRegex(ReferenceError, "exteriors"):
            self.load()

    def test_assembled_footprint_is_an_alternative_to_roof_sections(self):
        part = dict(exterior=dict(page_px=self.ring[:3]), holes=["private"])
        for footprint in (part, dict(components=[part])):
            self.save(combined_footprint=footprint)
            _, refs = self.load(roof_ids=[], combined_footprint=True)
            self.assertEqual(refs["area-1"]["rings"], [self.ring[:3]])

    def test_project_revisions_are_one_job_and_cannot_change_groups(self):
        self.save("another", sample_id="A_01.03")
        report = audit_validation(self.root)
        self.assertEqual((report["total"], report["jobs"]), (2, 1))
        self.save("another", sample_id="A_01.03", project_group="B")
        with self.assertRaisesRegex(ReferenceError, "inconsistent_validation_job"):
            self.load()

    def test_development_project_with_new_input_revision_remains_excluded(self):
        self.save(project_id="TP17202", project_group="TP17202_revision_B")
        self.assertIn("development_source", audit_validation(self.root)["samples"][0]["reasons"])
        with self.assertRaisesRegex(ReferenceError, "ineligible"):
            self.load()

    def test_reviewed_development_exterior_is_pinned_separately_from_raw_pack_approval(self):
        sid = self.sample["sample_id"]
        folder = self.root / f"{sid}_validation"
        roof = self.sample["roofs"][0]
        roof.update(boundary_convention="inner_parapet")
        roof["exterior"]["vertex_count"] = 4
        self.sample["coordinates"]["cad_mm_to_page_px"] = {"nominal_scale_px_per_mm": .1}
        self.save(folder.name, split="development", designer_approval="pending",
                  benchmark_eligible=False, provenance={"case_id": "north"})
        path = folder / "references" / f"{sid}_reference.json"
        (folder / "references/test_reference.json").rename(path)
        registration = dict(sample_id=sid, roof_id="R1", reference_sha256=sha256(path.read_bytes()).hexdigest(),
                            nominal_mm_per_px=10)
        case = dict(split="development", source_sha256=self.sample["input"]["sha256"], page_index=0,
                    boundary_policy="inner_parapet", roi_box=[0, 0, 1000, 1000])
        entry = dict(**case, id="north", document="example.pdf", tags=[], status="reviewed",
                     review=dict(reviewer="designer", reviewed_on="2026-12-15"),
                     reference=dict(method="registered", polygons=[self.ring], registration=registration))
        manifest = OutlineManifest(schema_version="outline-evaluation-v1", policy_status="draft",
                                   render={"scale": 2}, cases=[entry])
        replay = dict(**case, case_id="north")
        with patch("backend.roi_reference.outline_review_validation.load_outline_manifest", return_value=manifest):
            refs = reviewed_development_references([replay], self.root)
            self.assertTrue(refs["north"]["approved"])
            self.assertEqual(refs["north"]["rings"], [self.ring])
            self.assertIsNone(refs["north"]["mm_per_px"])
            self.assertIsNone(refs["north"]["tolerance_mm"])
            self.assertNotIn("secret", json.dumps(refs))
            for changes in [dict(split="held_out"), dict(page_index=1), dict(boundary_policy="roof_deck"),
                            dict(source_sha256="a"*64), dict(roi_box=[10, 10, 900, 900])]:
                with self.assertRaisesRegex(ReferenceError, "development_case_mismatch"):
                    reviewed_development_references([replay | changes], self.root)
            manifest.cases[0].reference.polygons[0].reverse()
            with self.assertRaisesRegex(ReferenceError, "development_exterior_mismatch"):
                reviewed_development_references([replay], self.root)
            manifest.cases[0].reference.polygons[0].reverse()
            path.write_bytes(path.read_bytes() + b" ")
            with self.assertRaisesRegex(ReferenceError, "development_source_mismatch"):
                reviewed_development_references([replay], self.root)
