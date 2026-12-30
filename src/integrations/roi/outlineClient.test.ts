import { describe, expect, it, vi } from "vitest";
import { syntheticAnnotation, syntheticPage } from "@/test/roi";
import { measuredResponse, outlineRequest, outlineResponse } from "@/test/outline";
import { initialRoiState, roiSessionReducer } from "@/utils/roiSession";
import { createRoiClient } from "./client";

function fixture() {
  const page = { ...syntheticPage(), source_image_hash: "a".repeat(64),
    vector_segments: [{ start: { x: 200, y: 100 }, end: { x: 300, y: 100 } }] };
  let state = roiSessionReducer(initialRoiState, { type: "activate", source: page, scale: { paperSize: "A1", scaleRatio: 50 } });
  state = roiSessionReducer(state, { type: "add", page_id: page.page_id, annotation: syntheticAnnotation() });
  const request = outlineRequest(state.pages[page.page_id]);
  const fetcher = vi.fn<typeof fetch>();
  const client = createRoiClient({ enabled: true, baseUrl: "http://127.0.0.1:8080", fetch: fetcher });
  return { page, request, fetcher, client };
}
const response = (value: unknown) => new Response(JSON.stringify(value), { headers: { "Content-Type": "application/json" } });

describe("outline API client", () => {
  it("uploads the pristine image without putting vector evidence into strict page identity", async () => {
    const { page, client, fetcher } = fixture();
    const { source_blob: sourceBlob, vector_segments: vectorSegments, ...context } = page;
    fetcher.mockResolvedValueOnce(response({ page: context, upload_id: "upload", expires_in_seconds: 100 }));
    await client.uploadPage({ ...page, dimension_labels: [
      { ...page.vector_segments[0], id: "pdf_text_1", value: 300, unit: "mm" },
    ] });
    const form = fetcher.mock.calls[0][1]?.body as FormData;
    expect(JSON.parse(form.get("context") as string)).toEqual(context);
    expect((form.get("image") as Blob).size).toBe(sourceBlob.size);
    expect(vectorSegments.length).toBe(1);
  });
  it("allows bounded numeric v9 data and rejects extra text before dispatch", async () => {
    const { page, request, client, fetcher } = fixture();
    const label = { ...page.vector_segments[0], id: "pdf_text_1", value: 300, unit: "mm" as const };
    const construction = { version: "v9" as const, strokes: page.vector_segments, labels: [label] };
    const result = outlineResponse(request);
    result.run.algorithm_version = "source-supported-outline-v9";
    result.run.prompt_version = "roof-outline-v9";
    fetcher.mockResolvedValueOnce(response(result));
    await client.generateOutline({ ...request, construction });
    expect(JSON.parse(fetcher.mock.calls[0][1]?.body as string).construction).toEqual(construction);
    const labels = [{ ...label, text: "extra" }];
    await expect(client.generateOutline({ ...request, construction: { ...construction, labels } }))
      .rejects.toMatchObject({ code: "invalid_contract" });
    expect(fetcher).toHaveBeenCalledOnce();
    fetcher.mockResolvedValueOnce(response(outlineResponse(request)));
    await expect(client.generateOutline({ ...request, construction }))
      .rejects.toMatchObject({ code: "response_identity_mismatch" });
  });
  it("checks outline response identity independently of valid geometry", async () => {
    const { request, client, fetcher } = fixture();
    fetcher.mockResolvedValueOnce(response({ ...outlineResponse(request), geometry_revision: 99 }));
    await expect(client.generateOutline(request)).rejects.toMatchObject({ code: "response_identity_mismatch" });
  });
  it("requires a v9 request and valid measured edge, join and review metadata", async () => {
    const { request, client, fetcher } = fixture();
    const result = measuredResponse(request);
    const input = { ...request, construction: { version: "v9" as const, labels: [], strokes: [] } };
    fetcher.mockResolvedValueOnce(response(result));
    await expect(client.generateOutline(request)).rejects.toMatchObject({ code: "response_identity_mismatch" });
    fetcher.mockResolvedValueOnce(response(result));
    await expect(client.generateOutline(input)).resolves.toEqual(result);
    const wall = result.measured_alternative;
    for (const invalid of [{ ...result, status: "complete" },
      { ...result, measured_alternative: { ...wall, wall_edge: 4 } },
      { ...result, measured_alternative: { ...wall, projections: [{ edge: 1, vertex: 0, length_px: 8 }] } },
      { ...result, measured_alternative: { ...wall, projections: [{ edge: 1, vertex: 2, length_px: 49 }] } }]) {
      fetcher.mockResolvedValueOnce(response(invalid));
      await expect(client.generateOutline(input)).rejects.toMatchObject({ code: "invalid_contract" });
    }
  });
  it("rejects mismatched edge evidence and an inconsistent response status", async () => {
    const { request, client, fetcher } = fixture();
    const malformed = outlineResponse(request);
    malformed.proposals[0].edges[0].index = 4;
    fetcher.mockResolvedValueOnce(response(malformed));
    await expect(client.generateOutline(request)).rejects.toMatchObject({ code: "invalid_contract" });
    fetcher.mockResolvedValueOnce(response({ ...outlineResponse(request), status: "no_outline" }));
    await expect(client.generateOutline(request)).rejects.toMatchObject({ code: "invalid_contract" });
  });
  it("validates fitted check intervals, join identity and full warning coverage on v9 only", async () => {
    const { request, client, fetcher } = fixture();
    const input = { ...request, construction: { version: "v9" as const, labels: [], strokes: [] } };
    const result = outlineResponse(request);
    const proposal = result.proposals[0];
    const edge = proposal.points.length - 1;
    const check = { edge, vertex: 0, start: .75, end: 1, category: "continuation" as const, source: "dimension" as const,
      code: "dimension_projection_limit", reason: "The wall ends early.", action: "Check the join." };
    result.run.algorithm_version = "source-supported-outline-v9";
    result.run.settings.fitting_revision = 11;
    result.status = "needs_review";
    result.warnings = proposal.warnings = [check.code];
    proposal.edges[edge].ambiguous = true;
    proposal.checks = [check];
    fetcher.mockResolvedValueOnce(response(result));
    await expect(client.generateOutline(input)).resolves.toEqual(result);
    fetcher.mockResolvedValueOnce(response(result));
    await expect(client.generateOutline(request)).rejects.toMatchObject({ code: "response_identity_mismatch" });
    const badChecks = [{ edge: edge + 1 }, { vertex: 1 }, { start: -.1 }, { end: .8 }, { end: .7 }, { end: 2 },
      { source: "model" }, { category: "unknown" }, { action: "" }, { code: "unrecorded" }];
    for (const invalid of [{ ...result, status: "complete" }, { ...result, warnings: [] },
      { ...result, proposals: [{ ...proposal, checks: undefined }] },
      { ...result, proposals: [{ ...proposal, checks: [] }] },
      ...badChecks.map(patch => ({ ...result, proposals: [{ ...proposal, checks: [{ ...check, ...patch }] }] }))]) {
      fetcher.mockResolvedValueOnce(response(invalid));
      await expect(client.generateOutline(input)).rejects.toMatchObject({ code: "invalid_contract" });
    }
  });
  it("does not dispatch aborted outline requests", async () => {
    const { request, client, fetcher } = fixture();
    const controller = new AbortController(); controller.abort();
    await expect(client.generateOutline(request, controller.signal)).rejects.toMatchObject({ name: "AbortError" });
    expect(fetcher).not.toHaveBeenCalled();
  });
});
