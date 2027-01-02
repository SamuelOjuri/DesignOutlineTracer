# Roof-area check: Nano Banana 3 as a second opinion

Date: 2026-12-31. **Decision: leave `ROI_OUTLINE_AREA_CHECK=off`.** On eight
unseen drawings the check found no wrong-area outline that v8 had not already
marked for review.

## What it does

Neon draws the outline. `gemini-nano-banana-3` then paints the same accepted
region white on black, and the two areas are compared inside the ROI.

1. 95% overlap or more: `agree`.
2. Less than that, or an unusable picture: ask for one more mask.
3. The second mask reaches 95%: `agree`. Both usable and both below: `disagree`.
   Anything else: `inconclusive`.

The masks never move an edge. Merging them with Neon outlines lowered boundary
F1 on every development combination tried.

`ROI_OUTLINE_AREA_CHECK=record` runs this after an outline is ready and writes
one `outline_area_check` log line. The user's outline, warnings and waiting time
do not change. There is no mode that shows the result to users.

- One check runs at a time. An outline finished meanwhile is logged as `skipped`.
- Calls count toward `ROI_MAX_TOTAL_CALLS` but stop at half of it, so user
  requests keep the rest. They do not use the per-session allowance.
- Deleting the page stops any further call. Shutdown cancels a running check.
- Logs hold the request ID, scores, token counts and error codes, never notes,
  drawing text or coordinates.
- Calls use `generate_content`. The SDK's Interactions client retries once even
  with `attempts=1`, which could bill twice.

## Trial on the Phase 13 run

The trial reused the 24 saved v8 outlines (method A, three per drawing) from the
frozen run `trial-d8xymo6h` and painted two masks for each of its eight regions:
16 calls, $1.39 estimated, median 40 s and at most 78 s per mask. The threshold
was fixed beforehand. References were opened only for scoring. An outline counts
as wrong when its true IoU is below 95%.

| Signal | Wrong-area outlines flagged | Correct-area outlines flagged |
|---|---|---|
| Area check (Nano Banana 3) | 5/9 | 3/15 |
| Repeat Neon outline | 2/9 | 0/15 |
| Existing v8 warning | 6/9 | 9/15 |

Wrong outlines caught only by the area check: **0**.

- **Region 09** should not count as wrong. Its reference is only an approximate fit,
  up to 10.8 px from the red outline on the drawing. V8 matches that red outline
  exactly, so `complete` was right and the mask was right to agree.
- **Region 01** was flagged. Both models followed input guidance that conflicts with
  the reference: they left out the pitched roof in the middle, giving 26% IoU as
  painted. The masks do surround it, so their outer boundary alone reaches 89%,
  against 24% for Neon.
- **Region 02** is the one genuine catch, in two of three outlines, and v8 had
  already marked all three for review. Its first mask was also wrong.
- **Region 06** produced all three false alarms.

Without region 09 there are six wrong outlines on two drawings. The area check flags 5/6
and 3/18 correct ones, a repeat outline 2/6 and 0/18, and v8 warnings 6/6 and 9/18. The
check still adds nothing v8 had not flagged. These are not rates to expect in use. The prompt also differs slightly from the development test: it
allows separate sections and passes on the boundary note.

## Reproduce

Both commands need the frozen run and its private drawings. Masks are saved under
the git-ignored `docs/roi-evaluation/private/outline-area-check/`. Capture skips
masks it already has, so use a new frozen run for new evidence.

```powershell
$python = "./backend/roi_reference/.venv/Scripts/python.exe"
$run = "docs/roi-evaluation/private/direct-cad/phase13/trial-d8xymo6h"

# Offline
& $python -m backend.roi_reference area-check-score --run $run --markdown

# Billable: sends each input crop to Google. Both caps are required.
& $python -m backend.roi_reference area-check-capture --run $run --allow-live --max-calls 16 --max-usd 2.50 --env-file backend/app/.env
```

Reconsider the check only if it catches wrong-area outlines, on new drawings, that
carry no v8 warning.
