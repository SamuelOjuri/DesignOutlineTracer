# Outline Benchmark: JSON Mode, Shapely Clean-up And OpenCV Experiment

The **2 November 2026** experiment used draft exteriors. The subsequent
[designer review and rescoring](development-outline-review.md) covers all
four development regions and replaces the TP17221 mask. Historical numbers
below retain their original references.

For the three-arm evaluation, validation pack audit and pilot criteria, see
the [Phase 6 benchmark](outline-review-benchmark.md).

This benchmark measures "Generate outline" against reference polygons. It
answers whether OpenCV and Shapely improve the feature. Live calls are made
only on request, with an explicit cap. Scoring re-runs only the local geometry
on the same captured model replies, so comparisons between variants are
like-for-like and cost nothing.

## Setup

The reference environment
([requirements.in](../../backend/roi_reference/requirements.in)) now also pins
`numpy`, `opencv-python-headless`, `shapely` and `pypdfium2`. The app
environment adds only `shapely` (and `numpy`, which Shapely needs).

```powershell
& ./backend/roi_reference/.venv/Scripts/python.exe -m pip install -r backend/roi_reference/requirements.lock
& ./backend/roi_reference/.venv/Scripts/python.exe -m unittest discover -s backend/roi_reference_tests
```

The harness runs the app's own pipeline: `backend.app` outline prompt, parser
and fitting, and the PDF.js vector extractor through
[extract-pdf-vectors.ts](../../scripts/extract-pdf-vectors.ts) (`vite-node`).
The outline benchmarks reuse the production pipeline in `backend.app`.
Historical pages are rendered with pdfium at the
app's PDF.js scale (2).

## Commands

```powershell
# Billable: one Gemini call per run. --allow-live and a cap are required.
$env:ROI_JSON_MODE = "true"
& ./backend/roi_reference/.venv/Scripts/python.exe -m backend.roi_reference outline-capture --case tp17221-roof --runs 3 --allow-live --max-calls 3 --env-file backend/app/.env

# Offline: re-parse every capture with the current parser and score the variants.
& ./backend/roi_reference/.venv/Scripts/python.exe -m backend.roi_reference outline-score --markdown

# Freeze the fitted geometry and scores for the December captures locally.
& ./backend/roi_reference/.venv/Scripts/python.exe -m backend.roi_reference outline-score --variant production+shapely --since 2026-12-08 --baseline-output docs/roi-evaluation/private/outline/phase0-turns-v8.json --markdown

# Offline: review sheets (overview plus zoomed corners) for each reference.
& ./backend/roi_reference/.venv/Scripts/python.exe -m backend.roi_reference outline-review
```

Captures, page renders, vector caches, reports and review sheets are written to
the git-ignored `docs/roi-evaluation/private/outline/`. Each capture stores the
raw reply text and is parsed again at scoring time, so parser changes are
measured on existing replies.

### Offline PDF.js review tiles

`outline-tiles` uses the [browser adapter](../../scripts/render-outline-review-tiles.mjs)
and the same [source](../../src/utils/pdfSource.ts) and [detail renderer](../../src/utils/outlineReviewTiles.ts)
as New Build. It requires the frontend dependencies and Playwright Chromium.
It does not need a running app, API key or live calls. Only the selected PDF,
page, region and requested windows go to the local renderer, not the reference outlines.

```powershell
$tiles = ".\docs\roi-evaluation\private\outline\tiles.json"
New-Item -ItemType Directory -Force (Split-Path $tiles) | Out-Null
'[{"tile_id":"wall","source_bounds":{"left":555.25,"top":905.75,"right":660.125,"bottom":1090.25},"max_side_px":768,"max_png_bytes":2000000,"max_strokes":4000}]' | Set-Content -Encoding ascii $tiles
& .\backend\roi_reference\.venv\Scripts\python.exe -m backend.roi_reference outline-tiles --case tp17202-south --tiles $tiles
```

Supply one to three windows inside the case ROI in **source pixels**. The
longest side is capped at 1,536 pixels. `max_strokes: 0` skips vector extraction.
Otherwise the local extractor keeps up to 4,000 intersecting straight strokes,
including short connectors. It retains endpoints outside the window; only PDF
clipping sets clip flags. Work or count limits produce `truncated`, not a
claim of complete coverage. Curves, fills and dashes remain raster evidence.

Each run writes a new private `review-tiles/<case>/pdfjs-*` directory with
`source.png`, `evidence.json` (version, page context, requests and evidence),
and `tile-1.png`, `tile-2.png`, etc. numbered by request position. Unavailable
tiles have metadata only. The command validates the recorded hashes and exits
with status 2 for a partial capture. Historical PDFium page and vector caches
are not modified.

## References

[outline-manifest.json](outline-manifest.json) holds four cases from three
drawings, all using the `inner_parapet` convention:

| Case | Drawing | How the original draft was made |
|---|---|---|
| `251004-terrace` | `251004 WD03 C7.pdf` | Approximate scope snapped to drawn lines; the ASHP-zone top edge was set by hand (see notes in the manifest) |
| `tp17221-roof` | TP17221 | Coloured scope mask snapped to drawn lines |
| `tp17202-north`, `tp17202-south` | TP17202 | Inner parapet faces, with widths taken from the drawing's dimensions |

The original snapping rule moved each edge to the drawn line nearest the roof
interior within 16 px. Edges without a drawn line used the strongest raster
edge. TP17256 remains outside the four-region evaluation.

**Bias caveat:** the references follow the "innermost drawn face" rule. The
OpenCV variant uses a similar idea, so part of its gain may come from this
shared assumption. Reassess any historical variant against the current
references before relying on its result.

## Metrics

- **IoU (failures = 0)**: area overlap with the reference, counting a failed or
  unusable reply as 0. **IoU (successes)** averages usable outlines only.
- **Boundary F1 @2px / @5px**: share of the outline lying within 2 or 5 px of
  the reference boundary, and vice versa (page pixels at scale 2; 1 px ≈ 0.18 mm
  on the page). This is the best measure of the edge placement that fitting
  controls.
- **Hausdorff / mean distance**: worst and average boundary distance, in pixels.
- **ms**: geometry time per outline in the harness, excluding the model call.

### Turn scoring and reproducible baselines

The offline scorer counts turns at **2 and 5 source pixels**. A true turn is
a matched corner. A false turn is an unmatched prediction. A lost turn is an
unmatched reference corner. A misplaced corner can therefore count once in
each error column. These are totals across captures, including failures. A
failed or empty outline loses all reference turns for that capture.

The scorer uses the individual exterior rings before the area union. It
ignores repeated closing points, consecutive duplicates and direction
changes under 5 degrees. Short perpendicular returns still count. It
normalises winding, matches convex corners to convex corners and reflex
corners to reflex corners, and requires both adjoining edge directions to
agree within 15 degrees. The 5 and 15 degree thresholds are provisional.
At each distance tolerance, the scorer maximises the number of compatible
one-to-one corner matches, pairing each roof with at most one other roof.
Changing ring start, winding or component order leaves the counts unchanged.

For example, adding a 1 by 20 px notch to a 200 by 200 px square gives
0.9995 IoU and perfect boundary F1 at 2 px. It still creates four false
turns. Removing the same notch from a genuinely stepped reference loses
four turns. Moving it elsewhere can produce both errors at unchanged area.

The JSON summary includes `true_turns_2px`, `false_turns_2px` and
`lost_turns_2px` and their 5 px equivalents, plus separate mean excess and
missing areas in square pixels. The optional `--baseline-output` file keeps
the reference and predicted rings, warnings, edge support and scores for
each capture. Edge index `i` spans vertex `i` to the next vertex, including
closure. Missing edge evidence is recorded as null for raw model rings and
for OpenCV changes without remeasured support. The snapshot excludes
timings and provider text so repeat runs on fixed inputs can be compared
byte for byte. Keep it in the ignored private directory.

### December 2026 turn baseline

The 13 December offline replay used the 12 saved `gemini-4-neon` low
thinking-level replies from the [8 December benchmark](neon-thinking-benchmark.md),
three per case. The figures below use `production+shapely` with the v8 fitter.
All 12 runs returned outlines. The four references were drafts at that time.

| Case | True @2px | False @2px | Lost @2px | True @5px | False @5px | Lost @5px |
|---|---:|---:|---:|---:|---:|---:|
| 251004 terrace | 7 | 11 | 11 | 12 | 6 | 6 |
| TP17221 roof | 27 | 9 | 9 | 27 | 9 | 9 |
| TP17202 north | 7 | 9 | 5 | 10 | 6 | 2 |
| TP17202 south | 6 | 18 | 6 | 6 | 18 | 6 |
| **Total** | **47** | **47** | **31** | **55** | **39** | **23** |

On TP17202 south, each eight-turn outline matched two of the four reference
corners at both distances. Six predicted corners went unmatched and two
reference corners were missing. Subtracting the vertex counts alone would
only show four extra corners. To reproduce this table, filter the December
baseline file to `thinking_level == "low"` before summing the run scores.

## Results (26 captures, 2026-11-02)

13 free-form and 13 JSON-mode replies from `gemini-4-argon`:

| Variant | Failures | IoU (failures = 0) | IoU (successes) | F1 @2px | F1 @5px | Mean distance px |
|---|---|---|---|---|---|---|
| Model only (no fitting) | 4 | 0.814 | 0.963 | 0.334 | 0.535 | 5.24 |
| Production fitting (before) | 6 | 0.745 | 0.969 | 0.465 | 0.604 | 4.07 |
| Production + Shapely (**now live**) | 4 | 0.818 | 0.967 | 0.470 | 0.626 | 4.72 |
| OpenCV side-aware (experiment) | 4 | 0.819 | 0.968 | 0.567 | 0.637 | 4.55 |

Boundary F1 @2px per case:

| Case | Production + Shapely | OpenCV side-aware |
|---|---|---|
| 251004-terrace | 0.263 | 0.444 |
| tp17221-roof | 0.453 | 0.510 |
| tp17202-north | 0.719 | 0.718 |
| tp17202-south | 0.871 | 0.871 |

The four remaining failures are all free-form replies with leaked reasoning text
and no JSON object, which cannot be recovered.

Shapely's mean distance and Hausdorff are slightly higher than production's.
This is because it adds two recovered outlines that production rejected; on
the 20 outlines both handled, the results are identical.

## Findings And Decisions

### 1. JSON mode: adopted (`ROI_JSON_MODE=true`)

- Parse rate: free-form 9/13, JSON mode 13/13. The free-form failures were
  leaked reasoning text.
- JSON-mode replies sometimes begin with `💭` and a newline, then a few
  non-ASCII tokens. The parser's leading-noise rule now accepts up to three
  such groups (each at most eight characters) separated by short whitespace,
  directly before the JSON. Prose is still rejected.
- Only `response_mime_type="application/json"` is sent; `gemini-4-argon` still
  returns HTTP 400 when a response schema is supplied
  (`ROI_STRUCTURED_OUTPUT` stays `false`).
- Sanity checks in JSON mode: ROI 2/2 and outlets 2/2 parsed on the first
  attempt.

### 2. Convert the page once: adopted (no setting)

Outline preparation used to decode and convert the whole page image twice. It
now decodes once and keeps only the region around the ROI, plus a 24 px margin.
The margin is larger than the snapping radius plus sampling distance, so
results stay identical. Checked on 48 refinements × 3 raster sources: 0
mismatches.

| Step | Before | After |
|---|---|---|
| `prepare_outline_crop` | 314 ms | 176 ms |
| Fitting (`refine_outline_polygons`) | 244 ms | 16 ms |

The Gemini call itself (about 11–14 s) remains the main cost.

### 3. Shapely clean-up: adopted (`ROI_OUTLINE_CLEANUP=shapely`)

Before fitting, each model ring is:

- **Repaired** if self-intersecting (`make_valid`). Parts under 1% of the area
  and holes are dropped. Warning: `outline_repaired`.
- **Clipped** to the ROI when it overshoots by at most the snapping radius
  (larger overshoot still returns `roi_too_tight`). Warning: `clipped_to_roi`.
- **Cleaned** of spikes and slots narrower than the snapping radius (mitre
  opening/closing by half the radius on each side). Warning:
  `thin_features_removed`.

The model's winding direction is kept. Results:

- It recovered two outlines that production had rejected: one overshot the ROI
  by 2.3 px on 251004, and one had a collinear back-track on TP17221.
- It was identical on the other 20.
- It adds about 10–15 ms per outline.

Set `ROI_OUTLINE_CLEANUP=none` to turn it off.

### 4. OpenCV "which side is the roof": not ported yet (reference tooling only)

[outline_side_aware.py](../../backend/roi_reference/outline_side_aware.py)
addresses the cases where production keeps the model's edge and warns
`ambiguous_parallel_edges` (two equally good parallel lines). It measures
ink density on each side of each candidate line, ignoring text glyphs under
25 px. It then picks the face with open roof on the inside and wall or
hatching on the outside. The same acceptance checks as production apply, and
it adds the `side_aware_reselection` warning.

- Boundary F1 @2px improves from 0.470 to 0.567 overall. The gains are on the
  two drawings with parallel parapet lines; TP17202 is unchanged.
- It costs about 200 ms more per outline.
- It is **not** in the live service. Port it only after the references are
  reviewed (see the bias caveat). If ported, it needs `opencv-python-headless`
  in the app lock, or a numpy-only ink-density version.

## Limits

- Four cases from three drawings, with 4–12 replies per case. This is enough
  to rank variants on the same replies, but not to claim accuracy in general.
- No held-out drawings yet. TP17256 and other drawings with unclear scope need
  reviewed references.
- Reply variance between runs is large on 251004; compare variants only on the
  same captures.

## Reviewing The References

Run `outline-review` with a new private `--output` directory and check that
the red line follows the inner face at every zoomed corner. Preserve earlier
sheets as provenance. Record a designer's approval by setting `status` to
`reviewed` and filling in `review` (`reviewer`, `role`, `reviewed_on`).
Validation rejects either change without the other. Then re-run
`outline-score`; the report drops "Provisional" once every case is reviewed.
