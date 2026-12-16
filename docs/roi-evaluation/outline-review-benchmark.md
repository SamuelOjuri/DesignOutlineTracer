# Paired roof outline review benchmark

**16 December 2026 · Step 4 complete on development drawings · Pilot off.**
The [supervised live comparison](supervised-live-outline-review.md) used 42
of 48 authorised Gemini attempts across 12 fresh pairs. Adaptive review
returned the original in every pair and endorsed the incorrect TP17202 south
steps three times without a warning. Fixed review made one change that
reduced accuracy. Neither corrected a confirmed error. Actual USD cost and
designer time remain unknown.

The [offline replay after fixes](supervised-live-outline-review.md#offline-check-after-the-fixes)
reused all 24 reviewer replies. It blocked the TP17221 change and the
TP17202 confirmations, recovered native evidence in all eight follow-ups
and delivered no new correction. The stretch scorer now reports
`deliberate_deferral` separately. A validation failure or an omitted issue
can warn a designer without earning judgement credit.

**Step 1 complete.** The [reviewed development exteriors and comparisons](development-outline-review.md)
cover all four regions. Against the same 12 first passes, boundary F1 is
**93.05% at 5 px** and **73.06% at 2 px**, both at PDF.js scale 2. The
registered TP17221 perimeter supersedes the old mask. Phase 6 and Phase 7
still give identical geometry. The 15 December tables below preserve the
original draft baseline.

**Step 2 complete.** The [candidate failure investigation](candidate-generation-failures.md)
checks all eight rejected paths, 42 follow-ups and 20 wider spans. None of
the original alternatives repaired a confirmed error. The TP17202 south
experiment matches both tolerances but still lacks evidence at the joins.

**Step 3 complete on a separate development replay.** The
[251004 ASHP head](real-world-correction.md) gained a selectable correction
at 5 px and 2 px against the Phase 6 controller. The November archive
predates the current prompt. Its results stay separate from the unchanged
12 December pairs, which preserved all three TP17221 west returns.

The [implementation plan](../Agentic-Roof-Outline-Review-Implementation-Plan.md)
defines the primary outcome as elapsed time from **Generate outline** to a
correct, independently confirmed perimeter. The [Step 3 guide](../Automatic-Roof-Outlines.md#optional-review-in-step-3)
describes application, rollout and rollback. No benchmark command deploys
changes, accepts geometry or connects to production storage.

## Phase 6 development results on 15 December

**The audit found the suspicious steps. The tested menus offered no
validated alternative.** All three TP17202 south first passes returned
eight corners and status `complete`. Each audit identified a face change
and a short return. The script deferred the decision on each run. The
draft has four corners. Counting the flags as corrections would conceal
the open boundary question.

The experiment used the three saved 8 December `gemini-4-neon` low
replies per region, PDF.js 4.10.38 at scale 2, v8, Shapely and inner
parapet. All 12 base responses produced usable geometry. Each review
arm retained exactly the same rings as A. The table gives means for
overlap and boundary F1, and turn totals across three repetitions.

| Development region | IoU | F1 at 2 px | False turns at 2 px | Lost turns at 2 px |
| --- | ---: | ---: | ---: | ---: |
| 251004 terrace | 0.988 | 0.463 | 11 | 11 |
| TP17221 | 0.992 | 0.832 | 9 | 9 |
| TP17202 north | 0.981 | 0.889 | 9 | 5 |
| TP17202 south | 0.978 | 0.911 | 18 | 6 |
| All 12 pairs, three jobs | 0.985 | 0.774 | 47 | 31 |

Mean F1 was 0.917 at 5 px. Mean excess was 3,313 px² and mean missing
area was 2,895 px². No component was missing at the majority-IoU threshold.
There were no geometry regressions between arms and no geometry gains.
Each review arm deferred on **12 of 12** runs.

| Arm | Simulated calls including A | Distinct sections across runs | Additional views | Median local review ms | Local p95 including A, ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 12 | 0 | 0 | 0 | 659 |
| B | 24 | 12 | 0 | 640 | 1,903 |
| C | 36 | 18 | 12 | 1,209 | 2,682 |
| D | 36 | 12 | 12 | 1,302 | 2,911 |

The replay incurred **zero new paid attempts**. These timings measure
local processing on one machine with scripted replies. Paid cost, live
p95 and time to approval remain unknown. The study export produced 48
blind tasks, 12 per dummy designer. No human assessments were entered.

### Phase 6 observations

The [Phase 7 implementation plan](../Phase-7-Outline-Candidate-Generation-and-Boundary-Reasoning.md)
uses these findings to define the next offline experiments and the evidence
needed before a paid evaluation.

- On all three 251004 runs the first issue covered the whole ring. Its
  anchors coincided and the local vector batch was truncated. On TP17221
  the batch was complete but the geometry tools reported truncation.
  Scripted C tried shorter sections in all six cases. None produced a
  selectable detour.
- On both TP17202 regions the first views had complete vector batches.
  A closer inspection still yielded only the original path. This test
  sampled specific windows. A live reviewer could choose others.
- The [paired synthetic regression](../../backend/roi_reference_tests/test_outline_review_benchmark.py)
  demonstrated a straight alternative on a second view. Against a straight
  reference it recovers the exact shape. Against a genuine 4 by 110 px
  return, the same validated edit loses four turns at 2 px despite
  0.989 IoU. Review the face and physical evidence before accepting any
  such change.

## Phase 7 replay results

**The final review retained all 12 first passes.** We replayed the same
saved replies and compared each checkpoint with the frozen Phase 6 run.
All original rings matched. There were zero paid attempts. The tests used
draft references, no independent physical calibration and no held-out cases.

| Checkpoint | What changed in the paired replays |
| --- | --- |
| Instrumentation only | All 48 paired arm results matched on rings, menus and decisions. All 60 empty views had a recorded cause. |
| Local sections | All nine initial windows per dense region had complete vectors. Both regions still hit the intersection limit. The first-option script introduced a short jog in one of three TP17202 north runs. It added false turns and reduced draft IoU in B and C. |
| Bounded paths | All 18 initial dense windows cleared graph limits. Two of three TP17221 runs offered an offset path with a small extra turn. Taking it reduced draft IoU in B and C. TP17202 north no longer offered the earlier jog. |
| Evidence checks | Both TP17221 alternatives competed with a drawn original. The service blocked the change. All four review policies deferred in 12 of 12 runs, with no geometry gain or regression against A. |

The initial views are shared across policies. The table counts each once.
The 128-point display limit was reached in all 18 dense initial views.
Each of those graphs finished within its separate construction limits.

| Region | Phase 6 first obstruction | Final initial views without a selectable change |
| --- | --- | --- |
| 251004 terrace | The whole ring had coincident anchors. All three native batches reached 4,000 strokes. | 9 of 9 lacked reliable outside anchors. No zoom can authorise an edit without two stable ends. |
| TP17221 | The complete tile contained 2,617 strokes. The graph reached 2,048 intersections with only 212 finite intersections. | 4 unsupported extensions, 3 original-only searches and 2 competing boundaries in 9 views. |
| TP17202 north | No connected alternative in 3 searches. | 3 of 3 lacked support for extending a corner. |
| TP17202 south | No connected alternative in 3 searches. | 3 of 3 lacked support across the break. All retained eight corners and highlighted the returns. |

Counting each policy separately, the final trace explains **138 of 138**
empty views. The targeted policy T and control C each added 12 views.
Neither gained a selectable path. D added 18 and gained none. Nine lower
ranked issues per policy were skipped initially and remained unresolved.
The first-option script and isolated trials are diagnostics only.

| Arm | Empty views / views | New paths on follow-up | Median local review ms | Machine p95 including A, ms |
| --- | ---: | ---: | ---: | ---: |
| A | — | — | 0 | 732 |
| B | 24 / 24 | — | 760 | 2,149 |
| C | 36 / 36 | 0 | 1,311 | 3,144 |
| D | 42 / 42 | 0 | 1,420 | 3,346 |
| T | 36 / 36 | 0 | 1,359 | 3,156 |

These timings describe one local run with simulated replies. They exclude
provider latency. The targeted rule evolved during development. Compare T
and C within this final run at equal view budgets.

Across each arm, mean IoU remained 0.985 and F1 remained 0.774 at 2 px
and 0.917 at 5 px. Against the drafts there were 47 false and 31 lost
turns at 2 px and no missing components. In the [synthetic cases](../../backend/roi_tests/test_outline_review_boundary.py),
visible evidence permitted a false step to be replaced, and even one
surviving connector prevented its removal. Ambiguous inputs still deferred.

**These results are scripted.** The original replay predated the
reviewed labels. The [subsequent comparison](development-outline-review.md#same-replies-reviewed-exteriors)
found zero selectable corrections in 12 mismatches at 5 px and 19 at 2 px
per review policy. The [supplemental replay](real-world-correction.md)
demonstrates one confirmed gain and records the remaining warnings.
The [release checks](../Phase-7-Outline-Candidate-Generation-and-Boundary-Reasoning.md#delivery-and-release-checks)
require separate approval and a call cap for live work. The subsequent
[Step 4 run](supervised-live-outline-review.md) covered only the four
reviewed development regions.

## What the comparison measures

| Arm | Policy after the common first pass | Maximum additional attempts |
| --- | --- | ---: |
| A | Show v8 with Shapely cleanup, fitting, verification and existing warnings | 0 |
| B | Present up to three highest-ranked issue views and their candidate menus. Ask for a final decision immediately. | 1 |
| C | Let the production reviewer choose tools or finish. Allow up to two additional views. | 2 |
| D, optional | Ask for a provisional decision. Reinspect the first two ranked views at high detail with 48 px context. Supply the provisional labels for the final decision. | 2 |
| T, offline only | Inspect the weaker join or competing face using the recorded blocker. Compare with scripted C at the same view budget. | 2 simulated |

The [capture adapter](../../backend/roi_reference/outline_review_capture.py)
uses the production outline service once per pair. Independent in-memory
copies of that operation start from the same page, vector list, upload,
review ID, proposal, clock and allowance. The adapter compares the initial
observation and labelled image hashes before dispatch. A mismatch stops the
experiment. The production controller computes sections, paths and previews
and validates selections together. B and D are evaluation policies only.
D has the same tile and output-token ceilings as C. Its first judgement
cannot change the planned windows.

A failed or unusable base stays in every arm. A clean audit skips all review
calls. An inconclusive review keeps the original. A revised result can still
have unresolved spans. The scorer measures what was offered, before the
designer's choice. The study separately measures the work to approval.

## Offline commands

Start at the repository root with the [reference environment](README.md#setup-and-offline-commands),
frontend dependencies and Playwright Chromium installed. These commands do
not use provider credentials.

```powershell
$python = ".\backend\roi_reference\.venv\Scripts\python.exe"
& $python -m backend.roi_reference outline-review-audit
$replay = & $python -m backend.roi_reference outline-review-replay --since 2026-12-08 --runs 3 --equal-budget | ConvertFrom-Json
& $python -m backend.roi_reference outline-review-score --run $replay.directory
```

The audit defaults to `docs/validation/Validation Data 15122026`. Supply
`--validation-dir` to use another pack. Exit 2 with status `blocked` means
no samples are currently eligible. The audit checks membership, grouping,
hashes, rotation, scale-2 viewport dimensions and approval metadata. It
does not score held-out polygons.

Replay requires the private December first-pass captures and the original
development PDFs. Use repeatable `--case` to select regions. It takes the
first matching saved replies in timestamp order, including failures, and
checks the original prompt fingerprint. It reparses the raw response through
the current service with retries off. The historical model saw a PDFium
crop. This replay fits its reply on a fresh scale-2 PDF.js page and uses
real local PDF.js tiles. It leaves the [historical cache](outline-benchmark.md)
intact. Only a new live run presents PDF.js imagery to the first model.

The offline reviewer deliberately tries the first validated alternative in
each viewed section, otherwise defers. Scripted C asks for high detail on
the first issue. When that view is truncated it instead inspects the shortest
disputed edge. This exercises the tool loop without consulting the answer.
The rule is a stress test and must never be used for designer recommendations.

### Phase 7 offline diagnostics

Use a frozen Phase 6 replay directory for `$baseline`. Run the following
commands on the build under test. Every invocation creates a new private
directory. Keep the earlier directories intact.

```powershell
$probe = & $python -m backend.roi_reference outline-review-replay --since 2026-12-08 --runs 3 --equal-budget --targeted --checkpoint evidence | ConvertFrom-Json
& $python -m backend.roi_reference outline-review-score --run $probe.directory --baseline $baseline
```

`--checkpoint` records the implementation stage in the protocol. Run
`diagnostics`, `sections` and `routes` on their respective builds with the
v1 tile contract. The default `evidence` stage requests v2 tiles without
calibration. Changing the label does not revert the code. Each protocol
records the exact source, prompt, renderer, policy and replay fingerprints.
The optional baseline comparison requires matching jobs, saved reply
timestamps, page hashes, render versions, first-pass settings and original
rings. It compares the displayed rings, decision sequences and menu paths
at every dispatch across the common policies. Older runs lack construction
traces. Their stage counters are unknown.

- `--targeted` adds scripted T. It spends the same one follow-up view as C.
  It uses the recorded blocker and weakest disputed edge to inspect a join
  or a competing face. Every policy receives the same initial images and
  menu within a pair. T is excluded from live capture and the blind study.
- `--isolate` runs independent path trials. It is included in `--targeted`.
  After each arm finishes, the harness tests each offered change against a
  fresh copy of the tools and original raster for that view. It supplies the
  required evidence IDs and calls the production finish checks. These trials
  cannot change the timed result. A rejected trial never earns availability
  credit. Neither the probe nor these trials measure reviewer accuracy.
- The private `pair.json` stores each policy's `review_trace`. Each view links
  to the preceding view of that issue, with one row for each skipped issue.
  Review the first blocker alongside all limits, stage counts, timings,
  rejected and ranked-out paths, candidate IDs, cited evidence, validation
  and displayed geometry. The aggregate report separates initial paths from
  new follow-up paths. It counts display limits independently of graph limits.

### Designer-labelled development stretches

The [four-region review](development-outline-review.md#reproduce-offline)
includes the commands for rescoring older scripted runs with
`--development-review` and the two private label sets.

The [offline diagnostic](candidate-generation-failures.md#reproduce-offline)
uses the same labels for scoring after construction. Save one private JSON file per
frozen set using the source PDF hash and the scale-2 source page coordinates.
This synthetic example describes a possible correction. A designer records
the observed stretch in `scope` including both joins, the accepted face, and
each permissible path in the same direction. Use `association_px` to locate
one affected component across first passes. Use `tolerance_px` for the tighter
join, face and ordered turn comparison. The two values require design review.

```json
{
  "schema_version": "outline-review-stretches-1",
  "stretches": [{
    "case_id": "synthetic",
    "source_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "stretch_id": "east-wall",
    "reviewer": "designer-01",
    "status": "draft",
    "classification": "correction_required",
    "face": "inner_parapet",
    "tolerance_px": 1,
    "association_px": 8,
    "scope": [[300,100], [300,140], [296,140], [296,250], [300,250], [300,300]],
    "acceptable": [[[300,100], [300,300]]]
  }]
}
```

Use `confirmed` only after designer review. The remaining classifications
are `genuine_return`, `already_correct` and `uncertain`. Only uncertain
stretches may have an empty list of acceptable paths. Score the same file
across checkpoints that captured isolated path trials.

```powershell
& $python -m backend.roi_reference outline-review-score --run $probe.directory --stretches docs/roi-evaluation/private/stretches.json
```

The report separates draft and confirmed labels by policy, job and drawing
tag. Each stretch contributes once per replay, including missed audits.
First passes already matching an acceptable path are excluded from the
correction denominator. A missing denominator yields null. Compare coverage,
initial and follow-up availability, filtering losses, choices, validation
and displayed fixes. The private rows include before and after geometry.
Check wrong-face changes, removed turns, unnecessary edits and unflagged
errors against the drawing. These diagnostic comparisons cannot approve a
reference or a pilot.

## Validation pack and held-out cases

The supplied pack contains **10 jobs**. The Step 4 metadata audit rechecked
all input SHA-256 hashes and found no mismatch.
Eight jobs await review and two are reference-only. Among the eight, three
have marked scope, one depicts an existing scheme and four have no confirmed
blind designation. No job was promoted, sent to a provider or scored. The
issued design and derived aerial reference stay excluded. The four reviewed
development regions on three jobs remain outside this pack.

The [adapter](../../backend/roi_reference/outline_review_validation.py)
reads the version 1.0 and 1.1 private packs. When a designer signs off a
versioned copy, record `designer_approval: "approved"`,
`benchmark_eligible: true` and `benchmark_status: "approved"` on a
`held_out_candidate` or `held_out` record. A blind case also requires
`blind_architectural_benchmark_eligible: true`. Missing flags do not grant
approval. Preserve raw provenance. Review registration, ambiguous stretches,
the selected face, true returns and scale before freezing. Keep uncertain
cases pending. All revisions of a project stay in one split. The adapter
checks the development documents and project IDs and uses `project_group`
with a fallback to `project_id`.

Freeze one private selection file per cohort. This example uses synthetic
values. Draw the accepted region on the **input PDF** independently of the
reference and specify its normalized box in top, left, bottom, right order
on a 0–1000 scale. Never derive a box or guidance from the answer.

```json
{
  "schema_version": "outline-review-validation-1",
  "cohort": "blind",
  "cases": [
    {
      "case_id": "region-01",
      "sample_id": "EXAMPLE_01",
      "roi_box": [110, 70, 820, 740],
      "boundary_policy": "inner_parapet",
      "boundary_notes": "",
      "tags": ["parallel_faces", "diagonal"],
      "roof_ids": ["R1"],
      "mm_per_px": 12.5,
      "tolerance_mm": 40,
      "reviewer": "designer-01",
      "reviewed_on": "2026-12-15"
    }
  ]
}
```

Use up to eight disjoint roof IDs, or replace `roof_ids` with
`"combined_footprint": true` for a reviewed assembled perimeter. Choose one
interpretation per region. Score only `exterior.page_px` in the full displayed
page frame. Holes, penetrations, drainage, net areas and CAD coordinates
are excluded. Avoid rotating coordinates twice. The source canvas truncates
fractional dimensions. Rendering checks both rotation and actual canvas size.
Only the hash-checked PDF under `inputs/` enters the renderer. References,
preview sheets, job IDs and designer findings stay outside the model and
geometry tools.

Use separate `marked` and `existing_scheme` cohorts for those comparisons.
Both are exploratory. Before reading held-out results, freeze representative
jobs, repeat counts, tags, accepted regions, policies, guidance, tolerances
and an agreed limits file. Cover genuine returns, multiple components,
all three conventions, scans, partial strokes, curves, diagonals, dense
linework and clipped regions. Record gaps in coverage explicitly.

## Live capture requires deliberate opt-in

Live capture sends drawing images and guidance to the configured model.
The default model is Neon with low thinking. It requires `ROI_ALLOW_LIVE`,
a provider key, `--allow-live` and a positive overall `--max-calls`.
The harness sets review on only inside its temporary in-memory services.
The production deployment flags can stay off. No other command creates a
live provider.

With default limits, budget four attempts per pair, six with D. The command
checks the worst-case total up front. A retry of A leaves at most one review
attempt per arm. Every dispatch, including a retry or provider error, spends
from the same experiment cap. Arms include the shared first-pass attempt in
their own totals. Actual experiment spend counts that attempt once. This
standalone cap is independent of the production service's persisted ledger.

```powershell
# Billable example for one development region, three pairs
& $python -m backend.roi_reference outline-review-capture --case tp17202-south --runs 3 --allow-live --max-calls 12 --env-file backend/app/.env

# Billable example for an approved held-out selection, including diagnostic D
$private = "docs/roi-evaluation/private"
$selection = "$private/selection.json"
$count = (Get-Content -Raw $selection | ConvertFrom-Json).cases.Count
$run = & $python -m backend.roi_reference outline-review-capture --held-out $selection --limits "$private/limits.json" --runs 3 --equal-budget --allow-live --max-calls (18 * $count) --env-file backend/app/.env | ConvertFrom-Json
```

The limits file contains positive numeric `max_mean_cost_usd` and
`max_p95_ms`, plus boolean `engineering_passed`. Only mark engineering
complete after the [test and rollout checklist](../Agentic-Roof-Outline-Review-Implementation-Plan.md#7-test-and-rollout-checklist)
passes for the frozen build. No cost, latency or physical limit has been
agreed in the supplied material.

## Blinded study and offline scoring

```powershell
& $python -m backend.roi_reference outline-review-study --run $run.directory --designer d1 --designer d2 --designer d3 --designer d4 --seed 20261215
& $python -m backend.roi_reference outline-review-score --run $run.directory --assessments "$private/completed.json" --costs "$private/actual-usd.json"
```

1. Generate the study once. Keep `study/key.json` with the coordinator.
   Give each designer only their assigned rows from `study/tasks.json`,
   the matching source drawings and their entries in
   `study/assessments.json`. Tasks include the drawing hash, page, accepted
   region, convention, original and offered rings, warnings and issues.
   Use the specified order. Assignment rotates arms across designers and
   randomizes order with the supplied seed. Prefer at least one designer
   per arm so the same repeat goes to different people. Check for repeated
   exposure to the same job.
2. Present the recorded proposals at matching zoom in the study session.
   Collect measured milliseconds for total elapsed time, active editing
   and waiting. Include investigation, failed attempts and manual rebuilds.
   Use `confirmed_correct` only after independent verification. Record time
   spent even when unresolved. The study files support manual observation.
   They do not instrument the production editor.
3. Record wrong-face, unflagged material error and silent lost-return counts
   on the offered geometry. Where independently knowable, annotate whether
   the correct section was inspected, the correct route existed, it was
   selected and validation accepted it. Leave unknown diagnostic flags
   null. Combine completed rows by task ID without adding arm labels.
   Partial returns keep missing assessments visible and block release.
4. Copy `costs-template.json` and fill every unique dispatch ID with its
   actual USD cost from reconciled billing records. The private request
   records include timestamps. Missing prices remain unknown. The scorer
   rejects incomplete or stale receipts. Omit `--costs` or
   `--assessments` for preliminary results.
5. Score locally as often as needed. Each run stores its frozen protocol,
   code and prompt hashes, references, source PNGs and vectors, requested
   tiles, observations, raw replies, validated responses and pairs under
   the ignored `docs/roi-evaluation/private/outline-review/`. Only complete
   runs with matching frozen inputs and pair hashes can be scored. A stopped
   capture never retries automatically. Each score creates a fresh folder
   with a private `report.json` and an aggregate `report.md`. Review the
   summary before sharing. Do not commit the private files.

### Interpretation and pilot decision

The [scorer](../../backend/roi_reference/outline_review_scoring.py) includes
every run. Missing geometry scores zero area overlap and boundary F1 and
loses all reference turns. Fallbacks retain the displayed original. A
deferral is never a correction. One predicted component must overlap a
reference component by more than 0.5 IoU to count as a match. Geometry
scores use the [existing turn and boundary definitions](outline-benchmark.md#turn-scoring-and-reproducible-baselines)
with 1 px boundary samples. Worst distance is sampled. Millimetres and F1
at physical tolerance require verified units. The report separates excess
and missing area, false and lost turns, missing components, failed and
deferred cases, review diagnostics, calls and p95 machine latency. It
lists regressions and breaks results down by job and drawing tag.

Paired differences average repeated measurements within each job. For
time saved, compare median elapsed times within each job, then take the
median percentage reduction across jobs. Intervals use a deterministic
bootstrap of whole jobs. The machine p95 uses nearest rank. It includes
the common first pass and measured browser tile time for each arm, even
when the same local batch is reused. It excludes browser startup, the
editor's HTTP transport and the designer's time. The primary outcome
comes from the study.

An advisory decision requires live blind held-out work, approved references,
at least two independent jobs, two repeats per case and two designers per
primary arm. These minimums guard against a single observation. The design
team must still assess sample size. Require complete confirmed outcomes, no
new missing components, silent losses of genuine returns or unflagged
material errors, no increase in rebuilds, and agreed engineering, physical,
mean cost and p95 limits. Proposed median savings are at least 15% against
A and 5% against B with the lower 95% bound above zero. Examine ambiguous
steps, wrong faces, drawing coverage and individual regressions before
any cohort decision. Inconclusive evidence keeps the public switches off.
