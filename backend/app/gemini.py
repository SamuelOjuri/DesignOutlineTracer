from dataclasses import dataclass
from functools import cache
import json
from pathlib import Path
from typing import Protocol

import httpx
from google import genai
from google.auth.exceptions import GoogleAuthError
from google.genai import errors, types
from pydantic import TypeAdapter

from .config import Settings
from .errors import OutputDiagnostic, RoiError
from .models import AcceptedRoi, SUBTYPES, Task
from .outline_review_actions import FinishReview, ReviewTurn


PROMPT_VERSIONS = {"roof_roi": "roof-roi-v3", "penetration": "penetration-v2",
                   "rainwater_outlet": "rainwater-outlet-draft-v1"}
PROMPTS = Path(__file__).parent / "prompts"
SYSTEM_PROMPT = (PROMPTS / "system-v1.txt").read_text(encoding="utf-8")
OUTLINE_SYSTEM_PROMPT = (PROMPTS / "outline-system-v1.txt").read_text(encoding="utf-8")
OUTLET_SYSTEM_PROMPT = (PROMPTS / "outlet-system-v1.txt").read_text(encoding="utf-8")
PENETRATION_SYSTEM_PROMPT = (PROMPTS / "penetration-system-v1.txt").read_text(encoding="utf-8")
TASK_PROMPTS = {task: (PROMPTS / f"{version}.txt").read_text(encoding="utf-8")
                for task, version in PROMPT_VERSIONS.items()}


@dataclass(frozen=True)
class ProviderResult:
    text: str
    finish_reason: str = "STOP"


class Provider(Protocol):
    @property
    def ready(self) -> bool: ...

    async def generate(self, image: bytes, prompt: str, schema: dict) -> ProviderResult: ...

    async def generate_outline_review(self, observation: dict, images: list[tuple[str, bytes]], *,
                                      final_only: bool) -> ProviderResult: ...

    async def close(self) -> None: ...


@cache
def review_instructions(final_only: bool) -> str:
    # Supply the same contract that the application enforces, including for
    # models that cannot accept a provider-native response schema.
    system = (PROMPTS / "outline-review-system-v1.txt").read_text(encoding="utf-8")
    if final_only:
        instructions = "This is the decision turn. Return finish_review only."
        schema = FinishReview.model_json_schema()
    else:
        instructions = (PROMPTS / "outline-review-tools-v1.txt").read_text(encoding="utf-8")
        schema = TypeAdapter(ReviewTurn).json_schema()
    return "\n".join((system, instructions, "Response JSON Schema", json.dumps(schema, separators=(",", ":"))))


def make_prompt(task: Task, parents: list[AcceptedRoi], maximum: int) -> str:
    prompt = TASK_PROMPTS[task] + f"\nReturn at most {maximum} objects."
    if parents:
        prompt += "\nAccepted ROIs: " + json.dumps(
            [parent.model_dump() for parent in sorted(parents, key=lambda parent: parent.id)],
            sort_keys=True, separators=(",", ":"),
        )
    return prompt


def response_schema(task: Task, parents: list[AcceptedRoi], maximum: int) -> dict:
    properties = {
        "label": {"type": "string"},
        "box_2d": {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1000},
                   "minItems": 4, "maxItems": 4},
    }
    if task != "roof_roi":
        properties["roi_id"] = {"type": "string", "enum": sorted(parent.id for parent in parents)}
        properties["subtype"] = {"type": "string", "enum": list(SUBTYPES[task])}
    if task == "penetration":
        coordinate = {"type": "number", "minimum": 0, "maximum": 1000}
        properties["footprint"] = {"anyOf": [{"type": "array", "minItems": 3, "maxItems": 128,
            "items": {"type": "object", "properties": {"x": coordinate, "y": coordinate},
                      "required": ["x", "y"], "additionalProperties": False}}, {"type": "null"}]}
    return {"type": "array", "maxItems": maximum, "items": {
        "type": "object", "properties": properties, "required": list(properties), "additionalProperties": False,
    }}


class GeminiProvider:
    def __init__(self, settings: Settings, client: genai.Client | None = None):
        self.settings = settings
        self.client = client

    @property
    def ready(self) -> bool:
        return self.settings.allow_live and bool(self.settings.api_key)

    @property
    def outline_review_ready(self) -> bool:
        return self.settings.outline_review_enabled and self.ready

    def get_client(self) -> genai.Client:
        if not self.ready:
            raise RoiError("provider_not_configured", 503)
        if self.client is None:
            self.client = genai.Client(
                vertexai=False, api_key=self.settings.api_key.get_secret_value(),
                http_options=types.HttpOptions(
                    api_version="v1beta", timeout=int(self.settings.timeout_seconds * 1000),
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        return self.client

    async def generate(self, image: bytes, prompt: str, schema: dict) -> ProviderResult:
        return await self._generate(image, prompt, schema)

    async def generate_with_context(self, image: bytes, prompt: str, schema: dict,
                                    context_image: bytes) -> ProviderResult:
        """The first image is the coordinate frame; the second is context only."""
        return await self._generate(image, prompt, schema, context_image, system_prompt=OUTLINE_SYSTEM_PROMPT)

    async def generate_outline_review(self, observation: dict, images: list[tuple[str, bytes]], *,
                                      final_only: bool) -> ProviderResult:
        if not self.outline_review_ready:
            raise RoiError("provider_not_configured", 503)
        config = types.GenerateContentConfig(
            **self.settings.generation_settings,
            system_instruction=review_instructions(final_only),
            response_mime_type="application/json",
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        parts = [types.Part.from_text(text=json.dumps(observation, separators=(",", ":"), allow_nan=False))]
        for label, png in images:
            parts.extend([types.Part.from_text(text=label), types.Part.from_bytes(data=png, mime_type="image/png")])
        return await self._stream(parts, config)

    async def generate_outlets_with_context(self, image: bytes, prompt: str, schema: dict,
                                            context_image: bytes) -> ProviderResult:
        return await self._generate(image, prompt, schema, context_image, system_prompt=OUTLET_SYSTEM_PROMPT)

    async def generate_penetrations_with_context(self, image: bytes, prompt: str, schema: dict,
                                               context_image: bytes) -> ProviderResult:
        return await self._generate(image, prompt, schema, context_image, system_prompt=PENETRATION_SYSTEM_PROMPT)

    async def _generate(self, image: bytes, prompt: str, schema: dict,
                        context_image: bytes | None = None, *, system_prompt: str = SYSTEM_PROMPT) -> ProviderResult:
        config = types.GenerateContentConfig(
            **self.settings.generation_settings,
            system_instruction=system_prompt,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        if self.settings.structured_output:
            config.response_mime_type = "application/json"
            config.response_json_schema = schema
        elif self.settings.json_mode:
            config.response_mime_type = "application/json"
        contents = [types.Part.from_text(text=prompt), types.Part.from_bytes(data=image, mime_type="image/png")]
        if context_image is not None:
            contents.extend([
                types.Part.from_text(text="Full-page overview for context only. Return coordinates in the FIRST detailed crop image."),
                types.Part.from_bytes(data=context_image, mime_type="image/png"),
            ])
        return await self._stream(contents, config)

    async def _stream(self, contents: list[types.Part], config: types.GenerateContentConfig) -> ProviderResult:
        try:
            stream = await self.get_client().aio.models.generate_content_stream(
                model=self.settings.model,
                contents=contents,
                config=config,
            )
            text_parts = []
            total_bytes = 0
            finish_reason = None
            try:
                async for chunk in stream:
                    total_bytes += len(chunk.model_dump_json(exclude_none=True).encode("utf-8"))
                    if total_bytes > self.settings.max_response_bytes:
                        raise RoiError("response_too_large", 502)
                    if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
                        raise RoiError("provider_refusal", 502)
                    if not chunk.candidates:
                        continue
                    if len(chunk.candidates) != 1:
                        raise RoiError("malformed_output", 502, diagnostic=OutputDiagnostic.STREAM_CANDIDATE_COUNT)
                    candidate = chunk.candidates[0]
                    if candidate.finish_reason:
                        finish_reason = candidate.finish_reason.value
                    if candidate.content:
                        for part in candidate.content.parts or []:
                            if part.text and not part.thought:
                                text_parts.append(part.text)
            finally:
                await stream.aclose()
            if finish_reason in {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"}:
                raise RoiError("provider_refusal", 502)
            if finish_reason is None:
                raise RoiError("malformed_output", 502, diagnostic=OutputDiagnostic.STREAM_MISSING_FINISH)
            if finish_reason not in {"STOP", "MAX_TOKENS"}:
                raise RoiError("malformed_output", 502, diagnostic=OutputDiagnostic.STREAM_UNEXPECTED_FINISH)
            return ProviderResult("".join(text_parts), finish_reason)
        except errors.APIError as error:
            code = {400: "unsupported_request_or_settings", 401: "authentication_failed",
                    403: "permission_denied", 404: "model_unavailable", 429: "rate_limited"}.get(
                        error.code, "provider_unavailable")
            raise RoiError(code, 502, error.code in {429, 500, 502, 503, 504}) from None
        except GoogleAuthError:
            raise RoiError("authentication_failed", 502) from None
        except httpx.TimeoutException:
            raise RoiError("provider_timeout", 504) from None
        except httpx.HTTPError:
            raise RoiError("provider_transport_error", 502, True) from None

    async def close(self) -> None:
        if self.client is not None:
            await self.client.aio.aclose()
            self.client.close()
