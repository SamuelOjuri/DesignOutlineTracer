import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import valid from "../../../tests/fixtures/outline-review-valid.json";
import type { OutlineResponse } from "@/types/outline";
import type { OutlineReviewResult } from "@/types/outlineReview";
import { additionalOmittedSections, reviewSectionBounds } from "@/utils/outlineComparison";
import { OutlineProposalOverlay } from "./OutlineProposalOverlay";

const result = valid.revised as OutlineReviewResult;
const points = result.proposals[0].proposed_points;
const { identity } = result;
const original: OutlineResponse = {
  ...identity, schema_version: "outline-1", request_id: identity.base_request_id,
  status: "complete", proposals: [{ id: "outline-1", points, proposed_points: points, warnings: [],
    edges: points.map((_, index) => ({ index, source: "vector", support: 1, ambiguous: false })) }],
  warnings: [], crop: { x: 0, y: 0, width: 400, height: 400, inference_width: 400, inference_height: 400 },
  run: { model: "test", prompt_version: "1", algorithm_version: "1", settings: {},
    duration_ms: 1, cached: false, provider_attempts: 1 },
};

it("uses every fitted edge including the closing edge for issue zoom bounds", () => {
  const wrap = { proposal_id: "outline-1", start_edge: 7, end_edge: 0 };
  expect(reviewSectionBounds(original.proposals, wrap)).toEqual({ left: 100, top: 100, right: 300, bottom: 300 });
  expect(reviewSectionBounds(original.proposals, result.issues[0])).toEqual({ left: 296, top: 100, right: 300, bottom: 300 });
  expect(reviewSectionBounds(original.proposals, { ...wrap, end_edge: 8 })).toBeNull();
  expect(reviewSectionBounds(original.proposals, { ...wrap, proposal_id: "other-roof" })).toBeNull();
});

it("keeps the same two hatch layers on both views and marks inferred edges only on the revised ring", () => {
  const view = (selection: "original" | "reviewed") => <OutlineProposalOverlay width={400} height={400}
    displayScale={2} proposals={selection === "original" ? original.proposals : result.proposals}
    comparison={{ original, result, selection }} />;
  const { container, rerender } = render(view("original"));
  const d = (kind: string) => container.querySelector(`[data-scope-difference="${kind}"]`)?.getAttribute("d");
  const added = d("added"), removed = d("removed");
  expect(added).toBe("M100,100 300,100 300,300 100,300Z");
  expect(removed).toContain("296,140 296,250");
  const clip = container.querySelector("clipPath path");
  expect(clip).toHaveAttribute("clip-rule", "evenodd");
  expect(clip).toHaveAttribute("d", `${removed} ${added}`);
  expect(container.querySelectorAll("[data-outline-edge]")).toHaveLength(8);
  expect(screen.queryByText("Inferred")).toBeNull();
  rerender(view("reviewed"));
  expect(d("added")).toBe(added);
  expect(d("removed")).toBe(removed);
  expect(container.querySelectorAll("[data-outline-edge]")).toHaveLength(4);
  expect(screen.getByText("Inferred")).toHaveAttribute("font-size", "6");
  expect(container.querySelector('[data-review-span="inferred"] [stroke-dasharray]')).toHaveAttribute("points", "300,100 300,300");
});

it("labels unresolved sections once and keeps them tied to the original even when the selected ring loses turns", () => {
  const wrap = { proposal_id: "outline-1", start_edge: 7, end_edge: 0 };
  const omitted = { ...wrap, start_edge: 6, end_edge: 6 };
  const partial: OutlineReviewResult = { ...result,
    issues: [...result.issues, { ...valid.inconclusive.issues[0], ...wrap, issue_id: "issue-2", decision: "defer" }],
    omitted_sections: [wrap, omitted, omitted],
  };
  expect(additionalOmittedSections(partial)).toEqual([omitted]);
  const { container } = render(<OutlineProposalOverlay width={400} height={400} proposals={result.proposals}
    comparison={{ original, result: partial, selection: "reviewed" }} />);
  expect(screen.getByText("Check 2")).toBeInTheDocument();
  expect(screen.getByText("Omitted 1")).toBeInTheDocument();
  expect(container.querySelectorAll('[data-review-span="omitted"]')).toHaveLength(1);
  expect(container.querySelector('[data-review-span="defer"] [stroke-dasharray]')).toHaveAttribute("points", "100,300 100,100 300,100");
});
