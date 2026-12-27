# Direct CAD tracing protocol

**Development only · 16 December 2026 · Disabled outside the standalone command**

[Findings and recommendation](direct-cad-outline.md) ·
[Experimental package](../../backend/roi_reference/direct_cad/) ·
[Regression tests](../../backend/roi_reference_tests/test_direct_cad.py)

The sections through Verification describe the original 16 December run.
[Phase 2](#phase-2--architectural-dimensions) onwards covers the newer tools.
[Phase 5](#phase-5-verification-and-designer-checks) describes the current verification and review decisions.
New captures use [Phase 6 conditional interactions](#phase-6-conditional-interactions)
with the [Phase 7 measured junctions and precision checks](#phase-7-pre-benchmark-validation).
Use the [Phase 8 protocol](#phase-8-controlled-live-benchmark) for the controlled A versus F comparison.

## Plan and constraints

The [previous live review](supervised-live-outline-review.md) found no correct selectable path
on 15 first-pass mismatches at 5 px. More local evidence did not establish reliable anchors.
The [ASHP example](real-world-correction.md) showed that a supported wall can be available on a
different initial geometry. This experiment asks whether one model can find and draw such
walls directly, with no fixed anchors, path menu or separate reviewer.

1. Pin the accepted Development regions independently of the answer files. Confirm that the
   source hashes, page frames and v8 controls reproduce the archived experiment.
2. Give one model a blank polyline, the whole source drawing, the selected roof, its convention,
   progressive views, native stroke queries, edits and geometric checks. Preserve its draft,
   operations, failures and deferrals.
3. Test the drawing tools, spend guard and saved-response path offline. Compare three fresh
   repetitions of each arm under the approved cap. Freeze all outcomes before loading answers.
4. Score within each region, group both TP17202 regions under one job, compare the historical
   arms separately, and inspect discrepancies and flags alongside the unchanged source.

The initial constraints were a small, previously discussed cohort, no archived direct-agent
conversations, ambiguous design intent, no verified physical tolerance and no independent
timed designer assessments. This is a supervised experiment on known Development cases.
It cannot measure performance on unseen work.

## Eligibility and answer isolation

The four folders under `docs/validation/Development` all contain original PDFs, previews and
reference JSON. The bundles describe multiple features and still say pending. The
[separate exterior sign-off](development-outline-review.md) and [manifest](outline-manifest.json)
confirm the following four exteriors only. TP17256 has five candidate roofs without corresponding
signed-off exterior registrations. It was excluded. No held-out input, metadata or calibration
was used in this experiment. Outlets, penetrations and net areas are outside the score.

| Input and accepted region | Page | Scale-2 width × height | Accepted box in thousandths, top / left / bottom / right | Scoring registration |
| --- | ---: | ---: | --- | --- |
| 251004 WD03 C7 terrace | 1 | 4768 × 3368 | 355 / 70 / 741 / 357 | R1 |
| TP17221 revision A | 1 | 4768 × 3368 | 478 / 156 / 797 / 699 | R1 |
| TP17202 revision A north | 1 | 2382 × 1684 | 324 / 232 / 444 / 281 | R1 |
| TP17202 revision A south | 1 | 2382 × 1684 | 532 / 230 / 653 / 281 | R2 |

[Source preparation](../../backend/roi_reference/direct_cad/source.py) pins PDF SHA-256,
page index, policy and accepted ROI from the earlier input protocol. It locates the unchanged
PDF in each Development inputs directory. Only image bytes, frame, policy, native evidence,
remaining limits and the agent's own draft and observations go to the model. The model sees
no file path, benchmark ID, job tags, preview, answer, other method, previous repetition,
expected vertex count or named correction. The prompt applies general principles to all regions.
The two marked TP17202 scopes remain visible in the source. The model works inside the accepted
region rather than choosing the project or detecting all regions on an unselected page.

Generation has no reference-file argument. It writes the protocol, request and image hashes,
returned non-thought text, detailed actions and outcomes under a fresh private run directory.
It records token counts including thinking without logging the thinking text. The completion
index requires all 24 result hashes. The [scoring process](../../backend/roi_reference/direct_cad/score.py)
first checks this index and the page hashes, then calls
[reviewed_development_references](../../backend/roi_reference/outline_review_validation.py)
to validate PDF and JSON hashes, region, convention, page, roof registration, approval and
exact geometry. Where available, it checks the two private stretch files against the signed
paths, with eight labels per tolerance in this run. It loads the prior paired capture only
after this check. A partial run cannot silently become a smaller benchmark.

## Architecture and tools

| Component | Responsibility |
| --- | --- |
| [PDF.js adapter](../../backend/roi_reference/outline_review_renderer.py) and [native extractor](../../src/utils/pdfVectorSegments.ts) | Render the selected page locally at scale 2 with PDF.js 4.10.38. Extract the same native straight lines as the editor. All new page image hashes matched the prior live experiment. |
| [Drawing](../../backend/roi_reference/direct_cad/source.py) | Index all extracted strokes intersecting the ROI with a Shapely spatial tree. Present the full sheet, unmarked region and later overlays. Crop and rerender requested windows from the original PDF with PDFium where magnification is possible. |
| [Single-agent loop](../../backend/roi_reference/direct_cad/agent.py) | The same model selects views, interprets the convention, draws, handles rejected commands, checks the overlay and decides whether to finish or abstain. The next request includes the current path, checks, previous batch, requested images and remaining budget. |
| [CAD kernel](../../backend/roi_reference/direct_cad/cad.py) | Resolve snaps, check constraints, retain edit history, test topology, measure alignment and attach edge-local geometric warnings. No v8 fitter or alternative-route generator runs in the direct arm. |
| [Provider and replay](../../backend/roi_reference/direct_cad/provider.py) | Reuse the configured Gemini client with one attempt per dispatch, reserve spend, check input tokens, log usage and replay exact request and image hashes offline. |
| [Fresh v8 control](../../backend/roi_reference/direct_cad/benchmark.py) | Use the production overview, outline crop, system and task prompts, JSON parser, region vectors, Shapely cleanup and v8 fitting and verification. Bypass storage, service cache, editor and review. |
| [Evaluation](../../backend/roi_reference/direct_cad/metrics.py) | Reuse area, sampled boundary, turn, component and stretch matching. Generate error polygons and lines, corner markers, deferral locations and pairwise repeatability. |
| [Report](../../backend/roi_reference/direct_cad/report.html) and [draft export](../../backend/roi_reference/direct_cad/exports.py) | Local HTML with embedded source images, high-resolution details and selected DXF downloads. The ZIP contains only valid generated drafts and their source-pixel sidecars. |

### Viewing and drawing

Source coordinates are absolute pixels, x right and y down from sheet top left. Each inspection
records source bounds, raster dimensions and both transforms. For image coordinates `u,v` and
`image_to_source = [sx,sy,tx,ty]`, the page point is `[u*sx+tx,v*sy+ty]`. The inverse is
stored separately so independently rounded raster dimensions remain reversible. Only unrotated,
zero-origin, matching scale-2 pages are accepted. The current Development cases all meet that
condition. For the R12 draft DXF the coordinates are `[x, sheet_height - y]`, with implicit
closure. The production export requires calibrated millimetres, so the experiment writes
unitless CAD geometry on layer `DRAFT_PIXEL_UNITS`.

- **Inspect** takes a new absolute rectangle, so changing its position pans and reducing its
  extent zooms. The agent may revisit a location with different bounds. Repeated windows at
  2 px quantisation are rejected. One batch may request up to three details. The full sheet
  is at most 1,024 px across the long side and region and agent details at most 1,280 px.
  Integer PDF magnification is capped at 12× over source. Of 28 requested details, 24 used
  native PDF rerendering and four used the source page at 1×. Fixed initial views and
  automatic draft overlays are separate from this count.
- **Native lines** include IDs and original endpoints. The agent sees up to 64 long strokes
  from the region and 32 per detail, ranked by length inside the window. The underlying
  extractor omits short strokes below 2 px, curves, fills, dashed paths and some clips.
  Eighteen detail lists omitted additional strokes. The visible count limits are reported.
  Raster evidence remains available. The index contains no labelled wall or route choices.
- **Measure** reports distance and heading between points, or the intersection of two lines
  and extension distances. **Start** and **add** draw a polyline. A point can be entered
  directly, snapped to an endpoint or nearest projection within 32 px, or calculated by
  intersecting two exposed strokes. Longer joins require an explanation and permit up to
  48 px of extension per operand. An optional axis constraint applies to an unsnapped add.
- **Move**, **insert**, **remove** and **undo** edit the draft, including after closure.
  Moving a vertex to an intersection trims or extends both incident straight segments.
  **Close** adds the implicit last segment. The kernel rejects hidden line IDs, nonfinite
  coordinates, out-of-region vertices, duplicates, crossings, backtracking and degenerate
  closure. Failed edits leave the previous sketch intact. Checks report near-straight
  redundant vertices without automatically deleting them.
- **Finish** requires a valid closed exterior, a short evidence statement and indexed
  uncertainties. **Abstain** records a reason. One selected exterior per execution is the
  current limit. On failure or exhaustion, the unfinished draft stays in the trace, with
  no proposal and no v8 fallback. The score assigns zero overlap and F1, full missing area
  and lost turns. Undefined distances are null. The same rule covers invalid final geometry.

### Evidence and measurement limits

For each edge, the kernel merges overlapping projected intervals within 1.6 px and 4°,
samples dark pixels within 1.5 px and reports nearby parallels extending along at least 40%
of the edge within 16 px. Vector coverage below 80% raises an interruption warning.
Vector and raster coverage both below 50% raise a weak-support warning. Short connectors
between roughly parallel runs get a separate face-change warning. These are experimental
heuristics. They cannot assign semantic meaning to ink. Explicit model deferrals and automatic
flags remain separate in the trace. Free-text evidence is a model statement, with no independent
verification that every cited construction feature is correctly interpreted.

The primary 5 px and stricter 2 px scores sample both perimeters about every pixel and match
significant turns one-to-one, ignoring turns below 5° and requiring adjacent headings within
15°. A component needs strictly more than half IoU. The spatial stretch check compares both
joins, ordered turns and path coverage within a 16 px association distance. This comparison
uses the displayed geometry in each method. Prior reviewer warnings use available local issue
spans. The original historical v8 summary lacks edge records, so use the archived reply replay
for those flags. Missed and extra corners can describe the same displaced vertex.

## Reproduce locally

Use the repository's [reference environment](README.md#setup-and-offline-commands), frontend
dependencies and Playwright Chromium. Keep the private inputs and runs in their existing
locations. The following commands need no provider or API key. The score command regenerates
the three derived files in the specified directory while leaving captured inputs unchanged.

```powershell
$python = "backend/roi_reference/.venv/Scripts/python.exe"
$module = "backend.roi_reference.direct_cad.benchmark"
$root = "docs/roi-evaluation/private/direct-cad"
$live = "$root/live-ygbvgza5"

& $python -m unittest discover -s backend/roi_reference_tests
& venv/Scripts/python.exe -m unittest discover -s backend/roi_tests
& $python -m $module score --run $live
& $python -m $module score --run "$root/offline-ned9vy16"
& $python -m $module score --run "$root/replay-9tx0461s"
node scripts/check-direct-cad-report.mjs $live

# Create new private outputs without any provider dispatch.
& $python -m $module offline
& $python -m $module replay --run $live
```

Use the directory printed by each new capture with `score --run`. The offline control needs the
archived 16 December A requests and replies in `private/outline-review/20261216-live-v8bak7s0`.
The replay needs the frozen live directory. Each direct turn must match the original instructions,
observation and ordered image hashes. The new replay index reports any outcome differences.
The complete historical A/B/C comparison and the labelled stretch panels require their private
archive and Step 1 label files. These drawings and responses are intentionally excluded from Git.

### Billable capture configuration

The approved run is complete. The following is its invocation for provenance. A further paid run
needs its own approval. The command requires the explicit live switch, a positive call and cost cap,
the local provider enablement and key. Neither offline mode reads provider credentials.

```powershell
& $python -m $module live --allow-live --max-calls 60 --max-usd 12 --env-file backend/app/.env
```

The model and thinking controls are `--model` and `--thinking`. The supported model list and
thinking capability follow the repository settings. Custom models require confirmed per-million
tariffs using `--confirm-rates`, `--input-rate` and `--output-rate`. The approved defaults were
`gemini-4-neon`, low thinking, `--turns 4 --tools 48 --inspections 6 --seconds 180`.
Each pair has at most four direct generations and one v8 generation. Three slots allow
independent attempts in flight, rotating method order. Each method starts fresh each time.
Only the drawing raster and extraction are shared.

The experiment reserves one worst-case slot before each [token count](https://ai.google.dev/gemini-api/docs/tokens)
and allows at most one subsequent generation. It counts the instructions, images and prompt
and requires 512 tokens of headroom under the 24,000 input cap. Output is limited to 8,192
tokens including thinking. At the [standard rates](https://ai.google.dev/gemini-api/docs/pricing#gemini-4-neon),
60 × (24,000 × $3 + 8,192 × $15) / 1,000,000 gives **$11.6928**. Failed or timed-out slots
receive no refund in the guard. Unexpected usage above a token limit stops new dispatches.
This is a per-process estimate at the specified tariff. A provider invoice remains the
authority for actual charges.

## Verification

- **103 reference tests passed**, including 16 [direct CAD tests](../../backend/roi_reference_tests/test_direct_cad.py).
  They cover coordinate inversion, snaps and extensions, topology, undo, ambiguity, replay identity,
  spend and token limits, timeouts, incomplete runs, invalid scoring, real returns and draft export.
- **432 application tests passed**. Production source, rollout settings, state and APIs are unchanged.
- The [local HTML check](../../scripts/check-direct-cad-report.mjs) exercised 4 regions × 5 methods
  × 3 repetitions × 2 tolerances, layer switching, zoom and small-screen width. Visual checks included
  the terrace, south wall and hip. The comparison opens with no network access.
- The installed ezdxf reader audited all 24 exported live polylines. Every closed path matched its
  JSON sidecar after reversing the vertical transformation to within 0.00000001 px.
- The [frozen replay](private/direct-cad/replay-9tx0461s/complete.json) reported zero differences
  across all 24 attempts. It evaluates the same model replies, so it adds no independent evidence
  of model repeatability.

## Phase 2 — Architectural dimensions

**18 December 2026 · Offline Development evaluation · Production v8 unchanged**

The [offline comparison](private/direct-cad/offline-08ymkvxq/comparison.html) includes a
[South construction trace](private/direct-cad/offline-08ymkvxq/tp17202-south-1-direct/result.json)
and [draft exports](private/direct-cad/offline-08ymkvxq/drafts.zip). Select **TP17202 · South** and
**Stroke control · Offline**. The three repetitions exercise the same deterministic control.
There were zero provider calls. The results measure what the source geometry permits.
How a model uses these observations remains untested.

### Reading and checking a span

1. The [PDF.js adapter](../../scripts/render-outline-review-tiles.mjs) optionally captures
   numeric text baselines and short native strokes across the original page. The existing
   v8 vector list stays separate. The agent can inspect anywhere inside `inspection_bounds`.
   All free, snapped, extended and edited vertices must remain inside `roi`.
2. The [dimension index](../../backend/roi_reference/direct_cad/dimensions.py) looks for a
   centred label, a parallel baseline, paired ticks or arrow wings and perpendicular
   extension lines. It measures between the witness intersections, allowing split ticks,
   overshooting baselines and gaps of up to 10 source pixels before a face. Only an
   unambiguous pair of finite faces entering the roof can support a local comparison.
   Detected annotation strokes contribute no wall support. The initial observation and
   each inspection show up to eight readings with an omitted count. A narrower view
   can retrieve a local reading. Raster-only text, filled marks without stroke geometry,
   clipped witnesses and ambiguous matches cannot establish a measured face pair.
3. Independent spans must agree to within one source pixel or 0.5% of the shorter
   span, whichever is greater. Repeated or reversed measurements cannot confirm each
   other. Explicit metres and millimetres are comparable. Bare values stay unitless.
   Mixed known and unknown units or incompatible readings withhold a scale. This checks
   local consistency only. [B08](../Insulation-Boundary-Interpretation.md#b08--conflicting-dimensions)
   still requires separate physical verification.
4. Closed drafts are checked at both joins where a transverse edge reaches a witnessed
   face. The check follows the actual angles. A discrepancy over 2 px raises an edge
   warning. Projected continuations are limited to the smaller of 48 px or 35% of the
   stroke. The agent receives targeted detail views within its existing budgets and
   may edit the draft. Each edit triggers fresh checks. If time or turns run short,
   unresolved discrepancies remain attached to the relevant edges in `dimension_review`.
   A conflicting draft cannot receive an unqualified finish.

### Development findings

The four labels outside the two TP17202 regions were recovered before drawing.
North has 1494 and 3136. South has 1569 and 3136. Neither pair states units.
On South the 1569 span measures 89.04 px between ticks. The independent 3136
span predicts 88.98 px. All three historical South drafts stop 10.0 px short
of the indicated upper face and 3.8 px short of its projected continuation below.
The lower check asks the designer to confirm whether the insulation returns.

The [offline control](../../backend/roi_reference/direct_cad/benchmark.py) tests
continuity when exactly two independent pairs identify four distinct faces with
near-perpendicular joins inside the allowable extension distances. It intersects
the native lines without changing their angles and flags the entire hypothesis
for review. This construction is confined to the offline control. The model
starts with an empty sketch and decides which faces to follow.

The South draft removed both recesses, matched all four corners and achieved
**99.16% IoU and 100% boundary F1 at 2 px and 5 px**. Maximum sampled error
was 1.53 px. The lower join relies on 33.15 px of inferred continuation.
North exceeded the extension limit. The control abstained on North and TP17221
and found only a partial enclosed face on the terrace. The signed-off North
and South outlines raised no dimension conflicts. TP17221 and the terrace had
no comparable perimeter spans, so these checks provide no evidence of improved
hip or parapet selection.

### Reproduction

The [synthetic suite](../../backend/roi_reference_tests/test_direct_cad_dimensions.py)
runs without drawings. The [Development checks](../../backend/roi_reference_tests/direct_cad_development.py)
require the pinned Development inputs, registered exteriors, local Chromium and the
original private live capture. They generate the South draft before reading any
saved drafts or reference geometry. The original replay retains its prompt,
region-only inspection and stroke IDs. All 24 attempts reproduced exactly.

```powershell
$python = "backend/roi_reference/.venv/Scripts/python.exe"
& $python -m unittest discover -s backend/roi_reference_tests -p test_direct_cad_dimensions.py
& $python -m unittest backend.roi_reference_tests.direct_cad_development -v
& $python -m backend.roi_reference.direct_cad.benchmark offline
```

Use the new private directory printed by the offline command with `score --run`
as described [above](#reproduce-locally).

## Phase 3 wall evidence

The experimental agent now receives [wall sections](../../backend/roi_reference/direct_cad/walls.py)
before drawing and on inspection. Each section uses its longest source stroke's ID
with ties resolved by page order. Panning changes the visible subset and local
junctions. Section IDs and spans stay fixed within the drawing. CAD snaps still
use the separately revealed native strokes.

The index excludes known dimension annotations and strokes shorter than 2 page
pixels. It groups aligned ink within 0.65 px of a fixed axis, recording breaks
up to 24 px. Parallel candidates must stay within 60 px with at most 1 px
offset variation over their overlap. Signed offsets suggest possible thicknesses.
The direction toward the ROI centre is only a roof-side hint and can be wrong
around recesses or adjacent roofs.

Junctions report projection distances up to 12 px and continuous ink past
the junction on each face. A return requires a connector up to 400 px with
two supported elbows between staggered runs. The agent still needs to check
the level and purpose of the structure. These pixel thresholds are experimental.
No section modifies a sketch automatically.

Run `test_direct_cad_walls.py` with the discovery command above for synthetic
checks. The Development suite checks competing Terrace faces at the ASHP head,
east upstand and green roof base and a TP17221 return. These checks establish
evidence availability. Measuring model selection accuracy requires a fresh live run.

## Phase 4 construction operations

New direct runs use [construction operations](../../backend/roi_reference/direct_cad/construction.py).
Archived runs retain the tools and prompt of their original phase. Each action
costs one tool call. Section queries use the existing index without rendering a
fresh image. Use `inspect` for additional detail views.

For example, this batch starts at a wall junction, crosses a gap on section 0
and checks support against the selected section.

~~~json
{"actions":[
  {"op":"construct_corner","face":4,"other":0},
  {"op":"continue_boundary","face":0,"other":2,"why":"Aligned parapet resumes beyond the drain"},
  {"op":"verify_boundary","face":0,"edge":0}
]}
~~~

Use `inspect_wall_face` with a revealed section ID in `face`. Supply a second
ID in `other` for `compare_wall_faces` (parallel runs) or `inspect_junction`
(intersecting runs). `read_dimensions` finds measurements associated with
any stroke in the section. For the whole draft and closed-ring dimension
checks, omit both `edge` and `face` from `verify_boundary`.

`trace_wall` accepts either `other` for a junction or `end` set to
`start` or `end` for a span endpoint. After the first vertex, the current
point must lie on the selected face within the Phase 3 tolerances. A run must
include ink. Crossing a gap or projecting beyond tolerance for a direct join
requires a reason. `continue_boundary` also requires a gap. Returning to the
first vertex closes the ring. Manual edits and wall operations share the same
validation and undo history. Geometric support cannot establish which side
of a wall carries insulation.

## Phase 5 verification and designer checks

**18 December 2026 · Development only · Production v8 unchanged**

The [verifier](../../backend/roi_reference/direct_cad/verification.py) checks the actual
vertices after manual edits and wall operations. Both the automatic observation and
`verify_boundary` expose `checks.verification.sections` in edge order. The raw vector,
raster and dimension observations remain available. Each section records its wall ID
where identified, both joins, relevant measurements and five separate assessments.

| Assessment | Evidence used |
| --- | --- |
| Geometric alignment | Coverage along the drawn edge. Weak or interrupted support needs a closer look. |
| Construction identification | A finite wall section must support the run. A parallel that reaches both ends and explains the turns at least as well is an alternative. |
| Boundary interpretation | Check the selected convention against gaps, projections, competing faces and changes of direction. The model may also raise a specific design concern. |
| Junction validity | Check both ends for projections and lines continuing through the corner. Two connected elbows support a short step. |
| Dimensional agreement | Compare only witnessed spans. A missing reading alone does not trigger review. Locate discrepancies at the affected join. |

A supported section stays in the draft. For conflicting evidence, the same agent sees
the disputed dimensions first, followed by other conflicts and then insufficient
evidence. The agent receives up to three local views per turn, reusing nearby details
and reserving a tool for submission. An early finish can trigger this investigation
once per revision. Corrections produce fresh assessments. The verifier never moves
a vertex, certifies a layer or establishes a physical tolerance.

An unresolved section retains the original finding and a designer question in the
result. Explicit model doubts and automatic checks are merged by edge. An empty
model list cannot clear independent concerns. When a turn, tool or provider budget
runs out during the extra investigation, only a previously submitted, valid draft
at the unchanged revision can survive as `needs_review`. Open and invalid paths
cannot finish. An abstention still withholds the proposal.

In the report, select a flag to inspect its location or expand **Boundary verification
by edge** to inspect the five assessments. New direct draft JSON sidecars retain the
verification record. Replaying a previous protocol keeps its original prompt, checks
and submitted geometry.

### Frozen draft comparison

[Open the local comparison](private/direct-cad/replay-0rgdmkoe/comparison.html) ·
[Inspect the scores](private/direct-cad/replay-0rgdmkoe/report.json)

All 24 archived attempts replayed without differences. The offline reassessment
kept the twelve direct proposals fixed and checked them against the original drawings
before loading the scoring labels. Each column counts labelled stretches with at
least one nearby flag. A flag on an adjoining edge can count.

| Checks | Mismatches flagged at 5 px | Matches flagged at 5 px | Mismatches flagged at 2 px | Matches flagged at 2 px |
| --- | ---: | ---: | ---: | ---: |
| Original direct agent | 11/11 | 13/13 | 17/17 | 7/7 |
| Phase 5 automatic checks | 11/11 | 3/13 | 14/17 | 0/7 |
| Phase 5 with original model doubts | 11/11 | 7/13 | 15/17 | 3/7 |

At 5 px the automatic checks flagged 23% of matched stretches. Including the
original model doubts raised that to 54%, above the provisional 25% target.
At 2 px the automatic checks missed the TP17221 east-to-south return in all
three repetitions. The tighter check remains important. These numbers measure
warning coverage on known Development drafts. They do not establish improved
outline accuracy, generalisation or fresh model behaviour.

To reproduce, run the following locally, then use the new private directory
printed by `replay` as `$replay`. Scoring writes the derived report and exports
in that directory. The optional `--reassess` comparison requires a complete
live capture or replay with one closed draft per direct attempt. It adds two
read-only comparisons. Their displayed time covers the verification check only.

~~~powershell
$python = "backend/roi_reference/.venv/Scripts/python.exe"
$module = "backend.roi_reference.direct_cad.benchmark"
& $python -m unittest discover -s backend/roi_reference_tests
& $python -m unittest backend.roi_reference_tests.direct_cad_development -v
& $python -m $module replay --run docs/roi-evaluation/private/direct-cad/live-ygbvgza5
& $python -m $module score --run $replay --reassess
node scripts/check-direct-cad-report.mjs $replay
~~~

## Phase 6 conditional interactions

**18 December 2026 · Offline Development evaluation · Production v8 unchanged**

New captures use [ConditionalAgent](../../backend/roi_reference/direct_cad/conditional.py).
One agent uses the same model, sketch, tool limits and time budget throughout.
The v8 control remains independent. Replay selects the captured prompt, limits and tools,
including the original four-turn protocol.

1. **Interpret.** The first request includes the sheet, pristine region, native lines,
   dimensions and wall relationships. Shorter walls at connected elbows and supported
   returns include their spans even when length ranking omits the full wall record.
   The agent specifies the perimeter in one batch. It can include an inspection of
   adjacent construction anywhere on the page. It can also abstain.
2. **Construct and check locally.** For an ordered list of faces the CAD engine starts
   at the intersection of the last and first faces. It traces each face to the next,
   checking finite support including the closing run. This uses one tool per vertex
   plus closure. The existing mixed wall and manual commands remain available.
   Phase 5 verification selects up to three detail views, prioritising dimension conflicts.
3. **Confirm.** The same agent receives its construction intent, numbered overlay,
   vertices, checks, command errors and targeted details. The sheet and global line and
   wall lists stay out of this request. The agent can correct and finish in the same
   reply. The CAD engine verifies the edited geometry and retains independent designer
   checks. A first-turn finish cannot bypass confirmation.
4. **Investigate only when useful.** A valid confirmation may request one new view for
   an edge with conflicting or insufficient evidence. The window must include the
   verifier's location on the current draft. Duplicate views, unsupported requests and
   exhausted inspection, tool or turn allowances leave the confirmed proposal in place.
   The third reply must finish or abstain. If the optional request exhausts its time,
   token or spend allowance, only the unchanged, previously submitted revision can survive
   as `needs_review`. An unsubmitted edit cannot inherit that confirmation.

For example, these synthetic section IDs specify four ordered edges. The agent can
use any number of faces that fits the tool budget and the polygon constraints.

~~~json
{"actions":[{"op":"perimeter","faces":[7,12,9,14],"why":"The inner parapet meets the existing wall at both ends."}]}
~~~

Normally the second reply ends with `finish`. When a closer view could resolve a
dispute, the agent can add `investigate` to that same submission.

~~~json
{"actions":[{"op":"finish","evidence":"The inner line reaches both corners.",
  "uncertain":[{"edge":1,"reason":"Does insulation stop at the upstand or continue to the outer wall?"}],
  "investigate":{"edge":1,"bounds":[350,80,400,120],"why":"Read the layer between the parallel lines."}}]}
~~~

### Request budgets and measurement

The default `--turns 3` allows one optional investigation. Use `--turns 2` to disable it.
Each live generation retains the input token preflight, full cost reservation and one
dispatch limit. At the configured benchmark rates and token limits, the 12 pairs need
capacity for at most 48 slots ($9.35424) with the optional turn or 36 slots ($7.01568)
without it. These ceilings include one v8 generation per pair. They are worst-case
reservations. The previous billable command describes the historical protocol only.

The live receipts now time token checks and generations separately. The local report
shows the stages reached, including scripted stages offline. In `report.json`, compare
`stages`, `preflights`, `calls`, `preflight_ms`, `generation_ms`, `median_s` and
`estimated_usd_per_attempt` alongside quality, coverage and abstentions. Time totals
sum across attempts. Cost per attempt includes failures. Unavailable historical
timings are null.

### Offline checks

The [Development regression](../../backend/roi_reference_tests/direct_cad_development.py)
used the same 12 archived model drafts and explicit deferrals as scripted inputs for
both workflows. Each script drew the complete draft and then submitted it. This holds
the construction decisions and turn count fixed to isolate request size.

| Across 12 drafts and 24 scripted interactions | Phase 5 | Phase 6 | Reduction |
| --- | ---: | ---: | ---: |
| UTF-8 bytes of system instructions and compact JSON observations | 724,293 | 337,746 | 53.4% |
| Images included across requests | 77 | 53 | 31.2% |

All 12 drafts retained identical geometry, status, verification and designer checks.
The separate original-protocol replay reproduced all 24 archived attempts. The
[synthetic tests](../../backend/roi_reference_tests/test_direct_cad_conditional.py)
exercise face selection, correction, conditional investigation, replay and spend guards.
The [Phase 7 tests](#request-size-and-reproduction) retain the Phase 6 scripted
comparison. New `offline` captures exercise the current control.

The [drawing-only control](private/direct-cad/offline-_raq8esf/comparison.html)
produced a continuous South draft and a partial terrace draft. It abstained on North
and TP17221. It has no architectural judgement. Neither exercise made live requests.
Request size alone cannot establish actual token usage, price, latency or fresh
model accuracy.

## Phase 7 pre-benchmark validation

**18 December 2026 · Four approved Development regions · Zero provider calls or token checks**

[Drawing-only control](private/direct-cad/offline-agq8fp0m/comparison.html) ·
[Frozen comparison](private/direct-cad/replay-yydvz8cc/comparison.html) ·
[Warning counts](private/direct-cad/replay-yydvz8cc/report.json)

The [Development tests](../../backend/roi_reference_tests/direct_cad_development.py)
tested North and South using drawing evidence before loading archived drafts or answers.
The second exercise replayed all 24 historical attempts with zero differences. The
reassessment then applied the current verifier to the 12 original direct drafts before
opening the scoring labels. Repeated controls and saved replies give no independent
evidence of model accuracy, live cost or latency. Production v8 and the signed reference
geometry are unchanged.

### TP17202 measured junctions

The previous control used manual stroke snaps. It could bypass the ordinary 12 px
wall join limit, so it did not establish that the preferred `perimeter` operation
could construct the same draft. The control now requests ordered walls using only
IDs in its observation. The [wall index](../../backend/roi_reference/direct_cad/walls.py)
keeps exceptional intersections in `measured_junctions`, separate from the ordinary
join and return graph.

* Exactly two consistent, independently witnessed local spans must identify four
  distinct section axes. Each crossing must be within 6° of perpendicular. The
  intersection must lie inside the accepted region. Measure each gap against the
  original finite stroke. A longer projection is allowed only at that intersection,
  up to the smaller of 48 px or 35% of each stroke's length.
* A projected join requires an explanation. The run still needs aligned ink and
  passes the same closure, validity and undo checks in either direction. The
  verifier retains an explicit B04 question at the projected endpoint even when
  the agent submits an empty list of doubts. No unitless label is used to move
  a wall or certify physical accuracy.
* An `over_limit` observation exposes the projections and limits for inspection.
  The wall tool refuses that join. The control abstains with the measured reason,
  leaving the sketch empty. A model can investigate other supported geometry.

**[South trace](private/direct-cad/offline-agq8fp0m/tp17202-south-1-direct/result.json).**
All three scripted repetitions constructed the same four-corner perimeter in two
interactions, including the 33.15 px lower projection. No tool was rejected. The
draft removed both false recesses, reached 99.16% IoU, 100% boundary F1 at both
tolerances and 1.53 px maximum sampled error. It remains `needs_review`.

**[North trace](private/direct-cad/offline-agq8fp0m/tp17202-north-1-direct/result.json).**
The 1494 witness selects the east stroke at x = 650.40. That stroke ends at
y = 645.60. Its intersection with the lower transverse line at y = 737.07
would need 91.47 px beyond the east stroke and 5.52 px beyond the transverse
stroke. Their limits are 48.00 and 27.97 px respectively. Two adjoining strokes
turn through (647.52, 694.32) towards (644.88, 747.84). Extending the upper
stroke ignores that change of direction. The control abstained in all three
repetitions. The intended straight, slightly skewed abutment still requires
independent interpretation. The terrace control still found a partial outline
and the TP17221 control still abstained.

### TP17221 east-to-south return

All three original drafts preserve the return. The east wall at x = 3240.72
lies 2.81 px west of the registered face. The return leg at x = 1788.96 lies
2.71 px east of its registered face. Both displacements pass at 5 px and fail
at 2 px. Connected ink supported both elbows. The nearby 5.28 px parallel is
interrupted, so the competing-face check rejected it. The north end of the east
wall runs 4.32 px past the turn to another line. Previously a single through
line at a T junction counted as supported.

The [verifier](../../backend/roi_reference/direct_cad/verification.py) now records
a precision check when one wall continues a short distance beyond a supported
turn and ends on an uninterrupted parallel spanning the adjoining run. It measures
the separation at the actual corner and records any close parallel along the
through wall, including interruptions. It does not infer an offset from the answer,
move a vertex or remove a supported return. All three scripted confirmations
received a local view of that junction within the existing inspection budget.
The report offers a zoom button under **Boundary verification by edge**.

This is an inspection for the drawing agent. An explicit remaining doubt still
goes to the designer. A precision check alone neither forces a third interaction
nor counts as a designer warning. If the model submits a doubt on that edge,
it can request a new view containing the checked location within the existing
third-turn limits. A missed designer warning remains a miss in the original metric.

### Warning attribution on frozen drafts

| Checks | Mismatches flagged at 5 px | Matches flagged at 5 px | Mismatches flagged at 2 px | Matches flagged at 2 px | 2 px mismatches with only a precision check |
|---|---:|---:|---:|---:|---:|
| Automatic | 11/11 | 3/13 | 14/17 | 0/7 | 3 |
| Automatic plus historical model doubts | 11/11 | 7/13 | 15/17 | 3/7 | 2 |

The seven flagged matches at 5 px comprise one automatic-only, two shared and four
model-only cases. All three automatic cases are North's upper projected join. The
four additions are one ASHP head question about adjacent parapet faces, two TP17221
west returns touched by eaves questions and one east-to-south return touched by a
north abutment question. The latter three adjoining edges have midpoints outside
the labelled corridor. The original 16 px whole-edge association still counts them.
Midpoint location is diagnostic only. It cannot establish what a designer would
consider unnecessary.

The [scorer](../../backend/roi_reference/direct_cad/metrics.py) records
`correct_warning_sources`, `correct_model_only_midpoint_outside`,
`correct_precision_checks`, `mismatch_precision_only` and
`mismatch_without_flag_or_check` in each tolerance summary. It retains every
explicit doubt. All three new precision checks also fall on 5 px matches. Turning
them into blanket warnings would increase automatic flags from 3/13 to 6/13.
The historical combined rate remains **7/13 (53.8%)**, above the provisional
25% target. The new instructions ask the agent to explain resolved alternatives
in its evidence and identify each outstanding question on the affected edge.
Whether this improves designer workload or resolves material errors is unverified.

### Request size and reproduction

The same 12 scripted drafts and 24 interactions used 356,934 bytes of instructions
and compact JSON plus 56 images. Compared with Phase 6 this adds 19,188 bytes
and three images. Compared with Phase 5 it saves 50.7% of text and 27.3% of images.
The geometry, section assessments, final status and designer doubts remained
identical across the three scripts.

All 148 reference tests and eight Development checks passed. The local HTML
test exercised 120 control and 168 replay combinations, including navigation
to the precision check. Run the following from the repository root with the
private inputs available. Each capture prints its new directory on the first
line. The [synthetic tests](../../backend/roi_reference_tests/test_direct_cad_prebenchmark.py)
require no private drawings.

~~~powershell
$python = "backend/roi_reference/.venv/Scripts/python.exe"
$module = "backend.roi_reference.direct_cad.benchmark"
& $python -m unittest discover -s backend/roi_reference_tests
& $python -m unittest backend.roi_reference_tests.direct_cad_development -v
$control = (& $python -m $module offline)[0]
& $python -m $module score --run $control
$replay = (& $python -m $module replay --run docs/roi-evaluation/private/direct-cad/live-ygbvgza5)[0]
& $python -m $module score --run $replay --reassess
node scripts/check-direct-cad-report.mjs $control
node scripts/check-direct-cad-report.mjs $replay
~~~

## Phase 8 controlled live benchmark

**18 December 2026 · Live capture, scoring and offline replay complete**

[Fresh results and mandatory cases](direct-cad-phase8.md) ·
[Live comparison](private/direct-cad/live-6wqjfopi/comparison.html) ·
[Per-section results](private/direct-cad/live-6wqjfopi/phase8.md) ·
[Frozen index](private/direct-cad/live-6wqjfopi/complete.json) ·
[Replay index](private/direct-cad/replay-nq8aid7h/complete.json)

The single authorised run completed all 24 attempts with 36 generations and an estimated
cost of $2.258397. Two direct attempts failed during CAD construction on North. Both
remain in the scores. Offline replay reproduced every outcome without differences.

The [runner](../../backend/roi_reference/direct_cad/benchmark.py) accepts `--phase8` for
the two capture modes below. The [rehearsal report](private/direct-cad/offline-rqmr4z76/phase8.md)
and [interactive comparison](private/direct-cad/offline-rqmr4z76/comparison.html) use saved v8
replies and a deterministic control. All 24 attempts were recorded with zero token checks and
zero generations. These results cannot establish the experimental agent's live performance.

### Fixed comparison

| Setting | Value |
|---|---|
| Development only | 251004 Terrace, TP17221 Roof, TP17202 North and South |
| A | Production v8 first pass and fitting, one generation at most |
| F | Direct CAD through Phase 7, interpretation and confirmation with one optional investigation |
| Repetitions | Three per region per method, 12 pairs, 24 attempts |
| Model | Gemini 4 Neon, low thinking, JSON output, one dispatch per slot, no retries |
| Limits | 180 seconds per attempt, 48 agent tools, six inspections, up to three concurrent attempts |
| Token budget | 24,000 input including 512 headroom, 8,192 output including thinking |
| Maximum | 48 generations and 48 input checks, $9.35424 reserved under a $10 ceiling |

The [standard tariff](https://aistudio.google.com/docs/pricing#gemini-4-neon) is $3 per
million input tokens and $15 per million output tokens. The budget reserves $0.19488 before
each token check, including checks that refuse generation. The full reservation is an upper
estimate at these rates. The report estimates usage from provider receipts. It leaves an
estimate unavailable if a dispatched request lacks usage data. Check the provider invoice
for actual charges.

Each arm starts fresh, alternating the scheduled order within pairs. The private protocol
records the schedule, input hashes, settings and ceilings. Before scoring, the verifier
checks all 24 identities and hashes, compares the first request hash across repetitions of
each arm and region, and reconciles live receipts, stage order, reservations and totals.
An attempt without a generation remains in the results and the summary calls out the gap.
The original direct agent, intermediate experiments, TP17256 and unseen projects receive
no requests. Production v8 and designer workflows are unchanged.

### Offline rehearsal

Run from the repository root with the [reference environment](README.md#setup-and-offline-commands)
and private inputs. The first line of a capture gives its directory. Score only after the
capture exits successfully.

~~~powershell
$python = "backend/roi_reference/.venv/Scripts/python.exe"
$module = "backend.roi_reference.direct_cad.benchmark"
& $python -m unittest discover -s backend/roi_reference_tests
& $python -m unittest backend.roi_reference_tests.direct_cad_development -v
$control = (& $python -m $module offline --phase8)[0]
if ($LASTEXITCODE -ne 0) { throw "Offline capture failed" }
& $python -m $module score --run $control
node scripts/check-direct-cad-report.mjs $control
~~~

The [synthetic tests](../../backend/roi_reference_tests/test_direct_cad_phase8.py) exercised all
48 slots using a fake provider and reproduced the outcomes in offline replay. They cover
changed settings, receipt discrepancies, rejected input checks, missing labels and the
distinction between inspections and warnings. All 153 reference tests and eight Development
checks passed. The rehearsal HTML passed 120 display combinations.

### Completed billable capture

The live provider receives private roof crops, whole-sheet overviews, extracted line,
wall and dimension evidence, draft overlays and requested details. These views can
include identifying project information outside the selected region. The user authorised
one transfer to Google's Gemini API for this benchmark under a $10 ceiling. The command
below records that completed run. A new billable capture needs separate authorisation.

~~~powershell
$python = "backend/roi_reference/.venv/Scripts/python.exe"
$module = "backend.roi_reference.direct_cad.benchmark"
& $python -m $module live --phase8 --allow-live --max-calls 48 --max-usd 10 --env-file backend/app/.env
~~~

### Verify the frozen Phase 8 results offline

Scoring regenerates only the derived files. Replay writes to a new private directory.
Both commands use the completed capture without a provider connection.

~~~powershell
$python = "backend/roi_reference/.venv/Scripts/python.exe"
$module = "backend.roi_reference.direct_cad.benchmark"
$live = "docs/roi-evaluation/private/direct-cad/live-6wqjfopi"
& $python -m $module score --run $live
node scripts/check-direct-cad-report.mjs $live
& $python -m $module replay --run $live
~~~

Read `phase8.md` for both arms, all regions and all eight signed sections at 5 px and
2 px. Review the ASHP head alongside the whole terrace, both TP17221 returns and hip,
the North skew and both South recesses. Use `comparison.html` to check the actual
locations and designer questions. A nearby flag may address an adjoining edge.
`report.json` contains paired changes, job-level results, repeatability, warning
attribution, preflight and generation timings, token totals and per-attempt costs.
Review any replay differences before interpreting the comparison.
