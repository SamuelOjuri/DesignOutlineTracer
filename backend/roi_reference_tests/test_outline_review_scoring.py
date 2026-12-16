import json
import unittest

from pydantic import ValidationError

from backend.roi_reference.contracts import ReferenceError
from backend.roi_reference.outline_review_scoring import score_pairs, study_schedule, unblind
from backend.roi_reference.outline_review_stretches import score_stretches


ROOF = [[0, 0], [10, 0], [10, 10], [0, 10]]
SECOND = [[x + 30, y] for x, y in ROOF]
LIMITS = dict(engineering_passed=True, max_mean_cost_usd=.20, max_p95_ms=500)


def pair(job, repeat, arms="ABC"):
    return dict(pair_id=f"{job}-{repeat}", case_id=job, job_id=job, tags=["dense", "vector"], split="held_out",
                mode="live", arms={name: dict(rings=[ROOF], status="complete" if name == "A" else "unchanged",
                                              reason_code="ok", deferred=False, calls=index + 1, cost_usd=.08,
                                              duration_ms=100 * (index + 1), diagnostics={"candidates": 1})
                                   for index, name in enumerate(arms)})


def refs(*jobs):
    return {name: dict(rings=[ROOF], approved=True, mm_per_px=2, tolerance_mm=5) for name in jobs}


def outcome(**changes):
    return dict(dict(elapsed_ms=1000, editing_ms=400, waiting_ms=300, confirmed_correct=True,
                     manual_rebuild=False, wrong_faces=0, unflagged_material_errors=0,
                     silent_lost_returns=0), **changes)


def results(pairs):
    return [outcome(pair_id=p["pair_id"], arm=name, designer=f"designer-{(i+j) % 3}",
                    elapsed_ms={"A": 1000, "B": 900, "C": 800}[name])
            for i, p in enumerate(pairs) for j, name in enumerate("ABC")]


class PairedScoreTests(unittest.TestCase):
    def test_blind_study_balances_orders_and_keeps_key_separate(self):
        pairs = [pair(job, 0) for job in "xyz"]
        people = ["designer1", "designer2", "designer3"]
        plan = study_schedule(pairs, people, seed=7)
        self.assertEqual(study_schedule(pairs, people, seed=7), plan)
        self.assertNotEqual(study_schedule(pairs, people, seed=8), plan)
        for designer in people:
            self.assertEqual(sorted(t["arm"] for t in plan["key"] if t["designer"] == designer), list("ABC"))
            self.assertEqual([t["order"] for t in plan["tasks"] if t["designer"] == designer], [1, 2, 3])
        for row in plan["tasks"] + plan["assessments"]:
            self.assertFalse({"pair_id", "arm", "status", "calls", "diagnostics", "cost_usd"} & set(row))
        partial = {**plan["assessments"][0], **outcome()}
        observations = unblind(plan, [partial])
        self.assertEqual(len(observations), 1)
        self.assertIn("arm", observations[0])
        for bad in ([partial, partial], [dict(partial, designer="other")], [dict(partial, arm="B")]):
            with self.assertRaises(ReferenceError):
                unblind(plan, bad)
        for bad in (dict(elapsed_ms=5), dict(manual_rebuild=1), dict(wrong_faces=-1), dict(waiting_ms=float("nan"))):
            with self.assertRaises(ValidationError):
                unblind(plan, [dict(partial, **bad)])

    def test_pair_integrity_and_cohort_separation(self):
        p = pair("x", 0)
        for rows in ([], [p, p], [pair("x", 0, "AC")], [p, dict(pair("x", 1), job_id="y")],
                     [p, dict(pair("y", 1), split="development")], [p, dict(pair("x", 1), mode="scripted")]):
            with self.assertRaises(ReferenceError):
                score_pairs(rows, refs("x", "y"))
        with self.assertRaises(ReferenceError):
            score_pairs([p], {})
        with self.assertRaises(ReferenceError):
            score_pairs([p], refs("x"), assessments=results([p]) * 2)
        with self.assertRaises(ReferenceError):
            score_pairs([p], refs("x"), assessments=results([pair("x", 1)]))

    def test_failures_and_deferrals_stay_in_denominator_and_json_is_finite(self):
        first, second = pair("x", 0), pair("x", 1)
        for arm in first["arms"].values():
            arm.update(status="failed", rings=[], cost_usd=None)
        second["arms"]["C"].update(status="inconclusive", deferred=True)
        report = score_pairs([first, second], refs("x"))
        json.dumps(report, allow_nan=False)
        summary = report["by_tag"]["dense"]["C"]
        self.assertEqual(summary, report["overall"]["C"])
        self.assertEqual((summary["failed"], summary["deferred"], summary["missing_components"]), (1, 1, 1))
        self.assertEqual((summary["lost_turns_2px"], summary["missing_area_px2"]), (4, 50))
        self.assertEqual((summary["iou"], summary["physical_f1"], summary["boundary_f1_5px"]), (.5, .5, .5))
        self.assertEqual(summary["calls"], 6)
        self.assertEqual(summary["diagnostics"]["candidates"], 2)
        self.assertIsNone(summary["menus"])
        self.assertIsNone(summary["mean_cost_usd"])
        self.assertFalse(report["gates"]["eligible_for_pilot_review"])

    def test_component_identity_and_invalid_geometry_regressions(self):
        p = pair("x", 0)
        truth = refs("x")
        truth["x"]["rings"].append(SECOND)
        p["arms"]["B"]["rings"] = [[[0, 0], [3, 3], [0, 3], [3, 0]]]
        p["arms"]["C"]["rings"] = [SECOND]
        report = score_pairs([p], truth)
        self.assertEqual(report["overall"]["B"]["invalid"], 1)
        self.assertEqual(report["overall"]["B"]["missing_components"], 2)
        self.assertEqual(report["overall"]["C"]["missing_components"], 1)
        self.assertEqual(report["overall"]["A"]["missing_components"], 1)
        self.assertIn("material_regression", report["gates"]["blockers"])
        self.assertTrue(any(r["arm"] == "C" and "missing_components" in r["metrics"] for r in report["regressions"]))

    def test_each_job_has_one_vote_even_with_unequal_repeats(self):
        pairs = [pair("x", i, "ABCD") for i in range(6)] + [pair("y", i, "ABCD") for i in range(2)]
        observations = results(pairs)
        for row in observations:
            if row["pair_id"].startswith("y") and row["arm"] == "C":
                row.update(elapsed_ms=1100, section_inspected=True, path_available=False)
        report = score_pairs(pairs, refs("x", "y"), assessments=observations, limits=LIMITS)
        change = report["comparisons"]["C-A"]
        self.assertEqual(change["median"]["elapsed_saving_pct"], 5)
        self.assertEqual(change["interval_95"]["elapsed_saving_pct"], [-10, 20])
        self.assertEqual(report["overall"]["C"]["section_inspected"], {"yes": 2, "assessed": 2})
        self.assertEqual(report["overall"]["C"]["path_available"], {"yes": 0, "assessed": 2})
        self.assertIn("C-D", report["comparisons"])
        self.assertIn("time_target_unproven_vs_A", report["gates"]["blockers"])

    def test_gates_count_manual_fallback_unresolved_results_and_unpriced_calls(self):
        pairs = [pair(job, repeat) for job in "xy" for repeat in range(2)]
        truth, observations = refs("x", "y"), results(pairs)

        def evaluate():
            return score_pairs(pairs, truth, assessments=observations, limits=LIMITS)

        self.assertEqual(evaluate()["gates"]["blockers"], [])
        single = [dict(row, designer="one") for row in observations]
        self.assertIn("insufficient_designers_per_arm",
                      score_pairs(pairs, truth, assessments=single, limits=LIMITS)["gates"]["blockers"])
        observations[-1].update(manual_rebuild=True, confirmed_correct=False, silent_lost_returns=1)
        pairs[-1]["arms"]["C"].update(cost_usd=None, duration_ms=550)
        truth["x"].update(mm_per_px=None, approved=False)
        report = evaluate()
        self.assertEqual(report["overall"]["C"]["p95_ms"], 550)
        self.assertIsNone(report["overall"]["C"]["median_elapsed_ms"])
        self.assertIsNone(report["comparisons"]["C-A"]["median"]["elapsed_saving_pct"])
        self.assertTrue({"material_regression", "unconfirmed_outcomes", "more_rebuilds_vs_A",
                         "physical_limit_unknown_or_exceeded", "reference_unapproved",
                         "cost_limit_unknown_or_exceeded", "latency_limit_unknown_or_exceeded"}
                        <= set(report["gates"]["blockers"]))


class StretchTests(unittest.TestCase):
    def setUp(self):
        self.case = dict(case_id="source", source_sha256="0"*64, boundary_policy="roof_deck", split="development")
        self.label = dict(case_id="source", source_sha256="0"*64, stretch_id="north", reviewer="d",
                          status="confirmed", classification="correction_required", face="roof_deck",
                          tolerance_px=.5, association_px=2., scope=[[0, 0], [4, 0], [4, 1], [6, 1], [6, 0], [10, 0]],
                          acceptable=[[[0, 0], [10, 0]]])
        self.ring = [*self.label["scope"], [10, 10], [0, 10]]
        self.pair = pair("source", 1)
        for arm in self.pair["arms"].values():
            arm.update(rings=[self.ring], proposal_ids=["p"], review_trace=[])
        self.current = self.pair["arms"]["C"]
        self.trace = dict(proposal_id="p", disputed_edges=[2], skipped=False, initial=True, latest=True,
                          bounds=[0, 0, 10, 10],
                          quality="vector", decision_result=dict(decision="defer", submitted=True, candidate_id=None,
                                                                 validation_failure=None),
                          candidates=[])

    def summary(self):
        labels = dict(schema_version="outline-review-stretches-1", stretches=[self.label])
        return score_stretches([self.pair], [self.case], labels)["overall"]["confirmed"]["C"]

    def test_spatial_stretches_include_misses_and_ignore_repeated_issues(self):
        row = self.summary()
        self.assertEqual((row["problems"], row["missed_audits"], row["unflagged"]), (1, 1, 1))
        self.assertIsNone(row["among_inspected"]["fraction"])
        self.trace["filtered_candidates"] = [dict(points=ROOF[:2], rejection=None)]
        self.current["review_trace"] = [self.trace, dict(self.trace, disputed_edges=[3])]
        row = self.summary()
        self.assertEqual((row["problems"], row["inspection"]["count"], row["lost_before_menu"]), (1, 1, 1))
        self.assertEqual(row["unflagged"], 0)
        self.label.update(classification="uncertain", acceptable=[])
        self.assertEqual(self.summary()["justified_deferral"], 1)

    def test_failed_or_omitted_decisions_warn_without_earning_deferral_credit(self):
        self.current["review_trace"] = [self.trace]
        decision = self.trace["decision_result"]
        for submitted, failure in ((True, "unknown_review_evidence"), (False, None)):
            decision.update(submitted=submitted, validation_failure=failure)
            self.assertEqual(self.summary()["unflagged"], 0)
            self.assertEqual(self.summary()["deliberate_deferral"], 0)
        self.label.update(classification="uncertain", acceptable=[])
        self.assertEqual(self.summary()["justified_deferral"], 0)
        # An older capture still distinguishes delivered warnings from an invalid turn.
        del decision["submitted"]
        decision["issue_id"] = "join"
        self.current.update(reason_code="unresolved_sections", issues=[
            dict(issue_id="join", decision="defer", reason_code="missing_join")])
        self.assertEqual(self.summary()["justified_deferral"], 1)
        self.current["reason_code"] = "invalid_review_action"
        self.assertEqual(self.summary()["justified_deferral"], 0)

    def test_individual_availability_and_batch_failure_across_winding_and_vertex_zero(self):
        self.trace["candidates"].append(dict(original=False, rejection=None, candidate_id="s",
                                              isolation=dict(accepted=True, points=ROOF[1:]+ROOF[:1])))
        self.trace["decision_result"].update(decision="select", candidate_id="s",
                                             validation_failure="overlapping_review_edits")
        self.current["review_trace"] = [self.trace]
        row = self.summary()
        self.assertEqual((row["correct_choices"], row["validated"], row["displayed"]), (1, 0, 0))
        self.current["rings"] = [ROOF[::-1]]
        self.trace["decision_result"].update(validation_failure=None)
        self.assertEqual(self.summary()["displayed"], 1)
        self.label.update(classification="genuine_return", acceptable=[self.label["scope"]])
        row = self.summary()
        self.assertEqual((row["unnecessary"], row["wrong_face"], row["removed_turns"]), (1, 1, 4))
