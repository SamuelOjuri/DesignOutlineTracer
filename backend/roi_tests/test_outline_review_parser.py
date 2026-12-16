import json
import unittest

from backend.app.errors import RoiError
from backend.app.gemini import ProviderResult
from backend.app.outline_review_actions import FinishReview, ToolBatch
from backend.app.outline_review_parser import parse_review_turn
from test_outline_review_actions import FINISH, INSPECT, SCOPE, SELECT


class ReviewParserTests(unittest.TestCase):
    def test_overlong_prose_recovery_is_limited_to_deferral_only_batches(self):
        defer = dict(SELECT, decision="defer", explanation="x" * 535)
        del defer["candidate_id"]

        def parse(*decisions, last=True, limit=4096):
            result = ProviderResult(json.dumps(dict(FINISH, decisions=decisions)))
            return parse_review_turn(result, final_only=last, max_bytes=limit)

        for last in (True, False):
            valid = dict(defer, explanation="x" * 500)
            self.assertEqual(parse(valid, last=last).decisions[0].model_dump(), valid)
            decision, = parse(defer, last=last).decisions
            self.assertEqual(decision.decision, "defer")
            self.assertIn("both joins", decision.explanation)
            self.assertEqual(decision.evidence_ids, defer["evidence_ids"])
        for batch in ([dict(defer, decision="keep")], [dict(SELECT, explanation="x" * 501)],
                      [defer, dict(SELECT, issue_id="other")], [dict(defer, explanation=" " * 501)],
                      [dict(defer, evidence_ids=["id", "id"])], [dict(defer, candidate_id="extra")]):
            with self.assertRaisesRegex(RoiError, "malformed_output"):
                parse(*batch)
        with self.assertRaisesRegex(RoiError, "response_too_large"):
            parse(defer, limit=512)

    def test_accept_one_complete_turn_and_restrict_last_turn(self):
        batch = ProviderResult(json.dumps(dict(SCOPE, actions=[INSPECT])))
        finish = ProviderResult(json.dumps(FINISH))
        self.assertIsInstance(parse_review_turn(batch, final_only=False, max_bytes=1024), ToolBatch)
        for last in (False, True):
            self.assertIsInstance(parse_review_turn(finish, final_only=last, max_bytes=1024), FinishReview)
        with self.assertRaisesRegex(RoiError, "malformed_output"):
            parse_review_turn(batch, final_only=True, max_bytes=1024)

    def test_reject_ambiguous_or_unstructured_actions_without_echoing_input(self):
        valid = json.dumps(FINISH)
        marker = "private_marker"
        for text in (
            "", valid + valid, f"```json\n{valid}\n```", json.dumps([dict(text=valid)]),
            valid.replace('"issue_id":', f'"issue_id": "{marker}", "issue_id":'),
            valid.replace('"operation":', '" operation":'), valid.replace('"draft_revision": 0', '"draft_revision": NaN'),
            json.dumps(dict(FINISH, decisions=[dict(SELECT, hidden=marker)])),
            json.dumps(dict(SCOPE, actions=[dict(INSPECT, context_px=True)])),
            "[" * 4096 + "]" * 4096,
        ):
            with self.subTest(text=text[:30]), self.assertRaisesRegex(RoiError, "^malformed_output$"):
                parse_review_turn(ProviderResult(text), final_only=False, max_bytes=16384)

    def test_byte_limit_counts_utf8_and_never_accepts_partial_or_refused_results(self):
        text = json.dumps(dict(FINISH, decisions=[dict(SELECT, explanation="Caf\u00e9")]), ensure_ascii=False)
        size = len(text.encode())
        parse_review_turn(ProviderResult(text), final_only=True, max_bytes=size)
        for reason, maximum, code in (("MAX_TOKENS", size, "truncated_output"),
                                      ("SAFETY", size, "provider_refusal"),
                                      ("STOP", size - 1, "response_too_large")):
            with self.subTest(reason=reason), self.assertRaisesRegex(RoiError, code):
                parse_review_turn(ProviderResult(text, reason), final_only=True, max_bytes=maximum)
