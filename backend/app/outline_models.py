"""Versioned contracts for reviewed exterior-outline proposals.

Coordinates in the public response are source-page pixels, independent of zoom.
The provider's crop-relative coordinate contract is deliberately separate.
"""
from dataclasses import dataclass
from math import hypot
from typing import Annotated, Literal

from pydantic import Field, StrictFloat, StrictInt, model_validator

from .models import AcceptedRoi, Contract, Identifier, ModelName, Sha256


BoundaryPolicy = Literal["inner_parapet", "roof_deck", "outer_roof"]
OutlineStatus = Literal["complete", "needs_review", "no_outline", "roi_too_tight"]
Pixel = Annotated[StrictFloat | StrictInt, Field(ge=0, le=10_000_000, allow_inf_nan=False)]
Normalized = Annotated[StrictFloat | StrictInt, Field(ge=0, le=1000, allow_inf_nan=False)]
WarningList = Annotated[list[Annotated[str, Field(min_length=1, max_length=500)]], Field(max_length=50)]


class OutlinePoint(Contract):
    x: Pixel
    y: Pixel


class VectorSegment(Contract):
    start: OutlinePoint
    end: OutlinePoint

    @model_validator(mode="after")
    def nonzero(self):
        if self.start == self.end:
            raise ValueError("zero_length_segment")
        return self


class DimensionLabel(VectorSegment):
    """Numeric text baseline only. Never accept free-form PDF text."""
    id: Annotated[str, Field(pattern=r"^pdf_text_[0-9]{1,6}$")]
    value: Annotated[StrictFloat, Field(gt=0, le=100_000_000, allow_inf_nan=False)]
    unit: Literal["mm", "m", "unknown"]


class ConstructionEvidence(Contract):
    version: Literal["v9"]
    labels: Annotated[list[DimensionLabel], Field(max_length=64)] = Field(default_factory=list)
    strokes: Annotated[list[VectorSegment], Field(max_length=800)] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_labels(self):
        if len({label.id for label in self.labels}) != len(self.labels):
            raise ValueError("duplicate_dimension_label")
        if any(hypot(s.end.x-s.start.x, s.end.y-s.start.y) < 1 for s in [*self.labels, *self.strokes]):
            raise ValueError("subpixel_construction_segment")
        return self


class OutlineInput(Contract):
    schema_version: Literal["outline-1"]
    page_id: Identifier
    request_id: Identifier
    source_image_hash: Sha256
    roi_revision: Annotated[StrictInt, Field(ge=0)]
    geometry_revision: Annotated[StrictInt, Field(ge=0)]
    roi: AcceptedRoi
    boundary_policy: BoundaryPolicy
    boundary_notes: Annotated[str, Field(max_length=1000)] = ""
    vector_segments: Annotated[list[VectorSegment], Field(max_length=2000)] = Field(default_factory=list)
    construction: ConstructionEvidence | None = Field(default=None, exclude_if=lambda v: v is None)


class NormalizedPoint(Contract):
    x: Normalized
    y: Normalized


class ModelPolygon(Contract):
    points: Annotated[list[NormalizedPoint], Field(min_length=3, max_length=128)]


class ModelOutline(Contract):
    polygons: Annotated[list[ModelPolygon], Field(max_length=8)]
    roi_too_tight: bool


EdgeIndex = Annotated[StrictInt, Field(ge=0, le=127)]
Fraction = Annotated[StrictFloat, Field(ge=0, le=1, allow_inf_nan=False)]


class OutlineEdge(Contract):
    index: EdgeIndex
    support: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
    source: Literal["vector", "raster", "unsupported"]
    ambiguous: bool


class OutlineCheck(Contract):
    """A directed interval on the fitted edge. A vertex identifies a disputed join."""
    edge: EdgeIndex
    start: Fraction
    end: Fraction
    vertex: EdgeIndex | None = Field(default=None, exclude_if=lambda v: v is None)
    category: Literal["construction", "continuation", "positioning"]
    source: Literal["vector", "raster", "dimension", "geometry"]
    code: Annotated[str, Field(pattern=r"^[a-z_]{1,64}$")]
    reason: Annotated[str, Field(min_length=1, max_length=500)]
    action: Annotated[str, Field(min_length=1, max_length=500)]


class OutlineProposal(Contract):
    id: Identifier
    points: Annotated[list[OutlinePoint], Field(min_length=3, max_length=128)]
    proposed_points: Annotated[list[OutlinePoint], Field(min_length=3, max_length=128)]
    edges: Annotated[list[OutlineEdge], Field(min_length=3, max_length=128)]
    warnings: WarningList
    checks: Annotated[list[OutlineCheck], Field(max_length=128 * 21)] | None = Field(
        default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def matching_edges(self):
        if [edge.index for edge in self.edges] != list(range(len(self.points))):
            raise ValueError("outline_edge_identity_mismatch")
        if self.checks is not None:
            for check in self.checks:
                if (check.edge >= len(self.points) or check.start >= check.end or check.code not in self.warnings
                        or check.vertex is not None and not (
                            check.vertex == check.edge and check.start == 0
                            or check.vertex == (check.edge+1) % len(self.points) and check.end == 1)):
                    raise ValueError("invalid_outline_check")
            flagged = {check.edge for check in self.checks}
            if any(e.ambiguous != (e.index in flagged) or
                   not e.ambiguous and (e.source == "unsupported" or e.support < .55) for e in self.edges):
                raise ValueError("outline_check_coverage_mismatch")
        return self


CornerIndex = Annotated[StrictInt, Field(ge=0, le=3)]


class ProjectedEnd(Contract):
    edge: CornerIndex
    vertex: CornerIndex
    length_px: Annotated[float, Field(gt=0, le=48, allow_inf_nan=False)]


class WitnessedDimension(Contract):
    value: Annotated[StrictFloat, Field(gt=0, le=100_000_000, allow_inf_nan=False)]
    unit: Literal["mm", "m", "unknown"]


class MeasuredAlternative(Contract):
    points: Annotated[list[OutlinePoint], Field(min_length=4, max_length=4)]
    edges: Annotated[list[OutlineEdge], Field(min_length=4, max_length=4)]
    wall_edge: CornerIndex
    projections: Annotated[list[ProjectedEnd], Field(max_length=8)]
    dimensions: Annotated[list[WitnessedDimension], Field(min_length=2, max_length=2)]

    @model_validator(mode="after")
    def matching_evidence(self):
        if ([e.index for e in self.edges] != list(range(4)) or not self.edges[self.wall_edge].ambiguous
                or len({(p.edge, p.vertex) for p in self.projections}) != len(self.projections)):
            raise ValueError("invalid_measured_edges")
        for p in self.projections:
            a, b = self.points[p.edge], self.points[(p.edge+1) % 4]
            if (p.vertex not in (p.edge, (p.edge+1) % 4) or not self.edges[p.edge].ambiguous
                    or p.length_px >= hypot(a.x-b.x, a.y-b.y)):
                raise ValueError("invalid_measured_projection")
        return self


class OutlineCrop(Contract):
    x: Pixel
    y: Pixel
    width: Annotated[StrictInt, Field(gt=0)]
    height: Annotated[StrictInt, Field(gt=0)]
    inference_width: Annotated[StrictInt, Field(gt=0, le=2048)]
    inference_height: Annotated[StrictInt, Field(gt=0, le=2048)]


class OutlineRun(Contract):
    model: ModelName
    prompt_version: str
    algorithm_version: str
    settings: dict
    duration_ms: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    cached: bool
    provider_attempts: Annotated[StrictInt, Field(ge=0, le=2)]


class OutlineResponse(Contract):
    schema_version: Literal["outline-1"] = "outline-1"
    page_id: Identifier
    request_id: Identifier
    source_image_hash: Sha256
    roi_revision: Annotated[StrictInt, Field(ge=0)]
    geometry_revision: Annotated[StrictInt, Field(ge=0)]
    roi_id: Identifier
    roi_annotation_revision: Annotated[StrictInt, Field(ge=1)]
    boundary_policy: BoundaryPolicy
    status: OutlineStatus
    proposals: Annotated[list[OutlineProposal], Field(max_length=8)]
    measured_alternative: MeasuredAlternative | None = Field(default=None, exclude_if=lambda v: v is None)
    warnings: WarningList
    crop: OutlineCrop
    run: OutlineRun

    @model_validator(mode="after")
    def consistent_status(self):
        if bool(self.proposals) != (self.status in {"complete", "needs_review"}):
            raise ValueError("outline_status_mismatch")
        if self.measured_alternative and (self.status != "needs_review" or len(self.proposals) != 1
                                          or self.boundary_policy != "inner_parapet"):
            raise ValueError("invalid_measured_context")
        for proposal in self.proposals:
            if self.run.settings.get("fitting_revision") == 11 and proposal.checks is None:
                raise ValueError("missing_outline_checks")
            if proposal.checks is not None and (self.run.algorithm_version != "source-supported-outline-v9"
                    or proposal.checks and self.status != "needs_review"
                    or any(check.code not in self.warnings for check in proposal.checks)):
                raise ValueError("invalid_outline_check_context")
        return self


@dataclass
class CachedOutline:
    response: OutlineResponse
    expires: float
