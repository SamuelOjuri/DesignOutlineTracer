"""One preflight and at most one generation per reserved slot, with durable receipts."""
from dataclasses import dataclass
import json
import os
from time import monotonic

from backend.app.config import Settings
from backend.app.gemini import GeminiProvider
from google.genai import types

from .source import digest


def write(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False), encoding="utf-8")


def read(path):
    return json.loads(path.read_bytes())


@dataclass
class Budget:
    max_calls: int
    max_usd: float
    input_rate: int = 3
    output_rate: int = 15
    input_limit: int = 24000
    output_limit: int = 8192
    checks: int = 0
    calls: int = 0
    stopped: bool = False

    @property
    def reservation(self):
        return self.input_limit*self.input_rate + self.output_limit*self.output_rate

    def reserve(self):
        # Reserve the full worst case before any await. No refunds on timeouts.
        if (self.stopped or self.checks >= self.max_calls
                or not (self.checks+1)*self.reservation <= self.max_usd*1_000_000):
            raise ValueError("budget_exhausted")
        self.checks += 1
        return self.checks

    def cost(self, prompt, output):
        return (prompt*self.input_rate+output*self.output_rate)/1_000_000


def live_client(env_file, settings):
    values = {}
    if env_file:
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            key, sep, val = line.partition("=")
            if sep and key.strip() in ("GOOGLE_API_KEY", "ROI_ALLOW_LIVE"):
                values[key.strip()] = val.strip().strip("'\"")
    values.update({k: os.environ[k] for k in ("GOOGLE_API_KEY", "ROI_ALLOW_LIVE") if k in os.environ})
    if values.get("ROI_ALLOW_LIVE", "").lower() not in ("true", "1") or not values.get("GOOGLE_API_KEY"):
        raise ValueError("live_provider_not_enabled")
    config = Settings(**settings, allow_live=True, api_key=values["GOOGLE_API_KEY"])
    return GeminiProvider(config).get_client()


def request_hash(system, state, images):
    return digest(json.dumps([system, state, [(k, digest(v)) for k, v in images]],
                            sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


class Live:
    def __init__(self, client, settings, budget, folder):
        self.client = client
        self.settings = settings
        self.budget = budget
        self.folder = folder
        self.records = []

    async def __call__(self, system, state, images):
        if self.client is None:
            raise ValueError("missing_client")
        b = self.budget
        slot = b.reserve()
        record = dict(slot=slot, request_hash=request_hash(system, state, images), dispatched=False,
                      reserved_usd=b.reservation/1e6)
        if isinstance(state, dict) and "stage" in state:
            record["stage"] = state["stage"]
        self.records.append(record)
        receipt = self.folder / f"call-{len(self.records)}.json"
        write(receipt, record)
        started = monotonic()
        try:
            parts = [types.Part.from_text(text=state if isinstance(state, str) else
                                          json.dumps(state, separators=(",", ":"), allow_nan=False))]
            for label, data in images:
                if label:
                    parts.append(types.Part.from_text(text=label))
                parts.append(types.Part.from_bytes(data=data, mime_type="image/png"))
            model = self.settings.model
            # Count the system text too. Reserve extra framing space in the input cap.
            preflight = monotonic()
            try:
                counted = await self.client.aio.models.count_tokens(
                    model=model, contents=[types.Part.from_text(text=system), *parts])
            finally:
                record["preflight_ms"] = (monotonic()-preflight)*1000
            record["counted_input"] = counted.total_tokens
            if (type(counted.total_tokens) is not int or counted.total_tokens <= 0
                    or counted.total_tokens+512 > b.input_limit or b.stopped):
                raise ValueError("input_limit_or_stopped")
            config = types.GenerateContentConfig(
                **self.settings.generation_settings, system_instruction=system, response_mime_type="application/json",
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
            if config.max_output_tokens != b.output_limit:
                raise ValueError("output_limit_mismatch")
            b.calls += 1
            record["dispatched"] = True
            write(receipt, record)
            generation = monotonic()
            try:
                result = await self.client.aio.models.generate_content(model=model, contents=parts, config=config)
            finally:
                record["generation_ms"] = (monotonic()-generation)*1000
            usage = result.usage_metadata
            if usage and usage.prompt_token_count and usage.total_token_count:
                inp = usage.prompt_token_count
                out = max(usage.total_token_count-inp,
                          (usage.candidates_token_count or 0)+(usage.thoughts_token_count or 0))
                record.update(input_tokens=inp, output_tokens=out, thinking_tokens=usage.thoughts_token_count,
                              estimated_usd=b.cost(inp, out))
                if inp > b.input_limit or out > b.output_limit:
                    b.stopped = True
                    raise ValueError("unexpected_usage_stop")
            if not result.candidates or len(result.candidates) != 1:
                raise ValueError("missing_or_multiple_candidates")
            candidate = result.candidates[0]
            record["finish"] = getattr(candidate.finish_reason, "value", None)
            if record["finish"] != "STOP" or not candidate.content:
                raise ValueError("finish_"+str(record["finish"]))
            text = "".join(p.text for p in candidate.content.parts or [] if p.text and not p.thought)
            if len(text.encode()) > 262144:
                raise ValueError("reply_too_large")
            record["reply"] = text
            return text
        except BaseException as exc:
            # Never serialize exception text, headers, keys or reasoning parts.
            record["error"] = type(exc).__name__
            code = getattr(exc, "code", None)
            if type(code) is int:
                record["http_status"] = code
                if code in (400, 401, 403, 404):
                    b.stopped = True
            raise
        finally:
            record["elapsed_ms"] = (monotonic()-started)*1000
            write(receipt, record)


class Replay:
    """Replay only an exact observation and image match, including order."""
    def __init__(self, records):
        self.records = []
        self.saved = iter(records)

    async def __call__(self, system, state, images):
        record = next(self.saved, None)
        if not record or record["request_hash"] != request_hash(system, state, images):
            raise ValueError("replay_input_changed")
        self.records.append(dict(dispatched=False, source_slot=record["slot"]))
        if "reply" not in record:
            raise ValueError("saved_dispatch_failed")
        return record["reply"]
