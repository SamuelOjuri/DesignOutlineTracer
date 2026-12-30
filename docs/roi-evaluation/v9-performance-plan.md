# Automatic roof outlines · v9 assessment and validation plan

**[28 December 2026 · Phase 13 results](phase13-results.md)** · All three methods
missed release targets on the eight independent drawings. Enhanced fitting
reproduced v8 geometry on 23 of 24 paired attempts. Keep v8 as the default.

**27 December 2026 · Original development assessment**

**Keep v8 as the default.** Take the v8 prompt with v9 fitting into the next
offline trial. Keep full v9 as a comparator because it improved North. Check
whether each proposed wall matches the supplied reference while retaining
genuine returns. The [commercial objective](../Direct-CAD-Agent-v2.md#5-proposed-performance-targets)
is less elapsed time from requesting an outline to a correct, approved
insulation perimeter. The December run measured only part of that time.

[Live comparison](private/direct-cad/live-2qtcvdy6/comparison.html) ·
[Benchmark and targets](production-v9.md) ·
[Drafts](private/direct-cad/live-2qtcvdy6/drafts.zip) ·
[Configuration](../Automatic-Roof-Outlines.md#single-pass-v9-candidate)

## What improved

The 18 December run covered four accepted regions on **three known jobs**.
Each region had three attempts per method under the inner parapet convention.
All 24 returned valid polygons. A complete match also requires full sampled
boundary coverage and all significant turns at the stated tolerance.

| Measure | Live v8 | Saved v8 replies with v9 fitting | Live full v9 | Provisional target |
|---|---:|---:|---:|---:|
| Mean area overlap (IoU) | 98.34% | 98.69% | 98.90% | ≥99% |
| Mean boundary F1 at 5 px | 92.26% | 96.42% | 97.07% | ≥95% |
| Mean boundary F1 at 2 px | 69.02% | 87.78% | 88.96% | ≥85% |
| Complete at 5 px | 0/12 | 3/12 | 6/12 | Track separately |
| Complete at 2 px | 0/12 | 3/12 | 3/12 | Track separately |
| Mean share of perimeter flagged | 39.31% | 27.69% | 39.12% | Diagnostic |
| Median processing time | 18.45 s | Offline only | 20.08 s | ≤25 s |
| Estimated cost per valid outline | $0.0399 | Offline only | $0.0512 | ≤$0.08 |

**The terrace accounted for 86.5% of the 5 px gain and 94.1% of the 2 px
gain.** Excluding it, the average improvement fell from 4.81 to 0.87 percentage
points at 5 px and from 19.94 to 1.57 points at 2 px. This is a sensitivity
check on the same jobs. The terrace remains part of the primary score.

I replayed the saved replies through both fitters. Changing only the fitter
moved all three v8 terrace outlines and no other v8 geometry. On the 12 full
v9 replies the points were identical with either fitter. On South, v9 fitting
changed the status from `complete` to `needs_review` with both sets of replies.
The [same-reply control](private/direct-cad/offline-rrw6rydn/v9.md) therefore
captures most of the measured gain at the original model input. Full v9 cost
28.3% more than live v8. Its three extra 5 px matches over the replay were
all North. Separate
generations leave uncertainty about how often that benefit would recur.

Keep the one-generation design. The [earlier multi-turn trial](direct-cad-phase8.md)
delivered 10/12 valid outlines at a median 41.66 s and $0.1785 per valid
outline. A second model call has yet to demonstrate enough benefit to
justify making it routine.

## Where review is failing

Every full v9 draft needed review. The [existing metric](../../backend/roi_reference/direct_cad/metrics.py)
counts any flagged edge crossing a section's 16 px corridor. That covered all
six 5 px mismatches **and all 18 correct sections**. It cannot establish that
the designer saw the actual fault or that every warning was unnecessary.

I also measured how much of each proposed perimeter was flagged, and how much
of the proposed line outside the reference tolerance lay on a flagged edge.
The second measure excludes missing reference segments and turn-only errors.
Keep those as separate checks.

| Full v9 region | Perimeter flagged | Out-of-tolerance proposed length on flagged edges at 2 px | What a designer encounters |
|---|---:|---:|---|
| 251004 Terrace | 90.47% | No excursion | All three match at 2 px. Five of six edges are orange. |
| TP17202 North | 16.27% | 0% | Only the top edge is flagged. The 42.59 px stretch outside tolerance is lower down the abutment. |
| TP17202 South | 7.38% | 73.91% | Both recesses remain. V9 highlights two edges on each attempt. |
| TP17221 | 42.36% | 46.17% | Warnings cover much of the hip error but miss the offset east face and return leg. |

On the terrace the two v9 configurations produced corresponding corners
within 0.01 px of each other. The saved v8 replies with v9 fitting flagged
40.47% of the perimeter. **Recheck uncertainty on the final geometry** whether
or not a line moved. Retain unresolved construction conflicts and record the
reason at each join. A good geometric match alone cannot clear a warning.
The [refinement step](../../backend/app/outline_v9.py) updates edge evidence
after a qualifying move. Compare its decisions with an independent pass over
the final ring, including near-identical points, different starting corners
and unchanged proposals. Keep the coordinates fixed for this experiment.

## First experiment · offer a measured South alternative

The [signed Development target](development-outline-review.md#boundary-decisions-and-input-evidence)
has a straight, slightly skewed abutment. Both apparent recesses are false
returns for this job. The plan alone leaves their meaning ambiguous.
[Current v9 fitting](../../backend/app/outline_v9.py) deliberately skips
realignment on a dimension conflict and preserves the number of vertices.
It cannot turn this eight-corner proposal into the signed four-corner shape.

I ran the existing [measured corner construction](../../backend/roi_reference/direct_cad/benchmark.py)
against the **bounded evidence already sent by the editor**. Only South
produced an alternative. The 1569 and 3136 labels identified four witnessed
faces. Intersecting those lines reproduced the [earlier offline construction](direct-cad-protocol.md#tp17202-measured-junctions)
with **99.16% IoU, 100% F1 at both tolerances, four matched turns and 1.53 px
maximum sampled error**. It passed the [ring checks](../../backend/app/outline_verification.py)
against all six cleaned South proposals. The largest change in scope was
2.24% and the largest displacement was 6.82 px against limits of 4% and 10 px.
The lower join still requires 33.15 px of projected line. The labels lack units.

**Why designer confirmation matters.** I tested the same construction on a
synthetic roof with a genuine 4 × 24 px recess and continuous vector evidence
on all six edges. The rectangle passed the same ring checks and scored 99.04%
IoU, 100% F1 at 5 px and 94.25% at 2 px. It erased two real turns at 5 px.
This tests a possible shortcut. Current v9 does not apply that shortcut.

If a designer chose the measured alternative on all three full v9 South runs,
keeping everything else fixed, mean IoU would reach **99.23%** and complete
matches would reach **9/12 at 5 px and 6/12 at 2 px**. This is a what-if
calculation from one repeated construction. It gives no estimate of selection
accuracy, time saved or performance on new jobs.

## Recommended work in order

1. **Make warnings actionable.** Keep the published corridor metric for
   comparison. Add the affected span, join, evidence source and reason to
   each warning. Separate conflicting faces, inferred continuation and
   fine positioning. Check the final overlay against the recorded edges.
   Require a local warning at North's lower join and each unresolved South
   join. Report warning proximity separately from geometry scores.
2. **Compare two complete South proposals offline.** Show the original by
   default, both joins, the highlighted inferred length and added or removed
   scope at the same zoom. Ask whether the insulation continues through both
   recesses at board level. Require two independent, consistent spans, four
   distinct faces and bounded intersections to construct the alternative.
   Preserve the original on contradiction or missing evidence. A projected
   join always requires review, even if the dimension check reports no issue.
   Keep selection explicit, undoable and subject to all existing geometry checks.
   Count proposed, selected and independently confirmed corrections separately.
3. **Treat North and TP17221 separately.** North needs 91.47 px of projection
   against a 48 px limit. Surface that limitation and test a continuous,
   slightly skewed face only with independent evidence at the far join.
   On TP17221 preserve the 12-turn layout and both returns. Compare the rounded
   hip, existing wall and adjoining faces together under [B06 and B07](../Insulation-Boundary-Interpretation.md#b06--rounded-corners-and-angled-intersections).
   The worst local error rose from 7.95 to 8.89 px. The two flanking strokes
   still diverged from the registered sides by over 5 px when I checked all
   8,080 saved segments. Raising the 2,000-segment cap alone is unlikely to
   resolve the face choice. Record competing faces and why the fitter rejected
   each join. Check registration and tie-in detail before
   squaring any join. Preserve real skew and defer unresolved cases.
4. **Run the offline regression suite before fresh generation.** Replay both
   December v8 batches and the full v9 replies. Include paired examples of
   true and false recesses, skew, curves, split lines, missing or conflicting
   dimensions, rotation, reversed winding, scans, clipped regions and multiple
   components. Require all terrace matches at both tolerances, no new lost
   components or genuine returns, no silent South misses, and no regressions
   on accepted geometry. Test [the service and editor](../Automatic-Roof-Outlines.md#verification-and-remaining-evaluation)
   for one generation, cache separation, cancellation, stale results, explicit
   use, undo and unchanged v8 behaviour. Report the original and chosen
   geometries separately. A warning or an available alternative earns no
   credit as a correction.

## Independent validation and release decision

- **Use the supplied reference files.** The [Phase 13 runner](phase13-independent-validation.md)
  pairs the eight approved input drawings with their registered reference
  exteriors. Exclude the two reference-only projects. Keep marked plans,
  existing schemes and unclassified plans separate. Keep all revisions of
  a project together. Select regions and guidance from the input drawings
  alone. Freeze the references separately from the generation inputs.
- **Compare fairly.** After separate authorisation for new calls, rotate live
  v8 and full v9 in randomised blocks, with three repetitions per region.
  Fit each fresh v8 reply both ways. This needs six generations per region
  before any separate service checks. Freeze the model, settings, limits
  and analysis in advance. Include every failure and deferral.
- **Score automatically.** Verify the completed capture, then compare the
  proposed outlines with the supplied page-pixel exteriors. Use the assembled
  footprint where available and otherwise use the separate roof exteriors.
  Report IoU, missing and excess scope, component losses, significant turns,
  boundary F1 at 2 and 5 px, sampled error, processing time and estimated cost.
  Keep measured alternatives separate from the original score. Report
  per-job changes, worst cases and 95% intervals resampling whole jobs.
- **Interpret the results.** Apply the reference benchmark targets below.
  Include physical errors only with independent calibration. A warning
  near a reference edge measures proximity only. Keep v8 as the default
  and retain explicit approval in the editor. If a pilot reveals an unflagged
  material error or a silently removed genuine return, roll back the frontend
  first.

## Verification record

The capture index and embedded HTML data checked out. All 24 geometry
scores reproduced. All 24 closed DXF polylines and 192 vertices agreed with
their JSON sidecars to within 0.00000001 px after reversing the vertical
axis. The drafts are uncalibrated. This replay used no new provider calls.

The [local diagnostic](private/direct-cad/v9_assessment.py) reproduces the
warning analysis, measured construction, ring checks and synthetic return.
Run it from the repository root with the existing private captures.

```powershell
backend/roi_reference/.venv/Scripts/python.exe -B docs/roi-evaluation/private/direct-cad/v9_assessment.py
```




##################################################



## Recommendation

**Keep v8 as the production default and develop the next iteration using the v8 prompt with v9 geometric fitting.** Retain full v9 as a comparison candidate.

V9 demonstrates a meaningful improvement in accuracy. The remaining challenge is achieving consistently correct outlines across different roof types while reducing designer intervention.

I've completed a [detailed performance assessment and validation plan](./docs/roi-evaluation/v9-performance-plan.md), including additional offline experiments.

## 1. Performance assessment

| Metric | v8 | v9 | Target | Assessment |
|---|---:|---:|---:|---|
| Valid outlines | 100% | 100% | 100% | ✅ Pass |
| Mean IoU | 98.34% | 98.90% | ≥99% | 🟠 Close |
| Boundary F1 at 5 px | 92.26% | 97.07% | ≥95% | ✅ Pass |
| Boundary F1 at 2 px | 69.02% | 88.96% | ≥85% | ✅ Pass |
| Mean boundary error | 1.59 px | 0.74 px | — | ✅ Improved |
| Complete outlines at 5 px | 0/12 | 6/12 | — | 🟠 Further work |
| Complete outlines at 2 px | 0/12 | 3/12 | — | 🔴 Further work |
| Median processing time | 18.45 s | 20.08 s | ≤25 s | ✅ Pass |
| Estimated cost per outline | $0.0399 | $0.0512 | ≤$0.08 | ✅ Pass |
| Correct sections near warnings | 100% | 100% | ≤25% | 🔴 Fail |

*The warning measure is a proximity-based proxy. It cannot establish which warnings are unnecessary.*

### Three important findings

- **Performance gains are concentrated.** The 251004 Terrace accounts for 86.5% of the improvement at 5 px and 94.1% at 2 px.
- **The geometric fitter delivers most of the improvement.** Applying v9 fitting to existing v8 responses achieved 96.42% F1 at 5 px and 87.78% at 2 px without further AI generation.
- **Warning accuracy requires significant improvement.** V9 marked every outline for review, including geometrically excellent results.

## 2. Outstanding problems by roof

| Roof | Current v9 performance | Recommended improvement |
|---|---|---|
| **251004 Terrace** | 100% F1 at both tolerances | Preserve geometry and reduce unnecessary warnings. |
| **TP17202 South** | 93.35% at 5 px | Introduce a dimension-supported alternative that resolves false recesses. |
| **TP17202 North** | 100% at 5 px, 91.40% at 2 px | Improve continuous wall interpretation and preserve genuine skew. |
| **TP17221** | 94.94% at 5 px, 73.35% at 2 px | Improve hip intersections, existing-wall interpretation and precise face selection. |

### A promising breakthrough on TP17202 South

I tested the earlier dimension-based construction method using only the evidence already captured by the v9 editor.

| South measurement | Current v9 | Offline alternative |
|---|---:|---:|
| IoU | 97.82% | **99.16%** |
| F1 at 5 px | 93.35% | **100%** |
| F1 at 2 px | 91.10% | **100%** |
| Maximum boundary error | 6.52 px | **1.53 px** |
| Vertices | 8 | **4** |

The alternative passed the existing geometric area and displacement checks against all six saved South proposals.

If this alternative were selected successfully on all three v9 South attempts, the overall development results would become:

| Metric | Current v9 | Potential result |
|---|---:|---:|
| Mean IoU | 98.90% | **99.23%** |
| F1 at 5 px | 97.07% | **98.74%** |
| F1 at 2 px | 88.96% | **91.19%** |
| Complete outlines at 5 px | 6/12 | **9/12** |
| Complete outlines at 2 px | 3/12 | **6/12** |

These projections apply only to the original development drawings. No measured
alternative was offered in the [independent run](phase13-results.md).

**An important safeguard emerged during testing.** I constructed a synthetic roof containing a genuine recess. The same dimension-based simplification incorrectly removed it while still achieving 99.04% IoU and 100% F1 at 5 px.

This demonstrates why geometric accuracy alone cannot establish correct insulation scope.

## 3. Recommended development roadmap

### Phase 10 — Improve geometric interpretation

**Priority: Highest**

1. Introduce dimension-supported alternative outlines for disputed abutments.
2. Assess complete wall runs and both adjoining corners together.
3. Distinguish genuine structural returns from changes in wall thickness and interrupted linework.
4. Improve hip and existing-wall junction reconstruction.
5. Retain the original proposal whenever construction evidence remains ambiguous.

Continue using a single AI generation. The previous multi-turn CAD experiment was considerably slower, more expensive and less reliable.

### Phase 11 — Improve warning intelligence

The current warning system needs greater precision.

My additional analysis found that v9 highlighted **90.47% of the correctly traced terrace perimeter**. Conversely, on North, none of the proposed boundary length outside the 2 px tolerance was directly highlighted.

I recommend:

- Reassessing uncertainty after final geometric fitting.
- Highlighting the precise disputed section or corner.
- Separating construction ambiguity from minor positioning discrepancies.
- Providing a specific explanation and suggested designer action for each issue.
- Retaining warnings whenever genuine construction intent remains unresolved.

### Phase 12 — Automated regression testing

Build a repeatable offline test suite covering:

- All existing Development drawings and saved model responses.
- Genuine versus false recesses.
- Parallel parapet faces and wall thickness transitions.
- Skewed, rotated and diagonal roofs.
- Rounded corners and genuine curves.
- Conflicting, missing and incomplete dimensions.
- Multiple roof components and raster-only drawings.

Require preservation of the successful terrace geometry, genuine returns and existing safety checks.

### Phase 13 — Independent validation

The [28 December 2026 validation](phase13-results.md) extended the original
three-project benchmark to eight independent drawings. All 72 outputs were
scored against the supplied references. No method met every release target
in any drawing group. Keep v8 as the default.

Use the eight approved drawing and reference pairs in the ten-project validation pack. Exclude the two reference-only projects.

Compare three configurations:

| Configuration | Purpose |
|---|---|
| A — Production v8 | Baseline |
| B — v8 prompt with enhanced v9 fitting | Cost-efficient candidate |
| C — Full v9 prompt with enhanced fitting | Accuracy candidate |

Use three repetitions per eligible region with identical source conditions.
[Score each configuration offline](phase13-independent-validation.md)
against the registered exteriors in the provided reference files.

## 4. Recommended release criteria

Phase 13 evaluates the following measurable targets.

| Acceptance criterion | Recommended target |
|---|---:|
| Valid outlines | 100% |
| Mean IoU | ≥99% |
| Boundary F1 at 5 px | ≥95% |
| Boundary F1 at 2 px | ≥85% |
| Missing reference components | Zero observed |
| Median processing time | ≤25 seconds |
| Estimated cost per valid outline | ≤$0.08 |

Report lost and extra turns, warning proximity and p95 processing time
separately. Apply physical accuracy limits only on independently calibrated
drawings. Reference geometry alone cannot establish editing effort, warning
necessity or readiness for production.

The wider product goals remain zero unflagged material errors, zero silent
losses of genuine returns, no increase in rebuilds and faster completion.
These outcomes are outside the automated benchmark. A matching outline
does not by itself authorise deployment.

## 5. Deliverables and verification

- [Detailed assessment and implementation roadmap](./docs/roi-evaluation/v9-performance-plan.md)
- [Reproducible offline diagnostic script](./docs/roi-evaluation/private/direct-cad/v9_assessment.py)
- [Original interactive comparison](./docs/roi-evaluation/private/direct-cad/live-2qtcvdy6/comparison.html)

I independently reproduced all 24 geometry scores and verified all 24 exported DXFs, including their 192 vertices, against the saved results.

The original offline verification used no paid calls. The separate
[Phase 13 run](phase13-results.md) used 48 paid generations. Production
code and configuration were unchanged by both evaluations.

**My recommendation is to prioritise the dimension-supported South alternative and warning localisation next.** They offer the clearest opportunity to improve practical performance using the evidence already available within the application.
