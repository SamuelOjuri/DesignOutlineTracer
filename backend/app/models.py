from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, model_validator


# Keep previously used names: persisted runs are revalidated against ModelName on restart.
ModelName = Literal["gemini-3.7-flash", "gemini-4-argon", "gemini-4-neon"]
DEFAULT_MODEL: ModelName = "gemini-4-neon"
# These models take a thinking level and ignore sampling parameters; others take a temperature.
THINKING_MODELS: frozenset[ModelName] = frozenset({"gemini-4-argon", "gemini-4-neon"})
Task = Literal["roof_roi", "penetration", "rainwater_outlet"]
Identifier = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[a-zA-Z0-9_-]+$")]
Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Coordinate = Annotated[StrictFloat | StrictInt, Field(ge=0, le=1000, allow_inf_nan=False)]
Box = tuple[Coordinate, Coordinate, Coordinate, Coordinate]
SUBTYPES = {
    "roof_roi": (),
    "penetration": ("rooflight", "vent", "flue", "access_hatch", "riser", "lift_overrun", "other_upstand", "unknown"),
    "rainwater_outlet": ("internal_outlet", "parapet_outlet", "scupper"),
}


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Geometry(Contract):
    box_2d: Box

    @model_validator(mode="after")
    def ordered_box(self) -> Self:
        ymin, xmin, ymax, xmax = self.box_2d
        if ymin >= ymax or xmin >= xmax:
            raise ValueError("invalid_box_order")
        return self


class PageContext(Contract):
    document_id: Identifier
    file_name: Annotated[str, Field(min_length=1, max_length=255)]
    page_id: Identifier
    page_index: Annotated[StrictInt, Field(ge=0)]
    source_image_hash: Sha256
    source_width: Annotated[StrictInt, Field(gt=0)]
    source_height: Annotated[StrictInt, Field(gt=0)]
    render_scale: Annotated[StrictFloat, Field(gt=0)]
    render_rotation: Literal[0, 90, 180, 270]
    render_version: Annotated[str, Field(min_length=1, max_length=160)]
    pdf_view_box: tuple[StrictFloat, StrictFloat, StrictFloat, StrictFloat]


class AcceptedRoi(Geometry):
    id: Identifier
    revision: Annotated[StrictInt, Field(ge=1)]


Pixel = Annotated[StrictFloat | StrictInt, Field(ge=0, le=10_000_000, allow_inf_nan=False)]


class PixelPoint(Contract):
    x: Pixel
    y: Pixel


Ring = Annotated[list[PixelPoint], Field(min_length=3, max_length=128)]
ScopeRing = Annotated[list[PixelPoint], Field(min_length=3, max_length=512)]


class PenetrationScope(Contract):
    roi_id: Identifier
    outline_id: Identifier
    outer: ScopeRing
    holes: Annotated[list[ScopeRing], Field(max_length=100)] = Field(default_factory=list)


class DetectionVector(Contract):
    start: PixelPoint
    end: PixelPoint


class DetectionInput(Contract):
    page_id: Identifier
    request_id: Identifier
    task: Task
    source_image_hash: Sha256
    roi_revision: Annotated[StrictInt, Field(ge=0)] | None
    geometry_revision: Annotated[StrictInt, Field(ge=0)]
    accepted_rois: Annotated[list[AcceptedRoi], Field(max_length=25)] = Field(default_factory=list)
    follow_up_of: Identifier | None = None
    # Penetration geometry is in original page pixels; boxes remain normalized.
    scopes: Annotated[list[PenetrationScope], Field(max_length=100)] = Field(default_factory=list)
    vector_segments: Annotated[list[DetectionVector], Field(max_length=30000)] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_parents(self) -> Self:
        if self.task == "roof_roi":
            if self.accepted_rois or self.roi_revision is not None:
                raise ValueError("unexpected_parents")
        elif not self.accepted_rois or self.roi_revision is None:
            raise ValueError("accepted_parents_required")
        if len({parent.id for parent in self.accepted_rois}) != len(self.accepted_rois):
            raise ValueError("duplicate_parents")
        if self.task != "penetration" and (self.scopes or self.vector_segments):
            raise ValueError("unexpected_penetration_geometry")
        if any(scope.roi_id not in {parent.id for parent in self.accepted_rois} for scope in self.scopes):
            raise ValueError("unknown_scope_parent")
        if sum(len(ring) for scope in self.scopes for ring in [scope.outer, *scope.holes]) > 8192:
            raise ValueError("scope_geometry_too_large")
        return self


class Proposal(Geometry):
    label: Annotated[str, Field(min_length=1, max_length=240)]
    roi_id: Identifier | None = None
    subtype: str | None = None
    footprint: Ring | None = None

    @model_validator(mode="after")
    def nonblank_label(self) -> Self:
        if not self.label.strip():
            raise ValueError("invalid_label")
        return self


class Annotation(Proposal):
    id: Identifier
    page_id: Identifier
    kind: Task
    proposed_box_2d: Box
    origin: Literal["gemini"] = "gemini"
    review_status: Literal["suggested"] = "suggested"
    validity: Literal["current"] = "current"
    revision: Literal[1] = 1
    edits: list = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    proposed_footprint: Ring | None = None
    footprint_source: Literal["model", "vector", "raster", "manual", "legacy_box"] | None = None
    outline_id: Identifier | None = None


class DetectionRun(Contract):
    page_id: Identifier
    request_id: Identifier
    task: Task
    source_image_hash: Sha256
    roi_revision: int | None
    geometry_revision: int
    model: ModelName
    prompt_version: str
    schema_version: Literal["1"] = "1"
    settings: dict
    started_at: str
    duration_ms: float
    status: Literal["complete", "no_detections", "partial"]
    warnings: list[str]
    cached: bool
    provider_attempts: int


class DetectionResponse(Contract):
    schema_version: Literal["1"] = "1"
    page_id: Identifier
    request_id: Identifier
    task: Task
    status: Literal["complete", "no_detections", "partial"]
    roi_revision: int | None
    model: ModelName
    prompt_version: str
    annotations: list[Annotation]
    warnings: list[str]
    run: DetectionRun
