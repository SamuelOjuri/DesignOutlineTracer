# Phase 13 results · 28 December 2026

**Keep v8 as the default and retain explicit editor approval.** No configuration met all
[release targets](v9-performance-plan.md#4-recommended-release-criteria) in any drawing group.
All 72 proposals had valid geometry. Each method matched the entire reference boundary
and all significant turns on just 6 of 24 attempts at 5 px and 3 of 24 at 2 px.

The [validation protocol](phase13-independent-validation.md) used the eight approved input
drawings and their supplied reference files. The two reference-only projects were excluded.
All 48 live generations completed, with **$2.88 estimated spend** against a $9.36 cap.
Reference geometry stayed local.

[Inspect the drawings and overlays](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/comparison.html) ·
[Download the 72 results as CSV](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/outlines.csv) ·
[Full scoring report](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/report.json) ·
[Verification and paired results](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/checks.json)

These links open private, local files in the ignored evaluation directory.
The HTML includes the source drawings. Open it locally in a browser, choose a drawing
group, then switch methods at the same zoom or use **Largest error**.

## Results by drawing group

**A** used production v8. **B** applied enhanced v9 fitting to the exact reply from A.
**C** used the full v9 prompt and enhanced fitting with a fresh generation.
Each drawing contributed three repetitions per method.

IoU measures area overlap. Boundary F1 measures agreement in both directions at
the stated distance. The targets were 100% valid, at least 99% mean IoU, 95% F1
at 5 px, 85% F1 at 2 px, zero unmatched components, at most 25 s median time
and at most $0.08 per valid outline. The plan set no p95 limit.

| Drawing group | Method | Valid | Mean IoU | F1 5 px | F1 2 px | Unmatched | Median | p95 | USD/valid |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Unclassified | A | 12/12 | 97.97% | 76.28% | 53.40% | 0 | 16.4 s | 40.6 s | $0.0435 |
| Unclassified | B | 12/12 | 97.96% | 76.28% | 52.73% | 0 | 16.6 s | 40.7 s | $0.0435 |
| Unclassified | C | 12/12 | 98.24% | 77.78% | 53.96% | 0 | 26.8 s | 41.2 s | $0.0505 |
| Marked | A | 9/9 | 71.42% | 43.80% | 26.81% | 27 | 31.4 s | 134.2 s | $0.0618 |
| Marked | B | 9/9 | 71.42% | 43.80% | 26.81% | 27 | 31.5 s | 134.5 s | $0.0618 |
| Marked | C | 9/9 | 71.34% | 42.31% | 26.55% | 27 | 36.3 s | 47.9 s | $0.0710 |
| Existing scheme | A | 3/3 | 98.92% | 99.45% | 99.13% | 0 | 32.6 s | 35.2 s | $0.0801 |
| Existing scheme | B | 3/3 | 98.92% | 99.45% | 99.13% | 0 | 32.8 s | 35.4 s | $0.0801 |
| Existing scheme | C | 3/3 | 98.91% | 99.63% | 99.13% | 0 | 38.5 s | 42.2 s | $0.1039 |

- **Unclassified, four drawings.** C gained 0.27 percentage points of mean IoU over A.
  All three missed every accuracy threshold. C also exceeded the median time limit.
- **Marked, three drawings.** Every method missed the accuracy, component and median
  time targets. Two drawings account for every unmatched component.
- **Existing scheme, one drawing.** All three met both boundary F1 targets but missed
  the IoU, time and cost targets. A and B cost an estimated $0.080103 each per valid
  outline, just over the limit before rounding.

## What changed on each drawing

Each row gives three-run means. The change is C minus A in percentage points,
calculated before rounding. The last column is the largest sampled boundary gap
across C's three attempts, in source page pixels.

| Region | Group | A IoU | B IoU | C IoU | Change (pp) | C F1 5 px | C F1 2 px | C max gap (px) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 02 | Unclassified | 94.47% | 94.47% | 95.76% | +1.285 | 24.88% | 20.16% | 69.6 |
| 03 | Unclassified | 97.79% | 97.75% | 97.66% | -0.134 | 86.24% | 0.20% | 6.5 |
| 05 | Unclassified | 99.85% | 99.85% | 99.80% | -0.042 | 100.00% | 100.00% | 0.9 |
| 10 | Unclassified | 99.76% | 99.76% | 99.76% | 0.000 | 100.00% | 95.46% | 3.4 |
| 01 | Marked | 24.46% | 24.46% | 24.36% | -0.106 | 34.14% | 19.68% | 1011.4 |
| 06 | Marked | 96.54% | 96.54% | 96.40% | -0.138 | 63.48% | 52.71% | 464.9 |
| 09 | Marked | 93.27% | 93.27% | 93.27% | 0.000 | 29.32% | 7.26% | 10.7 |
| 07 | Existing scheme | 98.92% | 98.92% | 98.91% | -0.002 | 99.63% | 99.13% | 7.5 |

**The main source of error on marked plans was scope.** Each method had 27 unmatched
reference components across 48 component comparisons (16 components × 3 rounds).
A match requires one proposal to exceed 50% IoU with that individual reference
component. A merged outline can therefore cover most of the area and still miss
every component.

- **[Region 01](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/region-01.png)** contributed three misses per method.
  The frozen input guidance included the connecting roof and excluded the central
  pitched area. The supplied exterior excludes the link and encloses the central area.
  This was the largest gap, about 1,012 px. It reflects a difference in requested
  coverage as well as tracing accuracy.
- **[Region 06](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/region-06.png)** contributed the other 24 misses per method.
  The input guidance asked for the outer perimeter and ignored internal divisions.
  All nine outputs merged the roof into one outline. The supplied combined footprint
  has eight components. C still covered much of the same area, with 96.40% mean IoU.
- **[Region 09](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/region-09.png)** returned the same outline in every run.
  All nine were labelled `complete` with zero flagged edges despite 29.32% F1 at 5 px
  and a 10.7 px maximum gap. Check the selected boundary against the reference
  before relying on the service's completion status.

The linked examples show A's first repetition. The full comparison contains all
repetitions and the original input guidance. No scores, regions or references were
changed after inspection. For future validation, specify how to handle links,
pitched areas and separate catchments before selecting regions. Keep this run intact.

## Paired comparisons

**Enhanced fitting alone** reproduced v8 geometry on 23 of 24 comparisons.
The only change was [region 03](private/direct-cad/phase13/trial-d8xymo6h/score-tq4qs1a0/region-03.png), repetition 1.
IoU fell from 97.82% to 97.69% and 2 px F1 from 8.23% to 0.20%.

**Full v9** improved mean IoU on region 02, tied on 09 and 10, and scored lower on
the other five. Across 24 paired repetitions it won six, tied six and lost twelve.
A and C used separate generations, so this comparison includes model variability.

The table shows median changes for C versus A in percentage points, with 95%
intervals from 2,000 bootstrap samples of whole jobs. Each job's value is its
mean paired change over three rounds. The existing scheme has only one job.
The full report includes B versus A and C versus B for every metric.

| Group | IoU | F1 5 px | F1 2 px |
| --- | ---: | ---: | ---: |
| Unclassified | −0.021 [−0.134, +1.285] | +0.005 [0, +5.985] | 0 [−2.676, +4.918] |
| Marked | −0.106 [−0.138, 0] | −1.908 [−2.553, 0] | 0 [−2.740, +1.969] |
| Existing scheme | −0.002 | +0.179 | <0.001 decrease |

## Descriptive totals across eight drawings

These totals weight the eight drawings equally. The separate groups above determine
which targets were met. Each method produced 24 valid outputs. No measured alternatives
were offered.

| Method | Mean IoU | F1 5 px | F1 2 px | Needs review | Median | p95 | USD/valid |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 88.13% | 67.00% | 49.14% | 15/24 | 23.3 s | 59.8 s | $0.0550 |
| B | 88.13% | 67.00% | 48.81% | 15/24 | 23.5 s | 60.1 s | $0.0550 |
| C | 88.24% | 67.21% | 49.33% | 13/24 | 32.2 s | 42.5 s | $0.0649 |

Missing and excess areas are means per attempt. Lost and extra significant turns
are totals. Each warning column gives the fraction of mismatching edges near a
warning followed by the fraction of matching edges near one, using a 16 px corridor.
These counts measure proximity only.

| Method | Missing px² | Excess px² | Lost / extra 5 px | Lost / extra 2 px | Warning 5 px, mismatch · match | Warning 2 px, mismatch · match |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 200,938 | 47,961 | 379 / 256 | 432 / 309 | 199/476 · 39/139 | 208/499 · 30/116 |
| B | 201,030 | 47,954 | 381 / 258 | 432 / 309 | 201/476 · 43/139 | 212/499 · 32/116 |
| C | 197,660 | 48,961 | 375 / 265 | 433 / 323 | 219/476 · 48/139 | 231/497 · 36/118 |

## Run and verification

- The frozen run `trial-d8xymo6h` used Gemini 4 Neon with low thinking. All 48
  generations finished normally in 24 randomized pairs. There were no extra B calls.
  B uses A's provider time plus B's local processing time and shares A's token cost.
- A used an estimated $1.319142 and C $1.556436. The total counts A once.
  At the [Google Gemini rates](https://ai.google.dev/gemini-api/docs/pricing#gemini-4-neon)
  used for the run, 170,796 input tokens at $3 per million and 157,546 output
  tokens including thinking at $15 per million give $2.875578. Billing may differ.
- The scorer verified the completed capture and frozen references. Offline checks
  reproduced IoU, missing and excess areas and worst sampled distances for all 72
  outputs. Browser checks verified each source image hash, every displayed polygon
  and accuracy score, and eight largest-error jumps without external requests.
- All tolerances are in source pixels. No independent physical calibration was supplied.
  The small drawing groups limit generalisation. These scores cannot establish
  editing time, warning necessity or production readiness. Production settings are unchanged.
