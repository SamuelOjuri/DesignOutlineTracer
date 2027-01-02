# Selective refinement of v8's uncertain edges (Phase 15)

Date: 2026-12-31. Production is unchanged.

**Result: worth a designer-reviewed trial, but with Neon choosing between labelled PDF
lines rather than Nano Banana painting them.** On December drawings, with the method
frozen, it raised boundary F1 at 2 px from 0.725 to 0.799, close to the 0.805 a perfect
choice would give. Every image-based method made development outlines worse. The choices
are not reliable enough to apply automatically.

## Method

1. Start from a saved v8 outline. Take only the edges v8 already flags.
2. For each, list the parallel lines drawn in the PDF within 36 px along at least half
   its length. If there are none, make no call.
3. Draw a 480 px page window at up to 2048 px from the PDF, covering one or two edges.
4. Ask a model. Move the edge to the selected line and rebuild its two corners.
   Unflagged lines are never moved, and new positions always come from the PDF.

| Plan ID | Method tested |
|---|---|
| SR-02 | `inner face rule`: innermost fully drawn line within 12 px (outermost for `outer_roof`), no AI |
| SR-03 | `sam3`: up to five inside and five outside points |
| SR-04 | `dense`: Nano Banana black-and-white local mask |
| SR-05 | `hardmask`: Nano Banana may edit only a band around the edge |
| SR-06 | `magenta`: Nano Banana fills the area on the drawing |
| SR-07 | `> PDF line`: the mask selects a drawn line. `> splice` uses its edge directly |
| SR-08 | `Neon choice`: Neon picks from lines labelled A, B, C. V8's own line is not identified |
| SR-09 | `perfect local choice`: the reference selects the line |

Regions 03 and 09 are scored against their drawings because their CAD references do not
match them ([finding 8](outline-mask-experiment.md#findings)).

## 15A: does v8 flag the right edges?

| Set | Tolerance | Wrong edge length that is flagged | Flagged length that is wrong |
|---|---:|---:|---:|
| Development | 2 px | 83% | 65% |
| Development | 5 px | 96% | 20% |
| December | 2 px | 75% | 62% |
| December | 5 px | 77% | 45% |

An edge is wrong when over a quarter of it lies outside the tolerance. Nothing is flagged
on TP17202 South or region 10, so their errors cannot be reached. Region 06 is flagged but
its roof lines are a picture, not vectors, so it has no candidates.

## Development: 12 outlines, 16 windows

| Method | IoU | F1 2 px | F1 5 px | 2 px better / worse | 5 px better / worse |
|---|---:|---:|---:|---:|---:|
| **v8** | 0.983 | 0.690 | 0.923 | | |
| v9 | 0.989 | 0.890 | 0.971 | 7 / 0 | 5 / 0 |
| `inner face rule` | 0.986 | 0.847 | 0.959 | 3 / 3 | 2 / 0 |
| `perfect local choice` | 0.987 | 0.882 | 0.968 | 6 / 0 | 5 / 0 |
| `dense > PDF line` | 0.980 | 0.676 | 0.771 | 1 / 3 | 0 / 3 |
| `dense > splice` | 0.979 | 0.639 | 0.853 | 0 / 5 | 0 / 5 |
| `hardmask > PDF line` | 0.968 | 0.652 | 0.812 | 0 / 3 | 0 / 5 |
| `hardmask > splice` | 0.976 | 0.640 | 0.847 | 0 / 5 | 0 / 5 |
| `magenta > PDF line` | 0.977 | 0.673 | 0.837 | 1 / 4 | 0 / 2 |
| `magenta > splice` | 0.979 | 0.643 | 0.851 | 1 / 5 | 1 / 5 |
| `sam3 > PDF line` | 0.975 | 0.713 | 0.848 | 3 / 2 | 0 / 3 |
| `Neon choice` | 0.984 | 0.752 | 0.847 | 3 / 2 | 1 / 3 |
| `Neon choice-rule` | 0.982 | 0.802 | 0.897 | 3 / 2 | 1 / 2 |

On 251004 the models kept choosing the outer of two faces about 5 px apart, because
pebbles are drawn up to it. The signed-off reference uses the inner one. The `-rule`
prompt states that convention for `inner_parapet`. It helped Neon. Repeating `dense` with
it on 251004 (10 windows) did not help: F1 at 2 px averaged 0.13, against 0.25 for v8.

SAM 3 splices were all rejected on development, which keeps v8.

## December: 24 outlines, 36 windows, one frozen run

`Neon choice-rule` was the best AI method on development, so only it was run.
SAM 3 and the rule are free.

| Method | IoU | F1 2 px | F1 5 px | 2 px better / worse | 5 px better / worse |
|---|---:|---:|---:|---:|---:|
| **v8** | 0.892 | 0.725 | 0.776 | | |
| v9 | 0.894 | 0.734 | 0.778 | 5 / 5 | 2 / 5 |
| `inner face rule` | 0.893 | 0.731 | 0.774 | 5 / 2 | 2 / 3 |
| `sam3 > PDF line` | 0.892 | 0.729 | 0.769 | 4 / 3 | 3 / 5 |
| **`Neon choice-rule`** | **0.897** | **0.799** | **0.842** | **7 / 0** | **4 / 0** |
| `perfect local choice` | 0.898 | 0.805 | 0.849 | 7 / 0 | 5 / 0 |

- **One drawing gives most of the gain.** Region 02 rises from 0.15 to 0.62 at 2 px.
  Without it the averages are 0.807 and 0.824.
- On the frozen CAD references the gain is similar: 0.491 to 0.558 at 2 px and 0.670 to
  0.737 at 5 px.
- It costs $0.026 per window. The median reply took 9 s and the slowest 26 s.

## Can it be applied automatically?

| `Neon choice-rule` | Development | December | Plan target |
|---|---:|---:|---:|
| Changed edges on the right line | 8/16 (50%) | 32/45 (71%) | at least 95% |
| Changed edges moved further away | 8/16 (50%) | 8/45 (18%) | at most 2% |

No. A designer needs to see and accept each change.

## Limits

- December had been examined before this trial, although not used to tune this method.
  Eleven December outlines on four drawings changed. Confirm on new projects.
- One reply per window; consistency between replies was not measured.
- Only parallel lines and short false steps are considered. A missing recess is not added.
- V9 fitting still leads on development, which it was developed on, but not on December.
- Designer correction time was not measured.

## Found along the way

Production v8 fitting can raise `ZeroDivisionError` when an input ring leads to a
zero-length edge (`_line` in `backend/app/outline_geometry.py`). A ragged splice triggered
it. In the app it would appear as `outline_generation_failed`. It has not been changed.

## Reproduce

Needs the private saved runs. Replies are kept under the git-ignored
`docs/roi-evaluation/private/outline-refine-trial/`; capture skips any already saved.
Recorded spend was $9.35. An early crash may have sent up to four further calls.

```powershell
$python = "./backend/roi_reference/.venv/Scripts/python.exe"

# Offline
& $python -m backend.roi_reference refine-trial-score --set development
& $python -m backend.roi_reference refine-trial-score --set december

# Billable: sends drawing windows to Google. Both caps are required.
& $python -m backend.roi_reference refine-trial-capture --set december --arm choice-rule --allow-live --max-calls 36 --max-usd 2.4 --env-file backend/app/.env
```

SAM 3 replies came from a one-off script in the separate SAM3Playground environment.
