# Phase 7 · Roof outline candidate generation and boundary reasoning

**Development evaluation · Updated 16 December 2026 · New Build, Step 3 · Pilot off**

Part of the [agentic roof outline review plan](Agentic-Roof-Outline-Review-Implementation-Plan.md).
The [Phase 6 benchmark](roi-evaluation/outline-review-benchmark.md) supplies the baseline.

## Delivery status

The [checkpoint results](roi-evaluation/outline-review-benchmark.md#phase-7-replay-results)
cover instrumentation, local sections, bounded routing and the final evidence
checks on the same 12 December replies. All retained their original outlines.
A separate [Step 3 replay](roi-evaluation/real-world-correction.md) demonstrates
one real, selectable improvement over Phase 6 on a previously recorded
251004 first pass. The designer confirmed the target exterior. Selection
was scripted.

The [Step 4 live comparison](roi-evaluation/supervised-live-outline-review.md)
used 42 of 48 authorised attempts. Adaptive review found no new alternative
in eight extra views. Both reviewers selected the same inaccurate TP17221
path. Only fixed review delivered it. The agent also retained the incorrect
TP17202 south steps without a warning in three of three runs. This fails
the ambiguity check in 7.5. The held-out pack remains untouched by inference.

The [offline replay of those decisions](roi-evaluation/supervised-live-outline-review.md#offline-check-after-the-fixes)
now flags a connector where a wall continues past a turn and rejects a
parallel shift that changes direction at a fixed anchor. Both reviewers
retain all 12 originals with unresolved sections. The eight additional
inspections now have complete native coverage, but the anchors remain
unstable. A new live run would be needed to measure model behaviour.

- [Boundary checks](../backend/app/outline_review_boundary.py) assess each
  join and transition, including [point-chain attempts](../backend/roi_tests/test_outline_review_service.py).
  [Paired tests](../backend/roi_tests/test_outline_review_boundary.py) cover
  rotations, opposing face conventions, missing connectors and hatching.
- [Dimension checks](../backend/app/outline_review_dimensions.py) support
  native ticked dimensions with two identifiable extensions. A physical
  comparison needs [independent calibration](Automatic-Roof-Outlines.md#optional-review-in-step-3)
  and one matching numeric label with explicit units. Unsupported styles
  and ambiguous associations supply no physical confirmation.
- [Stretch scoring](../backend/roi_reference/outline_review_stretches.py)
  compares isolated candidates against independent labels. The
  [16 December review](roi-evaluation/development-outline-review.md)
  records designer sign-off on all four development exteriors. At PDF.js
  scale 2 the reviewers offered a correct alternative for 0 of 12 mismatches
  at 5 px and 0 of 19 at 2 px on the December replay. The live evaluation
  measures offered geometry. Time to correct approval remains unmeasured.
- The [Step 2 investigation](roi-evaluation/candidate-generation-failures.md)
  traced all eight rejected alternatives and found no correct path among
  them. A separate four-corner projection passes geometry on TP17202 south
  run 3. Independent support for the missing wall and top join is still
  required before a designer can select it.
- For an inner parapet with risks around the entire ring, the
  [section audit](../backend/app/outline_review_geometry.py) can now use
  retained portions of two reliable vector walls as anchors. The
  [review tools](../backend/app/outline_review_tools.py) require one fully
  supported local route, fixed adjoining lines, inward movement within a
  single snap and the same turn sequence. A competing connected return
  blocks both menu and point-chain changes. The remaining risks stay visible.

## What should change for a designer

When the trace steps onto a neighbouring wall line, the reviewer should be able to
show the original and a plausible correction between the same two fixed corners.
It should explain which roof face each path follows, what supports the change
and where the drawing leaves room for doubt. If both interpretations remain
plausible, highlight the exact stretch for the designer and retain the original.

Phase 7 has two separate goals.

1. **Find the right option.** Can the geometry tools construct a safe path along
   the intended boundary and put it in the reviewer's menu?
2. **Choose it for the right reason.** Can the reviewer distinguish a false step
   from a real recess, even when straightening either would pass the area checks?

Keep the v8 first pass, manual tracing, exterior-only scope and explicit designer
acceptance unchanged. No model-supplied coordinates, automatic application,
general drawing cleanup or increase in review budget is proposed.

## What Phase 6 established

Three saved first-pass replies for each of four regions on three jobs gave
12 development replays. The original averaged 0.985 area overlap and boundary
F1 of 0.774 at 2 source pixels and 0.917 at 5. Each scripted policy deferred
12 times. No tested view offered a validated alternative. The experiment
measured the options available in those views. Live reviewer judgement,
cost and designer time remain unmeasured.

| Development case | Observed result | Phase 7 question |
| --- | --- | --- |
| 251004 terrace | F1 at 2 px was 0.463. Each first issue covered the whole ring, had coincident anchors and exceeded the local vector budget. | Can we isolate a wall between reliable corners and obtain complete local linework? |
| TP17221 | F1 was 0.832. PDF extraction completed but the geometry tools reported truncation. | Which limit was reached? Can a narrower search retain the real connectors and returns? |
| TP17202 north | F1 was 0.889. Complete vector batches still yielded only the original. | Does the disputed face have two supported joins, or does part of it need independent evidence? |
| TP17202 south | F1 was 0.911. All three eight-corner results were marked `complete`. The audit found the face change and short returns. The draft has four corners. | Can we compare the full abutment with the stepped route and explain any missing support? |

The [synthetic pair](../backend/roi_reference_tests/test_outline_review_benchmark.py)
shows why both goals matter. The same straight edit can repair a false step
or erase four genuine turns on a 4 by 110 px return while retaining 0.989
area overlap. A valid polygon alone cannot settle that decision.

## Implementation sequence

### 7.1 · Explain every empty menu

Start in [the graph](../backend/app/outline_review_graph.py),
[review tools](../backend/app/outline_review_tools.py) and
[capture diagnostics](../backend/roi_reference/outline_review_capture.py).
The current counters see routes after they reach a menu. A single
`truncated` flag can also describe a shortened list of snap points.
It cannot identify which operation prevented a route.

Add an optional diagnostic recorder to the offline harness. Store one record
per run, policy, component, issue and view. Link subsequent attempts to the
same issue. Capture counts before and after each step, all applicable
reasons and the first blocking reason. Suggested fields follow.

| Stage | Record |
| --- | --- |
| Audit and inspection | Disputed edges, fixed corners, support just outside the proposed edit, window bounds, detail, vector status, clipped ends, unavailable tiles and skipped issues. |
| Construction | Strokes received and retained, pairs, intersections, connected anchors, search expansions, raw paths and each limit reached. Separate graph limits from the 128 displayed snap targets and four menu slots. |
| Filtering and validation | Distinct paths by type, duplicates, unsupported gaps, face conflicts, unstable anchors, splice failures, valid options dropped by ranking and options shown. |
| Decision | Latest candidate IDs, evidence cited, keep, select or defer, rejected selections, combined validation result, displayed geometry and elapsed time per stage. |

Write detailed traces only to the existing ignored private run directory.
Use aggregate counts and anonymised reasons in published results. Keep
reference data out of generation, provider requests and production logs.
Preserve the Phase 6 report format for older runs and mark unavailable
counters as unknown.

**Exit check.** Reproduce the original 12 pairs with instrumentation alone.
Rings, menus and decisions must match. Every empty menu has an attributable
cause, including a legitimate search that found only the original. Add tests
that independently exhaust each cap and distinguish display limits from
incomplete geometry.

### 7.2 · Choose an editable stretch and inspect it locally

Update [section auditing](../backend/app/outline_review_geometry.py),
[the review service](../backend/app/outline_review_service.py),
[tile rendering](../src/utils/outlineReviewTiles.ts) and
[PDF stroke extraction](../src/utils/pdfVectorSegments.ts).

1. Keep auditing every component, including `complete` proposals. Group connected
   face changes and the turns entering and leaving a possible recess. Work in
   local wall directions so the same rule handles rotated and diagonal roofs.
2. For a long or circular group, search in both directions for **distinct existing
   vertices** with reliable unchanged sides outside the edit. A parallel shift
   needs both joining turns inside the editable stretch. Fixing both ends of
   the shortest edge can make that shift impossible. Keep the current outside
   support and ambiguity checks. With no safe pair, expose the reason and defer.
3. Partition the group **before issuing decision IDs**. Assign each disputed
   edge to one decision. Keep the broad group as read-only context. Preserve
   uncovered risks as unresolved. This avoids a child edit conflicting with
   an omitted parent in `_resolve`. A later zoom cannot expand edit permission
   or override a kept or deferred edge. Rank ties by physical geometry.
4. Separate the edit extent from the image crop. Start with a view covering both
   joins. For dense drawings, restrict graph work to the relevant corridor
   before pair enumeration. Preserve short connecting strokes, clipping flags
   and source IDs. Never infer complete coverage from the first 4,000 strokes
   or from a neighbouring tile.
5. For each additional view, target a specific uncertainty. Zoom into a missing
   join, inspect the competing face or include an associated dimension within
   the accepted region. Map an inspected edge or corner back to its owning
   issue. A close-up supplies evidence for that issue without pinning both
   ends of the short edge. Track complete coverage by bounds and source revision
   when combining tiles. Rebuild the owning menu and invalidate superseded
   candidate IDs. Stop on repeated evidence, missing coverage or exhausted budget.

**Exit check.** A synthetic whole-ring warning with reliable local sides yields
an editable section. An entirely unsupported ring stays unresolved. Reversing
winding, rotating the first vertex or wrapping across vertex zero preserves
the physical choices. Report the 251004 and TP17221 limits before and after.

### 7.3 · Generate genuinely different boundary paths

Extend `build_graph`, `_search`, `inferred_routes` and `_inspect`. Keep the
original first. Generate the following alternatives within the same bounded
search. Reuse the existing finite intersections and separately tested
inference rules.

| Alternative | Construction and evidence required |
| --- | --- |
| Continuous side | Follow aligned fragments between the fixed ends. Check each gap separately and inspect both ends of every step that would disappear. |
| Parallel face | Group nearby parallel segments by signed offset and overlap. Follow one face through the run and establish a supported connection at **both** ends. Reject shortcuts across the wall thickness. |
| Real return | Follow transverse connectors onto and back from the offset face. Preserve short segments and concave turns. Include a stepped option when the first pass incorrectly went straight. |
| Joined corner | Split finite strokes at real crossings and T-junctions. Check the incident directions and evidence for turning. A through-crossing alone does not establish a corner. |
| Inferred join | Intersect the local directions of two interrupted sides. Keep extensions separate from drawn edges. Require bounded gaps, unclipped supporting strokes and corroboration for each missing arm. Reject unsupported extrapolation. |

Use the graph for connected ink. For a small break along a straight side,
test raster support over the missing interval or a verified matching witness.
Keep projected points and extension hints out of free point chains. A long
undrawn wall remains unresolved if the available evidence or movement
allowance cannot support it.

The current search favours short paths. Seed the queue with the supported
continuations on each plausible face and preserve their different first
turns. Share the existing 4,096 expansions and 16 raw graph routes across
the search. Do not restart the allowance for each face. If a hard limit
leaves the graph incomplete, request a tighter view or defer. A shortened
list of displayed snap points alone does not invalidate a complete graph.

Deduplicate by the physical path while preserving real turns and source
provenance. Evaluate a bounded mix of path types before filling the menu.
Prefer supported joins, continuous coverage and agreement with the selected
face. Use gap length, conflicting evidence and displacement to break ties,
then a stable coordinate order. Reserve space for distinct valid interpretations
so near-duplicates and rejected previews cannot crowd them out. Retain the
original plus at most three alternatives. Report rejection reasons separately.

Run every candidate and point-chain preview through the same safeguards in
[the splice validator](../backend/app/outline_review_splice.py). Recheck all
selected edits together against the same original. Preserve untouched vertices,
orientation, valid closure, component separation, region containment, the
eight-component and 3–128 vertex limits. Keep v8 displacement checks and both
4% limits on net area change and symmetric difference per changed component
against cleaned `proposed_points`. Report change from fitted geometry separately.
Any combined failure discards the batch.

**Exit check.** Each supported synthetic path type reaches a selectable menu
and survives final validation. Its unsupported counterpart is blocked with a
reason. Tests include overlapping edits, incompatible shared corners, stale
IDs, a missing connector and a dense hatch crossing a genuine step.

### 7.4 · Establish which face the drawing supports

Build the evidence for the original and every alternative in the same source-page
pixel frame. Use ring orientation to identify the roof interior. Follow the
insulation-side face for `inner_parapet`, the supported deck edge for
`roof_deck` and the outside extent for `outer_roof`. Check continuity through
both joins, changes in offset, the ends of short connectors, interruptions
and whether the route switches to an adjacent roof. Treat hatching, leaders,
coping lines and dimension marks as possible sources of confusion.

**Add dimension evidence in two increments.**

1. **Identify what is being measured.** The current `DimensionWitness` type
   accepts an independently identified extension line. The service starts the
   tools without witnesses. First test with labelled synthetic fixtures. Then
   find the dimension line, its end marks and the two extension lines in native
   tile strokes. Trace each extension to the corresponding measured face.
   Require unambiguous, unclipped associations. Exclude annotation strokes
   from routable roof ink. Bind evidence to the component, original side and
   current view after tile validation. Refresh conflict checks without changing
   issued edit permissions. A lone nearby line cannot qualify.
2. **Check the measurement independently.** The editor's
   [paper size and scale calculation](../src/utils/roiDrawing.ts) is a starting
   estimate. Require designer-confirmed calibration for the same page and
   region using a separate known distance, with units and source revision.
   Extract only bounded numeric labels and locations from PDF.js in the
   requested window. Transform text positions through the same viewport as
   the strokes. Compare the distance between the two measured faces along
   the dimension axis with the label at the agreed physical tolerance.
   Never calibrate from the dimension being tested or generate a wall by
   offsetting a printed number. Missing units, mixed scales, ambiguous labels
   or scans without reliable text disable this check. Conflicting credible
   measurements require deferral.

Keep internal diagnostics independent of the public contract. For the new
calibration and dimension payload, propose `outline-review-2` with matching
[Pydantic](../backend/app/outline_review_models.py),
[TypeScript](../src/types/outlineReview.ts) and
[Zod](../src/integrations/roi/outlineReviewContracts.ts) changes. Keep
`outline-1`, existing v1 clients and stored results readable. Validate finite
values, bounds, counts, evidence IDs and fingerprints on the server. Bind
calibration to review identity and invalidate pending comparisons if it changes.
Send only structured measurement evidence alongside the existing images.
Keep extracted free text out of prompts and logs. Update the shared browser
renderer and benchmark renderer together. Reserve reference-file scales and
designer answer annotations for scoring.

**Exit check.** A rotated, calibrated drawing with a matching witness pair
can distinguish two faces. Removing a witness, changing units, moving the
label to another dimension or using a stale calibration prevents that
conclusion. With no calibration, directly supported geometry still works.

### 7.5 · Make the review decision explainable

Update the [review prompt](../backend/app/prompts/outline-review-system-v1.txt),
tool observations, final decision checks and
[Step 3 comparison](../src/components/newbuild/OutlineComparisonPanel.tsx).
Give the reviewer the same labelled and pristine views, plus a short comparison
of both joins, continuous and inferred lengths, changed turns, face agreement,
measurement status, conflicts and evidence IDs. Apply these rules in the
service as well as the prompt.

| Evidence | Required behaviour |
| --- | --- |
| The current route follows the requested face through a genuine return. | Keep it and identify the supporting connectors. |
| A different route follows the specified face through both joins and explains the original deviation. | Allow selection of that validated path with supporting evidence from the latest view. Flag every inferred segment. |
| A change removes a return or switches faces. | Require evidence explaining **each** affected transition. Block the change if real connectors remain unexplained. A higher support score or fewer turns cannot settle it. |
| Both readings remain plausible, the search is incomplete or evidence conflicts. | Request a targeted view if it can resolve the question within budget. Otherwise defer, retain the original stretch and highlight the specific uncertainty. |

Keep the existing compare, discard, explicit replacement and one-step undo
flow. For example, a useful warning reads “The trace changes wall face twice.
The lower join is hidden. Check both highlighted corners before using this outline.”

**Worked case — TP17202 south.** Inspect the full abutment and both short
returns together. Seek fixed corners on the unaffected adjoining sides.
Check where the upper and lower faces actually end. Test a continuous side
only if the two joins can be established. The [reviewed reference](roi-evaluation/outline-manifest.json)
confirms one continuous wall. Registration used a dimension and a validation
layout to interpret the partly undrawn joins.
The reviewer only has the input drawing and authorised context. If these
cannot establish the face, keep the eight-corner proposal and flag both
transitions. Never supply the job ID, validation drawing, expected width or
corner count as an answer.

**Exit check.** Run the synthetic pair twice. With identical ambiguous inputs,
both must defer even when their hidden answers differ. With distinct visible
evidence, the supported false step can be corrected and the genuine return
must survive. A scripted attempt to remove a supported return must fail at
the service boundary, including via a point-chain preview.

### 7.6 · Measure where the improvement came from

Extend [the benchmark](../backend/roi_reference/outline_review_benchmark.py)
and [offline scorer](../backend/roi_reference/outline_review_scoring.py).
Start with the [existing offline commands](roi-evaluation/outline-review-benchmark.md#offline-commands).
Freeze the Phase 6 settings, saved replies and original results. Repeat with
section changes alone, then new route generation, then evidence and decision
checks. Record code, policy, prompt, renderer and fixture versions for each run.

Keep the original scripted follow-up as a control. Add a separate offline
policy that uses the recorded blocking reason to choose a closer view of
the join or competing face. Compare it with the shortest-edge rule at the
same view budget. Report initial-menu and follow-up gains separately. Keep
the fixed policies in the harness and check that B, C and D still receive
identical initial observations and image hashes within each pair.

Have a designer label development stretches as correction required, genuine
return, already correct or uncertain. Mark the intended face, joins, permitted
tolerance and acceptable alternatives. Keep labels separate until scoring.
Match stretches spatially across versions so splitting one issue cannot inflate
the result. Report draft comparisons separately from confirmed findings.

| Measure | Calculation |
| --- | --- |
| Inspection coverage | Confirmed problem stretches covered by a usable view divided by all confirmed problem stretches, including missed audits. |
| Candidate availability | Confirmed problems with a correct selectable path divided by all confirmed problems. Also report the fraction among inspected problems and losses before the menu. |
| Selection and validation | Of problems with a correct option, count correct selections, wrong choices and deferrals. Show which selected fixes survive combined validation and reach the designer. |
| Harm and uncertainty | Count wrong-face recommendations, removed real turns, new missing components, unflagged errors and unnecessary changes to correct sides. Report unresolved cases and justified deferrals separately. |

In a separate offline diagnostic, try each offered candidate in isolation on
a fresh copy through the production decision and validation code. Compare
the resulting stretch with the labelled face, joins and turns **after**
generation. Record individually valid options that fail together. This
measures what was achievable. Keep the Phase 6 “first valid option” script
as a stress test only. Never credit either diagnostic as agent accuracy.

Publish counts and denominators by job, drawing type and policy. Mark empty
denominators as unavailable. Retain F1 at 2 and 5 px, verified physical error,
area overlap, false and lost turns, cost, elapsed time and p95 latency. Include
before-and-after examples of improvements, regressions and unresolved cases.

## Delivery and release checks

1. **Offline engineering.** Deliver 7.1 first, then 7.2–7.3, followed by
   7.4–7.5. Run 7.6 at each checkpoint. Extend the geometry, graph, tool,
   splice, service, API, reference, PDF.js, contract and browser tests in the
   [existing test checklist](Agentic-Roof-Outline-Review-Implementation-Plan.md#7-test-and-rollout-checklist).
   Include timeout, cancellation, retry, restart, stale evidence, disabled
   review and manual fallback. Respect the existing three initial and two
   extra views, eight actions, two review calls and three total paid attempts
   including retries. Preserve all byte, pixel, search and deadline limits.
2. **Proposed threshold before paid evaluation.** Explain every empty menu
   in the 12 replays. Pass all supported and unsupported synthetic pairs with
   zero silent losses of genuine returns. Demonstrate improved correct-path
   availability over Phase 6 on at least one designer-confirmed development
   error, with no new unflagged material errors. If this cannot be shown,
   document the remaining blocker and continue offline. More options alone
   do not justify model spend.
3. **Supervised evaluation.** Obtain explicit authorisation and a call cap
   before any live capture. Freeze agreed cost, p95 and physical tolerances
   before held-out scoring. All ten input hashes matched, but eight jobs
   await approval and two are reference-only. Keep them out of tuning.
   Use the [approval and split rules](roi-evaluation/outline-review-benchmark.md#validation-pack-and-held-out-cases).
   Compare A (v8), B (fixed), C (adaptive) and optional D (equal budget)
   with identical starting evidence per pair. Include failures and fallback work.
4. **Pilot decision.** Keep `ROI_OUTLINE_REVIEW_ENABLED` and
   `VITE_OUTLINE_REVIEW_ENABLED` off until the
   [Phase 6 release gates](roi-evaluation/outline-review-benchmark.md#interpretation-and-pilot-decision)
   pass and a cohort is approved. Retain independent blind confirmation,
   no added missing roofs, silent return losses, unflagged material errors
   or increased rebuilds. The proposed median time savings to correct approval
   remain at least 15% against A and 5% against B, with lower 95% bounds
   above zero by job. If a pilot regresses, disable both switches and
   [return to the original workflow](Automatic-Roof-Outlines.md#optional-review-in-step-3).
