"""Bind the transient review controller to the existing ROI operation and paid-call ledger."""
import asyncio
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from typing import TYPE_CHECKING

from PIL import Image

from .errors import RoiError
from .outline_models import OutlineResponse
from .outline_review_models import (
    OutlineReviewContinue, OutlineReviewNeedsEvidence, OutlineReviewResponse, OutlineReviewResult,
    OutlineReviewStart, ReviewIdentity, ReviewTile,
)
from .outline_service import bounded_cpu
from .service import Operation, PageRecord, RoiService, Session, digest

if TYPE_CHECKING:
    from .outline_review_service import OutlineReviewRunState


def _verify_images(request: OutlineReviewContinue, parts: dict[str, bytes], hashes: dict[str, str]) -> None:
    """The decoder must agree with the bounded metadata before pixels reach a tool or provider."""
    tiles = {item.tile_id: item for item in request.evidence if isinstance(item, ReviewTile)}
    if parts.keys() != tiles.keys():
        raise RoiError("review_parts_mismatch")
    for tile_id, tile in tiles.items():
        data = parts[tile_id]
        if len(data) != tile.png_bytes or hashes[tile_id] != tile.png_sha256:
            raise RoiError("review_bytes_mismatch")
        box = tile.source_bounds
        width, height = box.right - box.left, box.bottom - box.top
        scale = max(tile.width, tile.height) / max(width, height)
        if (abs(max(1, width * scale) - tile.width) > .500001
                or abs(max(1, height * scale) - tile.height) > .500001):
            raise RoiError("review_image_mismatch")
        try:
            with Image.open(BytesIO(data), formats=["PNG"]) as image:
                if image.size != (tile.width, tile.height) or image.is_animated:
                    raise RoiError("review_image_mismatch")
                image.verify()
            with Image.open(BytesIO(data), formats=["PNG"]) as image:
                image.load()
                if image.getexif().get(274, 1) != 1:
                    raise RoiError("review_image_mismatch")
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            raise RoiError("review_image_mismatch") from None


@dataclass
class _Run:
    state: "OutlineReviewRunState"
    started: float
    deadline: float
    allowance: int
    request_id: str
    attempts: int = 0

    def result(self, response: OutlineReviewResult, now: float) -> OutlineReviewResult:
        response.run.duration_ms = max(0., (now - self.started) * 1000)
        response.run.provider_attempts = self.attempts
        return response

    def fallback(self, now: float, reason: str = "review_interrupted") -> OutlineReviewResult:
        return self.result(self.state.fallback(self.request_id, reason), now)


class OutlineReviewOperations:
    def __init__(self, service: RoiService, *, recorder=None):
        self.service = service
        self.recorder = recorder  # Supplied only by the private, in-memory evaluation harness.
        self._runs: dict[tuple[str, str], _Run] = {}
        self._image_slots = asyncio.Semaphore(service.settings.max_image_preparations)

    def clear(self) -> None:
        self._runs.clear()

    def remove_upload(self, upload_id: str) -> None:
        for key in list(self._runs):
            if key[0] == upload_id:
                del self._runs[key]

    def expire(self, session: Session, page: PageRecord, now: float) -> bool:
        changed = False
        for key, run in list(self._runs.items()):
            if key[0] != page.upload_id or now < run.deadline:
                continue
            op = session.operations[run.request_id]
            # Active work runs under asyncio.timeout and checks the clock again before publication.
            if isinstance(op.response, OutlineReviewNeedsEvidence):
                op.review_fallback = run.fallback(now, "review_expired")
                op.interrupted = True
                del self._runs[key]
                changed = True
        return changed

    def _context(self, owner: str, page_id: str, identity: ReviewIdentity) -> tuple[Session, PageRecord]:
        if not self.service.settings.outline_review_enabled:
            raise RoiError("outline_review_disabled", 404)
        session, page = self.service.get_page(owner, page_id)
        if (identity.page_id != page_id or identity.upload_id != page.upload_id
                or identity.source_image_hash != page.image.source_hash):
            raise RoiError("review_context_mismatch", 409)
        return session, page

    @staticmethod
    def _key(review_id: str) -> str:
        # Unlike a detection cache key, this groups only transitions of one explicit review.
        return "outline-review:" + review_id

    def _existing(self, session: Session, page: PageRecord, review_id: str, request_id: str,
                  fingerprint: str) -> Operation | None:
        op = session.operations.get(request_id)
        if op is not None:
            if (op.upload_id, op.key, op.fingerprint) != (page.upload_id, self._key(review_id), fingerprint):
                raise RoiError("request_identity_conflict", 409)
        elif len(session.operations) >= self.service.settings.max_requests_per_session:
            raise RoiError("request_limit_exceeded", 429)
        return op

    async def _wait(self, session: Session, page: PageRecord, op: Operation) -> OutlineReviewResponse:
        try:
            response = await self.service.replay_operation(op, session, page)
        except asyncio.CancelledError:
            if op.error and op.error[0] == "review_cancelled":
                raise RoiError(*op.error) from None
            raise
        # DELETE or expiry may race a shielded operation's final durable write.
        if isinstance(response, OutlineReviewNeedsEvidence) and self.expire(session, page, self.service.clock()):
            self.service.persist()
            await self.service.flush()
        if session.pages.get(page.context.page_id) is not page or page.expires <= self.service.clock():
            raise RoiError("page_not_found", 404)
        if op.error:
            raise RoiError(*op.error)
        if isinstance(response, OutlineReviewNeedsEvidence):
            # A client may retry the start even after a later step lost its
            # transient state. Don't send it back to an unusable browser window.
            for step in session.operations.values():
                if step.key == op.key and step.interrupted and step.task is None:
                    fallback = step.review_fallback or step.response
                    if isinstance(fallback, OutlineReviewResult):
                        return fallback.model_copy(deep=True, update={"request_id": response.request_id})
        return response

    def _remaining(self, session: Session, run: _Run) -> int:
        service = self.service
        service.refresh_budget()
        return max(0, min(run.allowance - run.attempts,
                          service.settings.max_calls_per_session - session.calls,
                          service.settings.max_total_calls - service.total_calls))

    async def start(self, owner: str, page_id: str, request: OutlineReviewStart) -> OutlineReviewResponse:
        identity = ReviewIdentity.from_start(request)
        session, page = self._context(owner, page_id, identity)
        if request.calibration:
            from .outline_geometry import _bounds
            from .outline_review_dimensions import validate_calibration
            try:
                validate_calibration(request, _bounds(request.outline.roi.box_2d, page.context.source_width,
                                                      page.context.source_height))
            except ValueError:
                raise RoiError("invalid_review_calibration", 422) from None
        service, settings = self.service, self.service.settings
        data = request.model_dump(mode="json")
        fingerprint = digest(data)
        rid = request.request_id
        existing = self._existing(session, page, rid, rid, fingerprint)
        if existing is not None:
            return await self._wait(session, page, existing)
        base = session.operations.get(identity.base_request_id)
        if (base is None or base.upload_id != page.upload_id or base.fingerprint != digest(data["outline"])
                or base.task is not None and (not base.task.done() or base.task.cancelled() or base.task.exception())
                or not isinstance(base.response, OutlineResponse) or not base.response.proposals):
            raise RoiError("review_context_mismatch", 409)
        if len(self._runs) >= settings.max_pending_outline_reviews:
            raise RoiError("review_limit_exceeded", 429)
        now = service.clock()
        deadline = min(now + settings.outline_review_timeout_seconds, now + settings.timeout_seconds,
                       session.expires, page.expires)
        allowance = max(0, min(settings.outline_review_max_calls,
                               settings.outline_review_max_total_attempts - base.response.run.provider_attempts))
        from .outline_review_service import OutlineReviewRunState
        state = OutlineReviewRunState(
            request, base.response, page.image.original, page.image.png,
            expires_at_ms=int((service.wall_clock() + deadline - now) * 1000), max_calls=allowance,
            max_response_bytes=settings.max_response_bytes, recorder=self.recorder,
        )
        run = _Run(state, now, deadline, allowance, rid)
        return await self._claim(session, page, rid, fingerprint, run, None, None, {})

    def _pending(self, session: Session, page: PageRecord, request: OutlineReviewContinue) -> Operation:
        key = self._key(request.identity.review_id)
        for op in session.operations.values():
            if (op.key == key and op.upload_id == page.upload_id and op.review_fallback is not None
                    and isinstance(op.response, OutlineReviewNeedsEvidence)):
                try:
                    request.check_request(op.response)
                except ValueError:
                    raise RoiError("review_step_mismatch", 409) from None
                return op
        raise RoiError("review_step_mismatch", 409)

    async def resume(self, owner: str, page_id: str, request: OutlineReviewContinue,
                     parts: dict[str, bytes]) -> OutlineReviewResponse:
        session, page = self._context(owner, page_id, request.identity)
        rid = request.identity.review_id
        hashes = {name: sha256(data).hexdigest() for name, data in parts.items()}
        fingerprint = digest({"metadata": request.model_dump(mode="json"), "parts": hashes})
        existing = self._existing(session, page, rid, request.request_id, fingerprint)
        if existing is not None:
            return await self._wait(session, page, existing)
        pending = self._pending(session, page, request)
        if parts or any(isinstance(item, ReviewTile) for item in request.evidence):
            async with self._image_slots:
                await bounded_cpu(_verify_images, request, parts, hashes)
            # Validation yielded. Recheck ownership, expiry, exact replay and the single-use token.
            session, page = self._context(owner, page_id, request.identity)
            existing = self._existing(session, page, rid, request.request_id, fingerprint)
            if existing is not None:
                return await self._wait(session, page, existing)
            pending = self._pending(session, page, request)
        run = self._runs.get((page.upload_id, rid))
        return await self._claim(session, page, rid, fingerprint, run, pending, request, parts)

    async def _claim(self, session: Session, page: PageRecord, rid: str, fingerprint: str,
                     run: _Run | None, pending: Operation | None,
                     evidence: OutlineReviewContinue | None, parts: dict[str, bytes]) -> OutlineReviewResponse:
        """No await between testing and consuming the token and installing the joinable task."""
        service = self.service
        request_id = evidence.request_id if evidence else rid
        if run and service.active_calls >= service.settings.max_concurrent_requests:
            raise RoiError("concurrency_limit_exceeded", 429)
        previous = pending.review_fallback if pending else None
        if run:
            previous_id = run.request_id
            run.request_id = request_id
            recovery = run.fallback(service.clock())
        else:
            # Expired or restored while waiting for a browser. Consume the known
            # token once and return the recorded unresolved sections without a call.
            if previous is None:
                raise RoiError("review_step_mismatch", 409)
            recovery = previous.model_copy(deep=True, update={"request_id": request_id})

        async def execute():
            if run is None:
                return recovery
            return await self._advance(session, page, rid, run, evidence, parts)

        previous_response = pending.response if pending else None
        if pending:
            pending.review_fallback = None
            if run is None:
                # No retry should send the browser back to an expired evidence window.
                pending.response = previous
        if run:
            service.active_calls += 1
        try:
            service.start_operation(session, page, request_id, fingerprint, self._key(rid), execute,
                                    uses_slot=run is not None, review_fallback=recovery)
        except Exception:
            if pending:
                pending.review_fallback = previous
                pending.response = previous_response
            if run:
                run.request_id = previous_id
            raise
        if run:
            self._runs[page.upload_id, rid] = run
        return await self._wait(session, page, session.operations[request_id])

    async def _advance(self, session: Session, page: PageRecord, rid: str, run: _Run,
                       evidence: OutlineReviewContinue | None, parts: dict[str, bytes]) -> OutlineReviewResponse:
        service = self.service
        op = session.operations[run.request_id]
        key = page.upload_id, rid

        def check_active():
            if session.pages.get(page.context.page_id) is not page or page.expires <= service.clock():
                raise RoiError("page_not_found", 404)
            if self._runs.get(key) is not run or not service.settings.outline_review_enabled:
                raise RoiError("review_cancelled", 409)
            if service.clock() >= run.deadline:
                raise TimeoutError

        async def dispatch(observation, images, *, final_only):
            # A retry spends another review attempt and may leave only a decision turn.
            for attempt in range(1, service.settings.max_attempts + 1):
                async with service.provider_slots:
                    check_active()
                    remaining = self._remaining(session, run)
                    if not remaining:
                        raise RoiError("call_budget_exceeded", 429)
                    run.state.max_calls = run.state.provider_attempts + (1 if final_only else remaining)
                    run.attempts += 1
                    op.review_fallback = run.fallback(service.clock())
                    service.reserve_call(session)
                    await service.flush()
                    check_active()
                    try:
                        return await service.provider.generate_outline_review(
                            observation, images, final_only=final_only or remaining == 1)
                    except RoiError as exc:
                        if not exc.retryable or attempt == service.settings.max_attempts or not self._remaining(session, run):
                            raise
                await asyncio.sleep(.1 * attempt)

        paused = False
        try:
            check_active()
            run.state.max_calls = run.state.provider_attempts + self._remaining(session, run)
            if not (getattr(service.provider, "outline_review_ready", service.provider.ready)
                    and callable(getattr(service.provider, "generate_outline_review", None))):
                return run.fallback(service.clock(), "provider_not_configured")
            async with asyncio.timeout(run.deadline - service.clock()):
                result = await run.state.advance(run.request_id, evidence, parts, dispatch)
                check_active()
            if isinstance(result, OutlineReviewNeedsEvidence):
                if not self._remaining(session, run):
                    return run.fallback(service.clock(), "call_budget_exceeded")
                op.review_fallback = run.fallback(service.clock())
                paused = True
                return result
            return run.result(result, service.clock())
        except TimeoutError:
            return run.fallback(service.clock(), "review_expired")
        except RoiError as exc:
            if exc.code in {"page_not_found", "review_cancelled", "storage_unavailable"}:
                raise
            reason = "call_budget_exceeded" if exc.code == "call_budget_exceeded" else "provider_unavailable"
            return run.fallback(service.clock(), reason)
        except Exception:
            # No model text, drawing data or partial changes leave a failed run.
            return run.fallback(service.clock(), "review_failed")
        finally:
            if not paused:
                self._runs.pop(key, None)

    async def cancel(self, owner: str, page_id: str, review_id: str) -> None:
        session, page = self.service.get_page(owner, page_id)
        key = self._key(review_id)
        start = session.operations.get(review_id)
        if start is None or start.upload_id != page.upload_id or start.key != key:
            raise RoiError("review_not_found", 404)
        self._runs.pop((page.upload_id, review_id), None)
        for op in session.operations.values():
            if op.key != key or op.upload_id != page.upload_id:
                continue
            if op.task is not None:
                op.task.cancel()
            op.response = op.review_fallback = None
            op.interrupted = False
            op.error = ("review_cancelled", 409, False)
        self.service.persist()
        await self.service.flush()
