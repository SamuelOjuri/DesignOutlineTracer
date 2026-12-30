/** Screen-space styling shared by proposed and accepted insulation outlines. */
export const OUTLINE_APPEARANCE = {
  stroke: "#2563eb",
  strokeWidth: 2,
  hoverStrokeWidth: 3,
  acceptedFillOpacity: 0.06,
  proposedFillOpacity: 0.12,
} as const;

export const OUTLINE_CHECKS = {
  construction: { label: "Wall and scope", color: "#c2410c", dash: "7 4" },
  continuation: { label: "Inferred span", color: "#6d28d9", dash: "3 3" },
  positioning: { label: "Fine positioning", color: "#0f766e", dash: "1 6" },
} as const;
