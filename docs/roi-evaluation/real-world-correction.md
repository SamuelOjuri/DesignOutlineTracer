# A selectable correction on the 251004 terrace

**Step 3 complete · 16 December 2026 · Development only · Pilot off**

The reviewer now offers the correct **ASHP head and east wall** on a real
251004 first pass. Phase 6 and the previous Phase 7 build offered no
selectable change on the same input. The new option passed isolated and
final validation. The head and both joins match the [designer-confirmed
exterior](development-outline-review.md#boundary-decisions-and-input-evidence)
at **5 px and 2 px**. The west end still needs review.

[See the private before-and-after drawing](private/step-3/251004-correction.svg)
or inspect the [scored options and final rings](private/step-3/step-3-correction.json).

## What the result establishes

The [Step 2 investigation](candidate-generation-failures.md) ruled out
recovering a correct answer from the eight existing rejected candidates.
The proposed TP17202 south shortcut still lacks 10.03 px of support at
the top join and 33.15 px along the wall. Three drawn connectors would
disappear. Knowing the reference does not resolve those conflicts.

The **12 December controls remain unchanged**. To test a different starting
error, I used the earlier 2 November archive for the same signed-off 251004
development drawing. This is a retrospective example chosen during
development. Those replies predate the current prompt and stay outside the
December denominator. Nothing from the held-out pack entered the experiment.

The designer confirmed the target geometry. A script tried the first valid
option in the initial menu, or deferred. This tests the ability to offer,
select and deliver a correction. It gives no estimate of live agent accuracy,
designer acceptance, approval time or cost savings.

## How the correction passed

The example is capture `20261102T004819287524`, at PDF.js scale 2.
The case uses `inner_parapet`. Coordinates are in page pixels.

| Check | Observation |
| --- | --- |
| Locate the error | The fitted head was at y = 1236.2065 and the east wall at x = 1659.53414. Every edge had an audit warning. The Phase 6 view wrapped back to its starting corner and was truncated. Previous Phase 7 reported truncated vectors and unstable anchors. |
| Establish fixed lines | The vertical side at x = 1371.12 and the base at y = 2448.08 had unambiguous vector support of 100% and 99.16%. Their far corners stayed fixed, including the large return. |
| Inspect both joins | The complete local view supplied 3,032 native strokes with no clipped ends. Both search points connected. The graph found one route in 221 expansions with no search limit reached. |
| Follow the drawing | `pdf_22501_0` meets the head `pdf_2157_0` at (1371.12, 1241.84). The head meets `pdf_2915_2` at (1656, 1241.84). That wall continues to `pdf_2915_1` at (1656, 2448.08). Nearby inner lines terminate early and the outer line runs past the base. |
| Validate the change | No inferred edges, no turn removed, 99.78% vector coverage across the full replacement. The far join checks were drawn and raster-supported respectively. Maximum displacement from the cleaned proposal was 8.82 px within the 60 px limit. Symmetric difference was 1.90% of its area. Net change was +0.80%. |
| Offer and deliver | `path_adbae8b8d28da310` appeared in the first menu with no rejection. Selection cited the view and both join IDs. The independent trial and the actual scripted finish returned `path_selected` with identical six-corner geometry. Only then did the scorer compare the result with `ashp-head`. |

| Whole 251004 outline on this reply | v8 / Phase 6 | Revised |
| --- | ---: | ---: |
| Boundary F1 at 5 px | 79.57% | 85.25% |
| Boundary F1 at 2 px | 55.06% | 85.13% |
| Intersection over union | 98.96% | 99.51% |
| Mean boundary distance | 2.25 px | 1.07 px |
| Extra / missed turns at 2 px | 5 / 5 | 2 / 2 |
| Maximum boundary distance | 7.21 px | 7.21 px |

**What still needs a designer.** The base now starts at the correct east
corner but still ends at x = 378.7055 instead of 385.92. The scorer flags
one `wrong_face` at both tolerances because this altered base still misses
the target. The 7.21 px west overrun predates the edit. The west and gully
issues remain deferred. Nearby parallel lines also leave
`boundary_policy_unverified` in the result. Connectivity supplies a
candidate for review. It cannot settle insulation intent or establish a
physical tolerance.

## What changed in the reviewer

The [section audit](../../backend/app/outline_review_geometry.py) can
now localise an all-around warning when exactly two reliable vector sides
bracket one or two long sides, including an unsupported side. It excludes
short returns, face changes, dimension conflicts and re-entrant turns inside
the edit. The rule applies only to the inner parapet.

Search starts one radius along each reliable line, 60 px here. These points
limit the graph only. The original far corners remain the splice anchors.
The [review tools](../../backend/app/outline_review_tools.py) recheck
support on both sides of each search point, require a single fully drawn
local route, keep both adjoining lines fixed and allow only inward movement
within one snap, 12 px here. They restore the full legs before checking
the splice. A second connected route, missing coverage or a changed turn
sequence prevents selection, including by point chain. The first-pass fit,
area, movement, topology, view and call limits are unchanged.

## Controls and remaining errors

**Supplemental 251004 replay.** All 12 archived `gemini-4-argon` replies
for the date were included. Three failed parsing on all builds. The nine
usable first passes each have three confirmed stretches. Phase 6
(`548b5f22`) offered zero alternatives. Previous Phase 7 (`e8126f9e`)
delivered zero corrections. The updated build revised two replies and
deferred seven. Both revisions concern **the same wall on one job**.

| Tolerance | Original misses | Inspected misses | Correct options, Phase 6 → now | Correct among inspected | Delivered |
| --- | ---: | ---: | ---: | ---: | ---: |
| 5 px, main | 22/27 | 7/22 | 0 → 1 | 1/7 | 1/22 |
| 2 px | 25/27 | 9/25 | 0 → 2 | 2/9 | 2/25 |

- On `20261102T005122408466` the head already passed at 5 px. Its
  change counts as unnecessary there. Whole-roof F1 at 5 px dipped from
  85.285% to 85.279%. At 2 px it rose from 79.46% to 85.16%.
- No previously matching stretch failed after either edit. No confirmed
  turn was removed. The same seven unflagged misses on five other,
  unrevised replies remain at both tolerances compared with previous
  Phase 7. Neither edited reply introduced an unflagged miss.
- Phase 6 has no independent trial recorder. Its zero comes from the
  absence of any selectable alternative in the actual fixed menus.

**Original December replay.** Run `a21eb6021c6e` against Phase 6
`1cdece293af8` retained A in B, C, D and T on all 12 pairs. Correct
availability remains 0/12 at 5 px and 0/19 at 2 px per policy. All 138
empty views had a recorded reason. Mean F1 stayed at 93.05% and 73.06%
respectively. There were no new missing roofs or unflagged errors.
All three TP17221 west returns matched at both tolerances. TP17202 north
stayed unchanged and south kept its eight corners on all three replies.
[Regression tests](../../backend/roi_tests/test_outline_review_sections.py)
also exercise a connected recess competing with a simpler path, clipped
or incomplete evidence, missing support, stale IDs, rotations and winding.

Keep both pilot switches off. The [release checks](../Phase-7-Outline-Candidate-Generation-and-Boundary-Reasoning.md#delivery-and-release-checks)
require explicit authority and a call cap before any live comparison.
No provider requests were made.

## Reproduce offline

Use the [reference environment](README.md#setup-and-offline-commands) from
the repository root. Keep private drawings, replies and report files local.
The [archive command](../../backend/roi_reference/outline_review_archive.py)
uses the installed application controller. Export just the old application
to a new directory so both builds use the same offline harness. The
[adapter](../../backend/roi_reference/outline_review_capture.py) checks the
saved crop, reparses the original text, refits with v8 and Shapely and
requests real PDF.js evidence. Phase 6 uses v1 tiles and Phase 7 uses
uncalibrated v2. Scoring checks the reviewed reference after generation.
Comparison requires matching page, request, metadata, raw replies, fitted
proposals, failures, reference and label hashes and an empty control menu.

```powershell
$python = "backend/roi_reference/.venv/Scripts/python.exe"
$private = "docs/roi-evaluation/private"
$folder = New-Item -ItemType Directory -Path "$private/step-3-$([guid]::NewGuid())"
$archive = @("-m", "backend.roi_reference.outline_review_archive",
    "--case", "251004-terrace", "--date", "2026-11-02",
    "--stretches", "$private/step-1/stretches-5px.json",
    "--stretches", "$private/step-1/stretches-2px.json")
$previous = $env:PYTHONPATH
try {
    foreach ($revision in @("548b5f22", "e8126f9e")) {
        $app = Join-Path $folder.FullName $revision
        git archive --format=zip --output="$app.zip" $revision backend/app
        if ($LASTEXITCODE) { throw "Application export failed" }
        Expand-Archive -LiteralPath "$app.zip" -DestinationPath $app
        $env:PYTHONPATH = "$app;$PWD"
        $run = & $python -P @archive | ConvertFrom-Json
        if ($LASTEXITCODE) { throw "Control replay failed" }
        if ($revision -eq "548b5f22") { $control = $run.directory }
        $run
    }
} finally {
    $env:PYTHONPATH = $previous
}
& $python @archive --baseline $control
```

Each run writes `archive.json` in its own private directory. The saved
[Phase 6](private/step-3/phase-6-control.json) and
[previous Phase 7](private/step-3/previous-phase7.json) reports are
available alongside the [new run](private/step-3/step-3-correction.json).

Recheck the original December set separately with its frozen baseline.

```powershell
$baseline = "$private/outline-review/20261215-scripted-cxroneqd"
$probe = & $python -m backend.roi_reference outline-review-replay --since 2026-12-08 --runs 3 --equal-budget --targeted --checkpoint evidence | ConvertFrom-Json
foreach ($px in 5, 2) {
    & $python -m backend.roi_reference outline-review-score --run $probe.directory --baseline $baseline --development-review --stretches "$private/step-1/stretches-$($px)px.json"
}
```
