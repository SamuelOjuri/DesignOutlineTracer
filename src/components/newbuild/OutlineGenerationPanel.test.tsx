import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import type { OutlineResponse } from "@/types/outline";
import type { PageSession } from "@/types/roi";
import { syntheticPage, syntheticAnnotation } from "@/test/roi";
import { measuredResponse, outlineRequest } from "@/test/outline";
import { measuredProposals } from "@/utils/outlineSession";
import { OutlineGenerationPanel, type OutlineGenerationPanelProps } from "./OutlineGenerationPanel";
import { OutlineProposalOverlay } from "./OutlineProposalOverlay";

const points = [{ x: 200, y: 100 }, { x: 400, y: 100 }, { x: 400, y: 300 }, { x: 200, y: 300 }];
const result: OutlineResponse = {
  schema_version: "outline-1", page_id: "page-1", request_id: "request", source_image_hash: "a".repeat(64),
  roi_revision: 1, geometry_revision: 0, roi_id: "roi-1", roi_annotation_revision: 1, boundary_policy: "inner_parapet",
  status: "needs_review", proposals: [{ id: "proposal", points, proposed_points: points, warnings: [],
    edges: points.map((_, index) => ({ index, source: "vector", support: 1, ambiguous: index === 2 })) }],
  warnings: ["ambiguous_edges"], crop: { x: 100, y: 50, width: 500, height: 400, inference_width: 500, inference_height: 400 },
  run: { model: "gemini-4-argon", prompt_version: "roof-outline-v1", algorithm_version: "test", settings: {},
    duration_ms: 1, cached: false, provider_attempts: 1 },
};

function props(patch: Partial<OutlineGenerationPanelProps> = {}): OutlineGenerationPanelProps {
  const page: PageSession = {
    source: syntheticPage(), annotations: [syntheticAnnotation()], roi_revision: 1, geometry_revision: 0, revision: 0,
    pending: {}, used_request_ids: [], runs: [], history: [],
    drawing: { outlines: [{ id: "manual-1", page_id: "page-1", roi_id: null, points }], holes: [], outlets: [],
      drainage_edges: [], drawing_scale: { paperSize: "A1", scaleRatio: 50 } },
  };
  return { page, regions: page.annotations, regionLabels: { "roi-1": "Roof area 1" }, outlinedIds: new Set<string>(), roiId: "roi-1", onRoiChange: vi.fn(), policy: "inner_parapet",
    onPolicyChange: vi.fn(), notes: "", onNotesChange: vi.fn(), result: null, busy: false, feedback: null,
    generate: vi.fn(), cancel: vi.fn(), dismiss: vi.fn(), apply: vi.fn(() => null), undo: vi.fn(), canUndo: false,
    onReviewRegion: vi.fn(), ...patch };
}

it("requires an accepted region and only generates from an explicit action with a selectable boundary", async () => {
  const user = userEvent.setup();
  const callbacks = props({ regions: [], roiId: null });
  const { rerender } = render(<OutlineGenerationPanel {...callbacks} />);
  expect(screen.queryByRole("button", { name: /Generate .*outline/ })).not.toBeInTheDocument();
  expect(callbacks.generate).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Review roof areas" }));
  expect(callbacks.onReviewRegion).toHaveBeenCalledOnce();
  rerender(<OutlineGenerationPanel {...callbacks} regions={[syntheticAnnotation()]} roiId="roi-1" />);
  await user.selectOptions(screen.getByLabelText("Boundary to follow"), "roof_deck");
  expect(callbacks.onPolicyChange).toHaveBeenCalledWith("roof_deck");
  await user.click(screen.getByRole("button", { name: "Generate Roof area 1 outline" }));
  expect(callbacks.generate).toHaveBeenCalledOnce();
  expect(callbacks.apply).not.toHaveBeenCalled();
});

it("shows v9 dimension warnings and offers a separate review action", async () => {
  const user = userEvent.setup();
  const callbacks = props({ result: { ...result, warnings: ["dimension_face_conflict", "dimension_continuation_unresolved"] },
    requestReview: vi.fn() });
  render(<OutlineGenerationPanel {...callbacks} />);
  expect(screen.getByText(/Check the witness marks/)).toBeVisible();
  expect(screen.getByText(/where the dimensioned face ends/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Use outline" })).toBeEnabled();
  expect(callbacks.requestReview).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Request AI review" }));
  expect(callbacks.requestReview).toHaveBeenCalledOnce();
  expect(callbacks.apply).not.toHaveBeenCalled();
});

it("draws and zooms to the recorded fitted span and corner, with a specific check and action", async () => {
  const user = userEvent.setup();
  const check = { edge: 3, vertex: 0, start: .75, end: 1, category: "continuation" as const,
    source: "dimension" as const, code: "dimension_projection_limit",
    reason: "The wall stops 50 px short of this join.", action: "Check the far wall in the section detail." };
  const position = { edge: 1, start: .25, end: .3, category: "positioning" as const,
    source: "vector" as const, code: "boundary_position_unverified",
    reason: "The PDF line is offset.", action: "Check the precise line position." };
  const warnings = [check.code, position.code, "outline_repaired"];
  const proposal = { ...result.proposals[0], proposed_points: points.map(p => ({ ...p, x: p.x + 10 })), warnings,
    checks: [check, position], edges: result.proposals[0].edges.map(e => ({ ...e, ambiguous: e.index % 2 === 1 })) };
  const callbacks = props({ result: { ...result, proposals: [proposal], warnings }, zoomToWall: vi.fn() });
  const { container } = render(<>
    <OutlineGenerationPanel {...callbacks} />
    <OutlineProposalOverlay proposals={[proposal]} width={800} height={600} displayScale={2} />
  </>);
  expect(screen.getByText("Corner 1 · Dimension")).toBeVisible();
  expect(screen.getByText(`${check.reason} ${check.action}`)).toBeVisible();
  expect(screen.getByText("Fine positioning")).toBeVisible();
  expect(screen.queryByText(/ends too far from the highlighted join/)).toBeNull();
  expect(screen.getByText(/perimeter crossed itself/)).toBeVisible();
  expect(container.querySelectorAll("[data-outline-check]")).toHaveLength(2);
  expect(container.querySelectorAll("[data-outline-edge][stroke-dasharray]")).toHaveLength(0);
  const line = container.querySelector('[data-check-edge="3"] line[stroke-dasharray]');
  expect(line).toHaveAttribute("x1", "200");
  expect(line).toHaveAttribute("y1", "150");
  expect(line).toHaveAttribute("y2", "100");
  const join = container.querySelector('[data-check-vertex="0"]');
  expect(join).toHaveAttribute("cx", "200");
  expect(join).toHaveAttribute("cy", "100");
  expect(join).toHaveAttribute("r", "3");
  expect(container.querySelector('[data-check-category="positioning"] line[stroke-dasharray]')).toHaveAttribute("stroke-dasharray", "1 6");
  await user.click(screen.getByRole("button", { name: /Zoom to Corner 1/ }));
  expect(callbacks.zoomToWall).toHaveBeenCalledWith({ left: 200, top: 100, right: 200, bottom: 150 });
  expect(callbacks.apply).not.toHaveBeenCalled();
});

it("compares the whole measured wall with its two joins and only the projected part of a face", async () => {
  const user = userEvent.setup();
  const original = measuredResponse(outlineRequest(props().page));
  original.proposals[0].checks = [{ edge: 5, vertex: 6, start: 0, end: 1, category: "continuation", source: "dimension",
    code: "dimension_continuation_unresolved", reason: "The wall ends early.", action: "Verify the return." }];
  const callbacks = props({ result: original, chooseWall: vi.fn(), zoomToWall: vi.fn() });
  const { container, rerender } = render(<>
    <OutlineGenerationPanel {...callbacks} />
    <OutlineProposalOverlay proposals={original.proposals} wallComparison={{ original }} width={800} height={600} />
  </>);
  expect(screen.getByText(/both recesses at board level/)).toBeVisible();
  expect(screen.getByText(/Check the projected lengths.*20\.00 px/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Use outline" })).toBeDisabled();
  expect(container.querySelectorAll("[data-wall-join]")).toHaveLength(2);
  expect(container.querySelector('[data-check-edge="5"]')).toBeInTheDocument();
  expect(screen.getByText("The wall ends early. Verify the return.")).toBeVisible();
  expect(container.querySelectorAll("[data-scope-difference]")).toHaveLength(2);
  const projected = container.querySelector("[data-projected-length]");
  expect(projected).toHaveAttribute("y1", "300");
  expect(projected).toHaveAttribute("y2", "280");
  expect(screen.getByRole("img", { name: /Original outline/ })).toHaveAttribute("viewBox", "0 0 800 600");
  await user.click(screen.getByRole("button", { name: "Zoom to both options" }));
  expect(callbacks.zoomToWall).toHaveBeenCalledWith({ left: 180, top: 100, right: 380, bottom: 300 });
  await user.click(screen.getByRole("radio", { name: /Continue along measured wall/ }));
  expect(callbacks.chooseWall).toHaveBeenCalledWith("measured");
  expect(callbacks.apply).not.toHaveBeenCalled();
  rerender(<>
    <OutlineGenerationPanel {...callbacks} wallChoice="measured" />
    <OutlineProposalOverlay proposals={measuredProposals(original)} wallComparison={{ original, selection: "measured" }}
      width={800} height={600} />
  </>);
  expect(screen.getByRole("img", { name: /Measured outline/ })).toHaveAttribute("viewBox", "0 0 800 600");
  expect(container.querySelectorAll("[data-outline-edge]")).toHaveLength(4);
  expect(container.querySelectorAll("[data-outline-check], [data-outline-edge][stroke-dasharray]")).toHaveLength(0);
  expect(container.querySelector("[data-projected-length]")).toBeInTheDocument();
  expect(screen.queryByText(/The wall ends early/)).toBeNull();
  expect(screen.getByRole("button", { name: "Use outline" })).toBeEnabled();
});

it("preserves existing outlines by default and passes only explicitly selected replacements", async () => {
  const user = userEvent.setup();
  const callbacks = props({ result, apply: vi.fn(() => "Select the overlapping outline to replace it.") });
  render(<OutlineGenerationPanel {...callbacks} />);
  expect(screen.getByText(/orange dashed edges need review/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Use outline" }));
  expect(callbacks.apply).toHaveBeenLastCalledWith([]);
  expect(screen.getByRole("alert")).toHaveTextContent("Select the overlapping outline");
  await user.click(screen.getByRole("checkbox", { name: "Outline 1 (manual)" }));
  await user.click(screen.getByRole("button", { name: "Use outline" }));
  expect(callbacks.apply).toHaveBeenLastCalledWith(["manual-1"]);
});

it("blocks a truncated ROI proposal and allows cancellation and undo without regenerating", async () => {
  const user = userEvent.setup();
  const callbacks = props({ result: { ...result, status: "roi_too_tight" }, busy: true, canUndo: true });
  render(<OutlineGenerationPanel {...callbacks} />);
  expect(screen.queryByRole("button", { name: "Use outline" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Generating outline..." })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await user.click(screen.getByRole("button", { name: "Undo generated outline" }));
  expect(callbacks.cancel).toHaveBeenCalledOnce();
  expect(callbacks.undo).toHaveBeenCalledOnce();
  expect(callbacks.generate).not.toHaveBeenCalled();
});

it("renders canonical polygon coordinates and differentiates uncertain edges without changing geometry", () => {
  const original = JSON.stringify(result.proposals);
  const { container } = render(<OutlineProposalOverlay proposals={result.proposals} width={800} height={600} />);
  expect(screen.getByRole("img")).toHaveAttribute("viewBox", "0 0 800 600");
  expect(container.querySelector("polygon")).toHaveAttribute("points", "200,100 400,100 400,300 200,300");
  expect(container.querySelectorAll('[data-uncertain="true"]')).toHaveLength(1);
  expect(container.querySelector('[data-outline-edge="2"]')).toHaveAttribute("stroke-dasharray", "7 4");
  expect(JSON.stringify(result.proposals)).toBe(original);
});

it("explains a straightened boundary and highlights unresolved continuity for review", () => {
  const reviewed: OutlineResponse = { ...result, warnings: ["boundary_steps_straightened", "boundary_continuity_ambiguous"],
    proposals: [{ ...result.proposals[0], warnings: ["boundary_continuity_ambiguous"],
      edges: result.proposals[0].edges.map(edge => ({ ...edge, ambiguous: edge.index <= 2 })) }] };
  const { container } = render(<>
    <OutlineGenerationPanel {...props({ result: reviewed })} />
    <OutlineProposalOverlay proposals={reviewed.proposals} width={800} height={600} />
  </>);
  expect(screen.getByText(/aligned to a continuous drawn roof edge/)).toBeInTheDocument();
  expect(screen.getAllByText(/A small step may switch between different boundary lines/)).toHaveLength(1);
  expect(container.querySelectorAll('[data-uncertain="true"]')).toHaveLength(3);
  expect(screen.getByRole("button", { name: "Use outline" })).toBeEnabled();
});

it("explains recovered boundaries while keeping the proposal subject to review", () => {
  const reviewed: OutlineResponse = { ...result, warnings: ["boundary_edges_recovered", "local_fitting_limited"] };
  render(<OutlineGenerationPanel {...props({ result: reviewed })} />);
  expect(screen.getByText(/An unsupported edge was aligned to a continuous drawn boundary/)).toBeInTheDocument();
  expect(screen.getByText(/Some edges at a corner were retained/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Use outline" })).toBeEnabled();
});

it("explains perimeter corrections and unresolved connections and boundary conventions", () => {
  const reviewed: OutlineResponse = { ...result,
    warnings: ["boundary_alignment_corrected", "boundary_connections_unverified", "boundary_policy_unverified"] };
  const callbacks = props({ result: reviewed });
  render(<OutlineGenerationPanel {...callbacks} />);
  expect(screen.getByText(/Boundary edges were aligned using connected drawing lines/)).toBeInTheDocument();
  expect(screen.getByText(/Some edges or corner connections could not be verified/)).toBeInTheDocument();
  expect(screen.getByText(/Some drawn edges may follow a different face/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Use outline" })).toBeEnabled();
  expect(callbacks.apply).not.toHaveBeenCalled();
});

it("explains an automatic retry and a service that is still restarting", () => {
  const { rerender } = render(<OutlineGenerationPanel {...props({ busy: true, restarting: true, feedback: { status: "generating" } })} />);
  expect(screen.getByText("The service is restarting after an update. Retrying automatically...")).toBeInTheDocument();
  rerender(<OutlineGenerationPanel {...props({ feedback: { status: "error", error: "storage_unavailable" } })} />);
  expect(screen.queryByText(/Retrying automatically/)).not.toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent(
    "The service is restarting after an update. Your drawing is unchanged; try again in a minute.");
});
