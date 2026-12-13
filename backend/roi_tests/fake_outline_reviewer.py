"""Offline, one-step reviewer double for exercising the public message boundary."""
from hashlib import sha256
from io import BytesIO
from typing import Callable

from PIL import Image

from backend.app.outline_models import OutlineInput, OutlineResponse
from backend.app.outline_review_actions import FinishReview
from backend.app.outline_review_models import (
    OutlineReviewContinue, OutlineReviewNeedsEvidence, OutlineReviewResult, OutlineReviewStart,
    ReviewIdentity, ReviewTile, ReviewTileRequest,
)
from backend.app.outline_review_tools import OutlineReviewTools


class FakeOutlineReviewer:
    def __init__(self, base: OutlineInput, upload_id: str, tile: ReviewTileRequest):
        self.base = base.model_copy(deep=True)
        self.upload_id = upload_id
        self.tile = tile.model_copy(deep=True)
        self.started_at_ms: int | None = None
        self.pending: OutlineReviewNeedsEvidence | None = None

    def start(self, request: OutlineReviewStart, now_ms: int) -> OutlineReviewNeedsEvidence:
        if self.started_at_ms is not None or request.upload_id != self.upload_id or request.outline != self.base:
            raise ValueError("review_context_mismatch")
        self.started_at_ms = now_ms
        self.pending = OutlineReviewNeedsEvidence(
            schema_version=request.schema_version, request_id=request.request_id,
            identity=ReviewIdentity.from_start(request), status="needs_evidence",
            step=1, continuation_id="next-1", expires_at_ms=now_ms + 90_000, tiles=[self.tile],
        )
        return self.pending.model_copy(deep=True)

    def resume(self, request: OutlineReviewContinue, parts: dict[str, bytes], now_ms: int, *,
               fitted: OutlineResponse | None = None, page_size: tuple[int, int] | None = None,
               script: Callable[[OutlineReviewTools], FinishReview] | None = None) -> OutlineReviewResult:
        pending = self.pending
        if not pending or self.started_at_ms is None or now_ms >= pending.expires_at_ms:
            self.pending = None
            raise ValueError("no_pending_review")
        request.check_request(pending)
        tile = request.evidence[0]
        available = isinstance(tile, ReviewTile)
        if parts.keys() != ({tile.tile_id} if available else set()):
            raise ValueError("review_parts_mismatch")
        if available:
            data = parts[tile.tile_id]
            if len(data) != tile.png_bytes or sha256(data).hexdigest() != tile.png_sha256:
                raise ValueError("review_bytes_mismatch")
            with Image.open(BytesIO(data)) as image:
                if image.format != "PNG" or image.size != (tile.width, tile.height):
                    raise ValueError("review_image_mismatch")
                image.verify()

        self.pending = None
        if available and script is not None:
            if fitted is None or page_size is None:
                raise ValueError("missing_review_original")
            start = OutlineReviewStart(schema_version=request.schema_version, outline=self.base,
                                       upload_id=self.upload_id, request_id=pending.identity.review_id)
            tools = OutlineReviewTools(start, fitted, page_size, strokes=tile.strokes,
                                       truncated=tile.vector_status == "truncated")
            tools.initial_views()
            return tools.finish(script(tools), request_id=request.request_id,
                                duration_ms=now_ms - self.started_at_ms)

        return OutlineReviewResult(
            schema_version=request.schema_version, request_id=request.request_id, identity=pending.identity,
            status="unchanged" if available else "inconclusive",
            reason_code="original_supported" if available else "evidence_unavailable",
            explanation=("The evidence supports the original outline." if available
                         else "The requested detail is unavailable. Check the original outline manually."),
            proposals=[], issues=[], omitted_sections=[], warnings=[] if available else ["Review incomplete."],
            run=dict(duration_ms=now_ms - self.started_at_ms, provider_attempts=0,
                     tool_actions=1, initial_views=int(available), additional_views=0),
        )
