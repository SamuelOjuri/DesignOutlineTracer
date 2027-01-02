# Production Neon compared with default Carbon

Date: 2026-12-31. **Decision: keep `gemini-4-neon` at low thinking.** Carbon at its
defaults took about 11 times as long and cost about 9 times as much. It was not more
accurate overall, and one of its 26 requests returned no outline.

## What was compared

| Setting | Production | Carbon default |
|---|---|---|
| Model | `gemini-4-neon` | `gemini-4-carbon` |
| Thinking level | `low` | Not sent, so the documented default applies: `medium` |
| Output limit | 32,768 tokens | 65,536 tokens |
| Price per million tokens, input / output | $3 / $15 | $4 / $20 |

Everything else was the production v8 workflow: the app's prompt, crop, overview, JSON
mode, provider and parser, its two-attempt rule, Shapely clean-up and v8 fitting. The
two models were run as a pair for each region.

- **Development:** the four reviewed regions, plus the main roof of TP17256.
- **Validation:** the eight December regions from Phase 13, with their frozen input guidance.
- Every region has two runs per model, 52 requests in all. Five regions also have a third;
  the budget did not cover the rest. The tables use the two complete rounds.
- Regions 03 and 09 are scored against their drawings because their CAD references do not
  match them ([finding 8](outline-mask-experiment.md#findings)).
- Each region has equal weight. A missing outline scores zero.

## Results

| All 13 regions | Neon, production | Carbon, default |
|---|---:|---:|
| Usable outlines | 26/26 | 25/26 |
| Mean IoU | **0.927** | 0.877 |
| Boundary F1 at 2 px | **0.702** | 0.675 |
| Boundary F1 at 5 px | **0.799** | 0.747 |
| Met all three accuracy targets | **8/26** | 5/26 |
| Median time | **17.7 s** | 197.7 s |
| Slowest | **50 s** | 623 s |
| Requests over one minute | **0/26** | 21/26 |
| Mean cost per request | **$0.054** | $0.507 |
| Median thinking tokens | 1,814 | 18,928 |

The targets are 99% IoU, 85% F1 at 2 px and 95% F1 at 5 px.

| By set | Model | IoU | F1 2 px | F1 5 px | Median s | USD each |
|---|---|---:|---:|---:|---:|---:|
| Development, 4 regions | Neon | 0.983 | 0.717 | 0.886 | 14.5 | 0.040 |
| | Carbon | 0.982 | 0.805 | 0.931 | 141.5 | 0.387 |
| TP17256 main roof | Neon | 0.963 | 0.467 | 0.568 | 40.5 | 0.109 |
| | Carbon | 0.946 | 0.433 | 0.501 | 591.0 | 1.282 |
| December, 8 regions | Neon | 0.894 | 0.724 | 0.784 | 17.5 | 0.055 |
| | Carbon | 0.815 | 0.640 | 0.685 | 197.7 | 0.471 |

### Is the accuracy difference real?

Carbon minus Neon, by region, with 95% bootstrap intervals over the 13 regions:

| Metric | Difference | Interval | Carbon better / worse by over 0.01 |
|---|---:|---:|---:|
| IoU | -0.050 | -0.134 to -0.001 | 1 / 4 |
| F1 2 px | -0.027 | -0.120 to +0.063 | 2 / 5 |
| F1 5 px | -0.052 | -0.151 to +0.032 | 4 / 5 |

The edge scores do not separate the models. Most of the IoU gap comes from Carbon's
failure on region 06; without that region it is -0.012 (-0.031 to +0.001). There is no
evidence that Carbon is more accurate overall. Using all 62 requests, or the original CAD
references, gives the same conclusion.

### Where they differ

Ranges cover every saved run.

| Region | Neon F1 2 px | Carbon F1 2 px | Note |
|---|---:|---:|---|
| 251004 | 0.20 to 0.54 | 0.65 to 0.80 | Mixed: Carbon matched more edges at 2 px, but its worst error was larger (10 and 18 px, against 7 and 8 px) |
| Region 02 | 0.15 to 0.21 | 0.31 to 0.38 | Carbon closer on every measure; both poor |
| Region 07 | 0.99 | 0.74 to 0.85 | Carbon misplaced parts of a complex perimeter |
| Region 06 | 0.51 to 0.55 | 0 to 0.32 | Carbon returned nothing once |
| Region 01 | 0.22 to 0.34 | 0.06 to 0.16 | Guidance conflicts with the reference |

## Risks of switching

- **Running out of output.** On region 06 Carbon spent all 65,536 tokens thinking, for
  557 s and $1.32, and gave no answer. Nine of its 26 replies used more than production's
  32,768-token limit. Changing only the model name would put such requests at risk.
- **Waiting.** Nine of 26 Carbon requests took over five minutes. The app stops at 15.
- **The app cannot select Carbon today.** It is not in `ModelName` or the frontend contract.
- **Argon now means Carbon.** For existing projects, Google says it has routed
  `gemini-4-argon` to Carbon, at Carbon prices, since 15 December 2026. The app still accepts `gemini-4-argon`, so choosing it
  would bring this cost and delay.

## Limits

- Two runs per region, from 12 jobs. This is enough for cost and time, but small accuracy
  differences remain uncertain.
- TP17256 has no frozen region, so its box is the reference's bounding box plus 3% for
  both models. Its four narrow strips were left out.
- The December drawings had been studied before, although the v8 prompt was not changed.
- Carbon at `low` was not tested. It may be faster and cheaper; its accuracy is unknown.
- Outlines only. Roof-area, outlet and penetration detection were not compared.
- Costs use reported tokens at list prices. Actual billing may differ.

## Reproduce

Replies are kept under the git-ignored `docs/roi-evaluation/private/outline-model-trial/`;
capture skips any already saved. Total spend was $16.26.

```powershell
$python = "./backend/roi_reference/.venv/Scripts/python.exe"

# Offline. Prints every saved run, including the partial third round.
& $python -m backend.roi_reference model-trial-score

# Billable: sends the drawings to Google. Both caps are required.
& $python -m backend.roi_reference model-trial-capture --runs 2 --allow-live --max-calls 104 --max-usd 20 --env-file backend/app/.env
```
