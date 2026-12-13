import json
import unittest

from pydantic import TypeAdapter, ValidationError

from backend.app.outline_review_actions import FinishReview, ReviewTurn, ToolBatch


TURN = TypeAdapter(ReviewTurn)
SCOPE = {"review_id": "review", "draft_revision": 0}
INSPECT = {"operation": "inspect_section", "proposal_id": "roof", "section_id": "wall",
           "context_px": 24, "detail": "high"}
FIND = {"operation": "find_snap_targets", "section_id": "wall", "kinds": ["endpoint", "finite_crossing"]}
COMPARE = {"operation": "compare_paths", "section_id": "wall", "start_anchor_id": "a", "end_anchor_id": "b"}
PREVIEW = {"operation": "preview_polyline", "route": {"candidate_id": "direct"}}
SELECT = {"issue_id": "step", "decision": "select", "candidate_id": "direct", "reason_code": "continuous_face",
          "explanation": "Both anchors lie on the same visible face.", "evidence_ids": ["stroke1"]}
FINISH = {**SCOPE, "operation": "finish_review", "decisions": [SELECT]}


class ReviewActionTests(unittest.TestCase):
    def test_batch_may_reference_one_section_and_preview_either_route_shape(self):
        chain = dict(PREVIEW, route={"section_id": "wall", "point_ids": ["a", "turn", "b"]})
        payload = {**SCOPE, "actions": [INSPECT, FIND, COMPARE, PREVIEW, chain]}
        turn = TURN.validate_json(json.dumps(payload))
        self.assertIsInstance(turn, ToolBatch)
        self.assertEqual(turn.model_dump(), payload)
        with self.assertRaises(ValidationError):
            FinishReview.model_validate(payload)

    def test_finish_allows_mixed_decisions(self):
        keep = {"issue_id": "return", "decision": "keep", "reason_code": "visible_turn",
                "explanation": "The return is drawn.", "evidence_ids": ["stroke2"]}
        defer = {"issue_id": "corner", "decision": "defer", "reason_code": "missing_view",
                 "explanation": "The detail view is unavailable.", "evidence_ids": []}
        payload = dict(FINISH, decisions=[SELECT, keep, defer])
        turn = TURN.validate_json(json.dumps(payload))
        self.assertIsInstance(turn, FinishReview)
        self.assertEqual(turn.model_dump(), payload)

    def test_rejects_invalid_scope_batches_and_mixed_turns(self):
        for payload in ({"actions": [INSPECT]}, dict(FINISH, review_id=""), dict(FINISH, draft_revision=True),
                        dict(FINISH, draft_revision=-1), dict(FINISH, actions=[INSPECT]),
                        dict(SCOPE, actions=[]), dict(SCOPE, actions=[INSPECT] * 9),
                        dict(SCOPE, actions=[INSPECT, FINISH])):
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                TURN.validate_python(payload)

    def test_rejects_unknown_operations_coordinates_and_unbounded_requests(self):
        for action in (dict(INSPECT, operation="edit_canvas"), dict(INSPECT, x=50), dict(INSPECT, context_px="4"),
                       dict(INSPECT, context_px=1537), dict(FIND, kinds=["anything"]),
                       dict(FIND, kinds=["endpoint"] * 2), dict(COMPARE, end_anchor_id="a"),
                       dict(PREVIEW, route={"candidate_id": "route", "section_id": "wall", "point_ids": ["a", "b"]})):
            with self.subTest(action=action), self.assertRaises(ValidationError):
                TURN.validate_python(dict(SCOPE, actions=[action]))

    def test_point_chain_requires_distinct_ids_including_anchors(self):
        for points in (["a"], ["a", "a"], ["a", {"x": 1, "y": 2}, "b"], [str(i) for i in range(129)]):
            action = dict(PREVIEW, route={"section_id": "wall", "point_ids": points})
            with self.subTest(points=points), self.assertRaises(ValidationError):
                TURN.validate_python(dict(SCOPE, actions=[action]))

    def test_rejects_conflicting_or_unsupported_decisions(self):
        no_route = {key: value for key, value in SELECT.items() if key != "candidate_id"}
        too_many = [dict(SELECT, issue_id=str(i)) for i in range(129)]
        for decisions in ([], too_many, [SELECT, SELECT], [no_route], [dict(SELECT, decision="defer")],
                          [dict(no_route, decision="keep", evidence_ids=[])], [dict(SELECT, evidence_ids=[])],
                          [dict(SELECT, evidence_ids=["s"] * 2)], [dict(SELECT, explanation="  ")],
                          [dict(SELECT, explanation="x" * 501)], [dict(SELECT, evidence_ids=list(map(str, range(33))))]):
            with self.subTest(decisions=decisions), self.assertRaises(ValidationError):
                TURN.validate_python(dict(FINISH, decisions=decisions))
