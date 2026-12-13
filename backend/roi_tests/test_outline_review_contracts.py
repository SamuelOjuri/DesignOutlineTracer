from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import unittest

from pydantic import TypeAdapter, ValidationError

from backend.app.outline_review_models import (
    OutlineReviewContinue, OutlineReviewNeedsEvidence, OutlineReviewResponse, OutlineReviewStart,
)
from fake_outline_reviewer import FakeOutlineReviewer
from test_images import image_bytes


FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
VALID = json.loads((FIXTURES / "outline-review-valid.json").read_text(encoding="utf-8"))
INVALID = json.loads((FIXTURES / "outline-review-invalid.json").read_text(encoding="utf-8"))
RESPONSE = TypeAdapter(OutlineReviewResponse)


def parse(name, payload):
    schema = {"start": OutlineReviewStart, "available": OutlineReviewContinue,
              "unavailable": OutlineReviewContinue}.get(name)
    if schema:
        return schema.model_validate(payload)
    return RESPONSE.validate_python(payload)


def changed(fixture, path, value):
    # Invalid fixtures replace one field of a valid message, including nested arrays.
    payload = deepcopy(VALID[fixture])
    keys = [int(key) if key.isdigit() else key for key in path.split(".")]
    target = payload
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = value
    return payload


class ReviewContractTests(unittest.TestCase):
    def test_shared_valid_messages_round_trip(self):
        for name, payload in VALID.items():
            with self.subTest(name=name):
                self.assertEqual(parse(name, payload).model_dump(mode="json"), payload)

    def test_shared_invalid_messages(self):
        for case in INVALID:
            with self.subTest(case=case):
                payload = changed(**case)
                with self.assertRaises(ValidationError):
                    parse(case["fixture"], payload)

    def test_aggregate_png_limit_and_stroke_limit(self):
        available = VALID["available"]["evidence"][0]
        evidence = [dict(available, tile_id=name, png_bytes=7 * 1024 * 1024) for name in ("a", "b")]
        with self.assertRaises(ValidationError):
            parse("available", dict(VALID["available"], evidence=evidence))
        strokes = [dict(available["strokes"][0], id=f"line{i}") for i in range(4001)]
        with self.assertRaises(ValidationError):
            parse("available", changed("available", "evidence.0.strokes", strokes))

    def test_next_step_can_request_more_evidence(self):
        request = dict(VALID["needs_evidence"], request_id="resume-1", step=2, continuation_id="next-2")
        pending = RESPONSE.validate_python(request)
        reply = dict(VALID["unavailable"], request_id="resume-2", step=2, continuation_id="next-2")
        OutlineReviewContinue.model_validate(reply).check_request(pending)


class FakeReviewTests(unittest.TestCase):
    def setUp(self):
        self.start = OutlineReviewStart.model_validate(VALID["start"])
        self.pending = OutlineReviewNeedsEvidence.model_validate(VALID["needs_evidence"])
        self.now = 1_800_000_000_000
        self.reviewer = FakeOutlineReviewer(self.start.outline, self.start.upload_id, self.pending.tiles[0])

    @staticmethod
    def evidence(data):
        payload = deepcopy(VALID["available"])
        payload["evidence"][0].update(png_sha256=sha256(data).hexdigest(), png_bytes=len(data))
        return OutlineReviewContinue.model_validate(payload)

    def test_pause_and_finish_using_a_separate_png_part(self):
        paused = self.reviewer.start(self.start, self.now)
        self.assertEqual(paused.model_dump(mode="json"), VALID["needs_evidence"])
        data = image_bytes((80, 480))
        request = self.evidence(data)
        result = self.reviewer.resume(request, {"tile-1": data}, self.now + 30)
        self.assertEqual(result.model_dump(mode="json"), VALID["unchanged"])
        self.assertEqual(self.start.model_dump(mode="json"), VALID["start"])
        with self.assertRaisesRegex(ValueError, "no_pending_review"):
            self.reviewer.resume(request, {"tile-1": data}, self.now + 31)
        with self.assertRaisesRegex(ValueError, "review_context_mismatch"):
            self.reviewer.start(self.start, self.now + 32)

    def test_unavailable_evidence_retains_original_without_a_provider_call(self):
        self.reviewer.start(self.start, self.now)
        request = OutlineReviewContinue.model_validate(VALID["unavailable"])
        result = self.reviewer.resume(request, {}, self.now + 30)
        self.assertEqual(result.status, "inconclusive")
        self.assertEqual(result.proposals, [])
        self.assertEqual(result.run.provider_attempts, 0)
        self.assertTrue(result.warnings)

    def test_start_requires_the_original_upload_and_complete_input(self):
        for path, value in (("upload_id", "new-upload"), ("outline.boundary_notes", ""),
                            ("outline.roi.box_2d", [90, 80, 340, 340]), ("outline.vector_segments", [])):
            with self.subTest(path=path):
                start = parse("start", changed("start", path, value))
                with self.assertRaisesRegex(ValueError, "review_context_mismatch"):
                    self.reviewer.start(start, self.now)

    def test_shape_valid_but_stale_evidence_is_rejected(self):
        self.reviewer.start(self.start, self.now)
        for path, value in (("identity.upload_id", "new-upload"), ("identity.roi_id", "other"),
                            ("identity.source_image_hash", "c" * 64), ("identity.geometry_revision", 4),
                            ("identity.boundary_policy", "roof_deck"), ("identity.boundary_notes_hash", "d" * 64),
                            ("step", 2), ("continuation_id", "expired"), ("evidence.0.tile_id", "other")):
            with self.subTest(path=path):
                reply = parse("unavailable", changed("unavailable", path, value))
                with self.assertRaisesRegex(ValueError, "review_(step|tile)_mismatch"):
                    self.reviewer.resume(reply, {}, self.now + 1)
        with self.assertRaisesRegex(ValueError, "no_pending_review"):
            self.reviewer.resume(OutlineReviewContinue.model_validate(VALID["unavailable"]),
                                 {}, self.pending.expires_at_ms)

    def test_limits_and_bounds_are_specific_to_the_issued_tile(self):
        reply = OutlineReviewContinue.model_validate(VALID["available"])
        for path, value in (("tiles.0.source_bounds.top", 81), ("tiles.0.max_side_px", 400),
                            ("tiles.0.max_png_bytes", 1000), ("tiles.0.max_strokes", 0)):
            with self.subTest(path=path):
                pending = parse("needs_evidence", changed("needs_evidence", path, value))
                with self.assertRaisesRegex(ValueError, "review_tile_outside_request"):
                    reply.check_request(pending)

    def test_missing_substituted_or_wrong_image_is_rejected(self):
        self.reviewer.start(self.start, self.now)
        data = image_bytes((80, 480))
        for expected, parts in ((data, {}), (data, {"tile-1": data + b"x"}),
                                (image_bytes((80, 480), "JPEG"), None), (image_bytes((80, 481)), None)):
            with self.assertRaisesRegex(ValueError, "review_(parts|bytes|image)_mismatch"):
                self.reviewer.resume(self.evidence(expected), {"tile-1": expected} if parts is None else parts,
                                     self.now + 1)
