"""Model-facing review turns. The controller checks issued IDs and remaining budgets.

Each section ID denotes an edge, corner or span on a proposal. Searches and
comparisons use its latest view, including one requested in the same batch.
"""
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, StrictInt, model_validator

from .models import Contract, Identifier


def _unique(values: list[str]) -> list[str]:
    if len(values) != len(set(values)):
        raise ValueError("duplicate_review_reference")
    return values


class InspectSection(Contract):
    operation: Literal["inspect_section"]
    proposal_id: Identifier
    section_id: Identifier
    context_px: Annotated[StrictInt, Field(ge=0, le=1536)]
    detail: Literal["source", "high"]


TargetKind = Literal["endpoint", "finite_crossing", "projection", "parallel_face"]


class FindSnapTargets(Contract):
    operation: Literal["find_snap_targets"]
    section_id: Identifier
    kinds: Annotated[list[TargetKind], Field(min_length=1, max_length=4), AfterValidator(_unique)]


class ComparePaths(Contract):
    """Follow the ring's stored order from start to end, including wraparound."""

    operation: Literal["compare_paths"]
    section_id: Identifier
    start_anchor_id: Identifier
    end_anchor_id: Identifier

    @model_validator(mode="after")
    def distinct_anchors(self) -> Self:
        if self.start_anchor_id == self.end_anchor_id:
            raise ValueError("identical_review_anchors")
        return self


class Candidate(Contract):
    candidate_id: Identifier


class PointChain(Contract):
    # The first and last points are the directed anchors.
    section_id: Identifier
    point_ids: Annotated[list[Identifier], Field(min_length=2, max_length=128), AfterValidator(_unique)]


class PreviewPolyline(Contract):
    operation: Literal["preview_polyline"]
    route: Candidate | PointChain


ToolAction = Annotated[
    InspectSection | FindSnapTargets | ComparePaths | PreviewPolyline,
    Field(discriminator="operation"),
]


class ReviewScope(Contract):
    review_id: Identifier
    draft_revision: Annotated[StrictInt, Field(ge=0)]


class ToolBatch(ReviewScope):
    actions: Annotated[list[ToolAction], Field(min_length=1, max_length=8)]


MAX_EXPLANATION_CHARS = 500


class IssueDecision(Contract):
    issue_id: Identifier
    decision: Literal["keep", "select", "defer"]
    reason_code: Identifier
    explanation: Annotated[str, Field(min_length=1, max_length=MAX_EXPLANATION_CHARS, pattern=r"\S")]
    evidence_ids: Annotated[list[Identifier], Field(max_length=32), AfterValidator(_unique)]

    @model_validator(mode="after")
    def supported_decision(self) -> Self:
        if self.decision != "defer" and not self.evidence_ids:
            raise ValueError("missing_review_evidence")
        return self


class KeepOrDefer(IssueDecision):
    decision: Literal["keep", "defer"]


class SelectRoute(IssueDecision):
    decision: Literal["select"]
    candidate_id: Identifier


Decision = Annotated[KeepOrDefer | SelectRoute, Field(discriminator="decision")]


class FinishReview(ReviewScope):
    operation: Literal["finish_review"]
    decisions: Annotated[list[Decision], Field(min_length=1, max_length=128)]

    @model_validator(mode="after")
    def distinct_issues(self) -> Self:
        _unique([decision.issue_id for decision in self.decisions])
        return self


# On the final turn the controller exposes only FinishReview.
ReviewTurn = ToolBatch | FinishReview
