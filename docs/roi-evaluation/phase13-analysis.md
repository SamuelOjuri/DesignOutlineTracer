# Phase 13 in plain English

[Validation results](phase13-results.md) · [Interactive drawing comparison](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/comparison.html) · [All 72 attempts](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/outlines.csv)

**Keep v8 as the default and keep the approval step.** Full v9 took about nine
seconds longer on a typical attempt and cost about one cent more. It improved
average area overlap by 0.11 percentage points. It did not increase the number
of drawings that cleared the accuracy targets.

The most useful finding is where the work goes wrong. On some drawings the
system traced a different part of the roof from the one the reference described.
On others it found the right roof, but placed long stretches of the perimeter
a few pixels away from the intended line. Those problems call for different fixes.

## What the test tells us

The test covered eight drawings, repeated three times with each method. v8 and
full v9 each generated 24 answers. The third method applied the new fitting
process to the same 24 v8 answers. That comparison isolates what happens when
the software adjusts the points returned by the model. It also explains why
48 paid generations produced 72 scored outlines.

All 72 results formed valid shapes. To check whether they traced the intended
roof, the scorer compared each one against the supplied reference file.

| Question | How to read the result |
| --- | --- |
| Did it cover the right area? | Area overlap, or IoU, compares the area shared by the two outlines with the total area covered by either. It penalises both missing and extra roof area. |
| Did it trace the right line? | Boundary F1 checks how closely the proposed perimeter follows the reference and how much of the reference it follows. The 2-pixel test is stricter than the 5-pixel test. |
| Did it preserve separate sections? | Each reference section needs a separate outline with more than 50% overlap by IoU. One large outline can cover almost all the area and still fail this check. |
| Did it preserve every corner? | A full match requires the entire sampled perimeter to be within tolerance and significant turns to match in position and direction. Moving a corner can count as both a missed turn and an extra one. |

Distances are pixels on the source page. A 5-pixel discrepancy can represent
different physical distances on different drawings. These results cannot support
a claim about accuracy in millimetres.

## How often did it get the outline right?

For each method, the same two drawings, **05 and 10**, supplied all six
attempts that met the three numerical accuracy targets together. Those targets
were 99% area overlap, 95% boundary F1 at 5 pixels and 85% at 2 pixels.
Both drawings also preserved all reference sections.

| Check applied to each attempt | v8 | v8 with new fitting | Full v9 |
| --- | ---: | ---: | ---: |
| Valid shape | 24/24 | 24/24 | 24/24 |
| Meets the area target | 6/24 | 6/24 | 6/24 |
| Meets both boundary targets | 9/24 | 9/24 | 9/24 |
| Meets area and both boundary targets | 6/24 | 6/24 | 6/24 |
| Entire perimeter and corners match at 5 pixels | 6/24 | 6/24 | 6/24 |
| Entire perimeter and corners match at 2 pixels | 3/24 | 3/24 | 3/24 |

These counts help interpret the group averages. The formal release decision
uses the three drawing groups separately. No method met every target in any
group. The three repeats test consistency on the same drawing. They do not
give us 24 independent projects or an estimate of the percentage of future
jobs that could be approved unchanged.

## What happened on the individual drawings

The examples below use full v9 unless stated otherwise. Area percentages are
three-run averages. The linked images show v8's first attempt for orientation.
In the interactive comparison, select the same drawing and switch methods
without changing the zoom.

### Two drawings explain every unmatched section

**[01 · Which roof belongs in the outline?](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/region-01.png)**
The guidance asked for the connecting roof and excluded the central pitched area.
The reference excluded the link and enclosed the central area. Full v9 left out
about 73% of the reference area, and v8 did much the same. This explains the
roughly 24% overlap. Adjusting individual corners will do little while the
requested coverage and the reference disagree.

**[06 · One outline or eight?](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/region-06.png)**
The guidance asked for the outer perimeter and said to ignore internal divisions.
All nine proposals returned one outline. The supplied footprint contains eight
separate sections. On average, full v9 covered 99.65% of their area and added
an area equivalent to 3.37% of the reference outside it. That gives 96.40%
overlap, but none of the eight sections matched separately. Over three repeats
this accounts for 24 of the 27 unmatched sections per method. Region 01 accounts
for the other three.

**Would the conclusion change without these two drawings?** As a diagnostic,
the table below gives every remaining drawing equal weight. The official scores
retain all eight.

| Drawings included | v8 area overlap | Full v9 area overlap | Full v9 F1 at 5 pixels | Full v9 F1 at 2 pixels |
| --- | ---: | ---: | ---: | ---: |
| All eight | 88.13% | 88.24% | 67.21% | 49.33% |
| Six others, setting aside 01 and 06 | 97.34% | 97.53% | 73.34% | 53.70% |
| Target | 99% | 99% | 95% | 85% |

The two scope differences explain much of the low area score. A substantial
boundary accuracy problem remains on the other drawings.

### Three drawings show why line placement matters

**02 · The only drawing where full v9 improved average overlap.**
Overlap rose from 94.47% to 95.76%. The amount of reference area left out
fell from 5.30% to 3.99%. The 5-pixel boundary score still averaged just
24.88%, with a maximum gap of almost 70 pixels. The clearest gain was in the
first repetition. The other two scored about 19% each on the 5-pixel test.

**[03 · Correct rectangles, displaced edges.](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/region-03.png)**
Both methods identified two roofs. In full v9's first attempt the sides of
the two rectangles were roughly 3.5 to 6.5 pixels from their corresponding
reference lines. The shapes look close when viewed at page scale. Average area
overlap was 97.66%, but the boundary score fell from 86.24% at 5 pixels to
0.20% at 2 pixels. A small displacement repeated along a long wall can affect
almost the entire boundary while changing very little of the total area.

**[09 · Consistent output with no warning.](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/region-09.png)**
All nine attempts returned the same outline and all were marked `complete`.
No edges were flagged. The shape covered most of the target but added an area
equivalent to 6.82% of the reference outside it. The boundary scores were 29.32%
at 5 pixels and 7.26% at 2 pixels. Asking for another attempt did not fix this
drawing. Check which edge of the marked band the software follows.

### Three drawings show what worked

**05 · Best result.** Every method matched the entire boundary and the
significant corners at 2 pixels in all three attempts. Full v9's largest
sampled gap was less than one pixel.

**10 · Strong geometry, longer waits with v9.** Every method returned the
same shape with 99.76% area overlap and 100% boundary agreement at 5 pixels.
The median wait went from 16.3 seconds with v8 to 33.7 seconds with full v9.

**07 · Close on most of the perimeter, with small local differences.**
Full v9's 5-pixel boundary score averaged 99.63%. Its second attempt followed
the entire sampled perimeter within 5 pixels, but four reference turns still
had no matching corner. The system asked for review on that attempt. It
marked the other two attempts complete even though their largest gaps were
7.45 pixels, compared with 4.32 pixels for the reviewed attempt. This one
existing scheme is encouraging for boundary placement, but it cannot establish
how other existing schemes will perform.

## What the new version actually changed

- **New fitting alone** produced exactly the same geometry as v8 in 23 of
  24 comparisons. In the single changed case, region 03's first attempt,
  the 2-pixel score fell from 8.23% to 0.20%. The test found no improvement
  in geometric accuracy from changing the fitting step alone.
- **Full v9** had higher average overlap on one drawing, lower on five and
  identical on two. The improvement on 02 outweighed several small drops.
  The result depends heavily on which drawings are included. The uncertainty
  ranges for both multi-drawing groups include no improvement. The fresh
  generations also introduce variation from one attempt to another.
- **Speed and cost** favour v8 for a typical attempt. The median wait increased
  from 23.3 to 32.2 seconds, about 38%. Estimated cost per valid result rose
  from 5.5 to 6.5 US cents, about 18%. Full v9 had fewer very long waits in
  this run. The two slowest v8 attempts, 134.2 and 59.8 seconds, were both
  on region 01. It would take more drawings to establish a reliable advantage
  on slow requests.
- **Review status** changed from 15 requests for review with v8 to 13 with
  full v9. Both changes came from region 07. At 5 pixels, warnings were near
  219 of 476 mismatching reference edges with full v9, up from 199 with v8.
  They were also near 48 of 139 matching edges, up from 39. Proximity alone
  cannot tell us whether the warning helped. The test measured no editing time.

The [earlier development trial](v9-performance-plan.md#what-improved) used
three known jobs. One terrace accounted for most of the observed boundary
improvement. The new pack includes different roof types and scope conventions.
The earlier gain did not carry across this pack. Comparing the absolute scores
between the two packs cannot tell us whether the software got worse.

## Recommended order of work

1. **Define the roof before tracing it.** Use 01 and 06 to clarify how the
   application should handle connecting roofs, pitched areas and separate
   sections. Decide the intended output from the drawing and task instructions
   before running a new test. Keep the supplied references separate and
   preserve these original scores.
2. **Check the selected edge.** Use 02, 03 and 09 to compare the model's
   initial points with the final fitted lines. This can show whether the
   wrong edge was selected at the outset or whether fitting moved an
   otherwise accurate line. The current scores alone cannot distinguish those causes.
3. **Keep approval explicit.** Use 09 to test whether an uncertain edge can
   pass through without a warning. Use 07 to check local corners even when
   almost the entire perimeter agrees. Preserve 05 and 10 as checks that
   future changes keep the successful outlines intact.
4. **Measure progress on separate drawings.** Use these eight to diagnose
   changes. Once they inform development, reserve fresh drawing and reference
   pairs for the next independent comparison. Track how many more drawings
   meet the accuracy targets and whether response times remain acceptable.

## Calculation notes

The additional checks use the saved attempts and supplied exterior polygons.
For each attempt, missing and extra areas are divided by the area of the
corresponding reference. Coverage is 100% minus the missing percentage.
The six-drawing calculation leaves out 01 and 06 for all methods and all three
rounds. It is an explanation of the original results, with no changes to the
official scoring or release criteria. No additional model calls were made.
