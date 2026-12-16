# Development outline sign-off and replay

**16 December 2026 · Step 1 complete for four exteriors.** Sam, Design Architect,
reviewed these four Development outlines on **15 December 2026**. The project
owner confirmed the sign-off, including the TP17202 straight abutments, the
TP17221 revision A junction and the 251004 gully simplification. The
[outline manifest](outline-manifest.json) records the reviewer, role, date,
source and reference SHA-256, sample, roof and full-precision perimeter.

This sign-off covers the insulation exteriors under `inner_parapet`. The
original multi-feature bundles still say `pending`. They predate this
confirmation and remain unchanged. It does not approve outlets, penetrations,
net areas, the general policy, TP17256, a construction tolerance or a pilot.
The unseen validation drawings were excluded from this work.

## What changed

Each exterior comes from `roofs[].exterior.page_px` in
`docs/validation/Development`. The input PDF, preview and reference sheet
hashes matched for all three drawings. The 251004 sheet was in the private
historical review cache. The PDF.js 4.10.38 render was **scale 2, rotation 0°**
for all four regions. Coordinates start at the top left, with x right and y
down. Vertices below use one-based manifest order and implicit closure.
Only the exterior counts, once per selected roof.

| Region | Development sample and roof | Page, px | Corners | Decision |
| --- | --- | --- | ---: | --- |
| 251004 terrace | `251004_WD03_C7` R1 | 4768 × 3368 | 6 | Retain the full L, ASHP and green roof. All coordinates agree with the earlier draft. |
| TP17221 | `TP17221_25.01_A` R1 | 4768 × 3368 | 12 | Use the registered green perimeter. All twelve positions come from revision A. |
| TP17202 north, No. 19 | `TP17202_25.01_A` R1 | 2382 × 1684 | 4 | Keep the straight wall between V2 and V3. The four positions agree with the draft. |
| TP17202 south, No. 17 | `TP17202_25.01_A` R2 | 2382 × 1684 | 4 | Keep the straight wall between V2 and V3. The four positions agree with the draft. |

**TP17221 is the only reference change.** The old mask put the hip at
x = 1470.50 px. Revision A puts it at x = 1487.45218992 px. The largest
corner displacement is 17.04 px at V2. Registration used one translation and
the five rooflight centres at a fixed scale, with a 1.05 px RMS residual.
The joins use the full coordinate precision in the manifest.

## Boundary decisions and input evidence

The confirmed paths fix the expected insulation line. The evidence assessments
and error counts below are offline analysis of the input PDFs and saved first
passes. They describe what the source reveals independently of the answer.
The sign-off does not imply the reviewer can deduce every join from the input.

| Stretch | Confirmed face, joins and returns | What the original drawing establishes | Misses at 5 px / 2 px, each out of 3 |
| --- | --- | --- | ---: |
| TP17202 south · V2–V3 | (651.27, 909.93) to (650.55, 1087.47). Both apparent steps are false insulation returns. | The marked 1569 × 3136 dimensions support the extent. Neighbouring linework obstructs the upper and lower joins. The input alone leaves the continuous wall ambiguous. | 3 / 3 |
| TP17202 north · V2–V3 | (650.38, 559.53) to (649.66, 737.07). No recess. Preserve the slight skew. | The marks give 1494 × 3136. The drawn face changes direction and the bottom join is incomplete. Two runs step in at the top. The third misses only the tighter check. | 2 / 3 |
| 251004 · V1–V2 | ASHP head from x = 1371.12 to 1656 at y = 1241.84. Keep the full east upstand at x = 1656. | Adjoining strokes support closure. The inner balustrade and competing parallel lines cannot independently settle insulation scope. | 1 / 2 |
| 251004 · V3–V4 | Green roof base from x = 1656 to 385.92 at y = 2448.08. No inset at the planting. | The west upstand continues below the paving. The selected face includes the planted strip. Outer parallel lines displace the base and corners in the first passes. | 2 / 3 |
| 251004 · V5–V6 | From x = 385.92 to 1371.12 at y = 1713.92. Keep the large return at V6. | The left wall starts at y = 1719.44. The 5.52 px detail near x = 452.64 is real ink. Simplifying it across the gully requires design intent. | 1 / 2 |
| TP17221 · V2–V5 | (1487.45, 2086.32) via V3 and V4 to (2230.49, 1771.68). One angular hip corner and a genuine wall step. | A rounded hip and sloping existing wall support the broad shape. They leave the exact squared joins uncertain. The first passes follow the skew. | 3 / 3 |
| TP17221 · V6–V9 | (3243.53, 1771.68) via V7 and V8 to (1786.25, 2619.12). Preserve the east and south returns. | Drawn connectors establish the turn sequence. The small offsets from registration matter at 2 px. Inlet boxes do not create insulation recesses. | 0 / 3 |
| TP17221 · V10–V1 | (1114.49, 2619.12) via V11 and V12 to (816.41, 2086.32). Genuine west return. | The connected faces support this step. All three first passes preserve it at both tolerances. | 0 / 0 |

TP17202 widths and depths are in millimetres on the corresponding validation
layout. Both numbers are also visible on each input region, without an
explicit unit beside the red labels. The red dashed boxes identify scope.
The scale bar is outside both review regions. A known answer or nominal scale
cannot substitute for independent calibration or supply missing face evidence.

## Scale and tolerances

**5 px** is the main development comparison and **2 px** is the stricter
check. Both measure the same scale-2 perimeter. The benchmark samples the
boundary every pixel and checks turns separately. A larger tolerance accepts
more displacement. It cannot establish that the traced side is correct.

| Drawing | Scale evidence | Nominal mm/px | 5 px | 2 px |
| --- | --- | ---: | ---: | ---: |
| 251004 | 1:50 at A1. The 5 m bar spans 567.12 px. | 8.8194 | 44.10 mm | 17.64 mm |
| TP17221 | 1:50 at A1. The 21,400 mm width and 5,096 mm right edge measure 21,405.85 and 5,092.70 mm on the registered outline. | 8.8194 | 44.10 mm | 17.64 mm |
| TP17202, both | Input at nominal 1:100. The 10 m bar spans 566.88 px. The 1:50 validation sheet has a different placement and scale. | 17.6389 | 88.19 mm | 35.28 mm |

The equivalents use 25.4 × scale denominator / 144. No document supplies an
agreed construction tolerance. The 40 mm value in the held-out guide is an
example. Physical scoring fields stay null and no reference scale enters the
reviewer. The tighter check is particularly useful on TP17202, where 5 px
covers twice the real distance of 5 px on the other jobs.

## Same replies, reviewed exteriors

The frozen Phase 6 run, the published Phase 7 evidence run and the current
code scored identically against these exteriors. The 12 first passes are
three saved replies per region across three jobs. All 12 originals matched
between versions. B, C, D and T retained A throughout the current replay.
The means below weight each run equally. Turns are totals across runs.

| Region | F1 at 5 px | F1 at 2 px | IoU | Extra / missed turns at 5 px | Extra / missed at 2 px |
| --- | ---: | ---: | ---: | ---: | ---: |
| 251004 terrace | 86.49% | 46.30% | 98.83% | 6 / 6 | 11 / 11 |
| TP17221 | 93.88% | 65.95% | 99.02% | 6 / 6 | 24 / 24 |
| TP17202 north | 98.47% | 88.88% | 98.12% | 6 / 2 | 9 / 5 |
| TP17202 south | 93.35% | 91.10% | 97.82% | 18 / 6 | 18 / 6 |
| **All 12** | **93.05%** | **73.06%** | **98.45%** | **36 / 20** | **62 / 46** |

The [15 December results](outline-review-benchmark.md#phase-7-replay-results)
used the old mask and gave 91.7% at 5 px, 77.4% at 2 px and 98.5% IoU.
Only the scoring reference changed. TP17202 south illustrates why the corner
test matters. All three eight-corner proposals still diverge from the
four-corner perimeter at both tolerances.

Eight stretches × three runs give **24 comparisons per policy**. The seven
potential corrections enter the denominator only where A misses the target.
The west return is a preservation control. These labels describe the
confirmed geometry. The window definitions, classifications against A and
pixel tolerances are evaluation choices.

| Check | Mismatching stretches | Covered by usable views | Correct selectable paths | Delivered fixes |
| --- | ---: | ---: | ---: | ---: |
| 5 px | 12/24 | 12/12 | 0/12 | 0/12 |
| 2 px | 19/24 | 19/19 | 0/19 | 0/19 |

B, C, D and T each gave these counts. Across policies the 138 empty views
include repeated inspections. All had a recorded blocker. A usable view
covering the labelled path does not guarantee sufficient evidence. No
component disappeared. No edit was made, so preservation under actual
changes remains unproven. Phase 6 did not capture isolated trials. Its
stretch availability is unavailable.

**Decision.** Step 1 establishes the target. The [Step 2 investigation](candidate-generation-failures.md)
found a continuous TP17202 south interpretation that matches both tolerances.
It still lacks independent drawing support. Keep reference files and expected
answers out of generation. The December set alone did not demonstrate a
gain. [Step 3](real-world-correction.md) subsequently demonstrated one on
a separate November 251004 reply. No paid calls, live timing study or
pilot activation occurred.

## Reproduce offline

Use the [reference environment](README.md#setup-and-offline-commands).
The private review folder contains the original and reviewed manifest snapshots,
the two scorer label files and a [visual comparison](private/step-1/output/pdf/development-outline-review.pdf).
The two label sets differ only in `tolerance_px`. Each path includes 24 px
of each adjoining side so both corner turns are internal to the comparison.
The 16 px search distance associates an observed component, without relaxing
the 5 or 2 px match. For TP17202 the observed scope includes the first frozen
proposal's intervening points. For the other jobs the registered arc defines
the spatial window. Only the confirmed path is acceptable.

```powershell
$python = ".\backend\roi_reference\.venv\Scripts\python.exe"
$private = "docs/roi-evaluation/private"
$phase6 = "$private/outline-review/20261215-scripted-cxroneqd"
$phase7 = "$private/outline-review/20261215-scripted-fyibeyil"
& $python -m backend.roi_reference outline-review-score --run $phase6 --development-review
$replay = & $python -m backend.roi_reference outline-review-replay --since 2026-12-08 --runs 3 --equal-budget --targeted --checkpoint evidence | ConvertFrom-Json
foreach ($run in @($phase7, $replay.directory)) {
  foreach ($px in @(5, 2)) {
    & $python -m backend.roi_reference outline-review-score --run $run --baseline $phase6 --development-review --stretches "$private/step-1/stretches-${px}px.json"
  }
}
```

`--development-review` is a scoring-only option. The scorer verifies the
frozen run first, then checks the reviewed manifest against the private
Development files, including the PDF and JSON hashes, frame, page, region,
roof ID, policy and exact exterior. It writes a new private report with
the reviewed geometry and provenance. Omit the flag to use the run's own
frozen reference. Live and held-out runs cannot use this override.
