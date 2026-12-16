# Supervised live roof outline evaluation

**Step 4 complete · 16 December 2026 · Development only · Pilot off**

**Keep v8 as the default and leave both review switches off.** Neither
reviewer corrected a confirmed error. The agent returned the original
perimeter in all 12 pairs and endorsed the incorrect TP17202 south steps
without a warning on all three attempts. Fixed review made one change,
which reduced accuracy. The agent chose that same change, but a citation
error elsewhere prevented it from reaching the designer.

The [offline check after the fixes](#offline-check-after-the-fixes) reports
what the revised software does with the same replies. All live figures
below describe the original capture on build `805ad912`.

[Inspect all 12 comparisons locally](private/step-4/outline-comparison.html)
or open the [private aggregate score](private/outline-review/20261216-live-v8bak7s0/scores-0idpj614/report.md).
The comparison opens at the changed TP17221 join. Select a region and
repeat to see the full perimeter or individual joins with the drawing,
signed-off reference and each proposal overlaid. Keep this coordinator
view separate from the blinded study.

## What the live comparison established

Each pair used one fresh v8 first pass. **A** shows that proposal after
Shapely cleanup, fitting and verification. **B** makes a single fixed
review call. **C** can decide immediately or use tools and make a second
call. All 12 first passes were usable. The table includes every fallback.
Scores are means over pairs. Timings are machine seconds, including the
shared first pass except in the added review column.

| Method | Changed / 12 | Confirmed fixes | IoU | F1 at 5 px | F1 at 2 px | Calls including A | Median total | Median added review | Total p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A · Original | — | — | 98.412% | 89.980% | 72.700% | 12 | 17.24 | — | 24.91 |
| B · Fixed | 1 | 0 | 98.405% | 89.980% | 72.095% | 24 | 31.42 | 14.88 | 41.93 |
| C · Adaptive | 0 | 0 | 98.412% | 89.980% | 72.700% | 30 | 39.36 | 22.69 | 57.73 |

The experiment used **42 of 48 authorised billable attempts**. A used 12,
B added 12 and C added 18. Six adaptive reviews used a second turn.
All 42 provider responses finished with `STOP`. There were no transport
failures, retries or timeouts. The validator rejected 16 of 24 reviews.
Those rejections retained the original and count in the totals.

The three independent jobs are the units of comparison. TP17202 contributes
both regions to one job. Averaging paired differences within each job, then
taking the median across jobs, C added **28.83 s over A** and **10.60 s over
B**. The corresponding 95% job bootstrap intervals were 14.93 to 32.41 s
and 2.30 to 16.14 s. With only three jobs these intervals describe a small
development sample. The median job change in F1 was zero for every comparison.
The one regression is visible in the individual results below. With 12
pairs, nearest-rank p95 is the slowest observation. Machine time excludes
browser startup, editor HTTP transport and human work.

| Region, three repeats each | A and C F1 at 5 px | B F1 at 5 px | A and C F1 at 2 px | B F1 at 2 px | Median total seconds A / B / C | First-pass stretch misses at 5 px / 2 px |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| 251004 terrace | 73.00% | 73.00% | 37.51% | 37.51% | 21.74 / 38.21 / 53.39 | 7 of 9 / 9 of 9 |
| TP17221 | 95.10% | 95.10% | 73.34% | 70.91% | 19.24 / 37.72 / 46.60 | 3 of 9 / 6 of 9 |
| TP17202 north | 98.47% | 98.47% | 88.85% | 88.85% | 11.91 / 30.34 / 31.64 | 2 of 3 / 3 of 3 |
| TP17202 south | 93.35% | 93.35% | 91.10% | 91.10% | 9.58 / 20.86 / 23.53 | 3 of 3 / 3 of 3 |

All methods returned valid geometry with no missing components. Each had 39 extra and
23 missed turns at 5 px, and 66 extra and 50 missed at 2 px. Mean excess
area was 5,286 px² throughout. Mean missing area was 1,870 px² for A and C
and 1,974 px² for B. Mean boundary distance was 1.535 px for A and C
and 1.550 px for B. The mean of the sampled maximum distances was 7.19 px
for each. There was no verified physical tolerance.

## What reached the designer

- **TP17202 south failed the ambiguity check.** The signed-off exterior
  has four corners. A produced eight and reported `complete` without
  warnings on every run. The audit found a face change and short return
  every time. The continuous option lacked support across the gap. Both
  reviewers chose `keep` on all three replies, treating the ink as proof
  of genuine insulation returns. C returned `original_supported` three
  times, with no unresolved marker. B did this twice. Its third warning
  came from a rejected citation. The service must preserve uncertainty
  when visible connectors alone cannot establish the intended face.
- **TP17202 north also had a false endorsement.** Repeat 2 retained a
  seven-vertex perimeter that missed the straight abutment at both
  tolerances. C confirmed it. A still carried a general connection warning.
  The stretch diagnostic counts four missed warnings for C at 5 px across
  the two regions. It checks for a local deferral, so these four should
  not be reported as four independently assessed material errors.
- **TP17221 repeat 1 regressed under B.** The sole selectable change
  continued the existing-wall leg by 1.38 px and shifted the long edge
  inward. This gave 13 stored vertices instead of 12, with unchanged
  significant-turn counts. Missing area increased by 1,255 px².
  IoU fell from 99.158% to 99.072%, F1 at 5 px from 95.500% to 95.493%,
  and F1 at 2 px from **73.47% to 66.20%**. The east return already passed
  at 5 px. At 2 px the revised path still missed that stretch and the
  adjoining hip. Both reviewers selected the same candidate. The genuine
  west return matched in every arm and repeat at both tolerances.
- **251004 remained the weakest region.** All nine initial views lacked
  stable anchors. Six extra inspections covered previously skipped issues
  with raster evidence only. None recovered a selectable path. The
  [November ASHP correction](real-world-correction.md) remains a valid
  example of path availability on a different starting geometry.

## Where the reviews stopped

The eight [confirmed stretches](development-outline-review.md) across three
repeats gave 24 comparisons per arm, including the genuine west return.
The same labels and 16 px association distance were used at both tolerances.
The [private decision audit](private/outline-review/20261216-live-v8bak7s0/offline-check-ue_zo_mi/audit.json)
reproduced both reviewers' observations, image hashes and terminal outcomes
from the frozen inputs and raw replies. It tested paths in isolation on copies
of the original state before consulting the labels. This added no provider
calls and did not affect capture timings.

| Check per review policy | 5 px, primary | 2 px, stricter |
| --- | ---: | ---: |
| Mismatches on A | 15/24 | 21/24 |
| Audited | 15/15 | 21/21 |
| Covered by usable inspections | 15/15 | 20/21 |
| Correct selectable alternative | 0/15 | 0/21 |
| Confirmed fixes delivered | 0/15 | 0/21 |

The tighter uncovered stretch was the 251004 ASHP head on repeat 2.
No eligible case had a correct path, so the probability of choosing a
correct option when offered is unknown.

**Search.** The two policies shared 24 initial views. Twenty-three had no
selectable change. The first blockers were nine unstable anchor pairs, six
unsupported extensions, three original-only searches, three unsupported gaps
and two competing boundaries. Each policy saw nine rejected alternatives
and one selectable alternative. C used 19 path comparisons and eight
additional inspections. All eight targeted previously skipped issues at
source resolution, six on 251004 and two on TP17221. Each lacked complete
vector coverage. C requested no high-detail PDF.js tiles and found no new
option. It left three issues uninspected, compared with eleven for B.

**Validation.** Nine B and six C reviews ended with
`unknown_review_evidence`. All 78 offending citations referred to original
joins shown in the current view. The [boundary assessment](../../backend/app/outline_review_boundary.py)
exposes an evidence ID on each original join but only requires those IDs
for changed routes. The [review tools](../../backend/app/outline_review_tools.py)
register the required IDs. An optional original join can therefore appear
in the observation while remaining outside the accepted evidence set.
One such citation rejects the whole decision batch. One more C response
on TP17202 north repeat 1 exceeded the 500-character explanation limit
with 535 characters. All 42 provider calls completed, but only **8 of 24**
review decisions passed the contract and validation checks.

In a separate offline check, allowing only those exact current original
join IDs on the corresponding issue changed the 15 citation failures to
12 unresolved reviews, two endorsements of incorrect abutments and one
revision. The revision reproduced B's worse TP17221 vertices exactly.
No other evidence checks changed. This explains why a citation fix alone
would make the wrong recommendation easier to deliver.

B had nine inconclusive outcomes, two confirmations and one revision with
outstanding issues. C had eight inconclusive outcomes and four confirmations.
The scorer counts an outstanding issue on a revised result as deferred, so
the totals were 10 for B and 8 for C. A validation fallback gives no credit
for a correct judgement about a disputed face.

## Scope and verification

Run `7080b3ca5db0` used build `805ad912`, Google Gemini `gemini-4-neon`
with low thinking, PDF.js 4.10.38 at scale 2, v8, Shapely, inner parapet,
empty guidance and uncalibrated `outline-review-2`. The authorised run
covered four reviewed regions, three repeats and A/B/C only. The optional
equal-budget arm D was omitted. Each policy had the same first pass,
audit and starting observation and images. The review service ran in
memory with a 90 s review deadline and at most three attempts including
the first pass per policy. No editor proposal was applied.

All four signed-off exteriors and input hashes matched the Development
files. Only the approved input imagery and review context went to Gemini.
Reference answers and stretch labels stayed local. The separate validation
pack audit found ten matching hashes, eight pending jobs, two reference-only
jobs and zero eligible jobs. No held-out case was sent, scored or used for
tuning.

Before capture, 128 outline review tests and 86 reference tests passed.
A fresh offline control (`97d7d22e3b6d`) preserved all 12 Phase 6 originals
and reproduced 93.05% F1 at 5 px and 73.06% at 2 px. The earlier draft
77.4% figure predates TP17221 registration. The live run used fresh
PDF.js imagery and replies. Comparing arms within a pair isolates the
review effect. Differences from the historical replays also include
changes to the input imagery and first pass.

## Offline check after the fixes

**The revised service preserves all 12 first passes and flags the disputed
joins. It still offers no confirmed correction on this set.** The
[private replay](private/step-4/fixes-ascm27gs/audit.json)
used the same saved B and C replies, review IDs, v8 rings and initial images.
PDF.js supplied the additional native windows locally. The scorer checked
the signed-off stretches after candidate generation. There were zero new
provider calls. A fresh model might choose differently given the revised
instructions, rejection reasons and evidence.

| Check | Original live capture | Same replies through revised code |
| --- | ---: | ---: |
| Reviews rejected for unknown evidence | 15/24 | 0/24 |
| Reviews rejected for overlong prose | 1/24 | 0/24 |
| Unqualified TP17202 confirmations, both policies | 6 | 0 |
| TP17221 changes that reduced accuracy | 1 | 0 |
| Adaptive follow-ups with complete native coverage | 0/8 | 8/8 |
| Correct options per policy at 5 px and 2 px | 0/15 and 0/21 | 0/15 and 0/21 |

Fourteen batches finished with unresolved sections. The validator blocked
eight attempted confirmations on TP17202 and both attempted TP17221 edits.
The difference between six delivered confirmations and eight attempts is
the two replies previously rejected for their citations. All 24 outcomes
retained the original. No mismatch went unflagged at either tolerance.

- [Boundary checks](../../backend/app/outline_review_boundary.py) identify a
  wall stroke spanning either end of a short connector. This requires a
  designer check even when the connector is drawn. A parallel refit must
  preserve the directions at both fixed anchors. The same checks apply to
  point chains. The genuine TP17221 west return survived all three repeats.
- [Evidence validation](../../backend/app/outline_review_tools.py) accepts
  original join IDs from the current view while still requiring all
  mandatory transition evidence. Stale, cross-issue and fabricated IDs
  remain invalid. The [parser](../../backend/app/outline_review_parser.py)
  substitutes a short warning for overlong prose only in a deferral-only
  batch. The 500-character limit still applies to every returned issue.
  The [scorer](../../backend/roi_reference/outline_review_stretches.py)
  now distinguishes a valid, explicit deferral from an omitted or rejected
  decision when awarding judgement credit.
- [Source inspections](../../backend/app/outline_review_service.py) request
  native evidence across the owning section on its first inspection and
  retain the requested focus for the image. All eight recovered windows
  still lacked two stable anchors. The reviewer cannot infer a reliable
  second wall from more strokes alone.

The separate [November ASHP control](real-world-correction.md) still delivered
the confirmed correction at 5 px and 2 px. The 12 December controls preserved
the Phase 6 outlines at both tolerances. Neither control enters the live totals.
All 432 backend tests and 87 reference tests passed.

## Decision and next checks

Keep both pilot flags off. The next engineering problem is finding two
independently supported wall lines when a whole perimeter is disputed.
Keep the genuine west return, ASHP correction and both TP17202 abutments
as regression cases. Another live comparison would be needed to assess
the new prompt and measure the extra browser work.

Reserve unseen jobs for Step 5 after approval and agreed cost, p95
and physical limits. The [blind study](outline-review-benchmark.md#blinded-study-and-offline-scoring)
has 36 blank tasks, with four tasks per method per placeholder slot.
There are no designer assessments, independently timed approvals,
rebuild counts, materiality judgements or reconciled billing receipts.
The time-saving targets and actual USD costs remain unknown.

### Recheck this capture offline

The [frozen run](private/outline-review/20261216-live-v8bak7s0/complete.json),
[verification script](private/step-4/verify_decisions.py), drawings,
study key and replies are in the ignored private directory. Keep that
directory local. These commands verify the existing run and create fresh
private reports without contacting Google. The ordinary score reads the
frozen reviewed exteriors. Use the original build for the exact diagnostic,
which checks the captured source hashes. Use the [replay script](private/step-4/recheck_fixes.py)
on the revised build for the offline check above.

```powershell
$python = "backend/roi_reference/.venv/Scripts/python.exe"
$private = "docs/roi-evaluation/private"
$run = "$private/outline-review/20261216-live-v8bak7s0"
& $python -m backend.roi_reference outline-review-score --run $run
# On build 805ad912
& $python "$private/step-4/verify_decisions.py" $run
# On the revised build
& $python "$private/step-4/recheck_fixes.py" $run
```
