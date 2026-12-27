## Overall recommendation

I agree with the direction of the supplied analysis. I recommend progressing to a **second-generation direct CAD agent that combines AI architectural interpretation, deterministic construction geometry and designer-approved insulation rules**.

The existing experiment established that the agent can construct accurate, editable polygons. The next objective should be improving its ability to determine which construction geometry defines the insulation scope.

I would retain v8 as the production system and develop this methodology independently.

## 1. An additional finding that changes the development priorities

While reviewing the analysis, I investigated the original TP17202 PDF and the agent's inspection implementation.

I confirmed that PDF.js can extract all four relevant architectural dimension labels directly from the original PDF. However, **every dimension label falls outside the agent's permitted high-resolution inspection region**.

| Dimension | Location relative to inspection region |
|---|---|
| North — 1494 | Approximately 38 px above |
| North — 3136 | Approximately 40 px to the left |
| South — 1569 | Approximately 31 px above |
| South — 3136 | Approximately 37 px to the left |

The agent could see these dimensions in the reduced-resolution whole-page overview, but could neither request detailed inspections of them nor retrieve them as structured measurement evidence.

This changes my earlier assessment slightly. The agent's limited use of dimensions was partly an architectural limitation of the experiment itself.

The restriction is implemented in [agent.py](backend/roi_reference/direct_cad/agent.py#L125).

I recommend addressing this first.

---

# 2. Recommended development roadmap

## Phase 1 — Establish designer-approved boundary interpretation rules

**Priority: Critical**

**Complete · 18 December 2026.** Sam, Design Architect, granted [TaperedPlus technical approval](Insulation-Boundary-Interpretation.md#taperedplus-technical-approval) for version 1.0 of rules B01–B08 for Development and designer-led use on live UK projects. Individual roof designs and software releases require separate approval.

| Architectural feature | Decision to establish |
|---|---|
| Parapet walls | Which construction face defines the insulation boundary? |
| Wall thickness transitions | When should the boundary remain continuous? |
| Structural projections | When should they create a recess? |
| Abutments | How should interrupted wall lines be interpreted? |
| Gullies and drainage details | When should local geometry be simplified? |
| Rounded corners | When should intersections be squared? |
| Existing structures | Which face should terminate the insulation? |
| Conflicting dimensions | Which evidence takes precedence? |

Each rule explains when it applies, illustrates contrasting examples and identifies exceptions and circumstances requiring designer confirmation.

These rules should be generalisable across projects. Known validation answers must remain excluded from the agent's generation instructions.

**Approved specification** · [Insulation boundary interpretation v1.0](Insulation-Boundary-Interpretation.md) · [Printable guide](../output/pdf/insulation-boundary-interpretation.pdf)

## Phase 2 — Implement architectural dimension intelligence

**Priority: Critical**

**Implemented and tested offline · 18 December 2026.** The [Phase 2 protocol and results](roi-evaluation/direct-cad-protocol.md#phase-2--architectural-dimensions) cover full-page inspection, independent dimension evidence, draft checks and the TP17202 South continuity test. The offline control removed both recesses. In Phase 8 the live agent retained the lower recess in all three attempts. Physical accuracy remains unverified.

Introduce two separate spatial boundaries within the system.

- **Drawing boundary** — The accepted roof region within which the agent can construct its insulation polygon.
- **Inspection boundary** — A wider area allowing the agent to investigate adjacent walls, dimensions, annotations and construction details.

The agent should be able to inspect the entire original drawing when necessary while retaining the selected roof as its drawing scope.

Then implement automated dimension processing that:

1. Extracts native PDF dimension text.
2. Identifies dimension lines, ticks, arrows and extension lines.
3. Associates measurements with construction faces.
4. Detects reliable drawing calibration where available.
5. Compares proposed geometry against associated measurements.
6. Investigates contradictions before finalising a polygon.

The existing [dimension verification module](backend/app/outline_review_dimensions.py) provides a useful starting point, although its current implementation depends on existing proposals and supported dimension styles. It will require adaptation for independent generation.

**Initial regression case:** TP17202 South.

The objective should be to establish whether dimensional and construction evidence can independently identify the continuous abutment and eliminate both false recesses.

## Phase 3 — Develop a deterministic wall-face and continuity engine

**Priority: Critical**

**Implemented and tested offline · 18 December 2026.** The [wall index](roi-evaluation/direct-cad-protocol.md#phase-3-wall-evidence) groups interrupted strokes, identifies parallel faces and distinguishes supported returns from possible steps. In Phase 8 the agent selected the intended terrace parapets consistently but repeated the same 2 px miss on the TP17221 return.

This is likely to be the most important technical development.

The current system largely presents the agent with individual PDF strokes. I recommend organising those strokes into meaningful construction relationships before asking the AI to interpret them.

The geometry engine should identify:

- Collinear and interrupted construction lines.
- Groups of parallel wall faces.
- Consistent offsets and potential wall thicknesses.
- Roof-facing sides.
- Connected and projected intersections.
- Lines continuing beyond apparent corners.
- Potential wall-face transitions.
- Genuine structural returns.

Each identified wall section should have a persistent identity that the agent can follow throughout the drawing process.

### Why this matters

On 251004 Terrace, all three agent attempts had access to the relevant competing construction lines. Nevertheless, one attempt selected neighbouring faces and achieved only 10.09% boundary F1 at 5 px.

The agent needs a consistent understanding of the relationships between these lines.

**Initial regression case:** 251004 Terrace, particularly the ASHP head, east upstand and green roof base.

## Phase 4 — Replace low-level tracing with construction-aware CAD operations

**Priority: High**

**Implemented and tested offline · 18 December 2026.** The [construction tools](roi-evaluation/direct-cad-protocol.md#phase-4-construction-operations) support all eight operations below. Ordered perimeters, manual edits and undo use the same sketch. Phase 7 exercises the long measured join through the ordered perimeter tool.

Retain the successful CAD functionality from the original experiment, but give the agent higher-level drawing and inspection tools.

| Proposed tool | Function |
|---|---|
| `inspect_wall_face` | Identify related construction lines and their relationships |
| `compare_wall_faces` | Compare continuity, offsets and roof-side evidence |
| `trace_wall` | Follow an established construction face |
| `inspect_junction` | Investigate adjoining walls and genuine returns |
| `read_dimensions` | Retrieve associated architectural measurements |
| `construct_corner` | Calculate justified intersections |
| `continue_boundary` | Extend a supported face across interruptions |
| `verify_boundary` | Check the selected face and dimensional consistency |

The agent should be able to express an intended operation such as:

> Follow the insulation-side face of the parapet to its intersection with the existing wall, maintaining continuity across the drainage detail.

The CAD engine would calculate the precise coordinates and validate the operation.

This should reduce the number of individual coordinate decisions required from the AI, although the improvement must be demonstrated experimentally.

## Phase 5 — Introduce intelligent verification and uncertainty management

**Priority: High**

**Implemented and tested offline · 18 December 2026.** The [five assessments and designer checks](roi-evaluation/direct-cad-protocol.md#phase-5-verification-and-designer-checks) preserve independent geometry findings and explicit model doubts. The frozen drafts exposed a missed precision check on a genuine return and a high combined warning rate. Phase 7 investigates both.

The original direct agent flagged all 11 incorrectly matched sections and all 13 correctly matched sections at 5 px.

That provides comprehensive warning coverage but little prioritisation.

I recommend maintaining separate assessments for:

- Geometric alignment.
- Construction identification.
- Boundary interpretation.
- Junction validity.
- Dimensional agreement.

Initially, these should use transparent evidence classifications instead of arbitrary numerical confidence percentages.

| Classification | Proposed behaviour |
|---|---|
| Supported | Retain the boundary |
| Conflicting evidence | Perform targeted investigation |
| Insufficient evidence | Request additional inspection where useful |
| Unresolved | Preserve the best-supported geometry and highlight the specific section |
| Invalid geometry | Prevent finalisation |

The agent should explain material uncertainty in language meaningful to a roof designer.

For example:

> The dimensioned roof width suggests a continuous abutment, but the architectural linework indicates a possible structural projection. Confirm whether insulation should extend across this section.

## Phase 6 — Optimise AI processing and operating cost

**Priority: Medium, following the accuracy improvements**

**Implemented and tested offline · 18 December 2026.** New Development captures use
[two interactions and a conditional detail request](roi-evaluation/direct-cad-protocol.md#phase-6-conditional-interactions).
Phase 8 measured cost, latency and accuracy for the complete workflow. All 12 direct attempts used two interactions. Production v8 is unchanged.

Approximately 99.1% of the direct agent's measured processing time occurred within AI requests and token-counting operations.

I recommend targeting a two-interaction workflow under ordinary circumstances.

| Interaction | Responsibility |
|---|---|
| First AI interaction | Interpret the architectural drawing and establish the intended construction boundaries |
| Deterministic processing | Construct and verify the precise polygon |
| Second AI interaction | Resolve identified conflicts and confirm the resulting geometry |
| Optional additional interaction | Investigate genuinely unresolved construction details |

The same agent should retain ownership of the drawing throughout execution.

This would preserve the direct methodology's independence from v8 and avoid introducing a separate AI reviewer.

## Phase 7 — Pre-benchmark validation

**Offline validation complete · 18 December 2026.** The [protocol, evidence and reproduction commands](roi-evaluation/direct-cad-protocol.md#phase-7-pre-benchmark-validation) cover the four approved Development regions. All 24 historical attempts replayed without differences. Production v8 remains unchanged. No new model proposals were generated.

| Question | Finding | Remaining risk |
|---|---|---|
| Can the wall tools construct TP17202 South? | The ordered perimeter used a 33.15 px measured projection and matched all four turns at 2 px. The ordinary wall limit stays at 12 px. | The projected join needs designer confirmation. |
| Why did North stop? | The measured stroke ends 91.47 px before the projected intersection. Two angled strokes follow. The control reports the 48 px limit and abstains. | A straight, slightly skewed abutment remains a live regression case. |
| Why did TP17221 pass verification? | The return follows connected ink. A second termination now triggers a local precision inspection in all three scripted confirmations. | The archived geometry still fails at 2 px. The inspection alone cannot establish the correct layer. |
| Why were 7 of 13 matches flagged at 5 px? | Automatic checks flagged three. Historical model doubts added four, including three on adjoining edges. | The combined rate of 53.8% remains above 25%. Measure fresh doubts separately from automatic inspections. |

## Phase 8 — Controlled live benchmark

**Live comparison complete · 18 December 2026.** The [Phase 8 results](roi-evaluation/direct-cad-phase8.md)
cover 24 fresh attempts on the four approved Development regions. All 36 generations
completed for an estimated $2.258397 under the $10 ceiling. Offline replay reproduced all
24 outcomes. The [protocol](roi-evaluation/direct-cad-protocol.md#phase-8-controlled-live-benchmark)
and [interactive comparison](roi-evaluation/private/direct-cad/live-6wqjfopi/comparison.html)
record the evidence.

| Fresh result | A · v8 | F · Direct CAD v2 |
|---|---:|---:|
| Valid proposals | 12/12 | 10/12 |
| Mean IoU | 98.37% | 82.30% |
| Boundary F1 at 5 px | 92.75% | 75.24% |
| Boundary F1 at 2 px | 69.41% | 66.71% |
| Median processing time | 15.14 s | 41.66 s |
| Estimated cost per attempt | $0.0395 | $0.1487 |

The agent matched the ASHP head in all three attempts. Two North attempts failed at
the same shallow join. The lower South recess and the TP17221 hip remained unresolved.
All three TP17221 east-to-south returns missed at 2 px without a final designer warning.
Keep production v8 in place.

---

# 3. Proposed system architecture

```mermaid
flowchart TD
    A[Original architectural PDF] --> B[PDF geometry and text extraction]
    B --> C[Wall-face grouping]
    B --> D[Dimension extraction]
    B --> E[Construction junction analysis]

    C --> F[Structured architectural evidence]
    D --> F
    E --> F

    G[Designer-approved interpretation rules] --> H
    F --> H[AI boundary interpretation]

    H --> I[Deterministic CAD construction]
    I --> J[Geometry and boundary verification]

    J --> K{Conflicting evidence?}

    K -->|No| L[Editable proposed outline]
    K -->|Yes| M[Targeted inspection by same agent]

    M --> N{Resolved?}
    N -->|Yes| I
    N -->|No or budget exhausted| O[Outline with specific designer checks]
```

The important architectural change is that the AI would receive structured information about construction relationships before commencing detailed drawing.

The agent would remain free to propose independent boundary geometry.

---

# 4. Recommended experimental evaluation

I would evaluate the improvements incrementally so we can identify which changes produce measurable benefits.

| Experiment | Methodology |
|---|---|
| A | Existing production v8 |
| B | Original direct CAD agent |
| C | Direct agent with expanded inspection and dimension analysis |
| D | C plus wall-face grouping and continuity analysis |
| E | D plus designer-approved interpretation rules |
| F | E plus conditional AI interactions and cost optimisation |

Each stage should first undergo offline geometry testing. Fresh model evaluations will be necessary to establish how the agent responds to new evidence and instructions.

### Mandatory regression cases

| Development case | Required outcome |
|---|---|
| TP17202 South | Resolve both false recesses or explicitly identify the unresolved interpretation |
| TP17202 North | Preserve the intended straight, slightly skewed abutment |
| TP17221 | Preserve genuine returns and improve the hip junction |
| 251004 Terrace | Consistently select the intended parapet faces |
| ASHP correction | Reproduce the successful boundary without introducing other errors |

TP17256 should become an additional development case once its five roof perimeters receive appropriate designer approval. Unseen validation projects should remain reserved for subsequent independent evaluation.

## 5. Proposed performance targets

These provisional targets were set before Phase 8. The two historical columns show the original 16 December benchmark. See the [fresh A versus F results](roi-evaluation/direct-cad-phase8.md) for the current comparison.

| Metric | v8 | Original direct CAD | Proposed target |
|---|---:|---:|---:|
| IoU | 98.32% | 98.59% | ≥99% |
| Boundary F1 at 5 px | 88.58% | 86.11% | ≥95% |
| Boundary F1 at 2 px | 72.27% | 76.34% | ≥85% |
| Median processing time | 16.56 s | 46.36 s | ≤25 s |
| Estimated cost per outline | $0.040 | $0.169 | ≤$0.08 |
| Valid polygons | 100% | 100% | 100% |
| Correct sections unnecessarily flagged | — | 100% | ≤25% |
| Unflagged material boundary errors | — | Unverified | Zero |

These are proposed targets, subject to agreement and experimental validation. Physical accuracy requirements should be established separately using verified drawing calibration.

The eventual commercial success measure should be **total designer time from requesting an outline to obtaining a correct, approved CAD perimeter**, including processing, inspection and manual corrections.

---

# 6. Next milestone

**Phase 9 · Performance assessment.** Use the frozen Phase 8 evidence to assess materiality and designer workload. Investigate the North failures offline first. Review the remaining South recess, TP17221 junctions and terrace offset against the approved rules. Physical tolerances and designer judgements remain open.

Any live run requires separate spending approval. Keep production v8 in place and defer the designer pilot until independent validation demonstrates a reliable improvement.
