# Phase 12 offline outline regression

Run from the repository root with the locked Node dependencies, Playwright
Chromium and both Python environments installed under `backend/app/.venv`
and `backend/roi_reference/.venv`. The runner uses local fixtures and
loopback browser servers. It has no live generation mode.

```powershell
# Synthetic and mocked tests, including the editor with v8 and v9
npm run test:outlines

# Include the private Development corpus
npm run test:outlines -- --development

# Repeat just the private replay and scoring
backend/roi_reference/.venv/Scripts/python.exe -B -m backend.roi_reference.direct_cad.regression
```

The public suite covers cleanup through the final warning audit, measured
options, cache isolation, cancellation, stale replies, explicit use and undo.
It pairs a genuine recess with a thickness change, checks competing parapet
faces, skew, diagonals, rotation, winding, split strokes, rounded corners,
curves, missing or contradictory measurements, scans, clipping and component
collisions. The browser tests use a synthetic stepped PDF and a mocked API.

## Private inputs

Keep the drawing packs in `docs/validation/Development` and the archives under
`docs/roi-evaluation/private`. Missing or changed fixtures fail the private run.
Do not commit drawings, raw replies or generated reports.

| Input within the private directory | Purpose |
| --- | --- |
| `direct-cad/live-6wqjfopi` and `direct-cad/live-2qtcvdy6` | Two sets of 12 v8 replies and 12 full v9 replies across four approved regions |
| `direct-cad/offline-1l9h8j3k` and `direct-cad/offline-rrw6rydn` | Frozen v9 fits of the two v8 batches, paired by source slot |
| `direct-cad/live-ygbvgza5` and `outline-review/20261216-live-v8bak7s0` | 24 earlier single-pass v8 replies |
| `outline/captures` | 62 legacy records dated 2 November and 8 December 2026 |
| `step-1/stretches-2px.json` and `step-1/stretches-5px.json` | Eight confirmed sections at each tolerance |

The [replay](../../backend/roi_reference/direct_cad/regression_replay.py)
renders each input with PDF.js. It checks the saved request and both images
before supplying a recorded reply to the service. Each of the 48 v8 replies
runs with both fitters. The 12 full v9 replies run with v9 fitting. All 108
requests must each consume one saved reply and then serve an identical
result from cache without a second generation. The multi-turn CAD and
optional review transcripts use different contracts and are outside the
single-pass comparison.

The earlier 62 records lack matching image receipts. The runner verifies
the frozen files and crop, reparses the raw text and refits the 55 usable
outlines on the current PDF.js page. Three empty responses and four parse
failures stay in the report. The archive means cover usable outlines only.
TP17256 has no approved region or saved outline reply. Its separate check
uses an empty response and five synthetic components on the real drawing.
It contributes no accuracy scores.

## Pass conditions and report

The runner prints a new `private/direct-cad/regression-*` directory. It saves
`replay.json` before opening the [approved exteriors](development-outline-review.md).
The [scorer](../../backend/roi_reference/direct_cad/regression.py) writes
`report.json` with results and failures by batch, region, repetition and
configuration. A failing check returns a nonzero exit code.

- V8 must reproduce its saved results. Each published v9 fit must preserve
  IoU, boundary F1, previously matched corners and sections at 2 and 5 px
  without adding false turns. Complete matches require full sampled coverage
  and all significant turns with no extras.
- All successful December v9 terrace fits must retain the six-corner perimeter
  at both tolerances. TP17221 must keep its twelve corners and both returns
  at 5 px in the published comparison. The suite checks winding, validity,
  containment, displacement, component separation and the 4% area limits.
- A local dimension warning must identify North's lower join and each
  unresolved South join. The original South proposal must keep both steps.
  The four-corner option must pass the safety checks against both original
  rings, retain the 33.15 px projection for review and match at both tolerances.
- The 79 usable earlier v9 fits have no published v9 control. Their per-region
  fingerprints use the original fitter at `0e4e7f7a`, in replay order with
  coordinates rounded to five decimal places. Any change requires inspection.
  The separate v8 comparison records one known decrease on TP17221, repetition 2
  of the 16 December review batch. Its 2 px F1 fell from 73.07% to 65.82%
  with the original v9 fitter. Both returns survived at 5 px.

Summary scores always use the fitted original. Each measured option has a
separate score. The `chosen` field stays null unless an explicit selection is
supplied. To replay recorded choices, pass `--choices path/to/choices.json`
to the Python command with a JSON object mapping the report's `choice_id`
values to `"original"` or `"measured"`. Unknown or unavailable choices fail.
A selection does not establish independent designer confirmation.

These are Development regressions. They do not measure live latency, cost,
designer time or accuracy on unseen jobs. Production v8 remains the default.
