# Phase 13 independent outline validation

**[28 December 2026 validation results](phase13-results.md)** · All 48 live
generations completed and 72 outputs were scored. No method met all release
targets in any drawing group. The results include the private comparison
and a breakdown of the two marked drawings with unmatched components.

The [Phase 13 runner](../../backend/roi_reference/direct_cad/phase13.py)
scores the three configurations against the supplied reference files.
The workflow is **audit → freeze → capture → score**. Only capture can
send drawings to a provider. Production stays on v8.

## Inputs and ground truth

The [roadmap](v9-performance-plan.md#phase-13--independent-validation)
records approval for eight complete drawings in the ten-project pack.
The [approval list](../../backend/roi_reference/direct_cad/phase13_plan.py)
pins their exact reference files by SHA-256. Each file identifies the
corresponding input PDF and its hash. This preserves the original review
flags and the eligibility rules of the older review benchmark.

| Drawing group | Jobs | Treatment |
| --- | ---: | --- |
| Unclassified | 4 | Score together under the supplied classification |
| Marked scope | 3 | Report separately |
| Existing scheme | 1 | Report separately |
| Reference only | 2 | Exclude from rendering, generation and scoring |

The scorer reads `exterior.page_px` in the original scale-2 PDF.js page
frame. Five samples supply an assembled `combined_footprint`, including
any separate components. The other three supply individual roof exteriors.
Never add internal sections to the assembled perimeter. Holes, penetrations,
drainage and CAD coordinates are outside this exterior benchmark.

The 28 December offline check found zero input hash mismatches. The local
`plan.json` uses one region per approved input PDF. The regions, boundary
conventions and guidance were selected from the input drawings alone.
All eight sets of exteriors fit inside their frozen regions and passed
a geometry self-check. These checks establish file and coordinate
compatibility. They do not measure model performance.

## Prepare offline

Use the [reference environment](README.md#setup-and-offline-commands),
locked Node packages and Playwright Chromium. Start in the repository root.
Keep the supplied pack in `docs/validation/Validation Data 15122026`.
The runner writes private plans and runs under the ignored directory below.

```powershell
$python = "backend/roi_reference/.venv/Scripts/python.exe"
$module = "backend.roi_reference.direct_cad.phase13"
$private = "docs/roi-evaluation/private/direct-cad/phase13"
& $python -B -m $module audit --check-inputs
& $python -B -m $module audit --template
npm run test:outlines -- --development
$trial = & $python -B -m $module freeze --plan "$private/plan.json" | ConvertFrom-Json
$trial
```

`audit` checks metadata. `--check-inputs` validates the default exterior
selection and exercises full-page requests with empty local replies.
`--template` creates `plan-template.json` with the reference hashes and
exterior selections filled in. The existing private `plan.json` can be used
directly. For a new plan, copy the template and set the following inputs.

1. Pick each `roi_box` from the **input PDF alone** in normalized top,
   left, bottom, right order from 0 to 1000. Set `input_only_roi` to true.
   Choose `inner_parapet`, `roof_deck` or `outer_roof` for `boundary_policy`.
   Keep `boundary_notes` limited to guidance visible on the input.
2. Keep the supplied exterior selection for a whole roof. For distinct
   regions use unique case IDs and disjoint `roof_ids` from that sample
   with `combined_footprint` false. Give a reason in `excluded` for any
   approved sample omitted from the run. Drawing groups come from pack
   metadata.
3. Scores always include 2 and 5 px tolerances. Only supply `mm_per_px`
   and `tolerance_mm` together when calibrated. Leave both null otherwise.
   The runner reports p95 by default and compares it with `max_p95_ms`
   only if the plan specifies a limit.
4. Optionally set `check_hybrid` on selected cases for one extra live B
   service check per case. These checks are separate from the paired scores.

Freezing renders each input once and exercises the three production
requests with a local stub. It saves the exact page, bounded vectors,
construction evidence, prompt and image hashes, code hashes, settings,
budget and randomized order. Reference rings are saved separately in
`references.json`. They never enter prompts, fitting or region selection.
Retain the frozen build for scoring.

## Billable capture requires separate authorization

| Arm | Prompt | Fitting | Paired generation |
| --- | --- | --- | --- |
| A | Production v8 | v8 | Fresh |
| B | Production v8 | Enhanced v9 | Exact reply from A |
| C | Full v9 | Enhanced v9 | Fresh |

Regions are shuffled in each of three rounds. The first prompt alternates
between rounds for each region. Each arm uses an uncached in-memory
production outline service with Shapely cleanup. All three see the same
source images, ROI, policy, notes and vector list. B and C also have the
same construction evidence. A and B must have identical provider requests.

Eight regions give 24 paired blocks, 72 scored outputs and at most
48 generations before optional checks. The maximum reservation is
$9.35424 at the December benchmark rates. Verify the tariff and authorization
before running. The frozen settings use Gemini 4 Neon, low thinking,
a 180 second timeout, one attempt, 24,000 input tokens and 8,192 output
tokens. The estimator uses $3 and $15 per million tokens respectively.
There is a token preflight per slot.

After authorization, set the two cap variables to the approved values.
The provider also requires `ROI_ALLOW_LIVE` and `GOOGLE_API_KEY`.

```powershell
& $python -B -m $module capture --run $trial.directory --allow-live --max-calls $approvedCalls --max-usd $approvedUSD --env-file backend/app/.env
```

A stopped capture retains receipts. The runner cannot resume or spend
the same freeze twice. The completion index covers every result and
live receipt before scoring.

## Score offline

```powershell
& $python -B -m $module score --run $trial.directory
```

The scorer verifies the capture and compares every original proposal
with the corresponding frozen reference. Each run writes a private
`score-*/report.json` with per-job and per-group metrics, paired changes,
regressions, worst errors and [missed targets](v9-performance-plan.md#4-recommended-release-criteria).
It calculates 95% intervals by resampling whole jobs. Missing or invalid
geometry earns zero IoU and F1 and loses the reference turns and components.
Measured alternatives receive separate scores and never improve the original.

For each nonzero reference edge, the warning diagnostic checks a 16 px
corridor at both pixel tolerances. It reports matching and mismatching
edges near flags. This measures proximity only. The report makes no
claim about the usefulness of a warning or time spent editing.

B's paired duration estimates A's provider time plus B's local processing.
Its estimated per-valid cost uses A's usage. Total spend counts A once,
plus C and any separate live B checks. Unknown usage stays unknown.
The report does not change production settings.
