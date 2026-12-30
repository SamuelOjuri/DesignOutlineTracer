"""Read the private CAD validation packs without deriving inference inputs from answers."""
from collections import Counter
from datetime import date
from hashlib import sha256
from math import isclose, isfinite
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely.geometry import MultiPolygon, Polygon

from .contracts import ReferenceError, validate_box
from .outline_benchmark import REPOSITORY, load_outline_manifest
from .runner import read_bounded_json


VALIDATION_ROOT = REPOSITORY / "docs/validation/Validation Data 15122026"
DEVELOPMENT_ROOT = REPOSITORY / "docs/validation/Development"


class RegionScope(BaseModel):
    """The input box is independent of the exterior selected for scoring."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    case_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    sample_id: str = Field(min_length=1)
    roi_box: list[float]
    boundary_policy: Literal["inner_parapet", "outer_roof", "roof_deck"]
    boundary_notes: str = Field(default="", max_length=1000)
    tags: list[str] = Field(default_factory=list)
    roof_ids: list[str] = Field(default_factory=list, max_length=8)
    combined_footprint: bool = False

    @model_validator(mode="after")
    def check(self):
        validate_box(self.roi_box)
        if (bool(self.roof_ids) == self.combined_footprint or
                len(set(self.roof_ids)) != len(self.roof_ids)):
            raise ValueError("select_roofs_or_combined_footprint")
        return self


class Region(RegionScope):
    """The earlier paired review protocol also requires a signed, calibrated selection."""

    mm_per_px: float = Field(gt=0)
    tolerance_mm: float = Field(gt=0)
    reviewer: str = Field(pattern=r"\S")
    reviewed_on: date = Field(strict=False)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["outline-review-validation-1"]
    cohort: Literal["blind", "marked", "existing_scheme"]
    cases: list[Region] = Field(min_length=1)


def _cohort(sample):
    if sample["split"] == "reference_only":
        return "reference_only"
    if sample.get("benchmark_category") == "existing_tapered_scheme":
        return "existing_scheme"
    if sample["input"].get("pre_marked_scope") is True:
        return "marked"
    if sample.get("blind_architectural_benchmark_eligible") is True:
        return "blind"
    return "unclassified"


def _source_size(sample):
    """The supplied v1 packs use the full media box and the displayed rotation."""
    page, frame = sample["input"], sample["coordinates"]["page_px"]
    rotation = page["rotation_deg"]
    if (sample["schema_version"] not in ("1.0", "1.1") or frame["unit"] != "px" or
            frame["pdfjs_scale"] != 2 or frame["axes"] != ["right", "down"] or
            frame["order"] != ["x", "y"] or rotation not in (0, 90, 180, 270) or
            type(page["page_index"]) is not int or not 0 <= page["page_index"] < page["page_count"]):
        raise ReferenceError("invalid_validation_frame")
    x, y, right, bottom = page["media_box_pt"]
    size = [2 * (right-x), 2 * (bottom-y)]
    if rotation in (90, 270):
        size.reverse()
    actual = frame["viewport_size_px"]
    if len(actual) != 2 or not all(a >= 1 and isclose(a, b, abs_tol=.01) for a, b in zip(actual, size)):
        raise ReferenceError("invalid_validation_frame")
    # Assigning continuous viewport dimensions to canvas.width/height truncates.
    return list(map(int, actual))


def _sample(root, path):
    if not path.resolve().is_relative_to(root):
        raise ReferenceError("validation_path_outside_pack")
    sample = read_bounded_json(path)
    inputs = path.parent.parent / "inputs"
    filename = sample["input"]["file"]
    document = (inputs / filename).resolve()
    if (document.suffix.lower() != ".pdf" or document.name != filename or
            document.parent != inputs or not document.is_relative_to(root)):
        raise ReferenceError("invalid_validation_pdf_path")
    return sample, document


def _samples(root):
    root = root.resolve()
    development = [c for c in load_outline_manifest().cases if c.split == "development"]
    source_hashes = {c.source_sha256 for c in development}
    development_jobs = {c.id.partition("-")[0].casefold() for c in development}
    samples, jobs, sources = {}, {}, {}
    for path in sorted(root.glob("*/references/*_reference.json")):
        sample, document = _sample(root, path)
        sid, project = sample["sample_id"], sample["project_id"]
        group = sample.get("project_group") or project
        if not sid or sid in samples:
            raise ReferenceError("duplicate_validation_sample")
        page = sample["input"]
        if (not group or not project or jobs.setdefault(project, group) != group or
                sources.setdefault(page["sha256"], group) != group):
            raise ReferenceError("inconsistent_validation_job")
        reasons = []
        if not document.is_file() or sha256(document.read_bytes()).hexdigest() != page["sha256"]:
            reasons.append("input_hash_mismatch")
        if (page["sha256"] in source_hashes or project.casefold() in development_jobs
                or group.casefold() in development_jobs):
            reasons.append("development_source")
        if sample["split"] not in ("held_out", "held_out_candidate"):
            reasons.append("excluded_split")
        if sample.get("designer_approval") != "approved":
            reasons.append("designer_approval_required")
        if sample.get("benchmark_eligible") is not True or sample.get("benchmark_status") != "approved":
            reasons.append("benchmark_approval_required")
        cohort = _cohort(sample)
        if cohort == "unclassified":
            reasons.append("cohort_unconfirmed")
        row = dict(id=sid, project_group=group, split=sample["split"], cohort=cohort,
                   reference_sha256=sha256(path.read_bytes()).hexdigest(),
                   category=sample.get("benchmark_category"), source_size=_source_size(sample),
                   benchmark_status=sample.get("benchmark_status"), eligible=not reasons, reasons=reasons)
        samples[sid] = row, document, sample
    if not samples:
        raise ReferenceError("empty_validation_pack")
    return samples


def audit_validation(root: Path = VALIDATION_ROOT) -> dict:
    """Metadata only. Do not inspect held-out rings or infer eligibility from the folder name."""
    rows = [row for row, _, _ in _samples(root).values()]
    return dict(total=len(rows), jobs=len({r["project_group"] for r in rows}),
                eligible=sum(r["eligible"] for r in rows),
                pending=sum(not r["eligible"] and r["split"] != "reference_only" for r in rows),
                reference_only=sum(r["split"] == "reference_only" for r in rows),
                hash_mismatches=sum("input_hash_mismatch" in r["reasons"] for r in rows),
                cohorts=dict(Counter(r["cohort"] for r in rows)), samples=rows)


def _rings(sample, roof_ids, combined_footprint=False):
    # The raw roof sections and assembled footprint are alternatives, never additive.
    # Internal openings, CAD millimetres and net exteriors are out of scope.
    if combined_footprint:
        footprint = sample.get("combined_footprint")
        if not footprint:
            raise ReferenceError("missing_combined_footprint")
        selected = footprint.get("components", [footprint])
    else:
        roofs = {roof["id"]: roof for roof in sample["roofs"]}
        if len(roofs) != len(sample["roofs"]) or not set(roof_ids) <= roofs.keys():
            raise ReferenceError("invalid_validation_roof_ids")
        selected = [roofs[rid] for rid in roof_ids]
    rings = [part["exterior"]["page_px"] for part in selected]
    width, height = sample["coordinates"]["page_px"]["viewport_size_px"]
    if (not 1 <= len(rings) <= 8 or any(len(ring) < 3 for ring in rings) or
            any(not isfinite(x) or not isfinite(y) or not 0 <= x <= width or not 0 <= y <= height
                for ring in rings for x, y in ring) or
            not MultiPolygon([Polygon(ring) for ring in rings]).is_valid):
        raise ReferenceError("invalid_validation_exteriors")
    return rings


def validation_case(entry, region: RegionScope) -> tuple[dict, dict]:
    """Only the first return value can enter the capture loop."""
    row, document, sample = entry
    if not row["eligible"] or row["id"] != region.sample_id:
        raise ReferenceError("ineligible_validation_case")
    page = sample["input"]
    tags = [f"cohort:{row['cohort']}", *region.tags]
    if row["category"]:
        tags.append(row["category"])
    case = dict(case_id=region.case_id, job_id=row["project_group"], split="held_out",
                tags=tags, document=str(document), source_sha256=page["sha256"],
                page_index=page["page_index"], source_size=row["source_size"],
                source_rotation=page["rotation_deg"], roi_box=region.roi_box,
                boundary_policy=region.boundary_policy, boundary_notes=region.boundary_notes)
    ref = dict(rings=_rings(sample, region.roof_ids, region.combined_footprint),
               approved=True, sample_id=region.sample_id)
    return case, ref


def load_validation(root: Path, manifest_path: Path) -> tuple[list[dict], dict]:
    selection = Selection.model_validate(read_bounded_json(manifest_path))
    samples = _samples(root)
    cases, refs = [], {}
    for region in selection.cases:
        if region.case_id in refs or region.sample_id not in samples:
            raise ReferenceError("duplicate_or_unknown_validation_case")
        entry = samples[region.sample_id]
        if entry[0]["cohort"] != selection.cohort:
            raise ReferenceError("ineligible_validation_case")
        case, ref = validation_case(entry, region)
        cases.append(case)
        refs[region.case_id] = dict(ref, reviewer=region.reviewer, reviewed_on=region.reviewed_on.isoformat(),
                                    mm_per_px=region.mm_per_px, tolerance_mm=region.tolerance_mm)
    return cases, refs


def reviewed_development_references(cases, root: Path = DEVELOPMENT_ROOT) -> dict:
    """Verify the current manifest against the signed-off exteriors for offline rescoring only."""
    manifest = load_outline_manifest()
    if manifest.render.get("scale") != 2:
        raise ReferenceError("invalid_validation_frame")
    approved = {c.id: c for c in manifest.cases if c.split == "development" and c.status == "reviewed"}
    root = root.resolve()
    refs = {}
    for case in cases:
        cid = case["case_id"]
        record = approved.get(cid)
        if (case["split"] != "development" or not record or not record.reference.registration or cid in refs
                or case["source_sha256"] != record.source_sha256 or case["page_index"] != record.page_index
                or case["boundary_policy"] != record.boundary_policy or case["roi_box"] != record.roi_box):
            raise ReferenceError("development_case_mismatch")
        entry = record.reference.registration
        sid = entry.sample_id
        path = root / f"{sid}_validation" / "references" / f"{sid}_reference.json"
        sample, document = _sample(root, path)
        page = sample["input"]
        if (sample["split"] != "development" or sample["sample_id"] != sid
                or sha256(path.read_bytes()).hexdigest() != entry.reference_sha256
                or page["sha256"] != record.source_sha256 or page["page_index"] != record.page_index
                or sha256(document.read_bytes()).hexdigest() != page["sha256"]):
            raise ReferenceError("development_source_mismatch")
        _source_size(sample)
        rings = _rings(sample, [entry.roof_id])
        roof = next(r for r in sample["roofs"] if r["id"] == entry.roof_id)
        # The same PDF contains both TP17202 regions. Check the registered roof independently.
        if len(sample["roofs"]) == 1:
            registered = sample["provenance"]["case_id"]
        else:
            matches = [r["case_id"] for r in sample["quality_checks"]["registration"]["by_roof"]
                       if r["id"] == entry.roof_id]
            registered = matches[0] if len(matches) == 1 else None
        scale = sample["coordinates"]["cad_mm_to_page_px"]["nominal_scale_px_per_mm"]
        if (registered != cid or roof["boundary_convention"] != record.boundary_policy
                or roof["exterior"]["vertex_count"] != len(rings[0])
                or not isclose(scale * entry.nominal_mm_per_px, 1)
                or rings != record.reference.model_dump(mode="json")["polygons"]):
            raise ReferenceError("development_exterior_mismatch")
        refs[cid] = dict(rings=rings, approved=True, source_sha256=record.source_sha256,
                         review=record.review.model_dump(mode="json"), registration=entry.model_dump(),
                         mm_per_px=None, tolerance_mm=None)
    return refs
