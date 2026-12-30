# Production v9 compared with v8

**18 December 2026 · Development only · Keep v8 as the default.**

The full v9 candidate improved boundary accuracy with one generation per outline.
Its largest gain came from the terrace, including the ASHP head. It still missed
the South abutment and the TP17221 hip in all three attempts. Every v9 outline
needed review. The four regions cover only three jobs, and the fitter was
developed using these drawings. Independent validation remains open.

[Interactive live comparison](private/direct-cad/live-2qtcvdy6/comparison.html) ·
[All sections and repetitions](private/direct-cad/live-2qtcvdy6/v9.md) ·
[Scored data](private/direct-cad/live-2qtcvdy6/report.json) ·
[Editable drafts](private/direct-cad/live-2qtcvdy6/drafts.zip) ·
[Configuration and rollback](../Automatic-Roof-Outlines.md#single-pass-v9-candidate)

The private links work in the local evaluation workspace. Keep the drawings,
model replies, draft exports and reports there. Draft DXFs use source pixels.
They require calibration and designer approval.

## Fresh live results

| Measure | Production v8 | Full v9 | Provisional target |
|---|---:|---:|---:|
| Valid outlines | 12/12 | 12/12 | 12/12 |
| Mean IoU | 98.34% | 98.90% | ≥99% |
| Mean boundary F1 at 5 px | 92.26% | 97.07% | ≥95% |
| Mean boundary F1 at 2 px | 69.02% | 88.96% | ≥85% |
| Complete outlines at 5 px | 0/12 | 6/12 | |
| Complete outlines at 2 px | 0/12 | 3/12 | |
| Mean boundary distance | 1.59 px | 0.74 px | |
| Worst boundary distance | 9.10 px | 8.89 px | |
| Median processing time | 18.45 s | 20.08 s | ≤25 s |
| Estimated cost per valid outline | $0.0399 | $0.0512 | ≤$0.08 |
| Outlines marked for review | 9/12 | 12/12 | |
| Correct sections near a warning at 5 px | 8/8 | 18/18 | ≤25% |
| Labelled mismatches without a nearby warning at 5 px | 3/16 | 0/6 | 0 |

At 5 px, v9 improved eight pairs, tied three and lost one. The mean change
was +4.81 percentage points and the median paired change was +0.58 points.
At 2 px it improved nine and tied three, with a mean change of +19.94 points
and a median change of +2.28 points. The terrace accounts for most of the
mean gain. Mean F1 increased on each of the three jobs at both tolerances.

The median processing time rose by 1.63 seconds. V9 was slower on nine pairs.
The longest v8 attempt took 45.47 seconds and the longest v9 attempt took
29.43 seconds. These are small samples with variable provider latency.

## Where the outlines differ

| Region | v8 F1 at 5 px | v9 F1 at 5 px | v8 F1 at 2 px | v9 F1 at 2 px |
|---|---:|---:|---:|---:|
| 251004 Terrace | 83.36% | 100.00% | 24.96% | 100.00% |
| TP17221 | 94.64% | 94.94% | 72.43% | 73.35% |
| TP17202 North | 97.71% | 100.00% | 87.60% | 91.40% |
| TP17202 South | 93.35% | 93.35% | 91.10% | 91.10% |

- **251004 Terrace.** V9 matched the ASHP head, green roof base and gully
  return on all three runs at both tolerances. V8 matched the ASHP head
  once at 5 px and never at 2 px. V9 still raised warnings here.
- **TP17221.** The hip meeting the existing wall missed at both tolerances
  every time. Both methods matched the west return at both tolerances and the
  east-to-south return only at 5 px. The first repetition lost 0.26 percentage
  points at 5 px. Worst local deviation rose from 7.95 to 8.89 px.
- **TP17202 North.** V9 matched the full perimeter and abutment three times
  at 5 px. The abutment still missed at 2 px on every attempt.
- **TP17202 South.** Both methods retained the disputed step. V8 returned
  three complete statuses without a warning. V9 flagged both a dimensioned
  face conflict and a disputed continuation every time. A designer still
  needs to determine where the insulation terminates.

A complete match requires full boundary coverage and matching significant
turns. The section check uses the existing warning proximity measure.
A flagged edge crossing a labelled section's corridor counts, including
adjoining edges. At 2 px v9 flagged all 12 mismatches and all 12 matches.
V8 flagged 18 of 21 mismatches and all three matches. V9 flagged 36 edges
overall, compared with 32 for v8. The warning burden is too high. Coverage
of eight labelled sections cannot establish zero unflagged material errors
elsewhere or verify physical dimensions.

## What the local fitter adds

The controls reused the exact v8 replies and verified the original request and
image hashes. They isolate the fitting and warning changes without another
generation. They cannot measure the latency of a fresh model call.

| Reply source and processing | IoU | F1 at 5 px | F1 at 2 px |
|---|---:|---:|---:|
| [Prior Phase 8 replies](direct-cad-phase8.md) with v8 | 98.37% | 92.75% | 69.41% |
| [Same Phase 8 replies with v9 fitting](private/direct-cad/offline-1l9h8j3k/v9.md) | 98.69% | 96.54% | 86.63% |
| Fresh v8 replies with v8 | 98.34% | 92.26% | 69.02% |
| [Same fresh v8 replies with v9 fitting](private/direct-cad/offline-rrw6rydn/comparison.html) | 98.69% | 96.42% | 87.78% |
| Fresh v9 replies with v9 fitting | 98.90% | 97.07% | 88.96% |

**For the next cost-sensitive trial, use v9 fitting with the v8 prompt.**
It kept the v8 model input and corrected the terrace in all three fresh
v8 replies. Median offline processing rose from 0.31 to 0.40 seconds.
The other three regions retained their geometry. The local checks also
flagged the unmarked South abutment. Full v9 added three complete matches
at 5 px on North. The two prompt configurations used independent generations,
so the difference includes model variation. The local wall correction never
needed to move the fresh v9 proposals.

## Implementation and safeguards

The [single-pass fitter](../../backend/app/outline_v9.py) uses the editor's
existing bounded PDF vectors. A [browser helper](../../src/utils/outlineConstruction.ts)
keeps nearby numeric baselines and short marks. It drops incomplete or dense
measurement windows. The service indexes one region in memory and separates
the caches by version, prompt choice and evidence. It sends the existing
crop and overview once. With the full v9 prompt it adds concise B01–B08
guidance and selected source faces and witnessed measurements.

The fitter checks finite wall ends and both adjoining turns. It only
moves ambiguous inner-parapet faces with a unique supported solution.
Ties, conflicts, locked continuity decisions and unsafe changes retain
the v8 geometry. Validity, winding, component separation, ROI containment,
movement and 4% area safeguards apply. Dimension conflicts highlight
affected edges without forcing measured lengths. The designer can request
the separate AI review explicitly if enabled. No review calls ran here.

## Protocol and cost

The [runner](../../backend/roi_reference/direct_cad/benchmark.py) rotated
the starting arm across three repetitions of each approved region with up
to three concurrent attempts. Both used Gemini 4 Neon with low thinking,
the same accepted ROI, inner parapet policy, source rendering, cleanup and
one uncached generation. Scoring loaded the approved geometry only after
the capture was frozen. Attempt times include token checks, model generation
and local fitting. They exclude browser upload, shared source preparation,
network travel from the editor and designer time.

| Usage | v8 | Full v9 |
|---|---:|---:|
| Token checks / generations | 12 / 12 | 12 / 12 |
| Input tokens | 39,021 | 48,114 |
| Output tokens including thinking | 24,101 | 31,321 |
| Estimated total | $0.478578 | $0.614157 |

**Estimated spend was $1.092735 against the authorised $5 ceiling.**
The frozen rates were $3 per million input and $15 per million output
tokens. The runner reserved up to $4.67712 across 24 slots at 24,000 input
and 8,192 output tokens each. All 24 receipts recorded STOP. No retries,
timeouts or optional calls occurred. Full v9 cost 28.3% more per outline.
These estimates use recorded usage. No invoice was available for comparison.

[Protocol](private/direct-cad/live-2qtcvdy6/protocol.json) ·
[Receipt index](private/direct-cad/live-2qtcvdy6/complete.json) ·
[Exact replay](private/direct-cad/replay-yod1e52q/complete.json) ·
[Same-reply section results](private/direct-cad/offline-rrw6rydn/v9.md)

Replay reproduced every saved status, proposal and warning. A second
offline check through the application service reproduced the model inputs,
outlines and warnings for all 36 combinations of region, repetition and
configuration. No additional live comparison is authorised by this record.

### Reproduce offline

The [Phase 12 suite](phase12-regression.md) checks both December v8 batches,
the full v9 replies and earlier archives against the current fitter and editor.

From the repository root with the private inputs and captures available,
run the following in PowerShell. The replay and control commands each print
a new directory. The score command can also read either new directory.

```powershell
$python = "backend/roi_reference/.venv/Scripts/python.exe"
$run = "docs/roi-evaluation/private/direct-cad/live-2qtcvdy6"
& $python -m backend.roi_reference.direct_cad.benchmark replay --run $run
& $python -m backend.roi_reference.direct_cad.benchmark offline --v9 --run $run
& $python -m backend.roi_reference.direct_cad.benchmark score --run $run
node scripts/check-direct-cad-report.mjs $run
```
