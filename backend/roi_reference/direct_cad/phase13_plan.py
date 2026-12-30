"""Phase 13 reference pack and input selections. Never derive a crop or guidance from a reference."""
from collections import Counter, defaultdict
from random import Random
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..contracts import ReferenceError
from ..outline_review_validation import RegionScope, _samples, validation_case


# The roadmap approves the eight complete December samples. Pin the exact reference
# files (including their source hashes), without changing the original pack or the
# eligibility rules of the earlier review experiment. No blanket pending -> approved.
APPROVED = frozenset({
    "2b6e6a623d14abc34d0aad7307b1c212ec32fbf05ee5a532f68384a7eaab2ce6",
    "a072fd51b60b407b52b88ebc04e7365487591774325638eb24917c64544d65e4",
    "dfb0c94112c8d7899ac6e38486d927aeb49503a5ad1579816255eebf82f2a375",
    "080017c25922651743a7df4be42044b1382f5d307be42e1e6c866f1c3a8630d7",
    "fc028bd452cb86e69d66f21ee6d2857d81f0e75f02b5f496019414b6b8b5e6de",
    "50a108b2a0f708088d7601535ceb269b5e245903d6257f7439ffaa1782e62a9f",
    "62515e591d3d2959a9113ae96b02a37272f463f06605856b852394369d34d1ec",
    "d2de9d574bcddd03aeb270e88f252015bc6dcbef25b28944b231477295d9b07c",
})
REPEATS = 3
ARMS = {"A": "v8", "B": "v8_prompt_v9_fit", "C": "v9"}


class ReferenceRegion(RegionScope):
    reference_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    input_only_roi: bool
    check_hybrid: bool = False
    mm_per_px: float | None = Field(default=None, gt=0)
    tolerance_mm: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def check_units(self):
        if (self.mm_per_px is None) != (self.tolerance_mm is None):
            raise ValueError("supply_scale_and_tolerance_together")
        return self


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    schema_version: Literal["outline-phase13-2"]
    seed: int
    max_p95_ms: float | None = Field(default=None, gt=0)
    cases: list[ReferenceRegion] = Field(min_length=1)
    excluded: dict[str, str] = Field(default_factory=dict)


def approved_pack(root):
    samples = _samples(root)
    for row, _, _ in samples.values():
        pinned = row["reference_sha256"] in APPROVED and row["split"] == "held_out_candidate"
        # Drawing type is descriptive. An unclassified plan stays in its own group.
        waived = {"cohort_unconfirmed"}
        if pinned:
            waived.update(("designer_approval_required", "benchmark_approval_required"))
        row["reasons"] = [r for r in row["reasons"] if r not in waived]
        row["eligible"] = not row["reasons"]
        row["approval_source"] = "phase13" if pinned else ("pack" if row["eligible"] else None)
    return samples


def audit(samples):
    rows = [r for r, _, _ in samples.values()]
    return dict(total=len(rows), jobs=len({r["project_group"] for r in rows}),
                approved_samples=sum(r["eligible"] for r in rows),
                reference_only=sum(r["split"] == "reference_only" for r in rows),
                hash_mismatches=sum("input_hash_mismatch" in r["reasons"] for r in rows),
                cohorts=dict(Counter(r["cohort"] for r in rows)), samples=rows)


def default_scope(sample):
    # Adjacent design sections can share edges. Use the supplied assembled perimeter
    # when present, otherwise score the separate exterior rings as components.
    combined = bool(sample.get("combined_footprint"))
    return dict(combined_footprint=combined, roof_ids=[] if combined else [r["id"] for r in sample["roofs"]])


def template(samples):
    cases = [dict(case_id=f"region-{i:02}", sample_id=r["id"], reference_sha256=r["reference_sha256"],
                  roi_box=None, input_only_roi=False, boundary_policy=None, boundary_notes="", tags=[],
                  **default_scope(sample), mm_per_px=None, tolerance_mm=None, check_hybrid=False)
             for i, (r, _, sample) in enumerate(samples.values(), 1) if r["eligible"]]
    return dict(schema_version="outline-phase13-2", seed=20261228, max_p95_ms=None, cases=cases, excluded={})


def select(samples, plan):
    """Account for the full approved pack before reading any selected exteriors."""
    ids = {c.sample_id for c in plan.cases}
    excluded = set(plan.excluded)
    approved_ids = {sid for sid, (r, _, _) in samples.items() if r["eligible"]}
    if (ids & excluded or ids | excluded != approved_ids
            or any(not reason.strip() for reason in plan.excluded.values())):
        raise ReferenceError("incomplete_or_ineligible_selection")
    cases, refs, jobs = [], {}, {}
    scopes = defaultdict(set)
    boxes = set()
    for region in plan.cases:
        sid, cid = region.sample_id, region.case_id
        row, _, sample = samples[sid]
        if (row["reference_sha256"] != region.reference_sha256 or not region.input_only_roi
                or any(t.startswith("cohort:") for t in region.tags)):
            raise ReferenceError("unconfirmed_region_or_changed_reference")
        if jobs.setdefault(row["project_group"], row["cohort"]) != row["cohort"]:
            raise ReferenceError("inconsistent_validation_cohort")
        box = (sample["input"]["sha256"], sample["input"]["page_index"], *region.roi_box)
        if (cid in refs or box in boxes or scopes[sid] and (region.combined_footprint
                or "*" in scopes[sid] or scopes[sid].intersection(region.roof_ids))):
            raise ReferenceError("duplicate_validation_region")
        boxes.add(box)
        scopes[sid].update(region.roof_ids or ["*"])
        case, ref = validation_case(samples[sid], region)
        cases.append(dict(case, cohort=row["cohort"], check_hybrid=region.check_hybrid))
        refs[cid] = dict(ref, approval_source=row["approval_source"], reference_sha256=region.reference_sha256,
                         roof_ids=region.roof_ids, combined_footprint=region.combined_footprint,
                         mm_per_px=region.mm_per_px, tolerance_mm=region.tolerance_mm)
    return cases, refs


def blocks(cases, seed):
    """Randomize region order in each round and alternate which prompt goes first."""
    rng = Random(seed)
    first = [i % 2 for i in range(len(cases))]
    rng.shuffle(first)
    order = []
    for n in range(REPEATS):
        for i in rng.sample(range(len(cases)), len(cases)):
            order.append(dict(index=i, repeat=n+1, live="AC" if (first[i]+n) % 2 == 0 else "CA"))
    return order
