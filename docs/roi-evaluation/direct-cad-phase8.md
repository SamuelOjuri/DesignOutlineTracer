# Direct CAD v2 · Phase 8 live benchmark

**18 December 2026 · Development only · Keep production v8 in place.**

The complete agent returned 10 valid outlines from 12 attempts. v8 returned 12. Two North
construction failures account for much of the difference, but even on the ten pairs with
two valid drafts, the agent trailed v8 at the primary 5 px tolerance. Its clearest gain
was consistent selection of the ASHP head and east parapet on 251004 Terrace.

[Interactive comparison](private/direct-cad/live-6wqjfopi/comparison.html) ·
[Section results](private/direct-cad/live-6wqjfopi/phase8.md) ·
[Scored data](private/direct-cad/live-6wqjfopi/report.json) ·
[22 editable drafts](private/direct-cad/live-6wqjfopi/drafts.zip) ·
[Protocol and offline commands](direct-cad-protocol.md#phase-8-controlled-live-benchmark)

The links to private files work locally. The DXFs use source pixels and need calibration
and design approval. No production configuration or reference geometry changed.

## Results for all 12 pairs

Each of four signed Development regions received three independent attempts per method.
Both used Gemini 4 Neon with low thinking on the same source and accepted region. The v8
arm used production fitting without the service cache. The direct agent started each
attempt with a blank sketch. Scoring opened the signed answers after all 24 results
were frozen. Failures count as zero IoU and boundary F1 and retain their time and cost.

| Measure | A · v8 | F · Direct CAD v2 | Provisional target |
|---|---:|---:|---:|
| Valid outlines | 12/12 | 10/12 | 12/12 |
| Mean IoU | 98.37% | 82.30% | ≥99% |
| Mean boundary F1 at 5 px | 92.75% | 75.24% | ≥95% |
| Mean boundary F1 at 2 px | 69.41% | 66.71% | ≥85% |
| Outlines matching all boundary samples and turns at 5 px | 0/12 | 0/12 | — |
| Matched sections at 5 px / 2 px | 9/24 · 3/24 | 12/24 · 9/24 | — |
| Median processing time | 15.14 s | 41.66 s | ≤25 s |
| Estimated cost per attempt | $0.0395 | $0.1487 | ≤$0.08 |
| Total estimated cost divided by valid outlines | $0.0395 | $0.1785 | — |

At 5 px the direct agent won three pairs, tied one and lost eight. The mean change
was −17.50 percentage points and the median was −0.68 points. Grouping North and South
as one job, mean 5 px F1 fell on all three jobs. At 2 px the agent won seven pairs,
tied one and lost four. Its mean change was −2.70 points and the median was +1.41 points.

**Effect of failed construction.** On the ten pairs where both arms returned a valid
outline, v8 and the direct agent respectively averaged 98.48% and 98.76% IoU, 91.76%
and 90.29% F1 at 5 px, and 65.80% and 80.05% F1 at 2 px. This subset helps locate the
losses. Excluding two failures from one method makes it unsuitable for the main comparison.

## Mandatory cases

| Region | 5 px F1, A → F | 2 px F1, A → F | Valid F drafts |
|---|---:|---:|---:|
| 251004 Terrace | 84.85% → 80.21% | 31.11% → 80.09% | 3/3 |
| TP17221 | 95.09% → 94.16% | 68.04% → 64.89% | 3/3 |
| TP17202 North | 97.71% → 32.50% | 87.38% → 29.25% | 1/3 |
| TP17202 South | 93.35% → 94.10% | 91.10% → 92.60% | 3/3 |

**TP17202 North.** All three ordered perimeters requested a corner between faces 1048
and 1046. Their directions differ by only 2.82°. The [wall index](../../backend/roi_reference/direct_cad/walls.py)
excludes such shallow changes from ordinary corner joins. On confirmation,
[attempt 1](private/direct-cad/live-6wqjfopi/tp17202-north-1-direct/result.json)
and [attempt 3](private/direct-cad/live-6wqjfopi/tp17202-north-3-direct/result.json)
tried to intersect the same numbered raw strokes. Stroke 1047 connects them. The
intersection of their axes lies 58.46 px beyond stroke 1046, so the finite snap failed
with `intersection_outside_segments`. These requests differ from Phase 7's 91.47 px
projection to the bottom wall. [Attempt 2](private/direct-cad/live-6wqjfopi/tp17202-north-2-direct/result.json)
placed two points manually. It closed but retained a top step and a bend in the abutment.
Neither method matched the signed abutment in any attempt.

**TP17202 South.** The [first](private/direct-cad/live-6wqjfopi/tp17202-south-1-direct/result.json)
and [second](private/direct-cad/live-6wqjfopi/tp17202-south-2-direct/result.json) drafts
removed the upper false recess. The [third](private/direct-cad/live-6wqjfopi/tp17202-south-3-direct/result.json)
kept both. All three retained the lower recess despite the available 33.15 px measured
continuation. The model treated that return as genuine each time. Independent B03 and
B08 checks raised the lower step for designer review on all three. The two explicit model
doubts concerned the upper corner. v8 retained both recesses and marked all three complete.

**TP17221.** Both methods preserved the west return at both tolerances. Neither
matched the hip-to-existing-wall section at either tolerance. All three direct
confirmations edited the hip or eaves. The [first](private/direct-cad/live-6wqjfopi/tp17221-roof-1-direct/result.json)
used a short chord, and the other two still displaced the junction. All three matched
the east-to-south return at 5 px and missed at 2 px. The east face sat 2.81 px west of
the registration and the return leg 2.71 px east. Each attempt recorded a precision
check but left no final designer warning there.

**251004 Terrace and the ASHP correction.** The direct agent produced one distinct
[six-vertex shape](private/direct-cad/live-6wqjfopi/251004-terrace-1-direct/result.json)
across three runs. It matched the ASHP head and both adjacent joins, the east face
and the green roof base each time at both tolerances. v8 missed the ASHP head on
all three. The complete correction remains unresolved. All three direct drafts
followed the pier line at y = 1719.44 across the openings, 5.52 px below the
registered gully-to-reentrant line. The agent and automatic checks both flagged it.

## Designer warnings

All ten delivered direct drafts required review. There were 21 flagged edges, ten with
explicit model doubts. Eight confirmed sections per repetition give 24 observations per
tolerance. Two North observations have no draft. The following breakdown isolates the
22 sections with a delivered perimeter.

| Direct CAD v2 | 5 px | 2 px |
|---|---:|---:|
| Mismatches with a nearby final warning | 10/10 | 10/13 |
| Mismatches with a precision check only | 0/10 | 3/13 |
| Matches with a nearby final warning | 3/12 (25%) | 3/9 (33.3%) |
| Matches with an explicit model doubt nearby | 2/12 | 2/9 |

The 5 px rate meets the provisional 25% ceiling exactly. All three flagged matches
were TP17221 west returns. One had an automatic warning only, one a model doubt only
and one both. The 16 px corridor can count a warning about an adjoining edge. A designer
has yet to determine whether those warnings were unnecessary or whether missed pixel
discrepancies are material. The zero unflagged material errors target remains unverified.

## Cost and reproducibility

| Recorded usage | A · v8 | F · Direct CAD v2 |
|---|---:|---:|
| Token checks / generations | 12 / 12 | 24 / 24 |
| Input tokens | 39,021 | 248,128 |
| Output tokens including thinking | 23,765 | 69,365 |
| Thinking tokens included above | 21,085 | 62,048 |
| Summed token-check time / generation time | 2.16 s / 190.70 s | 4.24 s / 501.45 s |
| Estimated spend | $0.473538 | $1.784859 |

All 36 generations finished with `STOP`. The direct agent used two turns every time,
including both failed constructions. No optional third request, retry or timeout occurred.
The run took 263.29 s including 13.29 s of setup with three concurrent slots. The direct
agent took longer in every pair. Its median time was 2.75 times v8's, and its cost per
attempt was 3.77 times v8's.

The budget reserved $7.01568 for 36 slots out of 48 allowed. At the configured
[standard rates](https://aistudio.google.com/docs/pricing#gemini-4-neon), the recorded
usage gives **$2.258397** under the $10 ceiling, before any discounts or tax. Actual
invoiced charges were unavailable.

The [protocol](private/direct-cad/live-6wqjfopi/protocol.json) and
[completion index](private/direct-cad/live-6wqjfopi/complete.json) passed verification.
[Offline replay](private/direct-cad/replay-nq8aid7h/complete.json) reproduced all 24
outcomes with zero differences. The local HTML test checked 120 combinations including
historical views. An independent DXF reader confirmed all 22 closed polylines and 181
vertices against the saved drafts within 0.00000001 px.

**Next investigation.** Reproduce North's shallow join and failed recovery offline,
then test how the agent handles the South dimension conflict and the TP17221 precision
check. Preserve the terrace gains while evaluating the remaining offset. These three
known jobs do not establish reliability on unseen drawings or justify a designer pilot.
