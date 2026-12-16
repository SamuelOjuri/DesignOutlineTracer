# Why the Phase 7 menus offered no correction

**Step 2 complete · 16 December 2026 · Development only**

**None of the eight alternatives that reached validation repaired a confirmed
error.** This includes the path hidden by the display limit. Relaxing the
rejection rules or asking a reviewer to choose differently would have
recovered zero corrections on these replies.

The best lead is **TP17202 south, run 3**. Extending the long wall to meet
both adjoining sides produces four corners and passes the whole-roof geometry
check. It matches the reviewed stretch at both tolerances. The drawing still
leaves the top join and the lower part of the wall unsupported, and the
existing steps have real ink. The experiment therefore stays outside the
menu. [Step 3](real-world-correction.md) subsequently demonstrated a
supported correction on the 251004 terrace using a separate archived reply.

## Where the searches stopped

The [reviewed exteriors](development-outline-review.md) cover four regions
on three jobs. Each region has three saved replies. At PDF.js scale 2,
**5 px** is the primary comparison and **2 px** the stricter check. These
are source-pixel evaluation choices. No physical tolerance was approved.

| Region | Misses at 5 px | Misses at 2 px | Initial views | First obstruction |
| --- | ---: | ---: | ---: | --- |
| 251004 terrace | 4/9 | 7/9 | 9 | All 9 lack stable anchors |
| TP17221 | 3/9 | 6/9 | 9 | 4 unsupported extensions, 2 competing boundaries, 3 original paths only |
| TP17202 north | 2/3 | 3/3 | 3 | 3 unsupported extensions, including one search with a separate displacement rejection |
| TP17202 south | 3/3 | 3/3 | 3 | 3 unsupported gaps |
| **All** | **12/24** | **19/24** | **24** | **0 correct selectable alternatives at either tolerance** |

The denominators count eight stretches across three replies, including the
genuine west return. Different review policies saw the same initial evidence.
Count those views once. B, C, D and T each had 24 initial views and skipped
nine lower-ranked issues on 251004. C added 12 views, D added 18 and T added
12. This accounts for all **138** inspections in the [Phase 7 replay](outline-review-benchmark.md#phase-7-replay-results).

- **Coverage and anchors.** Every mismatching stretch was covered by a
  usable view. In 7 of 12 misses at 5 px and 13 of 19 at 2 px, at least one
  fitted vertex lay outside tolerance of the entire confirmed exterior and
  no stable inspected span could move it. This affects 251004 and TP17221.
- **Graph connectivity.** Four initial graphs had zero anchors touching a
  stroke, nine had one and eleven had both. In five of those eleven, the
  two anchors belonged to different connected components. Only six searches
  produced paths. Of 11 raw paths, three reproduced the west return and
  eight differed from the original.
- **Vector retrieval.** All initial tile sets reported complete vectors.
  All 24 rebuilt graphs matched the recorded construction statistics and
  finished within their limits. All 18 dense views hit the 128-point display
  cap. The search had access to the larger underlying graph. No follow-up
  supplied a new stroke ID, changed a shared stroke or changed the graph,
  paths, losses or rejection reasons. This rules out a recorded truncation
  failure here. It cannot establish that PDF.js captures every drawing mark.
- **Dimensions.** None of the 24 initial searches had a verified measurement.
  The TP17202 tiles contained zero numeric labels even at high detail.
  The page has width and depth marks without explicit local units and a scale
  bar outside the review regions. The [nominal scales](development-outline-review.md#scale-and-tolerances)
  provide context only. No independent calibration accompanied these replies.
  A known roof width alone cannot distinguish a real return from adjacent ink.

### Every alternative that reached validation

The diagnostic inserts each path into a fresh copy of the fitted roof,
rechecks the entire ring and compares both joins, face coverage and ordered
turns against the confirmed stretches. The seven displayed rejections agree
with their saved isolated trials. The eighth has no isolated trial and was
also checked by inserting it into the full ring.

| Region and reply | Alternatives | What failed | Effect if the rejection were ignored |
| --- | ---: | --- | --- |
| TP17221 east, run 2 | 4 | 3 invalid rings, including the hidden one, and 1 competing boundary | Three paths double back at the join. The valid polygon adds a short jog. |
| TP17221 east, run 3 | 3 | 2 invalid rings and 1 competing boundary | The same backtracking and extra turn recur. Neither valid jog across runs 2 and 3 resolves the 2 px offset. |
| TP17202 north, run 3 | 1 | Displacement limit | Restores the upper notch, adds two significant turns and loses a 5 px match. |

**No correct path was lost to ranking or validation in this set.** The
experiments below test ideas that the menus never contained. Their matches
do not count towards availability.

## Fixed corners and competing faces

**251004.** All six sides carried risks in each run. Only the inside leg at
x = 1371.12 passed the edge reliability test. The [section partitioner](../../backend/app/outline_review_geometry.py)
prevents a single remaining side from anchoring an edit around an otherwise
disputed ring. Three views per run covered the highest-ranked issues, with
220–2,665 native strokes per view. None had both ends attached. The maximum
movement to the exact six-corner reference was 5.54–8.12 px, well inside
the 60 px same-count allowance. Changing that allowance would leave the
anchor problem intact. Establish the two flanking wall lines independently
for each local edit. Preserve the large L and defer the 5.52 px gully
simplification where the source leaves design intent unresolved.

**TP17221.** The hip search ends at the upper existing-wall join. This
fixed point is 5.11–5.12 px from the nearest approved exterior and has
no incident graph edge in any run. Moving just the hip cannot repair
the stretch. The east search in run 1 also lacks one attachment. In runs
2 and 3 it follows competing lines through a tiny vertical link near
x = 2233.44. The southern anchor stays 2.71 px from the approved exterior.
The west return is already correct in all three replies at both tolerances.
Keep it as a control and preserve the genuine existing-wall step.

**Wider spans.** In a separate test the diagnostic pooled complete initial
windows and moved one endpoint at a time to the next reliable outside edge,
leaving the ring open. It excluded unstable spans. Of 20 trials, 14 finished
and returned eight changed paths with zero repairs. On TP17221, moving
past the disputed hip join connected the anchors in all three runs but hit
the route limit. Extending the east search back across the hip hit the
expansion limit three times. Those **six trials are inconclusive**. A shorter
search around the shared join with independently supported ends is a better
next test than widening the entire wall again.

## TP17202 full-wall experiment

The [offline probe](../../backend/roi_reference/outline_review_failures.py)
uses only fitted geometry and the recorded drawing to form each hypothesis.
For a path with at least six vertices and opposing, nearly parallel flanks,
it extends each near-perpendicular leg spanning at least one third of the
anchor separation to meet both flanks. It retains the two outside anchors.
This deliberately exploratory rule is separate from production routing.
Only after construction does the scorer compare with the approved paths.

| Projected leg | Runs | Matches at 5 px / 2 px | Movement from cleaned proposal, px | Missing vector length on wall, px |
| --- | --- | ---: | --- | ---: |
| South long middle leg | 1, 2, 3 | 3 / 3 | 6.139, 6.138, 5.912 | 33.15 |
| North upper leg | 1, 2 | 2 / 2 | 9.012, 9.013 | 91.47 |
| North lower leg | 1, 2 | 2 / 0 | 13.453, 13.255 | 86.14–86.15 |

These are **seven hypotheses for five mismatches**. All seven match at
5 px, five match at 2 px and all seven fail the independent boundary check
with `unsupported_join`. The 5 px tolerance accepts both competing north
interpretations. The tighter check distinguishes them.

### South, No. 17

Both left anchors are usable. The finite graph stops 0.128 px short of
the lower corner of the stepped outline. Healing that break reproduces
the same shape and the menu records `duplicate_path`. The existing
continuous-side rule tests the line **between the two short inset legs**.
The intervening 138.27 px has no aligned vector coverage, far beyond the
6 px inference budget. This explains `unsupported_gap`.

The **long middle leg** instead intersects the top and bottom at
(651.31, 909.93) and (649.01, 1087.46). The confirmed points are
(651.27, 909.93) and (650.55, 1087.47). The top stroke ends at x = 641.28.
Three short links in the existing stepped path are drawn. Removing them
requires a reason to treat that ink as unrelated to the insulation line.

| Part of projected path | Missing aligned vector length | High-detail contrast on the missing interval |
| --- | ---: | ---: |
| Top join | 10.03 px | 0.0% |
| Wall down to bottom join | 33.15 px | 0.8% |
| Bottom side | 3.89 px | 6.7% |

C and D expanded the 122 × 204 view to 916 × 1536. Both returned the
same 48 native strokes. The targeted 1536 × 1251 upper view returned
20 of them and also gave 0% at the top gap. The high-detail check maps
each complete missing interval into the saved tile and samples contrast
using the application's raster function. Its sampling width is in tile
pixels. This check is diagnostic. The service uses the scale-2 source for
geometry, where the whole bottom side passes raster support. A side-wide
pass does not prove continuity across an individual gap.

The [splice check](../../backend/app/outline_review_splice.py) measures
movement from the cleaned proposal, including earlier fitting. A change
in vertex count allows 6 px here. Only run 3 passes for this projection.
The exact four-corner reference would require 6.46–6.61 px in all three
runs, even though its area difference stays below 4%. Relaxing movement
alone cannot resolve the missing evidence or the drawn connectors.

### North, No. 19

Runs 1 and 2 have disconnected anchors. The lower corner falls 0.533 px
short of a finite intersection and the incident leg lacks 3.18 or 5.91 px
of coverage. Extending the upper leg preserves the slight skew closely
enough at 2 px. Extending the lower leg also passes at 5 px. Both would
remove a drawn connector and require more than 6 px of movement. In the
887 × 1536 views, contrast along the missing wall intervals is at most
9.4%. Run 3 already passes at 5 px. At 2 px its fixed lower corner is
4.25 px from the corresponding turn even though it lies near the bottom
edge. Moving the end beyond that corner leaves the graph disconnected.

## Decision for Step 3

Test the south run 3 hypothesis first. Require independent evidence for
both joins, the missing wall segment and the meaning of the drawn steps.
A calibrated dimension can constrain location if its extensions identify
the relevant face. If the input still leaves the face ambiguous, retain
the original and ask the designer to resolve that section. Repeat the
genuine-return and north regression checks before counting any improvement.
Keep the geometry limits, paid evaluation gate and pilot switches unchanged.
No held-out data, provider calls or live timing results enter this analysis.

## Reproduce offline

Use the [reference environment](README.md#setup-and-offline-commands) with
the two private Step 1 label files. The original Phase 7 capture
(`4c917d207c81`) and the Step 1 replay (`9bd171915e54`) yielded identical
summaries at each tolerance. They reuse the same replies.

```powershell
$python = ".\backend\roi_reference\.venv\Scripts\python.exe"
$private = "docs/roi-evaluation/private"
foreach ($folder in @("20261215-scripted-fyibeyil", "20261216-scripted-mrwbntl1")) {
  foreach ($px in @(5, 2)) {
    & $python -m backend.roi_reference outline-review-diagnose --run "$private/outline-review/$folder" --stretches "$private/step-1/stretches-${px}px.json"
  }
}
```

The command verifies the frozen run, reviewed development references, label
paths, page and tile hashes and initial graph statistics. It requires an
isolated scripted evidence replay with complete local vectors. Each call
writes a fresh private `diagnosis.json` under the run. The local working
copies for the current replay are [5 px](private/step-2/diagnosis-5px.json)
and [2 px](private/step-2/diagnosis-2px.json). The files include full rings,
zero-based fitted indices, per-view losses, gap intervals, zoom measurements
and separate experimental results. Keep them out of version control.
