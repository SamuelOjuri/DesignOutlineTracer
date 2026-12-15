"""Versioned review messages. All geometry uses immutable source-page pixels.

The start carries the original input, never client-supplied proposal geometry.
Subsequent messages identify that input without repeating guidance or vectors.
PNG bytes travel separately in multipart fields named by tile_id.
"""
from hashlib import sha256
from math import hypot
from struct import pack
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, StrictFloat, StrictInt, model_validator

from .models import Contract, Identifier, Sha256
from .outline_models import (
    BoundaryPolicy, OutlineEdge, OutlineInput, OutlineProposal, Pixel, VectorSegment, WarningList,
)
from .outline_review_actions import IssueDecision


MAX_CONTINUATION_BYTES = 12 * 1024 * 1024
MAX_DECODED_PIXELS = 8_000_000
MAX_TILE_SIDE = 1536
MAX_STROKES = 4000
MAX_LABELS = 64
Count = Annotated[StrictInt, Field(ge=0)]
EdgeIndex = Annotated[StrictInt, Field(ge=0, le=127)]
TileSide = Annotated[StrictInt, Field(ge=1, le=MAX_TILE_SIDE)]
PngBytes = Annotated[StrictInt, Field(ge=1, le=MAX_CONTINUATION_BYTES)]
Affine = tuple[StrictFloat, StrictFloat, StrictFloat, StrictFloat, StrictFloat, StrictFloat]
Distance = Annotated[StrictFloat, Field(gt=0, le=100_000_000)]


class ReviewCalibration(VectorSegment):
    """A separate known distance in the original viewport, confirmed by the designer."""
    page_id: Identifier
    source_image_hash: Sha256
    roi_id: Identifier
    roi_annotation_revision: Annotated[StrictInt, Field(ge=1)]
    roi_revision: Count
    unit: Literal["mm", "m"]
    distance: Distance
    tolerance_mm: Distance
    confirmed_single_scale: StrictBool

    @model_validator(mode="after")
    def confirmed(self) -> Self:
        if not self.confirmed_single_scale or hypot(self.start.x-self.end.x, self.start.y-self.end.y) < 1:
            raise ValueError("invalid_review_calibration")
        if self.tolerance_mm >= self.distance * (1000 if self.unit == "m" else 1):
            raise ValueError("invalid_calibration_tolerance")
        return self

    def fingerprint(self) -> str:
        # Match the browser's big-endian IEEE 754 encoding, including fractions.
        # Identifiers are restricted to ASCII and cannot contain the delimiter.
        scope = f"{self.page_id}|{self.source_image_hash}|{self.roi_id}|{self.roi_annotation_revision}|{self.roi_revision}|{self.unit}|"
        values = (self.start.x, self.start.y, self.end.x, self.end.y, self.distance, self.tolerance_mm)
        return sha256(scope.encode() + pack(">6d", *(value or 0 for value in values))).hexdigest()


class ReviewMessage(Contract):
    schema_version: Literal["outline-review-1", "outline-review-2"]
    request_id: Identifier


class OutlineReviewStart(ReviewMessage):
    upload_id: Identifier
    outline: OutlineInput
    calibration: ReviewCalibration | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def new_request(self) -> Self:
        if self.request_id == self.outline.request_id:
            raise ValueError("review_reuses_base_request")
        if "calibration" in self.model_fields_set:
            c, base = self.calibration, self.outline
            if (self.schema_version != "outline-review-2" or c is None
                    or (c.page_id, c.source_image_hash, c.roi_id, c.roi_annotation_revision, c.roi_revision)
                    != (base.page_id, base.source_image_hash, base.roi.id, base.roi.revision, base.roi_revision)):
                raise ValueError("stale_review_calibration")
        return self


class ReviewIdentity(Contract):
    review_id: Identifier
    base_request_id: Identifier
    page_id: Identifier
    upload_id: Identifier
    source_image_hash: Sha256
    roi_id: Identifier
    roi_annotation_revision: Annotated[StrictInt, Field(ge=1)]
    roi_revision: Count
    geometry_revision: Count
    boundary_policy: BoundaryPolicy
    boundary_notes_hash: Sha256
    calibration_hash: Sha256 | None = Field(default=None, exclude_if=lambda v: v is None)

    @classmethod
    def from_start(cls, start: OutlineReviewStart) -> Self:
        base = start.outline
        calibration = {}
        if start.schema_version == "outline-review-2":
            calibration["calibration_hash"] = (start.calibration.fingerprint() if start.calibration
                                               else sha256(b"uncalibrated").hexdigest())
        return cls(
            review_id=start.request_id, base_request_id=base.request_id,
            page_id=base.page_id, upload_id=start.upload_id, source_image_hash=base.source_image_hash,
            roi_id=base.roi.id, roi_annotation_revision=base.roi.revision,
            roi_revision=base.roi_revision, geometry_revision=base.geometry_revision,
            boundary_policy=base.boundary_policy, boundary_notes_hash=sha256(base.boundary_notes.encode()).hexdigest(),
            **calibration,
        )

    @model_validator(mode="after")
    def distinct_ids(self) -> Self:
        if "calibration_hash" in self.model_fields_set and self.calibration_hash is None:
            raise ValueError("invalid_calibration_hash")
        if self.review_id == self.base_request_id:
            raise ValueError("review_reuses_base_request")
        return self


class ReviewTransition(ReviewMessage):
    identity: ReviewIdentity

    @model_validator(mode="after")
    def separate_request(self) -> Self:
        if (self.schema_version == "outline-review-2") != bool(self.identity.calibration_hash):
            raise ValueError("review_calibration_version_mismatch")
        if self.request_id == self.identity.base_request_id:
            raise ValueError("review_reuses_base_request")
        return self


class ReviewBounds(Contract):
    left: Pixel
    top: Pixel
    right: Pixel
    bottom: Pixel

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.left >= self.right or self.top >= self.bottom:
            raise ValueError("invalid_review_bounds")
        return self


class ReviewTileRequest(Contract):
    tile_id: Identifier
    source_bounds: ReviewBounds
    max_side_px: TileSide
    max_png_bytes: PngBytes
    max_strokes: Annotated[StrictInt, Field(ge=0, le=MAX_STROKES)]  # zero requests raster only


class ReviewStep(ReviewTransition):
    step: Annotated[StrictInt, Field(ge=1, le=5)]
    continuation_id: Identifier

    def check_tiles(self, ids: list[str]) -> None:
        if len(ids) != len(set(ids)) or (self.step > 1 and len(ids) > 2):
            raise ValueError("invalid_review_tile_batch")


class OutlineReviewNeedsEvidence(ReviewStep):
    status: Literal["needs_evidence"]
    expires_at_ms: Annotated[StrictInt, Field(ge=1, le=2**53 - 1)]  # Unix time
    tiles: Annotated[list[ReviewTileRequest], Field(min_length=1, max_length=3)]

    @model_validator(mode="after")
    def valid_request(self) -> Self:
        if (self.step == 1) != (self.request_id == self.identity.review_id):
            raise ValueError("invalid_review_step")
        self.check_tiles([tile.tile_id for tile in self.tiles])
        return self


class ReviewStroke(VectorSegment):
    # Endpoints can lie outside the tile. Only source PDF clipping sets these flags.
    id: Identifier
    start_clipped: StrictBool
    end_clipped: StrictBool


class DimensionLabel(VectorSegment):
    """Numeric label and text baseline only. Never accept arbitrary PDF text."""
    id: Annotated[str, Field(pattern=r"^pdf_text_[0-9]{1,6}$")]
    value: Distance
    unit: Literal["mm", "m", "unknown"]


class ReviewTile(Contract):
    status: Literal["available"]
    tile_id: Identifier
    source_bounds: ReviewBounds
    width: TileSide
    height: TileSide
    source_to_tile: Affine
    tile_to_source: Affine
    png_sha256: Sha256
    png_bytes: PngBytes
    vector_status: Literal["complete", "truncated", "raster_only", "unavailable", "not_requested"]
    strokes: Annotated[list[ReviewStroke], Field(max_length=MAX_STROKES)]
    labels: Annotated[list[DimensionLabel], Field(max_length=MAX_LABELS)] | None = Field(
        default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def consistent_evidence(self) -> Self:
        if self.strokes and self.vector_status not in ("complete", "truncated"):
            raise ValueError("unexpected_review_strokes")
        if len({stroke.id for stroke in self.strokes}) != len(self.strokes):
            raise ValueError("duplicate_review_stroke")
        # The page viewport already accounts for PDF rotation. Map the fractional
        # source window onto the actual (rounded) pixel dimensions in both directions.
        box = self.source_bounds
        if "labels" in self.model_fields_set:
            if self.labels is None or self.vector_status != "complete":
                raise ValueError("unexpected_dimension_labels")
            ids = {label.id for label in self.labels}
            if (len(ids) != len(self.labels) or ids.intersection(stroke.id for stroke in self.strokes)
                    or any(not (box.left <= p.x <= box.right and box.top <= p.y <= box.bottom)
                           for label in self.labels for p in (label.start, label.end))):
                raise ValueError("invalid_dimension_labels")
        corners = [(box.left, box.top, 0, 0), (box.right, box.bottom, self.width, self.height)]
        for matrix, inverse in ((self.source_to_tile, False), (self.tile_to_source, True)):
            a, b, c, d, e, f = matrix
            if a <= 0 or d <= 0 or b != 0 or c != 0:
                raise ValueError("invalid_tile_transform")
            for x, y, u, v in corners:
                if inverse:
                    x, y, u, v = u, v, x, y
                if abs(a * x + e - u) > 1e-6 or abs(d * y + f - v) > 1e-6:
                    raise ValueError("tile_transform_mismatch")
        return self


class UnavailableReviewTile(Contract):
    status: Literal["unavailable"]
    tile_id: Identifier
    reason: Literal["file_unavailable", "render_failed", "limit_exceeded", "unsupported"]


ReviewEvidence = Annotated[ReviewTile | UnavailableReviewTile, Field(discriminator="status")]


class OutlineReviewContinue(ReviewStep):
    evidence: Annotated[list[ReviewEvidence], Field(min_length=1, max_length=3)]

    @model_validator(mode="after")
    def valid_batch(self) -> Self:
        if self.request_id == self.identity.review_id:
            raise ValueError("review_reuses_start_request")
        self.check_tiles([item.tile_id for item in self.evidence])
        tiles = [item for item in self.evidence if isinstance(item, ReviewTile)]
        if self.schema_version != "outline-review-2" and any(tile.labels is not None for tile in tiles):
            raise ValueError("unexpected_dimension_labels")
        if (sum(tile.png_bytes for tile in tiles) > MAX_CONTINUATION_BYTES
                or sum(tile.width * tile.height for tile in tiles) > MAX_DECODED_PIXELS):
            raise ValueError("review_evidence_too_large")
        return self

    def check_request(self, pending: OutlineReviewNeedsEvidence) -> None:
        """Match metadata to the issued step before looking at any image parts."""
        if (self.schema_version != pending.schema_version or self.identity != pending.identity or self.step != pending.step
                or self.continuation_id != pending.continuation_id or self.request_id == pending.request_id):
            raise ValueError("review_step_mismatch")
        requests = {tile.tile_id: tile for tile in pending.tiles}
        if requests.keys() != {item.tile_id for item in self.evidence}:
            raise ValueError("review_tile_mismatch")
        for item in self.evidence:
            if isinstance(item, UnavailableReviewTile):
                continue
            request = requests[item.tile_id]
            if (item.source_bounds != request.source_bounds
                    or max(item.width, item.height) > request.max_side_px
                    or item.png_bytes > request.max_png_bytes or len(item.strokes) > request.max_strokes
                    or (request.max_strokes == 0) != (item.vector_status == "not_requested")):
                raise ValueError("review_tile_outside_request")


class ReviewSpan(Contract):
    """Inclusive directed range on the original fitted ring. May wrap across edge zero."""
    proposal_id: Identifier
    start_edge: EdgeIndex
    end_edge: EdgeIndex


JoinSupport = Literal["drawn", "raster", "inferred", "partial", "missing"]


class ReviewPathSummary(Contract):
    original: StrictBool
    joins: tuple[JoinSupport, JoinSupport]
    continuous_px: Annotated[StrictFloat, Field(ge=0)]
    inferred_px: Annotated[StrictFloat, Field(ge=0)]
    turns: Annotated[StrictInt, Field(ge=0, le=128)]
    face: Literal["original", "connected", "interior", "exterior", "mixed"]
    measurement: Literal["verified", "conflict", "unverified", "unavailable"]


class ReviewIssue(ReviewSpan, IssueDecision):
    comparison: Annotated[list[ReviewPathSummary], Field(min_length=1, max_length=2)] | None = Field(
        default=None, exclude_if=lambda v: v is None)


class AreaDifference(Contract):
    added_px2: Annotated[StrictFloat, Field(ge=0)]
    removed_px2: Annotated[StrictFloat, Field(ge=0)]


class ReviewEdge(OutlineEdge):
    support: Annotated[StrictFloat, Field(ge=0, le=1)]
    ambiguous: StrictBool


class ReviewedProposal(OutlineProposal):
    """Keep the original component ID and cleaned proposed_points. Index the new ring."""
    edges: Annotated[list[ReviewEdge], Field(min_length=3, max_length=128)]
    inferred_edges: Annotated[list[EdgeIndex], Field(max_length=128)]
    area_vs_fitted: AreaDifference
    area_vs_proposed: AreaDifference

    @model_validator(mode="after")
    def distinct_vertices_and_spans(self) -> Self:
        if len({(p.x, p.y) for p in self.points}) != len(self.points):
            raise ValueError("duplicate_review_vertex")
        if (len(set(self.inferred_edges)) != len(self.inferred_edges)
                or any(index >= len(self.edges) for index in self.inferred_edges)):
            raise ValueError("invalid_inferred_edge")
        return self


class OutlineReviewRun(Contract):
    duration_ms: Annotated[StrictFloat, Field(ge=0)]
    provider_attempts: Annotated[StrictInt, Field(ge=0, le=2)]
    tool_actions: Annotated[StrictInt, Field(ge=0, le=8)]
    initial_views: Annotated[StrictInt, Field(ge=0, le=3)]
    additional_views: Annotated[StrictInt, Field(ge=0, le=2)]


class OutlineReviewResult(ReviewTransition):
    status: Literal["unchanged", "revised", "inconclusive"]
    reason_code: Identifier
    explanation: Annotated[str, Field(min_length=1, max_length=500, pattern=r"\S")]
    proposals: Annotated[list[ReviewedProposal], Field(max_length=8)]
    issues: Annotated[list[ReviewIssue], Field(max_length=128)]
    omitted_sections: Annotated[list[ReviewSpan], Field(max_length=128)]
    warnings: WarningList
    run: OutlineReviewRun

    @model_validator(mode="after")
    def consistent_result(self) -> Self:
        revised = self.status == "revised"
        for issue in self.issues:
            if "comparison" in issue.model_fields_set and (
                    self.schema_version != "outline-review-2" or not issue.comparison
                    or not issue.comparison[0].original or len(issue.comparison) == 2 and issue.comparison[1].original):
                raise ValueError("invalid_path_comparison")
        if revised != bool(self.proposals) or revised != any(i.decision == "select" for i in self.issues):
            raise ValueError("review_status_mismatch")
        ids = {p.id for p in self.proposals}
        if len(ids) != len(self.proposals) or len({i.issue_id for i in self.issues}) != len(self.issues):
            raise ValueError("duplicate_review_id")
        if revised and any(span.proposal_id not in ids for span in [*self.issues, *self.omitted_sections]):
            raise ValueError("unknown_review_component")
        return self


OutlineReviewResponse = Annotated[OutlineReviewNeedsEvidence | OutlineReviewResult, Field(discriminator="status")]
