"""Exercise the full A/F schedule on synthetic drawings with a local fake Gemini client."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from backend.roi_reference.direct_cad import benchmark, score
from backend.roi_reference.direct_cad.phase8_report import section_result
from backend.roi_reference.direct_cad.provider import read, write
from backend.roi_reference_tests.test_direct_cad_conditional import FINISH, REQUEST, perimeter, reply
from backend.roi_reference_tests.test_direct_cad_verification import RIVAL, ROOF, page


def options(**changes):
    defaults = dict(phase8=True, mode="live", allow_live=True, env_file=None, run=None,
                    model="gemini-4-neon", thinking="low", turns=3, tools=48, inspections=6,
                    seconds=180, max_calls=48, max_usd=10, input_rate=3, output_rate=15)
    return SimpleNamespace(**(defaults | changes))


def generate(*, model, contents, config):
    if config.system_instruction == benchmark.OUTLINE_SYSTEM_PROMPT:
        text = '{"polygons":[],"roi_too_tight":true}'
    else:
        stage = json.loads(contents[0].text)["stage"]
        text = reply({"interpret": perimeter(), "confirm": REQUEST, "investigate": FINISH}[stage])
    part = SimpleNamespace(text=text, thought=False)
    candidate = SimpleNamespace(finish_reason=SimpleNamespace(value="STOP"), content=SimpleNamespace(parts=[part]))
    usage = SimpleNamespace(prompt_token_count=500, total_token_count=600,
                            candidates_token_count=80, thoughts_token_count=20)
    return SimpleNamespace(usage_metadata=usage, candidates=[candidate])


class Phase8Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch.object(benchmark, "ROOT", root))
        self.prepare = self.enterContext(patch.object(benchmark, "prepare", return_value=page(extra=[RIVAL])))
        self.models = AsyncMock()
        self.models.count_tokens.return_value = SimpleNamespace(total_tokens=500)
        self.models.generate_content.side_effect = generate
        client = Mock(aio=SimpleNamespace(models=self.models, aclose=AsyncMock()))
        self.client = self.enterContext(patch.object(benchmark, "live_client", return_value=client))

    async def test_drift_rejected_before_preparation_or_client_creation(self):
        for change in (dict(max_calls=49), dict(max_usd=11), dict(turns=2), dict(thinking="medium"),
                       dict(seconds=240), dict(inspections=5), dict(tools=50), dict(input_rate=3, output_rate=16)):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "phase8_requires"):
                await benchmark.capture(options(**change))
        self.prepare.assert_not_called()
        self.client.assert_not_called()

    async def test_single_pass_arms_reject_overspend_and_replay_each_one_call(self):
        config = dict(phase8=False, v9=True, max_usd=5, max_calls=24)
        for change in (dict(max_calls=25), dict(max_usd=5.01), dict(max_calls=23), dict(max_usd=4.67)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                await benchmark.capture(options(**(config | change)))
        self.client.assert_not_called()
        self.prepare.return_value.construction = dict(version="v9", labels=[], strokes=[])
        directory = await benchmark.capture(options(**config))
        plan = benchmark.verify_run(directory)["v9"]
        self.assertEqual(plan["max_reserved_usd"], 4.67712)
        self.assertEqual(len(set(plan["order"])), 24)
        self.assertEqual(sum("B08" in call.kwargs["contents"][0].text
                             for call in self.models.generate_content.await_args_list), 12)
        replay = await benchmark.capture(options(mode="replay", phase8=False, run=directory,
                                                 allow_live=False, max_calls=0, max_usd=0))
        self.assertEqual(read(replay / "complete.json")["replay_differences"], [])
        self.client.assert_called_once()
        self.assertEqual(self.models.count_tokens.await_count, 24)
        self.assertEqual(self.models.generate_content.await_count, 24)
        control = await benchmark.capture(options(mode="offline", v9=True, phase8=False, run=directory,
                                                  allow_live=False, max_calls=0, max_usd=0))
        self.assertEqual(read(control / "complete.json")["replay_differences"], [])
        for key in plan["order"]:
            saved = read(directory / (key[:-2]+"v8") / "result.json")
            replayed = read(control / key / "result.json")
            self.assertEqual(replayed["records"], [dict(dispatched=False, source_slot=saved["records"][0]["slot"])])
        self.client.assert_called_once()

    async def test_full_reservation_receipts_offline_scoring_and_replay(self):
        directory = await benchmark.capture(options())
        plan = benchmark.verify_run(directory)["phase8"]
        self.assertFalse(plan["rehearsal"])
        self.assertEqual(plan["max_reserved_usd"], 9.35424)
        self.assertEqual(len(set(plan["order"])), 24)
        for n in (1, 2, 3):
            for region in benchmark.REGIONS:
                for m in ("v8", "direct"):
                    key = f"{region.case_id}-{n}-{m}"
                    self.assertIn(key, plan["order"])
                    row = read(directory / key / "result.json")
                    self.assertEqual(len(row["records"]), 1 if m == "v8" else 3)
                    if m == "direct":
                        self.assertEqual(row["rings"], [ROOF])
                        self.assertEqual(row["trace"][0]["observation"]["vertices"], [])
        refs = {r.case_id: dict(rings=[ROOF], registration=dict(reference_sha256="synthetic"))
                for r in benchmark.REGIONS}
        with (patch.object(score, "reviewed_development_references", return_value=refs),
              patch.object(score, "sections", return_value=([], {})),
              patch.object(score, "history", return_value={}), patch.object(score, "html")):
            score.score(directory)
        summary = (directory / "phase8.md").read_text(encoding="utf-8")
        self.assertIn("Estimated spend is $0.144000", summary)
        self.assertIn("Incomplete section labels", summary)
        self.assertIn("| A · v8 | 0/12 |", summary)
        self.assertIn("| F · Direct CAD | 12/12 |", summary)
        replay = await benchmark.capture(options(mode="replay", phase8=False, run=directory,
                                                 allow_live=False, max_calls=0, max_usd=0))
        self.assertEqual(read(replay / "complete.json")["replay_differences"], [])
        self.client.assert_called_once()
        self.assertEqual(self.models.count_tokens.await_count, 48)
        self.assertEqual(self.models.generate_content.await_count, 48)
        receipt = directory / plan["order"][0] / "call-1.json"
        write(receipt, dict(read(receipt), slot=50))
        with self.assertRaisesRegex(ValueError, "phase8_receipt_changed"):
            benchmark.verify_run(directory)

    async def test_refused_preflights_are_accounted_for_without_retries(self):
        self.models.count_tokens.return_value = SimpleNamespace(total_tokens=24000)
        directory = await benchmark.capture(options())
        index = read(directory / "complete.json")
        self.assertEqual(index["budget"]["checks"], 24)
        self.assertEqual(index["budget"]["calls"], 0)
        self.models.generate_content.assert_not_awaited()
        index["budget"]["calls"] = 1
        write(directory / "complete.json", index)
        with self.assertRaisesRegex(ValueError, "receipt_count_mismatch"):
            benchmark.verify_run(directory)

    async def test_rehearsal_never_connects_or_claims_live_results(self):
        with patch.object(benchmark.ArchivedFirstPass, "__call__", return_value='{"polygons":[],"roi_too_tight":true}'):
            directory = await benchmark.capture(options(mode="offline", allow_live=False, max_calls=0, max_usd=0))
        protocol = benchmark.verify_run(directory)
        self.assertTrue(protocol["phase8"]["rehearsal"])
        self.assertEqual(protocol["budget"]["max_calls"], 0)
        self.client.assert_not_called()

    def test_inspection_and_final_warning_are_distinct(self):
        row = dict(valid=True)
        missed = dict(ok=False, flagged=False, precision_check=True)
        self.assertEqual(section_result(row, missed), "Miss · inspection")
        flagged = dict(missed, flagged=True, warning_source="model")
        self.assertEqual(section_result(row, flagged), "Miss · warning (model) · inspection")
        self.assertEqual(section_result(dict(valid=False), missed), "No draft")
        self.assertEqual(section_result(row, None), "Unscored")
