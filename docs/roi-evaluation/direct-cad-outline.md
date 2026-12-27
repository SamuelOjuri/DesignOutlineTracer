# Direct CAD roof outline experiment

**16 December 2026 · Development only · Keep v8 as the default. Defer the designer pilot.**

A single Gemini agent traced an editable perimeter from a blank canvas on **12 of 12 attempts**.
It recovered the ASHP head and adjoining joins twice, without a starting outline or a menu of paths.
It repeated both false TP17202 south steps every time. Against fresh v8 proposals, mean boundary F1
rose **4.07 percentage points at 2 px** and fell **2.46 points at 5 px**, the primary tolerance.
The median wait was 2.80 times as long and estimated model spend was 4.23 times as high.
These drawings establish technical feasibility. They leave the business case unresolved.

[Open the interactive comparison](private/direct-cad/live-ygbvgza5/comparison.html) ·
[Inspect the per-attempt scores](private/direct-cad/live-ygbvgza5/report.json) ·
[Download the editable drafts](private/direct-cad/live-ygbvgza5/drafts.zip) ·
[Read the protocol and rerun commands](direct-cad-protocol.md)

The drawings, responses and interactive reports stay in the ignored private directory on this machine.
Open the HTML locally. Select a roof, proposal, run and tolerance. **Plan only** hides every overlay.
**Whole sheet** locates the region. Click a named section, corner detail or flagged edge to zoom.
The overlay uses green for the signed-off perimeter, blue for the selected proposal and dashed
purple for its comparator. Magenta is missing scope, cyan is excess, red is outside tolerance and
amber marks a designer check. The DXFs are **unitless drafts** with one unit per source pixel.
They require scale calibration and design confirmation before downstream use.

## Fresh live comparison

Four signed-off exteriors on three Development PDFs, three fresh repetitions per exterior and
method. Both arms used Gemini 4 Neon at low thinking, the same accepted regions, inner parapet,
empty guidance, scale-2 PDF.js source, 8,192 output tokens per call and no retries.
The [capture protocol](private/direct-cad/live-ygbvgza5/protocol.json) records the drawing hashes,
configuration, prompt and source fingerprints. The [completion index](private/direct-cad/live-ygbvgza5/complete.json)
covers all 24 attempts. The direct process received no v8 result, reference or case-specific advice.

The table gives unweighted means over the 12 attempts per method unless marked otherwise.
Every attempt counts. Distance is sampled at approximately one source pixel in both directions.
A turn match also needs compatible headings and convexity. The [benchmark definitions](outline-benchmark.md#metrics)
and [reviewed Development geometry](development-outline-review.md) apply throughout.

| Fresh result | v8 | Direct CAD |
| --- | ---: | ---: |
| Valid closed proposals | 12/12 | 12/12 |
| Failures / timeouts / missing components | 0 / 0 / 0 | 0 / 0 / 0 |
| IoU | 98.32% | 98.59% |
| Boundary F1 at 5 px | 88.58% | 86.11% |
| Boundary F1 at 2 px | 72.27% | 76.34% |
| Mean boundary distance | 1.63 px | 1.38 px |
| Mean of sampled maxima / worst sample | 7.72 / 10.88 px | 6.49 / 8.89 px |
| Missing insulation | 2,222 px² | 3,670 px² |
| Excess insulation | 5,406 px² | 3,010 px² |
| Matched / extra / missed turns at 5 px, totals | 52 / 44 / 26 | 53 / 42 / 25 |
| Matched / extra / missed turns at 2 px, totals | 27 / 69 / 51 | 35 / 60 / 43 |
| All samples and all significant turns within 5 px | 1/12 | 3/12 |
| All samples and all significant turns within 2 px | 0/12 | 0/12 |
| Confirmed stretches matched at 5 px / 2 px | 9/24 / 4/24 | 13/24 / 7/24 |

More total length fell outside 5 px on some proposals even as other portions moved closer than
2 px. Direct CAD reduced average excess by 2,396 px² while increasing missing area by
1,447 px², using unrounded values. The nominal drawing scales have no independently verified
physical calibration in this cohort. All physical metrics are null. Pixel area means combine
different sheet scales and cannot establish material quantities.

**Repeatability matters.** At 5 px, direct CAD won four pairings, lost five and tied three.
At 2 px it won six, lost three and tied three. The paired median change was zero at 5 px and
+1.34 points at 2 px. Average within each job first, counting both TP17202 regions together,
and the median job changes are −0.65 and +1.37 points. Three jobs provide little evidence of
generalisation. Repeats on a PDF are independent requests on the same drawing.

| Region | F1 at 5 px, v8 → direct | F1 at 2 px, v8 → direct | Pairwise F1 at 2 px, v8 → direct | Median seconds, v8 → direct |
| --- | ---: | ---: | ---: | ---: |
| 251004 terrace | 68.34 → 56.84% | 39.23 → 56.61% | 63.53 → 53.01% | 25.13 → 48.02 |
| TP17221 | 94.91 → 94.26% | 70.76 → 66.90% | 100 → 98.93% | 18.03 → 69.13 |
| TP17202 north | 97.71 → 100% | 87.99 → 90.73% | 100 → 100% | 14.18 → 32.34 |
| TP17202 south | 93.35 → 93.35% | 91.10 → 91.10% | 100 → 100% | 10.12 → 40.89 |

Pairwise F1 compares the three within-method pairs of repetitions for each region.
A repeatable wrong wall can score 100%. The [scored JSON](private/direct-cad/live-ygbvgza5/report.json)
includes each individual result, disagreement geometry, timing, usage and grouped differences.

## Which interpretation changed

**251004 terrace.** [Run 1](private/direct-cad/live-ygbvgza5/251004-terrace-1-direct/result.json)
and [run 3](private/direct-cad/live-ygbvgza5/251004-terrace-3-direct/result.json) independently
found the signed-off ASHP head, east upstand and green roof base. Both joins on the head
matched at both tolerances. This recovers the region of the [November scripted correction](real-world-correction.md)
without receiving its anchors. Fresh v8 matched the head in one run at 5 px and none at 2 px.
Both successful direct traces still followed the gully-side stroke **5.52 px** below the simplified
reference along a long wall. [Run 2](private/direct-cad/live-ygbvgza5/251004-terrace-2-direct/result.json)
selected a parallel face roughly 5.5–5.8 px out and added a corner step. Its F1 at 5 px was
**10.09%**, against 80.21% for each of the other two direct attempts. The three v8 scores
were 79.38%, 25.64% and 100%. This sensitivity to parallel lines drives the reversal between
tolerances. The higher average 2 px score masks a serious failure.

**TP17221.** Both arms kept the genuine west return in all three repetitions at both tolerances.
Both matched the east and south returns three times at 5 px and never at 2 px. Neither arm
matched the hip-to-existing-wall stretch. The [direct drawing operations](private/direct-cad/live-ygbvgza5/tp17221-roof-1-direct/result.json)
show an extra short chord at the rounded hip. Each direct attempt stored 13 vertices against
12 signed-off vertices. Following the visible curve and skew did not resolve the intended
squared join. Direct CAD added six unmatched turns across the three repetitions at 5 px.

**TP17202 north.** The three direct attempts converged on the same six stored vertices.
The four significant corners and the abutment passed every 5 px check. The lower end
was displaced by about 4.23 px. The shallow bends fall below the 5° turn threshold.
None of the three direct paths matched the intended straight abutment at 2 px.
[Run 1](private/direct-cad/live-ygbvgza5/tp17202-north-1-direct/result.json) removed two vertices
and moved another after inspecting the closed perimeter. Fresh v8 kept seven vertices and
missed the abutment at both tolerances in every repetition.

**TP17202 south.** Both methods gave eight vertices instead of four on all three attempts.
v8 marked them complete. The [second direct attempt](private/direct-cad/live-ygbvgza5/tp17202-south-2-direct/result.json)
described both returns as structural and submitted no uncertainty. The other two questioned
only the upper obstruction. No direct attempt explicitly questioned the lower step. The
geometric warning on short connectors prevented an unqualified final result in all three.
Two south runs used only the initial high-resolution region and native lines, with no
additional detail requests. The run that requested two details made the same error.

## Warnings and designer work

All 12 direct proposals went to designer confirmation. Across 101 stored vertices, the agent
explicitly marked 23 edges uncertain. Including the geometric checks, 56 distinct proposed
edges carried a warning. v8 marked 31 edges ambiguous or unsupported in the fresh results.
A local warning is associated with a confirmed stretch if any flagged edge overlaps its 16 px
corridor. An adjoining join can trigger this rule. The result measures proximity and cannot
tell whether the explanation correctly identifies the problem.

| Direct warnings | At 5 px | At 2 px |
| --- | ---: | ---: |
| Mismatched stretches with an explicit model warning nearby | 10/11 | 13/17 |
| Matched stretches with an explicit model warning nearby | 6/13 | 3/7 |
| Mismatches flagged after geometric checks | 11/11 | 17/17 |
| Matches flagged after geometric checks | 13/13 | 7/7 |

The checks covered **every** labelled stretch. They give the designer little help prioritising.
The direct agent has no positive certification action. At 5 px, one mismatched stretch had
no explicit model warning nearby, and zero passed through without a final warning. The south
example shows why counting nearby warnings can overstate semantic understanding.

Unmatched corners, missed stretches, stored vertex counts and warnings are editing proxies.
An offset corner can count as both missing and extra. One edit might fix several measurements.
No designer timed these drafts, counted corrections or reconstructions, decided whether a complete
redraw was necessary, or confirmed CAD suitability. A valid DXF says only that the path can be
opened and edited. The results cannot establish designer productivity or commercial viability.

## Operating cost and latency

| Fresh work, all attempts | v8 | Direct CAD |
| --- | ---: | ---: |
| Generations / input token checks | 12 / 12 | 39 / 39 |
| Input tokens | 39,021 | 322,343 |
| Output tokens including thinking | 24,114 | 70,446 |
| Thinking tokens included above | 21,404 | 55,318 |
| Tool commands / detail requests included | 0 / 0 | 171 / 28 |
| Sum of attempt times | 201.78 s | 579.84 s |
| Median / nearest-rank p95 | 16.56 / 27.76 s | 46.36 / 80.88 s |
| Estimated USD total / per outline | $0.479 / $0.040 | $2.024 / $0.169 |

All 51 generations finished with `STOP`. No retries, fallbacks, invalid finals, abandoned attempts
or timeouts occurred. Two non-intersecting finite snaps were refused during the south traces.
Both recovered in the same execution. Every direct attempt took longer. The median paired
increase was 28.47 s. The p95 is the slowest observation with 12 attempts. Measured time includes
token preflights, network, rendering of detail and geometry, excludes queue wait before each
attempt, shared source preparation, scoring, editor transport and human work. With three concurrent
slots, wall time was 306.20 s including 10.67 s of source preparation.

The run used **51 of 60 authorised generations** and 51 of 60 token checks. Applying
[Google's standard Neon rates](https://ai.google.dev/gemini-api/docs/pricing#gemini-4-neon)
of $3 per million input and $15 per million output tokens including thinking gives **$2.502492**
against the $12 ceiling. The largest response used 5,230 output tokens. The peak prompt was
13,784 tokens. The estimate uses full rates and excludes any cache discounts or tax.
There is no reconciled billing receipt.

### Which tools helped

The agent used 12 starts, 93 adds, 12 closes, nine moves, two removals, three measurements,
28 inspections and 12 finishes. The 114 placement commands include the two rejected snaps.
The 112 successful placements used 59 endpoints, 24 finite intersections, nine extended
intersections and 20 direct points. No insert, undo or nearest-line snap was used. A smaller
visible command set could keep the common operations and expose the rest on demand.

The first closed overlay was available after two calls on every attempt. The agent changed
four of those sketches. Mean F1 moved from 74.82% to 76.34% at 2 px and from 85.92% to 86.11%
at 5 px. TP17221 run 1 went from 58.48% to 73.19% at 2 px. The remaining 15 calls after
initial closure account for about $0.62, including decisions and deferrals. These are
retrospective checkpoints in the same traces. Stopping early would omit warnings and could
change earlier choices. A smaller toolset or shorter policy needs its own controlled test.

## Separate controls and history

| Evidence | Executions | IoU | F1 at 5 px | F1 at 2 px | Median / p95 seconds |
| --- | ---: | ---: | ---: | ---: | ---: |
| Prior live v8 | 12 | 98.41% | 89.98% | 72.70% | 17.24 / 24.91 |
| Prior live fixed review | 12 | 98.40% | 89.98% | 72.09% | 31.42 / 41.93 |
| Prior live adaptive review | 12 | 98.41% | 89.98% | 72.70% | 39.36 / 57.73 |
| Offline v8 using prior replies | 12 | 98.41% | 89.98% | 72.70% | 0.29 / 0.56 |
| Offline stroke-only control | 12 | 8.67% | 15.98% | 15.30% | 0.27 / 0.88 |
| Offline v8 using new replies | 12 | 98.32% | 88.58% | 72.27% | 0.29 / 0.62 |
| Offline direct using new replies | 12 | 98.59% | 86.11% | 76.34% | 0.38 / 0.88 |

The [prior live reviewers](supervised-live-outline-review.md) shared the earlier v8 pass.
Their fallback and rejection outcomes remain in their scores. The two live studies used
different first-pass draws, output limits and execution paths. Only the fresh A/B comparison
is controlled here. The [offline control](private/direct-cad/offline-ned9vy16/report.json)
reproduced the 12 prior v8 rings exactly. Its deterministic drawing-only exercise picked a
partial enclosed face on the terrace and abstained on the other three regions. All 12 missed
the majority-IoU component test. It exercises failure accounting and has no model judgement.
The [new reply replay](private/direct-cad/replay-9tx0461s/complete.json) reproduced all 24
proposals and recorded no differences. Offline timings exclude inference. No offline capture
or score added a paid call.

## Recommendation

Keep this experiment outside the editor. Before any supervised pilot, test whether a
dimension-backed comparison of opposing faces can resolve both south joins without
erasing the TP17221 west return. Require explicit local reasons on both ends of a disputed
face. Compare the longer wall context against the nearest local stroke on the terrace.
Reduce blanket warnings by checking whether the competing line actually spans the disputed
joins. Evaluate a conditional final turn against the same geometry and warning measures.

Agree physical calibration, acceptable wait and cost, and a blinded measure of time to an
independently approved outline before making a commercial decision. Reserve unseen projects
for a separately authorised evaluation. No production setting, workflow or stored project changed.
