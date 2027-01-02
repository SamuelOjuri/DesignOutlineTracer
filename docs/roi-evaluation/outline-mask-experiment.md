# Can a Nano Banana 3 mask become the outline?

Date: 2026-12-31. **Decision: no. Keep production v8.** Three new ways of asking
for a mask, plus the direct mask, were converted with the unchanged v8 fitter. None
beat v8 on the development regions.

The pictures are spatially faithful and convert cleanly. What fails is choosing the
right one of several parallel lines, and written guidance did not fix that.

## Method

`gemini-nano-banana-3` painted a 2048 px square canvas. Each mask was scored
as painted, as an extracted polygon, and after v8 fitting. Rejected or unusable
results count as zero, and every region has equal weight.

| Arm | Change from the direct mask |
|---|---|
| `direct` | None: white area on black. 28 masks saved from earlier tests |
| `magenta` | Fill the area on the drawing itself |
| `guided` | Neon first describes what to include, exclude and which line is the edge |
| `refine` | A Neon v8 outline is drawn on the image to check and correct |

The new arms ran three times on the four development regions: 36 pictures and 12
Neon calls, $4.14 estimated. December drawings were used only for masks that already
existed, so the new prompts were not tuned on them.

`ideal_*` rows start from the reference. `ideal_exact` fits the reference itself;
the others redraw it as a mask at that resolution.

## Development: four regions, three jobs

| Method | Attempts | Outline IoU | F1 2 px | F1 5 px | Corners | Median s | USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Neon v8** | 12 | 0.983 | 0.690 | 0.923 | 8.2 | 18 | 0.04 |
| Neon v9 | 12 | 0.989 | 0.890 | 0.971 | 7.8 | 20 | 0.05 |
| `direct` | 12 | 0.949 | 0.590 | 0.763 | 14.4 | 51 | 0.10 |
| `guided` | 12 | 0.946 | 0.606 | 0.738 | 14.3 | 52 | 0.17 |
| `magenta` | 12 | 0.965 | 0.686 | 0.844 | 12.1 | 26 | 0.08 |
| `refine` | 12 | 0.983 | 0.652 | 0.925 | 9.6 | 39 | 0.09 |
| `ideal_2048` | 4 | 0.995 | 0.955 | 0.998 | 6.5 | | |

`refine` time and cost exclude the Neon outline it starts from. `guided` cost counts
each Neon call at $0.08, a cautious upper estimate.

No mask run met the 99% IoU, 85% (2 px) and 95% (5 px) targets together. Neither did
v8. V9 did in 3 of 12, all on 251004, but it did not beat v8 on the December drawings.

## December: eight regions, saved direct masks

| Method | Attempts | Outline IoU | F1 2 px | F1 5 px |
|---|---:|---:|---:|---:|
| **Neon v8** | 24 | 0.881 | 0.491 | 0.670 |
| `direct` | 16 | 0.944 | 0.443 | 0.536 |
| `ideal_exact` | 8 | 0.995 | 0.873 | 0.980 |
| `ideal_288` | 8 | 0.991 | 0.750 | 0.947 |
| `ideal_2048` | 8 | 0.994 | 0.858 | 0.978 |

The higher mask IoU comes from region 01. Without it v8 leads on all three: 0.972
against 0.952, 0.530 against 0.497, and 0.714 against 0.603.

## Findings

1. **Distortion is not the problem.** All 12 magenta drawings came back aligned: the
   worst 90th-percentile shift was 0.23 canvas px. Moving the direct masks did not
   help either.
2. **Line choice is the problem.** Offsets are steady along a side. Typical direct
   masks sit about 5 px outside the reference on 251004, 9 px on region 01 and 24 px
   on region 06. (Regions 03 and 09 are excluded; see finding 8.)
3. **Guidance did not fix line choice.** Neon's text named the inner parapet line
   correctly on 251004, yet the painted edge still missed it in two of three runs.
   Two of 12 guided masks also covered the wrong area.
4. **Refinement copies its input.** Refined masks overlap their v8 outline by 98.8%
   to 99.9%. At 5 px they were better in 1 run, unchanged in 8 and worse in 3.
5. **Runs vary.** On 251004, magenta scored 0.84, 0.20 and 0.01 at 2 px. Without a
   reference there is no sign of which run is right.
6. **There are isolated wins.** One of two masks on region 02 reached 99.5% IoU and
   0.99 F1 at 5 px, against 94.5% and 0.19 for v8. The other mask was poor.
7. **The perfect-mask ceiling is lower on new drawings.** F1 at 2 px falls from 0.955
   to 0.858, partly because of region 03 (finding 8). Resolution matters there too:
   288 px gives 0.750.
8. **Two December references do not match their own drawings.** The reference files
   record this. On region 03 the CAD roofs come from another background drawing, differ
   by 123 to 198 mm in size and were centred over this plan. On region 09 the CAD fit is
   approximate, up to 10.8 px from the red outline the guidance asks for. V8 follows
   both drawings: F1 at 2 px is 0.92 to 1.00 on region 03 and 1.00 on region 09, against
   0.08 or less when scored on the CAD reference. The lower `ideal_exact` score on
   region 03 is the fitter returning to the drawn parapet, not a fitting error.

   Scoring those two regions against their drawings, all else unchanged, gives:

   | Method | Outline IoU | F1 2 px | F1 5 px |
   |---|---:|---:|---:|
   | Neon v8 | 0.892 | 0.725 | 0.776 |
   | Neon v9 | 0.894 | 0.734 | 0.778 |
   | `direct` | 0.956 | 0.664 | 0.679 |

   This is a check made after seeing the results. The tables above keep the frozen
   references, and the decision is the same either way.

## Limits

- Four regions from three jobs, and TP17202 scarcely separates the methods.
- One wording per approach. The direct development masks used a slightly earlier
  prompt and the Interactions API.
- Magenta overlays keep the drawing's lines, so extraction bridges gaps up to 15 px.
  That was added after the first overlay split into pieces. Without it F1 at 5 px is
  0.702; 7 px gives 0.811 and 25 px matches 15 px.
- Local boundary correction was not tried. It relies on the same line choice.

## Reproduce

Needs the private saved runs. Masks are stored under the git-ignored
`docs/roi-evaluation/private/outline-mask-trial/`; capture skips any already saved.

```powershell
$python = "./backend/roi_reference/.venv/Scripts/python.exe"

# Offline
& $python -m backend.roi_reference mask-trial-score --markdown

# Billable: sends the development crops to Google. Both caps are required.
& $python -m backend.roi_reference mask-trial-capture --runs 3 --allow-live --max-calls 48 --max-usd 6 --env-file backend/app/.env
```
