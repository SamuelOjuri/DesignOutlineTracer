# TaperedPlus insulation boundary interpretation specification

**Direct CAD · Phase 1 · UK · Version 1.0 · 18 December 2026**

**Approved for Development and designer-led use on live UK projects.** Sam, Design Architect, approved version 1.0 on 18 December 2026. See the [TaperedPlus technical approval](#taperedplus-technical-approval) for the scope and limits of this decision.

**What to trace.** The field is the specified insulation laid across the roof. Trace its outside limit in plan where it meets the perimeter construction. Follow that same face through both ends of every run. **Turn only where the field changes extent.** Wall thickness, membrane upstands and changes of finish can leave that edge unchanged.

[Printable guide](../output/pdf/insulation-boundary-interpretation.pdf) · [Decision process](#decision-process) · [Eight feature rules](#eight-feature-rules) · [UK and international basis](#uk-and-international-basis) · [Review record](#review-record)

## Decision process

### 1. Establish the target

Record the nation, building use, project stage, roof identifier, level, accepted region, proposed works, roof build-up and layer in scope. Check whether the brief covers all field insulation or just the tapered package. A flat infill or separate gutter package can have a different extent. If layer limits differ, identify the one requested or seek clarification. Keep the selected [application convention](../backend/app/outline_service.py) explicit.

| Convention | Line to follow |
| --- | --- |
| `inner_parapet` · default | The roof-facing interface where field insulation stops against a wall, upstand or other perimeter restraint. At a free edge use the detailed end of the field. |
| `roof_deck` | The identified structural deck limit of this roof. Check overhangs and separate structures. |
| `outer_roof` | The identified outside extent of this roof, including its perimeter wall where shown. Check the specified treatment of trims and overhangs. |

The eight rules below address `inner_parapet`. For another convention, repeat the evidence checks at that convention’s face. Never change conventions mid-run to close a gap. If project instructions contradict the selected convention, resolve the selection first.

Draw a separate exterior for each disconnected field. Keep internal openings, rooflights, penetrations, outlet positions and cut-outs for their own reviews. Keep vertical upstand insulation, waterproofing, falls, board layouts, net quantities and compliance calculations separate. Record any junction that needs coordination even if the exterior stays unchanged.

### 2. Locate the same face in plan and section

1. **Check authority.** Check issue status, purpose, revisions, design responsibility and contractual precedence against the project register. Check the brief, approved changes, system details and warranty or certification conditions. Upload date and drawing scale alone cannot settle a conflict.
2. **Identify the construction.** On the coordinated roof plan, mark the roof side, detail call-outs and the two ends of the run. Follow the specified layer through the corresponding section or junction detail. Use the plan for location and the section for which layers meet. Confirm the detail applies to this roof, level, phase and system.
3. **Test competing lines.** Label each plausible face and trace it into both neighbouring junctions. Check offsets, returns, legends and dimensions. A unique, explicitly labelled field edge with consistent joins can support a proposal without a separate section. Unlabelled parallel lines require evidence that identifies the face. Stroke length, ink density and repeated model agreement alone cannot do that.
4. **Check each change.** Apply the relevant rule below. Distinguish a missing stroke from an actual break in the field. Check the entire run after resolving a local detail. Never use a benchmark pixel allowance, typical wall width or minimum notch size as a construction tolerance.

### 3. Decide and record

| Outcome | Evidence | Action |
| --- | --- | --- |
| **Trace** | One supported interface, located at both ends, with no unresolved contradiction. | Propose the evidenced run. Record the source and why alternatives were excluded. |
| **Review** | A plausible interpretation depends on a missing detail, uncertain face or proposed simplification. | Mark the span and alternatives for the designer. Keep any sketch provisional. Ask the feature-specific question below. |
| **Hold** | Authoritative evidence conflicts, a join cannot be located, scope is truncated or closure requires guessing. | Withhold the affected exterior. Request corrected information, a wider region or a recorded design decision. |

Use the most restrictive unresolved outcome for each component. Review or hold prevents treating that component as settled. A trace still requires normal designer review. A closed polygon proves only that its ends meet.

## Eight feature rules

These **TaperedPlus conventions** use the [published references](#uk-and-international-basis) to guide evidence checks. The public sources reviewed give no universal rule for choosing a PDF line, removing a recess or squaring a radius.

The original plan sketches are unscaled. **Heavy teal** shows the field edge, **pale fill** the field, **thin grey** other construction, **dashed amber** a feature to check and **blue** a dimension.

### B01 · Parapet walls and free edges

**Trace** the roof-side contact face of the field insulation. Where perimeter insulation or a kerb sits between the wall and the field boards, use the joint shown in section. If the field passes under the vertical piece, use its detailed termination beneath it. Coping, flashing and outside masonry can project past that point. At eaves check the edge restraint, profile or fascia detail before selecting a deck or trim line.

![A parapet with a separate lining stops the field at the lining. At a free edge the field stops at a kerb before the gutter.](insulation-boundaries/01-parapet.svg)

**Review** when several parallels close equally well or the joint is hidden. Ask *Which face do the field boards meet, and does the perimeter piece sit beside or over them?* Compare the Liquid Roofing and Waterproofing Association (LRWA) examples of an [insulated upstand](https://www.lrwa.org.uk/wp-content/uploads/2024/02/Warm-Roof-1-Minimum-300mm-Insulated-Upstand.pdf), [inverted parapet](https://www.lrwa.org.uk/wp-content/uploads/2024/02/Inverted-Roof-Typical-Insulated-Parapet-1.pdf) and [external gutter](https://www.lrwa.org.uk/wp-content/uploads/2024/02/Warm-Roof-2-Typical-External-Gutter.pdf). Use the system-specific detail for the job.

### B02 · Wall thickness transitions

**Continue** the established face if only the far leaf, cavity, cladding or cap changes. **Step** when the field contact face moves and a return or applicable detail locates the change. Compare the wall on both sides of the transition. Preserve a slight skew along a continuous run.

![A change to the outside leaf leaves the contact line straight. A shift in the roof-side face adds a return.](insulation-boundaries/02-thickness.svg)

**Review** a disappearing parallel or an offset with no explained connection. Ask *Which layer changes thickness, on which side, and where does the face return?* Never offset the whole wall to preserve a nominal thickness.

### B03 · Structural projections and recesses

**Retain** both returns around an edge-connected pier, nib or plinth that displaces the specified field at its own level. Verify the two tie-ins and the exposed face. **Continue** beneath an overhead projection or above a buried support only where the build-up confirms continuous field insulation. A freestanding internal plinth goes to the separate opening or obstruction review.

![An overhead canopy leaves a straight field edge. A pier at board level indents the field and keeps both short returns.](insulation-boundaries/03-projection.svg)

**Review** a symbol or plan footprint with unknown height or support. Ask *Does this object displace the field at this level, and is it attached to the perimeter?* A short return can represent a real exclusion.

### B04 · Abutments and interrupted lines

**Continue** through an annotation gap only when the same face is identified on both sides, its direction and position agree, and a detail or independent plan evidence confirms continuity. Record the inferred span. At a threshold, movement joint, higher roof or intervening wall, check for a change of construction. Keep separated fields distinct where the detail shows a break.

![A label obscures a confirmed continuous wall. A pair of raised kerbs separating fields prevents a join.](insulation-boundaries/04-abutment.svg)

**Review** if alignment is the only evidence. **Hold** if the crop hides an endpoint needed for closure. Ask *Does the layer pass through this junction or end separately on each side?* See the [LRWA raised-kerb movement joint](https://www.lrwa.org.uk/wp-content/uploads/2024/02/Warm-Roof-3-Typical-Movement-Joint-with-Raised-Kerbs.pdf).

### B05 · Gullies, sumps and drainage details

**Keep the perimeter** where a sump, outlet flange, cricket, valley, fall arrow or change of insulation thickness lies within the field. Retain the drainage feature for coordination. **Follow the actual termination** where a channel, edge outlet or separate gutter package cuts into or ends the specified layer. Check the section through the outlet as well as the adjacent undisturbed run.

![An internal sump remains in the drainage review. A separately detailed edge channel cuts into the specified package.](insulation-boundaries/05-drainage.svg)

**Review** any simplification that might hide a real exclusion, change outlet access or misrepresent the drainage path. Ask *Does the specified package continue through this detail, change thickness or stop at the channel?* Compare the [LRWA sumped outlet](https://www.lrwa.org.uk/wp-content/uploads/2024/02/Warm-Roof-6-Typical-Sumped-Internal-Outlet.pdf) with the external gutter in B01. Keep falls and outlet capacity for the drainage designer.

### B06 · Rounded corners and angled intersections

**Intersect** two verified straight field edges at their actual headings when the rounded stroke belongs to a cap, fillet, finish or symbol and the junction detail establishes a sharp meeting. A square corner requires evidence of perpendicularity. **Keep** a genuine radius, chamfer, diagonal or skew. Record curve endpoints and radius where given. If a polygon is required, use a designer-agreed approximation and retain the curve evidence.

![Rounding on a finish leaves a sharp junction between straight field edges. A radius on the actual field remains curved.](insulation-boundaries/06-corners.svg)

**Review** any unassigned radius, uncertain tangent, remote intersection or unagreed approximation. Ask *Which layer has the radius and where should the two field runs meet?* A hip or ridge within the field does not generate an exterior corner.

### B07 · Existing structures and limits of work

**Terminate** at the confirmed new-work interface against retained fabric. Check demolition, proposed works, survey and tie-in detail together. **Continue** across an old line only where its removal or overlay and the new extent are established. Existing roof adjacency, plant symbols, paving and green-roof finishes alone cannot establish a scope break. Check for a genuine change of package or upstand.

![A retained wall stops the new field. A removed wall shown for demolition lies inside the new continuous field.](insulation-boundaries/07-existing.svg)

**Review** unknown retention or an unverified tie-in. **Hold** where the site survey contradicts the proposed junction and affects the extent. Ask *What remains at installation, and where does the new insulated work end?* [Kingspan’s UK tapered service](https://www.insulation.kingspan.com/gb/en/campaigns/tapered-roofing-service) illustrates the role of surveys, existing obstructions and outlet positions.

### B08 · Conflicting dimensions

**Use a figured dimension for its stated span** in preference to measuring the drawing graphic, subject to project instructions. Trace both witness lines from their end marks to the identified faces. Confirm view, revision, datum, units, direction and whether the value is overall, chained, projected or true length. A wall-to-wall outside span and a clear inside span can both be correct.

![Two dimensions to different faces can coexist. Two incompatible values tied to the same faces require clarification.](insulation-boundaries/08-dimensions.svg)

- **Check** only like-for-like spans. Inspect a wider source view for clipped labels and witnesses while keeping geometry within the accepted region. Respect do-not-scale instructions. Require independently verified calibration for physical comparisons. Never calibrate with a dimension and then use it to verify itself.
- **Review** a missing witness, doubtful transcription or unexplained discrepancy. A unitless ratio may prompt inspection where the view permits it. Never infer a physical offset or move a face from that ratio.
- **Hold** an unresolved same-face conflict between controlling dimensions, details or verified survey evidence. Record both values and references. Never average them or stretch the polygon. Ask *Which issued dimension governs these endpoints, and is a revised detail or site check required?*

## UK and international basis

Use the British adoptions of relevant international standards for drawing interpretation and thermal assessment, alongside the applicable UK roof guidance. The following map separates published scope from how this project uses it. Public BSI catalogue entries, available scopes, government guidance and industry details were reviewed on 18 December 2026. Full licensed standards were not reviewed clause by clause. No external endorsement or statutory approval of the tracing rules is implied.

| Source and published subject | Use in this specification |
| --- | --- |
| [BS EN ISO 7519:2024](https://knowledge.bsigroup.com/products/technical-product-documentation-tpd-construction-documentation-general-principles-of-presentation-for-general-arrangement-and-assembly-drawings-1) covers construction drawing presentation. [BS EN ISO 128-3:2022](https://knowledge.bsigroup.com/products/technical-product-documentation-tpd-general-principles-of-representation-views-sections-and-cuts-1) covers views, sections and cuts. | B01–B07. Correlate the arrangement, section and detail before assigning a line to a layer. Distinguish construction at different heights. |
| [BS EN ISO 129-1:2019+A1:2021](https://knowledge.bsigroup.com/products/technical-product-documentation-tpd-presentation-of-dimensions-and-tolerances-general-principles) covers the presentation of dimensions and tolerances. | B02, B03, B06, B08. Identify the measured features. Contract precedence and permissible measurement error need separate project evidence. |
| [BS EN ISO 10211:2017](https://knowledge.bsigroup.com/products/thermal-bridges-in-building-construction-heat-flows-and-surface-temperatures-detailed-calculations) covers numerical assessment of thermal bridges. [BS EN ISO 6946:2017](https://knowledge.bsigroup.com/products/building-components-and-building-elements-thermal-resistance-and-thermal-transmittance-calculation-methods-1) covers component thermal resistance and transmittance. | B01–B05, B07. Refer breaks in insulation continuity and changes in build-up for thermal assessment. A polygon cannot establish thermal performance. |
| [BS 6229:2025](https://knowledge.bsigroup.com/products/flat-roofs-with-continuously-supported-flexible-waterproof-coverings-code-of-practice-1) concerns flat roofs with continuously supported flexible waterproof coverings. [BS 5250:2021](https://knowledge.bsigroup.com/products/management-of-moisture-in-buildings-code-of-practice-1) addresses moisture management. | B01–B07. Check the roof falls within the code’s scope. Coordinate junctions, moisture control and waterproofing with the specified system. Escalate unfamiliar systems before applying a typical detail. |
| [BS EN 12056-3:2000](https://knowledge.bsigroup.com/products/gravity-drainage-systems-inside-buildings-roof-drainage-layout-and-calculation) covers roof drainage layout and calculation within its scope. | B05. Preserve outlets, channels and overflows in the drainage review even when the exterior is continuous. |

The [LRWA examples](https://www.lrwa.org.uk/technical/downloads/) illustrate particular roof systems. [Bauder’s UK tapered design guidance](https://www.bauder.co.uk/flat-roof-solutions/insulating-flat-roofs/warm-roof-insulation) identifies inputs including roof shape, feature dimensions, drainage, heights and plant. Use them to identify information to request. Do not import typical dimensions, junctions or products into a project.

### Select the UK jurisdiction

Identify the applicable legislation, guidance edition, building type, work category and transition arrangements for each job. Check fire, moisture, drainage and energy implications where relevant. Record the project team’s chosen compliance route. These links are starting points for the responsible designer.

| Nation | Guidance to check |
| --- | --- |
| England | [Approved Documents](https://www.gov.uk/government/collections/approved-documents) B, C, H and L. Check [commencement and transitional provisions](https://assets.publishing.service.gov.uk/media/6a9eda6b1713677e47cb7e9b/Revised_ADs_MHCLG_Circular_04-2026.pdf#page=2) before applying a newly published edition. |
| Wales | [Welsh Approved Documents](https://www.gov.wales/building-regulations-approved-documents) B, C, H and L, including the applicable amendments. |
| Scotland | [Domestic or non-domestic Technical Handbook](https://www.gov.scot/policies/building-standards/monitoring-improving-building-regulations/), especially sections 2, 3 and 6. |
| Northern Ireland | [Technical Booklets](https://www.finance-ni.gov.uk/articles/building-regulations-technical-booklets) C, E, F1 or F2, and N, including applicable amendments. |

For example, England’s [Approved Document L, Volume 1, 2021 edition with 2023 amendments, paragraphs 4.14–4.19](https://assets.publishing.service.gov.uk/media/662a2e3e55e1582b6ca7e592/Approved_Document_L__Conservation_of_fuel_and_power__Volume_1_Dwellings__2021_edition_incorporating_2023_amendments.pdf#page=37) addresses insulation continuity and thermal bridges in dwellings. A thermally continuous junction may join horizontal and vertical pieces at different positions. **A requirement for thermal continuity cannot justify drawing through a pier.**

## Review record

Record the following against each disputed or inferred span. Keep the evidence with the project and reopen the decision when its source, layer, convention or revision changes.

| Field | Worked example · fictional |
| --- | --- |
| Job context | England, new dwelling, roof R, warm roof, field boards, `inner_parapet`, design review |
| Sources and location | Proposed plan P, revision 3, north run between grids A and B. Section S, revision 3, through the pier. |
| Observation | A projection interrupts the parapet line. The section stops the field at the pier. The plan shows both returns. The only figure spans the outside masonry. |
| Decision | **Trace · B01, B03, B08.** Keep both returns. The outside dimension cannot validate the clear width. Physical check unavailable. |
| Alternative and next action | A straight join would pass through the pier. Refer the insulation junction for thermal review. Record reviewer, date, disposition and any clarification reference. |

For **Review** or **Hold**, name the unresolved span, competing interpretations, missing evidence, question, decision owner and effect on scope. Attach the controlled reply before changing the disposition. If the pier’s height were unknown, the same plan would require **Review**. A conflicting approved section would require **Hold**.

### Adoption and verification

- **Development now.** Use B01–B08 for independent interpretation and offline tests. Keep the eight paired examples and their expected decisions on the evaluation side. Exclude project references, validation answers and case-specific fixes from generation instructions.
- **Before automating.** For each pair verify the distinct choices illustrated. Remove the deciding evidence and check that uncertainty is reported. Add a contradictory controlling detail and check for a hold. Repeat with a rotated plan and a change of convention. Require separate components, valid closure, no crossings and containment within the accepted region. Preserve source evidence for each decision.
- **For each live project.** Check the applicable full standards and project details. The responsible designer confirms the selected boundary, resolves exceptions and records the decision for that roof.

### TaperedPlus technical approval

**Approved by Sam, Design Architect, on 18 December 2026.** The approval covers version 1.0 of the Phase 1 insulation boundary interpretation rules B01–B08 for **Development and designer-led use on live UK projects**.

Individual roof designs require separate project approval. This decision does not authorise automated acceptance, a software release or a designer pilot.
