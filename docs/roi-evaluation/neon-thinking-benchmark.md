# Gemini 4 Neon Thinking-Level Benchmark

Date: 2026-12-08. Status: **provisional**. This small-sample comparison
used the original drafts. See the [subsequent review](development-outline-review.md)
for the confirmed exteriors and updated low-setting replay.

**Decision: `ROI_THINKING_LEVEL=low`** (now the default). `low` matched or beat
`medium` on every scored task, at about a third of the latency and cost.
`high` is not usable with the current limits: it ran out of output tokens on
outlines and overran the 120-second outlet/penetration call limits.

## Method

All runs used `gemini-4-neon` with production settings: JSON mode, Shapely
clean-up, `ROI_MAX_OUTPUT_TOKENS=32768`, 120-second outlet and penetration call
limits, and up to 4 concurrent provider calls.

- **Outline benchmark (scored):** the existing `outline-capture` harness, run
  3 times per case on the 4 cases in
  [outline-manifest.json](outline-manifest.json), for each thinking level.
  Medium and high alternated round by round. Each capture records its
  `thinking_level`, and every level was scored separately with
  `outline-score`'s metrics on the live `production+shapely` variant.
- **End to end:** the in-process API with in-memory storage, never Supabase.
  For each of the 3 drawings it ran 2 roof-area detections, 1 outlet scan and
  1 penetration scan, using the reference outlines as scopes and the page's
  vector segments, as the frontend does.
  - Roof-area boxes were compared with each reference outline's bounding box.
  - TP17221 outlets were compared with the 5 drawn rainwater-outlet inlets
    (from `tmp/verify_tp17221_outlets.py`), with a match radius of 40 px.
  - Penetrations have no references, so only agreement between levels is
    reported.

In total there were 88 live calls, costing about $9.50 at $3 per million input
tokens and $15 per million output tokens (output includes thinking).

## Outline Results (`production+shapely`, 12 captures per level)

| Level | Failures | IoU (failures = 0) | Boundary F1 @2px | Boundary F1 @5px | Mean distance px | Median s | Max s | Median thinking tokens | Cost per call |
|---|---|---|---|---|---|---|---|---|---|
| `low` | 0 | 0.985 | 0.774 | 0.917 | 1.36 | 16 | 27 | 1,728 | $0.04 |
| `medium` | 0 | 0.985 | 0.739 | 0.866 | 1.49 | 48 | 138 | 6,409 | $0.13 |
| `high` | 3 | 0.739 | 0.665 | 0.706 | 0.91 | 174 | 256 | 22,594 | $0.36 |

- All three `high` failures are on 251004. Thinking used the whole
  32,768-token budget (`MAX_TOKENS`) and left no answer. On the 9 outlines
  `high` did return, IoU was 0.985, the same as the other levels. Mean distance
  averages successful outlines only, so `high`'s lower figure leaves out
  251004, the hardest case.
- Per case, Boundary F1 @2px for `low` / `medium` / `high`:
  - 251004: 0.463 / 0.294 / failed
  - TP17221: 0.832 / 0.849 / 0.850
  - TP17202 north: 0.889 / 0.901 / 0.899
  - TP17202 south: 0.911 / 0.911 / 0.911

  251004 varies a lot between runs, so read `low` as at least as good as
  `medium`, not as better.
- For context, the 13 `gemini-4-argon` JSON-mode captures from 2026-11-02
  score IoU 0.974, F1 @2px 0.648 and F1 @5px 0.782. Their prompt hashes differ
  from the current ones, so this comparison is not like-for-like.

## End-To-End Results (3 drawings per level)

| Level | Calls | Failed scans | Median s: roof area / outlets / penetrations | Slowest call s | Cost |
|---|---|---|---|---|---|
| `low` | 16 | 0 | 9 / 10 / 14 | 27 | $0.44 |
| `medium` | 16 | 0 | 17 / 24 / 24 | 62 | $0.89 |
| `high` | 20 | 3 of 6 outlet/penetration scans | 43 / 105 / 120 | 120 (8 calls cancelled) | $1.68 |

- **Roof area:** every box enclosed its whole reference scope at every level.
  IoU against the reference bounding box was:
  - 251004: 0.83–0.89 at every level
  - TP17221: 0.87–0.88 at every level
  - TP17202: 0.63–0.64 at `low`, 0.54–0.61 at `medium` and `high` (`low`'s
    boxes were tighter)
- **Outlets:** TP17221 found 5 of 5 at every level that completed, each within
  1.2 px. 251004 returned 1 outlet and TP17202 returned 2 at every level that
  completed.
- **Penetrations:** `low` and `medium` returned identical results: 5 vents on
  251004, 5 rooflights on TP17221 and none on TP17202.
- **`high` failures:** `provider_timeout` (HTTP 504) on penetrations for 251004
  and TP17221, and on outlets for TP17202. Both attempts of each scan hit the
  120-second call limit.

## Limits

- Four outline cases from three drawings, three runs each. That is enough to
  reject `high` and to rank `low` against `medium` on the same drawings, but
  not to claim accuracy in general.
- No penetration-heavy drawing such as TP17256, and no penetration references.
- The benchmark processes overlapped, so absolute latencies include shared
  load. All levels ran under similar conditions.
- Re-check `medium` if harder drawings show reasoning failures at `low`. Do not
  use `high` unless the call limits and `ROI_MAX_OUTPUT_TOKENS` are raised.
