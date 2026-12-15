"""Synthetic tick dimensions in rotated source coordinates. No PDF text in the prompt."""
from copy import deepcopy
import json
from math import cos, sin
import unittest

from pydantic import ValidationError

from backend.app.outline_review_dimensions import detect_dimensions, validate_calibration
from backend.app.outline_review_geometry import audit_sections, matches_witness
from backend.app.outline_review_graph import StrokeIndex
from backend.app.outline_review_models import (
    DimensionLabel, OutlineReviewContinue, OutlineReviewStart, ReviewCalibration, ReviewIdentity, ReviewTile,
)
from test_outline_review_contracts import FIXTURES, VALID
from test_outline_review_splice import point, proposal, strokes


FIXTURE = json.loads((FIXTURES / "outline-review-calibration.json").read_text(encoding="utf-8"))


def rotate(x, y):
    return 140+x*cos(.6)-y*sin(.6), 90+x*sin(.6)+y*cos(.6)


def fixture():
    # Horizontal measurement between two upright walls. The second native
    # wall is four pixels to the right of the original fitted side.
    roof = proposal(tuple(rotate(*p) for p in ((0, 0), (96, 0), (96, 100), (0, 100))))
    marks = [((0, -20), (100, -20)), ((-2, -22), (2, -18)), ((98, -22), (102, -18)),
             ((0, -22), (0, -1)), ((100, -22), (100, -1)), ((0, 0), (0, 100)), ((100, 0), (100, 100))]
    tile = ReviewTile(
        status="available", tile_id="source", width=350, height=350,
        source_bounds=dict(left=0, top=0, right=350, bottom=350), png_sha256="b"*64, png_bytes=5,
        source_to_tile=[1, 0, 0, 1, 0, 0], tile_to_source=[1, 0, 0, 1, 0, 0], vector_status="complete",
        strokes=strokes(*[tuple(rotate(*p) for p in path) for path in marks]),
        labels=[dict(id="pdf_text_1", value=1000, unit="mm", start=point(rotate(40, -22)), end=point(rotate(60, -22)))])
    calibration = ReviewCalibration.model_validate(FIXTURE["calibration"])
    return tile, roof, calibration


class DimensionTests(unittest.TestCase):
    def test_identifies_both_faces_in_a_rotated_view_and_scopes_current_evidence(self):
        tile, roof, calibration = fixture()
        result = detect_dimensions(tile, [roof], calibration, 10)
        self.assertEqual(result.annotation_ids, frozenset(f"s{i}" for i in range(5)))
        self.assertEqual([m.status for m in result.measurements], ["verified", "verified"])
        edge = next(s for s in audit_sections("scope", [roof], (0, 0, 350, 350), StrokeIndex(tile.strokes))
                    if s.kind == "edge" and s.indices[0] == 1)
        first, = result.for_section(edge, "view1")
        second, = result.for_section(edge, "view2")
        self.assertNotEqual(first.evidence_id, second.evidence_id)
        self.assertEqual(first.summary()["extension_id"], "s4")
        extension = tile.strokes[4]
        self.assertTrue(matches_witness(rotate(100, 0), rotate(100, 100), extension, 10))
        self.assertFalse(matches_witness(*edge.path, extension, 10))
        self.assertNotIn("pdf_text", str(first.summary()))

    def test_no_verified_face_without_both_ticks_witnesses_and_drawn_faces(self):
        for index in range(7):
            for missing in (True, False):
                with self.subTest(stroke=index, missing=missing):
                    tile, roof, calibration = fixture()
                    if missing:
                        tile.strokes.pop(index)
                    else:
                        tile.strokes[index].end_clipped = True
                    self.assertFalse(detect_dimensions(tile, [roof], calibration, 10).measurements)

    def test_unrelated_measurement_ambiguous_units_and_self_calibration_are_unverified(self):
        for condition in ("moved", "missing", "duplicate", "units", "unknown", "no_scale", "same_distance"):
            tile, roof, calibration = fixture()
            label = tile.labels[0]
            if condition == "moved":
                label.start.y += 22
                label.end.y += 22
            elif condition == "duplicate":
                tile.labels.append(label.model_copy(update={"id": "pdf_text_2"}))
            elif condition == "missing":
                tile.labels = []
            elif condition in ("units", "unknown"):
                label.unit = "m" if condition == "units" else "unknown"
            elif condition == "no_scale":
                calibration = None
            else:
                calibration = ReviewCalibration.model_validate(dict(
                    FIXTURE["calibration"], start=point(rotate(100, 0)), end=point(rotate(0, 0)), distance=1000))
            with self.subTest(condition=condition):
                verdicts = detect_dimensions(tile, [roof], calibration, 10).measurements
                self.assertEqual([m.status for m in verdicts], ["unverified", "unverified"])

    def test_conflict_truncation_and_ambiguous_components(self):
        tile, roof, calibration = fixture()
        tile.labels[0].value = 1030
        measurements = detect_dimensions(tile, [roof], calibration, 10).measurements
        self.assertEqual([m.status for m in measurements], ["conflict", "conflict"])
        self.assertEqual(measurements[0].residual_mm, 30)
        self.assertFalse(detect_dimensions(tile, [roof, roof.model_copy(update={"id": "other"})],
                                           calibration, 10).measurements)
        tile.vector_status = "truncated"
        self.assertFalse(detect_dimensions(tile, [roof], calibration, 10).measurements)

    def test_browser_fingerprint_and_stale_or_invalid_calibration(self):
        payload = dict(VALID["start"], schema_version="outline-review-2", calibration=FIXTURE["calibration"])
        start = OutlineReviewStart.model_validate(payload)
        self.assertEqual(ReviewIdentity.from_start(start).calibration_hash, FIXTURE["calibration_hash"])
        validate_calibration(start, (80, 80, 340, 340))
        with self.assertRaisesRegex(ValueError, "calibration_outside_region"):
            validate_calibration(start, (80, 80, 140, 140))
        for key, value in (("roi_revision", 4), ("page_id", "page-2"), ("source_image_hash", "b"*64),
                           ("roi_id", "stale"), ("roi_annotation_revision", 2), ("confirmed_single_scale", 1),
                           ("unit", ""), ("distance", float("inf")), ("tolerance_mm", 0)):
            with self.assertRaises(ValidationError, msg=key):
                OutlineReviewStart.model_validate(dict(payload, calibration={**payload["calibration"], key: value}))
        with self.assertRaises(ValidationError):
            OutlineReviewStart.model_validate(dict(payload, schema_version="outline-review-1"))

    def test_numeric_only_labels_are_versioned_bounded_and_unique(self):
        payload = deepcopy(VALID["available"])
        tile = payload["evidence"][0]
        label = FIXTURE["label"]
        tile["labels"] = [label]
        with self.assertRaises(ValidationError):
            OutlineReviewContinue.model_validate(payload)
        payload["schema_version"] = "outline-review-2"
        payload["identity"]["calibration_hash"] = FIXTURE["calibration_hash"]
        self.assertEqual(OutlineReviewContinue.model_validate(payload).model_dump(mode="json"), payload)
        for bad in ([dict(label, text="private")], [dict(label, value="2000")], [dict(label, id="attempt")],
                    [dict(label, start=point((100, 100)))], [label, label],
                    [dict(label, id=f"pdf_text_{i}") for i in range(65)]):
            tile["labels"] = bad
            with self.assertRaises(ValidationError):
                OutlineReviewContinue.model_validate(payload)
