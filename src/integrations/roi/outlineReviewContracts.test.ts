import { webcrypto } from "node:crypto";
import { afterEach, describe, expect, it, vi } from "vitest";
import valid from "../../../tests/fixtures/outline-review-valid.json";
import invalid from "../../../tests/fixtures/outline-review-invalid.json";
import {
  outlineReviewContinueSchema, outlineReviewResponseSchema, outlineReviewStartSchema, parseOutlineReviewResponse,
} from "./outlineReviewContracts";

const schemas = {
  start: outlineReviewStartSchema,
  needs_evidence: outlineReviewResponseSchema,
  available: outlineReviewContinueSchema,
  unavailable: outlineReviewContinueSchema,
  unchanged: outlineReviewResponseSchema,
  revised: outlineReviewResponseSchema,
  inconclusive: outlineReviewResponseSchema,
};

describe("outline-review-1 shared wire fixtures", () => {
  afterEach(() => vi.unstubAllGlobals());

  it.each(Object.entries(valid))("accepts %s without losing fields", (name, payload) => {
    expect(schemas[name].parse(payload)).toEqual(payload);
  });

  it.each(invalid)("rejects $fixture.$path", ({ fixture, path, value }) => {
    const payload = structuredClone(valid[fixture]);
    const parts = path.split(".");
    const key = parts.pop()!;
    const parent = parts.reduce((object, part) => object[part], payload);
    parent[key] = value;
    expect(schemas[fixture].safeParse(payload).success).toBe(false);
  });

  it("matches the review and guidance digest before accepting evidence requests or results", async () => {
    vi.stubGlobal("crypto", webcrypto);
    const start = outlineReviewStartSchema.parse(valid.start);
    await expect(parseOutlineReviewResponse(start, valid.needs_evidence)).resolves.toEqual(valid.needs_evidence);
    start.outline.boundary_notes += " with different guidance";
    await expect(parseOutlineReviewResponse(start, valid.needs_evidence)).rejects.toThrow("does not match");

    const resume = outlineReviewContinueSchema.parse(valid.available);
    await expect(parseOutlineReviewResponse(resume, valid.revised)).resolves.toEqual(valid.revised);
    const stale = { ...valid.revised, identity: { ...valid.revised.identity, upload_id: "reuploaded" } };
    await expect(parseOutlineReviewResponse(resume, stale)).rejects.toThrow("does not match");
    await expect(parseOutlineReviewResponse(resume, { ...valid.revised, request_id: "older" })).rejects.toThrow();
  });

  it("uses the original outline defaults and counts guidance by Unicode code point", () => {
    const { boundary_notes, vector_segments, ...outline } = valid.start.outline;
    const parsed = outlineReviewStartSchema.parse({ ...valid.start, outline });
    expect(parsed.outline).toEqual({ ...outline, boundary_notes: "", vector_segments: [] });
    const atLimit = "📐".repeat(1000);
    parsed.outline.boundary_notes = atLimit;
    expect(outlineReviewStartSchema.safeParse(parsed).success).toBe(true);
    parsed.outline.boundary_notes += "x";
    expect(outlineReviewStartSchema.safeParse(parsed).success).toBe(false);
  });

  it("limits the combined PNG size across tiles, including mixed evidence statuses", () => {
    const available = valid.available.evidence[0];
    const mixed = { ...valid.available, evidence: [available, { ...available, tile_id: "tile-2" },
      { ...valid.unavailable.evidence[0], tile_id: "tile-3" }] };
    expect(outlineReviewContinueSchema.safeParse(mixed).success).toBe(true);
    expect(outlineReviewContinueSchema.safeParse({ ...mixed, step: 2 }).success).toBe(false);
    const oversized = structuredClone(mixed);
    oversized.evidence[1] = { ...available, tile_id: "tile-2", png_bytes: 12 * 1024 * 1024 };
    expect(outlineReviewContinueSchema.safeParse(oversized).success).toBe(false);
  });

  it("requires a fresh continuation at the next step and allows a scan without strokes", async () => {
    const resume = outlineReviewContinueSchema.parse(valid.available);
    const request = { ...valid.needs_evidence, step: 2, request_id: "resume-1", continuation_id: "next-2" };
    await expect(parseOutlineReviewResponse(resume, request)).resolves.toEqual(request);
    await expect(parseOutlineReviewResponse(resume, { ...request, step: 3 })).rejects.toThrow();
    await expect(parseOutlineReviewResponse(resume, { ...request, continuation_id: "next-1" })).rejects.toThrow();
    expect(outlineReviewContinueSchema.safeParse({
      ...valid.available, step: 2, request_id: "resume-2", continuation_id: request.continuation_id,
      evidence: [{ ...valid.available.evidence[0], vector_status: "raster_only", strokes: [] }],
    }).success).toBe(true);
  });
});
