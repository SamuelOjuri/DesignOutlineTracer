# Agentic roof outline review implementation plan

**Proposed for New Build, Step 3 · 13 December 2026 · baseline `tool-use` at `fb0370db`**

## 1. Product decision

Build **agentic review** into **Generate outline**. Keep the current first pass. Give the agent an overview of that proposal, the ability to choose which sections to inspect, and tools to compare different paths along the drawing. The geometry engine calculates every proposed vertex. The designer decides whether to use the result.

Keep the **fixed second pass** in the evaluation harness only. It will use the same evidence, geometry tools and validation rules, with its views selected in advance. This gives us a way to measure whether the agent's decisions about where to look save designers time.

The first release covers exterior insulation boundaries within one accepted roof region at a time, including multiple separate components. Keep the existing inner parapet, roof deck and outer roof conventions and job-specific guidance. Openings, outlets, drainage and export remain downstream. Do not add a general CAD command interpreter or let the agent operate the canvas.

**Success means less time from Generate outline to a correct, approved perimeter**, including waiting, inspecting and editing. A high area overlap score alone is insufficient.

Start with the [delivery sequence](#5-delivery-sequence) for the implementation backlog and the [benchmark design](#6-benchmark-design) for the release decision.

### Why this design

| Evidence from the assessment | Implementation consequence |
| --- | --- |
| The [December benchmark](roi-evaluation/neon-thinking-benchmark.md) reported 0.985 area overlap and 0.774 boundary F1 within two source pixels against the original drafts. | Keep the current fitter as a baseline. Score the positions and meaning of individual sides and turns. |
| In the offline replay, all three TP17202 south runs returned the same eight vertices without warnings. The dimension-based draft has four. [Earlier investigation](roi-evaluation/tp17202-generated-outline-assessment.md) found a similar failure. | Inspect suspicious steps even on a `complete` proposal. Allow an alternative to change the number of turns between anchors. |
| At 20 of 26 known draft corners the editor found a nearby endpoint or finite intersection at two pixels. Three had a projection only and three had no target. | Distinguish visible, projected and inferred corners. This test started at known answers, so it measures target availability only. |
| [TP17221](roi-evaluation/tp17221-cad-corners.md) has genuine steps. [251004](roi-evaluation/251004-perimeter-verification.md) has competing faces and internal transitions. | Test the cost of removing true returns as carefully as the benefit of removing false ones. Never force rectangles or always select the innermost line. |

## 2. Designer experience

1. The designer selects an accepted region, boundary convention and optional guidance. With the pilot enabled, **Generate outline** explains that review may send extra local drawing images. One action starts the workflow.
2. Run [the existing outline service](../backend/app/outline_service.py) unchanged. Show its result as **Original proposal** while review proceeds. For `roi_too_tight` or `no_outline`, preserve the existing guidance and manual route. Do not ask the agent to invent a perimeter.
3. Show short progress messages such as *Checking boundary continuity*, *Inspecting the right abutment* and *Validating the outline*. Let the designer stop review and keep the original, or discard the entire proposal. Neither action edits the drawing.
4. Present **Original** and **Reviewed** at the same zoom. Highlight added and removed scope separately, outline unresolved sides with a labelled dashed stroke and provide **Zoom to issue**. Each issue explains the observed evidence, change and remaining uncertainty. Use text and line style as well as colour.
5. Let the designer choose one whole proposal, explicitly select any existing outlines to replace, then choose **Use outline**. Apply once. Preserve **Discard**, latest-edit undo, manual Adjust, Snap to line and Redraw. Do not offer unchecked combinations of individual changes in the first release.

If review keeps the original, show one outline with a short reason. If a review fails, show that the displayed result is the original. A cancelled or stale run must never replace a newer result.

## 3. Agent and geometry workflow

```mermaid
flowchart TD
    A[Generate outline] --> B{Usable first pass?}
    B -->|No| C[Adjust region or trace manually]
    B -->|Yes| D[Preserve original and inspect every ring]
    D -->|No risk found| E[Show original]
    D -->|Review needed| F[Agent examines labelled sections and paths]
    F -->|Request tools| G[Query strokes, render detail or preview a route]
    G -->|Return observations within budget| F
    G -->|Limit or error| H[Keep original and flag unresolved issues]
    F -->|Keep or defer| H
    F -->|Select paths| I{Combined geometry valid?}
    I -->|No| H
    I -->|Yes| J[Compare original and reviewed outlines]
    E --> K[Designer chooses whether to apply]
    H --> K
    J --> K
```

### 3.1 Establish the review context

Freeze the accepted region, policy, notes, source identity, revisions, base request and fitted output. Use the pristine page for imagery and a separate overlay for labels. Retain both the fitted ring and the cleaned `proposed_points`. The latter is already processed and cannot reproduce the raw model output.

Run a deterministic check over **every** exterior ring. Give each edge and corner a stable identifier within this run. Mark unsupported or ambiguous sides, parallel faces, gaps at corners, short offsets that return to the prior alignment, unexpected face changes and conflicts with visible dimension witnesses. Group consecutive issues, including across the closing edge. Include both ends of the disputed side and its neighbours. Rank by potential scope impact and conflicting evidence. Use a deterministic tie-break independent of ring start and winding.

Give the agent a small page overview, labelled region image, compact list of issues and reliable anchors, and initial close-ups of the highest-ranked sections. Precompute snap targets, candidate paths and validation previews for these sections so the first turn can already make a decision. The agent can inspect **any** side in the region, including one the initial checks missed. A clean outline with no detected risks can skip additional model calls. Record the skip and audit a sample of skipped jobs during evaluation.

### 3.2 Make the tools callable

Create a separate review prompt, provider method and strict action schema. The current [outline prompt](../backend/app/prompts/outline-system-v1.txt) forbids tool use and [the provider](../backend/app/gemini.py) disables automatic function calling. Keep those settings for the first pass. For review, use an application-controlled loop of validated JSON actions and typed results. This avoids depending on a provider-specific tool executor.

| Proposed operation | What the agent chooses | What the application returns |
| --- | --- | --- |
| `inspect_section` | Component and edge, corner or span IDs, context width and detail level | Pristine crop, labelled overlay, locator on the region, source transform and evidence quality |
| `find_snap_targets` | A viewed section and target kinds | Stable point and stroke IDs, endpoints, finite crossings, projections, gaps and clipping flags |
| `compare_paths` | Two anchors on the same ring, the directed section to replace and an evidence window | Original path and a bounded set of alternatives with turn counts, face continuity, support, unsupported lengths and conflicts |
| `preview_polyline` | One candidate ID or an ordered chain of allowed point IDs between those anchors | A temporary draft, enlarged overlay and whole-ring validation including added and removed area |
| `finish_review` | Keep, choose a validated route, or flag each issue for a designer, with brief reasons and evidence IDs | A final server-validated proposal or the unchanged original with review notes |

**Turn sequence.** The agent can finish immediately or request a batch of inspections, target searches, path comparisons or previews. A request for a closer view can include a search and comparison in that section. The controller resolves dependencies and returns the images, candidates and checks together. Feed observations back to the model so it can change course. On the last permitted turn, expose only the final decision. Always validate the final selection again. Treat omitted issues as unresolved.

Accept only declared operations, bounded parameters and IDs issued for the current run and draft revision. Reject arbitrary coordinates, fabricated evidence, instructions in drawing text and attempts to act outside the selected scope. Return a concise explanation supported by reason codes and evidence references.

### 3.3 Construct and validate candidate paths

- Work in immutable **source-page pixels**, with top-left origin. Keep crop-normalised model coordinates, PDF user space, display zoom and real-world units distinct. Use local edge directions so diagonal and rotated roofs behave consistently.
- Index the local strokes using the existing [spatial index pattern](../backend/app/penetration_geometry.py). Split at finite intersections and T-junctions. Deduplicate coincident strokes with source provenance. Preserve short connectors. Distinguish clipped ends, projected points and extended-line intersections from true endpoints. Compare results with [editor snapping](../src/utils/polylineRedraw.ts) on common fixtures.
- Choose two stable anchors **outside** the disputed run. Search the local stroke graph for simple paths in a bounded corridor. Include the unchanged path and, where supported, a continuous face, an alternate parallel face or a real return. Cap graph work and candidate count. Report ambiguous or truncated searches. A nearby dimension, hatch or leader cannot qualify on length alone.
- For an obscured corner, evaluate a short extension or continuous-side hypothesis separately. Require matching side directions and corroborating evidence such as dimension witness lines tied to the same faces. Mark inferred spans explicitly. With insufficient evidence, show the conflict and keep the original. Never convert a printed number into an offset without an independently verified scale.
- Splice into a copy using the specified directed path, including wraparound. Changes may add or remove turns. Lock untouched vertices. Reject overlapping edits or incompatible changes to a shared anchor. Compose independent edits against the same original and validate the **combined** result. Do not accumulate a fresh movement allowance at each turn.
- Check implicit closure, finite unique vertices, winding, nonzero area, self-intersections, component separation, region containment and the existing limits of eight exterior rings and 3-128 points per ring. Recompute support for changed and neighbouring sides. Reuse the checks in [outline geometry](../backend/app/outline_geometry.py) and [perimeter verification](../backend/app/outline_verification.py) without running a second unrestricted cleanup over the whole roof.
- For the pilot, retain v8's 4% net-area and 4% symmetric-difference limits against the cleaned proposal for each changed component, plus its bounded displacement checks. Also report the difference from the fitted original. A candidate outside these limits can explain a discrepancy but cannot become the recommended geometry. The limits constrain drift. They do not certify accuracy.

**Worked case.** For TP17202 south, mark the two small steps on the same abutment even when all eight sides have strong vector support. Inspect both returns, the full wall and any associated dimension witnesses. Compare the stepped path with a continuous side between unaffected anchors. If the visible evidence cannot distinguish them, keep the original and flag both steps. The acceptance test must also preserve an otherwise similar roof with two genuine returns. Never supply the validation drawing, expected side count or job name to the model as an answer.

## 4. Browser and API design

### 4.1 Supply detail on demand

The browser retains the original file in [NewBuildApp](../src/components/NewBuildApp.tsx). The upload component can be unmounted by Step 3. Reopen the retained file by `document_id` using fresh bytes, then request PDF.js page `page_index + 1`. Keep it open only for the active review.

1. Use [OutlineCropSource](../backend/app/outline_geometry.py) first when the original page PNG contains more detail than the inference crop. This can recover detail lost when the TP17221 crop was reduced from 2,901 to 2,048 pixels wide.
2. If higher resolution or omitted linework matters, request a PDF.js render of a small section at a higher scale. Reproduce the source viewport, rotation and view box. Render directly to a bounded offscreen canvas using translation and scaling. Return the exact transform and inverse, accounting for fractional origins and rounded canvas dimensions. Keep the annotated editor canvas and original page hash untouched.
3. Extract local vectors using a review-specific mode of [pdfVectorSegments.ts](../src/utils/pdfVectorSegments.ts). Filter spatially **before** the existing page and length cutoffs, subject to independent work limits. Retain original stroke IDs and endpoints beyond the tile, with flags for genuine PDF clipping. Overlapping tiles must agree on shared IDs. For 251004 the current longest-first selection retained 2,000 of 11,040 eligible segments. Raising the global limit would still leave locality unresolved.
4. If the file is unavailable, extraction is truncated, or the page is a scan, return an explicit evidence status. Use the original PNG and raster evidence where possible. A magnified scan cannot create native PDF endpoints. Preserve uncertain curves and filled boundaries for manual review.

### 4.2 Version the review independently

Keep `POST /api/roi/v1/pages/{page_id}/outlines` and `outline-1` unchanged. Add `outline-review-1` under the same page prefix. The following routes are proposed additions.

| Request | Contract and effect |
| --- | --- |
| `POST /outline-reviews` | Start with a new review request ID and the exact original `OutlineInput`. Resolve the completed outline from the same owner and upload. Compare its stored fingerprint with the revalidated input. Use the server's original points. |
| `POST /outline-reviews/{review_id}/continue` | Supply a new request ID, the expected step number, a single-use continuation ID and requested evidence via multipart metadata and PNG parts. An explicit unavailable result is valid. |
| `DELETE /outline-reviews/{review_id}` | Cancel the review, invalidate continuations and release transient resources. Do not delete the uploaded page or original proposal. |

Use the start request ID as the review ID so cancellation is possible before the first response. A POST returns either `needs_evidence` or a terminal result. While the controller can fulfil tools locally, it continues inside the current request. A request for browser data ends the HTTP response and releases execution capacity. No polling or persistent browser connection is needed.

- **Identity** includes the review, base request, page, upload, image hash, region ID and annotation revision, region and geometry revisions, boundary convention and guidance digest. Validate on every transition and before application. The base response alone omits the region box, notes and original vector list. Use the original operation record, which outlives the short result cache.
- **Evidence request** includes step, expiry, requested source bounds, allowed resolution, vector requirements and byte limits. The browser verifies the request against the current page. The backend checks actual dimensions, format, bounds, transform and hashes before use. Image hashes identify bytes and cannot guarantee that a client rendered the correct drawing.
- **Terminal result** identifies `unchanged`, `revised` or `inconclusive`, with a validated set of rings when revised, per-edge support, issue locations, inferred spans, reason codes, omitted sections, warnings, area differences and run statistics. Keep review status separate from the base status. Adapt a selected result into the existing geometry checks without fabricating a new first-pass run. Keep revised and inferred sections visible for designer review.
- **Compatibility** requires matching Pydantic and Zod contracts. The current [request middleware](../backend/app/main.py) defaults unknown POST routes to 64 KiB. Give start and continuation explicit limits. Leave the 512 KiB outline route unchanged. Return compact metadata and overlays drawn from coordinates, keeping responses below the [client's 1 MiB limit](../src/integrations/roi/client.ts). Do not embed images in JSON.

### 4.3 Control cost, failures and persistence

These are proposed starting limits for the pilot. Measure them on held-out work before changing defaults.

| Resource | Initial limit and behaviour |
| --- | --- |
| Provider calls | Up to two review calls, with at most three paid attempts across first pass and review, including retries. Keep one decision turn in reserve before requesting additional evidence. Skip review when no allowance remains. |
| Evidence | Up to three initial views and two additional views per region. Limit each tile to 1,536 px on its longest side and 4,000 local strokes. Cap the start body at 1 MiB and each continuation at 12 MiB and 8 million decoded pixels total. Request smaller windows or mark incomplete evidence on overflow. |
| Search and actions | Up to eight tool actions per review and four paths per section including the original. Bound graph expansions and intersections per window. Stop on duplicate requests with no new evidence. |
| Elapsed time | Start with 90 seconds for review, including rendering, network waits and retries. Respect any shorter remaining page, session or overall operation deadline. On expiry retain the original and unresolved warnings. |

With a typical uncached first pass, the default permits one agent inspection turn and one decision turn. The first turn can choose an existing option immediately. The controller should support repeated observation and action cycles under a configurable cap. If the agent regularly encounters a second unresolved question, test a third review turn in the harness with an explicit four-attempt total cap. Record the cost of each policy.

Reuse [RoiService](../backend/app/service.py) ownership, request limits, provider slots, call ledger and storage. Reserve and flush each paid attempt before dispatch. Check the shared defaults of 12 calls per session and 100 per rolling day, including other detection tasks. Never hold a provider slot while awaiting a tile. Keep review call counts separate from `outline-1.run.provider_attempts`, which is capped at two. Do not use the detection follow-up counter.

- Persist a fingerprint per transition covering canonical metadata and actual part hashes. Atomically claim a continuation once. An identical retry with the same ID replays or joins the existing operation. Changed input or a competing continuation returns a conflict. Do not cache reviews across distinct runs in the pilot.
- Add the review response kind to operation types, snapshot dispatch and restore in `service.py`. Persist completed results, counts and minimal step metadata. Keep pending tile bytes and working graphs in memory with explicit expiry. Replay completed final results after restart. Mark interrupted or non-resumable intermediate runs as interrupted and fall back to the original without another paid call.
- Check cancellation before each call, on resumption and before publishing a result. Browser abort alone cannot stop shielded server work. An in-flight call may still incur a charge. Clear transient state on cancellation, deletion, expiry and shutdown. Store no raw tiles, PDF bytes, guidance or provider text in production logs.
- Treat invalid actions, repeat loops, timeouts, insufficient evidence or a failed final validation as an inconclusive review. Discard unvalidated partial edits. A stale context invalidates both proposals for that context. Keep manual tools usable if the provider is unavailable.

### 4.4 Integrate safely with the editor

Extend [useOutlineDetection](../src/hooks/useOutlineDetection.ts) with a review coordinator that keeps the original request and response together. Abort on page change, region change, boundary edits, changed guidance, meaningful scope edits or navigation. If scale starts affecting inference, include its fingerprint explicitly because [scope comparison](../src/utils/scopeGeometry.ts) ignores scale and redundant collinear vertices.

Keep [the proposal overlay](../src/components/newbuild/OutlineProposalOverlay.tsx) separate from accepted geometry. Preserve the Redraw completion lock during generation and proposal review. Reuse [prepareOutlineApplication](../src/utils/outlineSession.ts) and [the page reducer](../src/utils/roiSession.ts) to check other roofs, reconcile cutouts, remap or reset drainage as applicable, invalidate dependent reviews and apply a single undoable change. These editor checks remain necessary because the outline request omits other accepted roofs and openings.

Retain a page-session review record with the source proposal, applied geometry fingerprint, decisions and unresolved issues. Cutout operations can split components and reorder edges. Map evidence to the resulting geometry where unambiguous, otherwise keep it in the historical review only. Never attach stale warnings by edge index. Restore the matching record on undo. Leave project export formats unchanged.

## 5. Delivery sequence

The module names below are proposed where they do not already exist. Each phase should be independently testable. Phases 2 and 3 can proceed in parallel after the contracts in phase 1. The fixed benchmark shares those deliverables and does not block development of the agent.

| Phase | Work and primary files | Exit criterion |
| --- | --- | --- |
| **0 · Freeze the baseline** | Extend [outline_benchmark.py](../backend/roi_reference/outline_benchmark.py) and [outline_metrics.py](../backend/roi_reference/outline_metrics.py). Record baseline rings, warnings, true turns, supported spans and scope differences. Add synthetic paired cases. | Replaying the same stored reply reproduces the baseline. A deliberately wrong return fails a turn test even with high overlap. |
| **1 · Define contracts** | Add `backend/app/outline_review_models.py`, `src/types/outlineReview.ts` and `src/integrations/roi/outlineReviewContracts.ts`. Add shared valid and invalid fixtures, server and frontend flags, and a fake reviewer. | Both validators agree on every fixture. A mocked request can pause for evidence and finish. With flags off, generation sends no review traffic. |
| **2 · Build geometry tools** | Add `backend/app/outline_review_geometry.py` and `outline_review_tools.py`. Implement issue grouping, local indexing, candidate generation, draft splicing, combined validation and explanations. | Both the original and supported alternatives are available. The fake reviewer can change the turn count safely. Rotation, reversed winding, wraparound, conflicting edits and real returns pass. |
| **3 · Build the tile bridge** | Add `src/utils/outlineReviewTiles.ts`, extend [the PDF extractor](../src/utils/pdfVectorSegments.ts) and wire the retained file through New Build. Share the renderer with the evaluation harness. | A rotated, cropped, multi-page PDF round-trips points within 0.5 source px. Short strokes survive local selection. Repeated views agree and the source hash stays unchanged. |
| **4 · Run the agent** | Add `backend/app/outline_review_service.py`, separate review prompts and a provider adapter. Wire `main.py`, `service.py`, `config.py` and the ROI client. Exercise the state machine with scripted model replies. | A first observation leads to a model-chosen view and a different final path. Also prove no-change, abstention, invalid action, expiry, cancellation, concurrent replay and restart behaviour. |
| **5 · Deliver Step 3 review** | Add `src/hooks/useOutlineReview.ts` and a comparison panel. Integrate [OutlineGenerationPanel](../src/components/newbuild/OutlineGenerationPanel.tsx), overlays, selection and session history. | Mocked browser tests demonstrate compare, zoom, discard, explicit replacement, one-step undo and unchanged unrelated roofs. A late response cannot alter a new page or edited scope. |
| **6 · Benchmark and release** | Add `backend/roi_reference/outline_review_benchmark.py`, an opt-in capture command, offline scorer and results under `docs/roi-evaluation/`. Update [automatic outline documentation](Automatic-Roof-Outlines.md) and deployment settings. | Publish paired results, examples of regressions, cost and review time. Enable the agent only for the agreed pilot cohort after the gates below pass. |
| **7 · Candidate generation and boundary reasoning** | Follow the [Phase 7 implementation plan](Phase-7-Outline-Candidate-Generation-and-Boundary-Reasoning.md). Diagnose empty menus, choose editable sections, compare alternative faces and verify the evidence for adding or removing turns. | Demonstrate a correct selectable alternative on a confirmed development error, preserve genuine returns and explain unresolved cases before seeking a paid evaluation. The release gates still apply. |

**Phase 3 implementation.** [The tile bridge](../src/utils/outlineReviewTiles.ts) is local and demand-driven. When opted in, [outline detection](../src/hooks/useOutlineDetection.ts) retains the exact start input. For a validated `needs_evidence` response, `prepareReviewEvidence` produces continuation metadata and separate PNG blobs keyed by tile ID. Each batch reopens the retained file by content hash and closes PDF.js on completion or cancellation. Missing or incompatible files leave the original page raster available to the server.

The [offline tile command](roi-evaluation/outline-benchmark.md#offline-pdfjs-review-tiles) uses the same Chromium renderer without replacing the historical PDFium cache. The [browser regression](../tests/e2e/outline-generation.spec.ts) measures the position of actual rendered ink as well as the inverse transform on a rotated, cropped second page.

**Phase 4 implementation.** The [review controller](../backend/app/outline_review_service.py) audits the stored fitted proposal. A clean proposal can finish without a provider call. For a disputed perimeter the controller requests local evidence for up to three initial sections. The reviewer can finish immediately, use local tools, or request up to two more detailed views. Only the geometry service can construct and validate a revised proposal.

The [ROI client](../src/integrations/roi/client.ts) exposes `startOutlineReview(review.start, signal)`, `continueOutlineReview(batch, signal)` and `cancelOutlineReview(pageId, reviewId, signal)`. A continuation sends a multipart `metadata` field and one PNG per available tile. Retries reuse the same batch and request ID. DELETE uses a fresh signal if the POST has already been aborted.

The [operation ledger](../backend/app/outline_review_operations.py) checks the exact base input and upload, reserves paid attempts before dispatch and releases execution capacity during browser waits. The [settings](../backend/app/.env.example) default to two review attempts, three including generation and a 90-second deadline. Up to four reviews can retain temporary state across the service at once. Restart replays completed results and defers unfinished reviews without another provider call. Both review flags remain off by default.

The [scripted HTTP tests](../backend/roi_tests/test_outline_review_api.py) exercise a complete eight-corner proposal whose second view supplies a continuous alternative. The reviewed ring has four corners and the original remains available. [Controller tests](../backend/roi_tests/test_outline_review_service.py) also exercise local previews and invalid decisions. These synthetic cases verify control flow. They do not establish which path is correct on a real drawing.

**Phase 5 implementation.** With both review flags enabled, **Generate outline** shows the fitted original and starts the [review coordinator](../src/hooks/useOutlineReview.ts) for a usable proposal. **Stop review** keeps the original available. **Discard proposal** removes both previews. Changing the page, roof area, guidance, convention or geometry cancels pending work. The browser limits review to 90 seconds and respects earlier evidence deadlines.

The [comparison panel](../src/components/newbuild/OutlineComparisonPanel.tsx) requires a whole-proposal choice when a revision is available. **Zoom to issue** focuses on the disputed span. Switching versions preserves that view. Stripes mark added scope, cross-hatching marks removed scope, and labels identify unresolved and inferred sections. Differences are measured in source pixels squared before applying any existing cutouts.

**Use outline** checks the selected geometry and explicit replacements against the current page. [Review history](../src/utils/outlineReviewHistory.ts) keeps completed decisions in the page session and maps evidence to matching edges after cutout reconciliation. The latest generated-outline undo restores the previous drawing and review records together. Export formats are unchanged.

The [mocked browser tests](../tests/e2e/outline-generation.spec.ts) run with review enabled and disabled on separate local servers. They exercise two real PDF.js tile batches, comparison, discard, replacement, undo, cancellation during rendering and late decisions after switching pages or editing a roof.

**Phase 6 implementation · 15 December 2026.** The [paired benchmark](../backend/roi_reference/outline_review_benchmark.py) runs the production first pass once per repetition and gives each review policy the same initial evidence. The [evaluation guide and development results](roi-evaluation/outline-review-benchmark.md) cover the validation pack audit, offline replay, capped live capture, blinded study and release checks. Both fixed policies exist only in the harness.

The 12 scripted development replays exposed a limitation in the available routes. None of the original disputed spans offered a validated alternative in the initial menu. The supplied validation pack has eight pending jobs and two reference-only jobs. The pilot remains off pending approved references, live paired results, agreed limits and independently confirmed designer times.

**Phase 7 offline implementation · 15 December 2026.** The [section audit and bounded search](Phase-7-Outline-Candidate-Generation-and-Boundary-Reasoning.md) now separate edit permissions from close-ups. Each option reports support at both joins, changes of face, inferred lengths and any verified measurements. The service checks cited evidence again on selection and protects supported returns during point-chain previews. The optional Step 3 calibration uses `outline-review-2`. Existing v1 operations remain readable.

The [checkpoint replays](roi-evaluation/outline-review-benchmark.md#phase-7-replay-results) explain the empty menus and clear the dense graph limits. The final evidence checks retained all 12 December originals. Continue offline and keep both pilot switches off.

**Step 1 · 16 December 2026.** The [development review](roi-evaluation/development-outline-review.md) records Sam's sign-off on the four exteriors, the revised TP17221 registration and both tolerance checks. The same replies scored 93.05% boundary F1 at 5 px and 73.06% at 2 px. Phase 7 still offered no correct selectable change.

**Step 2 · 16 December 2026.** The [candidate failure investigation](roi-evaluation/candidate-generation-failures.md) found zero correct alternatives among eight rejections. All 42 follow-ups left the searches unchanged. A separate TP17202 south projection passes geometry in run 3 and matches at both tolerances. Step 3 requires independent drawing evidence before this can become a selectable correction.

**Step 3 · 16 December 2026.** The [real-world correction](roi-evaluation/real-world-correction.md) demonstrates one newly selectable, designer-confirmed stretch on the 251004 terrace. A separate November reply supplied two reliable wall lines. The corrected ASHP head passed isolated and final validation at both scoring tolerances. The west end still needs review. The original 12 December pairs stayed unchanged, including all three TP17221 west returns. This scripted result establishes path availability only. Live evaluation requires separate authorisation.

**Step 4 · 16 December 2026.** The [supervised live evaluation](roi-evaluation/supervised-live-outline-review.md) compared A, B and C on 12 fresh development pairs using 42 of 48 authorised attempts. Neither reviewer delivered a confirmed fix. B worsened one TP17221 perimeter. C retained every original and endorsed the incorrect TP17202 south returns without a warning on all three runs. Machine p95 was 24.91 s for A, 41.93 s for B and 57.73 s for C. The ambiguity check failed. Keep both switches off and investigate the decisions offline before a held-out evaluation.

**Step 4 follow-up · Offline.** The [replay after fixes](roi-evaluation/supervised-live-outline-review.md#offline-check-after-the-fixes) verified the same 24 reviewer replies with current-view citation checks and new boundary safeguards. The service flagged every measured mismatch and prevented the harmful edit. It offered zero confirmed corrections. Keep the pilot off while candidate availability remains unresolved.

## 6. Benchmark design

### Three paired comparisons

| Arm | Input and decision policy | Purpose |
| --- | --- | --- |
| **A · Current v8** | Current generation, Shapely cleanup, fitting and verification, followed by ordinary designer review. | Measure today's result and designer workload. |
| **B · Fixed second pass** | On eligible proposals, select up to three highest-ranked views by a frozen rule. Include the same candidate menus and deterministic previews used by the agent. Make one review call. No requests for new evidence. | Measure the value of extra context and explicit alternatives alone. Implement this as a harness policy only. |
| **C · Full agent** | Start from the same evidence as B. Permit the reviewer to choose additional sections, change zoom, search for candidates or preview a different path before deciding. | Measure whether adaptive inspection improves the final perimeter enough to justify its additional time and cost. |

1. **Pair the runs.** Generate each base reply once and use it for all three arms. Fix the model, thinking level, boundary policy, notes, renderer, first-pass settings, tool versions and validation limits. Apply the same eligibility rule to B and C. Include skipped and failed jobs. Start with the current configured model and low thinking level. For an equal-budget check, compare C with a preplanned two-call review using the same total tile and token ceilings. Keep this diagnostic separate from B.
2. **Separate development and evaluation.** Use the [reviewed references](roi-evaluation/outline-manifest.json) for TP17202 north and south, TP17221 and 251004 in development. Keep input ambiguities explicit and verify physical scale and tolerance before physical scoring. Reserve entire unseen jobs for evaluation. Include multiple regions, parallel parapets, genuine returns, roof-deck and outer-edge policies, diagonals, curves, scans, dense plans, partial linework and clipped regions. Freeze eligibility rules and targets before opening held-out results.
3. **Capture evidence consistently.** Historical benchmark images use PDFium and the production editor uses PDF.js. Capture a versioned PDF.js source and tile set for new comparisons. Keep drawings, recorded evidence and model responses in the ignored `docs/roi-evaluation/private/` directory. Keep references out of tool inputs. Existing first-pass captures support replay of geometry and scripted decisions. Measuring new agent choices requires fresh review calls. Require explicit live mode and an overall call cap for the harness.
4. **Measure the final task.** Repeat model runs and report paired differences by job, rather than treating repeated runs as independent roofs. Randomise presentation order and counterbalance designers to limit familiarity with each plan. Hide method names from assessors. Record time to an independently confirmed correct result, active editing time, elapsed waiting time, manual rebuilds and unresolved cases. Include failures and fallback work in the denominator.
5. **Diagnose the cause.** Track whether the correct section was inspected, whether the correct path existed in the candidate set, whether the agent selected it and whether validation accepted it. Report excess and missing area separately, IoU, F1 at 2 and 5 source px, boundary distance at the agreed physical tolerance, false and lost turns, wrong faces, missing components, unflagged errors, deferrals, model calls, cost and p95 latency. Break down performance by drawing type.

### Release gates

- **Engineering** — All existing and new offline tests pass. No change to manual or flag-off behaviour, no externally applied edit without designer acceptance, no duplicate paid call on retry, and no invalid or stale proposal reaches the drawing.
- **Geometry** — On the agreed test set, no added lost roofs, silently removed genuine returns or unflagged material scope errors versus A or B. TP17202-like ambiguity must be corrected with evidence or explicitly flagged. A flag counts as a deferral, never as a successful correction.
- **Value** — As a proposed pilot target, reduce median elapsed time to an approved perimeter by at least 15% against A and 5% against B, without increasing manual rebuilds. Agree acceptable cost, p95 latency and physical error limits with the design team before the held-out run. Report uncertainty by job. If results are inconclusive, extend the sample and leave the feature opt-in.

## 7. Test and rollout checklist

- **Geometry and model tests** cover real versus inferred intersections, short returns, parallel faces, clipping, raster fallback, repeated views, unknown IDs, omitted issues, mixed changes, final validation and warnings. Use synthetic plans and scripted provider responses in CI.
- **API and storage tests** cover cross-session requests, reuploads, exact multipart retries, stale continuations, deadline and budget exhaustion, deletion and restart. Test in-memory, SQLite and the existing mocked remote storage path. Verify older snapshots load.
- **Editor and browser tests** cover same-named files, page rotation, overlapping tiles, tile failure, cancellation while rendering, changed policy, no-op collinear edits, Redraw lock, cutout reconciliation and dependent opening and outlet review. Extend [outline-generation.spec.ts](../tests/e2e/outline-generation.spec.ts) under the current network guard. Exercise both flag states in [the ROI test configuration](../playwright.roi.config.ts) with independent server instances.

Run the existing suites after implementation, adding the new tests to their discovery paths.

```powershell
& ./backend/app/.venv/Scripts/python.exe -m unittest discover -s backend/roi_tests
& ./backend/roi_reference/.venv/Scripts/python.exe -m unittest discover -s backend/roi_reference_tests
npm test -- --maxWorkers=1
npm run typecheck
npm run lint
npm run test:e2e:roi
npm run test:e2e
npm run build -- --outDir .vite/outline-review-build-check
```

Deploy support for reading review records first. Keep proposed flags `ROI_OUTLINE_REVIEW_ENABLED` and `VITE_OUTLINE_REVIEW_ENABLED` off by default and respect the existing ROI and live-provider switches. Pilot with internal designers, monitor issue types, acceptance, correction time, call usage and remaining session budget for penetration and outlet scans.

For rollback, disable new review starts, stop pending work and return to the original Step 3 workflow. Keep a backend version that can read any stored review records until those records expire or are migrated. The benchmark stays available independently of the production flag.
