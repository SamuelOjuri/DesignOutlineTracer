"""Decode one bounded JSON action or decision from a completed review turn."""
import json

from pydantic import TypeAdapter

from .errors import RoiError
from .gemini import ProviderResult
from .outline_review_actions import MAX_EXPLANATION_CHARS, FinishReview, ReviewTurn
from .parsing import reject_constant, unique_object


_TURN = TypeAdapter(ReviewTurn)


def parse_review_turn(result: ProviderResult, *, final_only: bool, max_bytes: int) -> ReviewTurn:
    if result.finish_reason == "MAX_TOKENS":
        raise RoiError("truncated_output", 502)
    if result.finish_reason != "STOP":
        raise RoiError("provider_refusal", 502)
    if not isinstance(result.text, str):
        raise RoiError("malformed_output", 502)
    try:
        if len(result.text.encode("utf-8")) > max_bytes:
            raise RoiError("response_too_large", 502)
        # An action must be unambiguous. Do not unwrap provider envelopes,
        # strip prefixes or normalise misspelt keys as in detection output.
        value = json.loads(result.text, object_pairs_hook=unique_object, parse_constant=reject_constant)
        # A deferral cannot authorise geometry. Keep its warning when just
        # the prose overflows, without cutting a sentence in mid-claim.
        # Keep/select and all IDs, structure and byte limits remain strict.
        decisions = value.get("decisions") if isinstance(value, dict) else None
        if isinstance(decisions, list) and all(
                isinstance(item, dict) and item.get("decision") == "defer" for item in decisions):
            for item in decisions:
                explanation = item.get("explanation")
                if (isinstance(explanation, str) and len(explanation) > MAX_EXPLANATION_CHARS
                        and explanation.strip()):
                    item["explanation"] = "Check the highlighted boundary and both joins on the original drawing."
        if final_only:
            return FinishReview.model_validate(value, strict=True)
        return _TURN.validate_python(value, strict=True)
    except (TypeError, ValueError, RecursionError):
        # Validation errors may contain the provider's full reply.
        raise RoiError("malformed_output", 502) from None
