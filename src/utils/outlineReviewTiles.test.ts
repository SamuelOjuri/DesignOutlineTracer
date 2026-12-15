import { webcrypto } from "node:crypto";
import { OPS } from "pdfjs-dist";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  outlineReviewIdentity, outlineReviewResponseSchema, outlineReviewStartSchema, parseOutlineReviewResponse,
} from "@/integrations/roi/outlineReviewContracts";
import { mockCanvasContext } from "@/test/canvas";
import { syntheticPage } from "@/test/roi";
import valid from "../../tests/fixtures/outline-review-valid.json";
import { prepareReviewEvidence, renderOutlineReviewTiles } from "./outlineReviewTiles";
import { PDF_RENDER_VERSION, readPdfFile } from "./pdfSource";
import { readBlobBytes, sha256 } from "./roiSource";

const pdf = vi.hoisted(() => ({ getDocument: vi.fn() }));
vi.mock("pdfjs-dist", () => ({ ...pdf, version: "test", GlobalWorkerOptions: {},
  OPS: { constructPath: 1, moveTo: 2, lineTo: 3, stroke: 4 } }));

beforeEach(() => {
  vi.stubGlobal("crypto", webcrypto);
  mockCanvasContext();
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(cb => cb(new Blob(["tile"], { type: "image/png" })));
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  pdf.getDocument.mockReset();
});

async function setup() {
  const file = new File(["%PDF"], "plan.pdf");
  const source = { ...syntheticPage(), source_image_hash: valid.start.outline.source_image_hash,
    document_id: (await readPdfFile(file)).documentId, render_version: PDF_RENDER_VERSION,
    source_width: 1000, source_height: 1000, pdf_view_box: [0, 0, 500, 500] };
  const render = vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() }));
  const getOperatorList = vi.fn(async () => ({ fnArray: [], argsArray: [] }));
  const streamTextContent = vi.fn();
  const getViewport = vi.fn(() => ({ width: 1000, height: 1000, rotation: 0, viewBox: source.pdf_view_box,
    transform: [2, 0, 0, -2, 0, 1000] }));
  const destroy = vi.fn();
  const getPage = vi.fn(async () => ({ getViewport, render, getOperatorList, streamTextContent }));
  pdf.getDocument.mockReturnValue({ promise: Promise.resolve({ getPage }), destroy });
  const start = outlineReviewStartSchema.parse(valid.start);
  const request = outlineReviewResponseSchema.parse({ ...valid.needs_evidence, expires_at_ms: Date.now() + 30000 });
  if (request.status !== "needs_evidence") throw new Error("Expected an evidence request");
  const controller = new AbortController();
  const prepare = (pending = request) => prepareReviewEvidence(source, file, start, pending, controller.signal);
  return { source, file, start, request, prepare, render, getViewport, getOperatorList, streamTextContent, destroy, controller };
}

describe("review tile bridge", () => {
  it("reads bounded numeric labels only from a complete v2 tile and drops overflow", async () => {
    const { start, request, prepare, streamTextContent, getOperatorList } = await setup();
    getOperatorList.mockResolvedValue({ fnArray: [OPS.constructPath, OPS.stroke],
      argsArray: [[[OPS.moveTo, OPS.lineTo], [150, 400, 520, 400]], []] });
    expect((await prepare()).metadata.evidence[0]).not.toHaveProperty("labels");
    expect(streamTextContent).not.toHaveBeenCalled();
    start.schema_version = request.schema_version = "outline-review-2";
    request.identity = await outlineReviewIdentity(start);
    const label = { str: "200 mm", transform: [10, 0, 0, 10, 145, 400], width: 10, dir: "ltr" };
    const stream = (items: typeof label[]) => new ReadableStream({
      start(controller) { controller.enqueue({ items }); controller.close(); },
    });
    streamTextContent.mockReturnValueOnce(stream([{ ...label, str: "private notes" }, label]))
      .mockReturnValueOnce(stream(Array(65).fill(label)));
    const batch = await prepare();
    expect(batch.metadata.schema_version).toBe("outline-review-2");
    expect(batch.metadata.evidence[0]).toMatchObject({ labels: [{ id: "pdf_text_2", unit: "mm", value: 200,
      start: { x: 290, y: 200 }, end: { x: 310, y: 200 } }] });
    expect(JSON.stringify(batch.metadata)).not.toContain("private notes");
    expect((await prepare()).metadata.evidence[0]).not.toHaveProperty("labels");
  });

  it("clips long strokes to the uploaded canvas when the PDF viewport has fractional dimensions", async () => {
    const { prepare, getViewport, getOperatorList } = await setup();
    getViewport.mockReturnValueOnce({ ...getViewport(), width: 1000.75 });
    getOperatorList.mockResolvedValueOnce({ fnArray: [OPS.constructPath, OPS.stroke],
      argsArray: [[[OPS.moveTo, OPS.lineTo], [150, 400, 520, 400]], []] });
    const { metadata } = await prepare();
    expect(metadata.evidence[0]).toMatchObject({ vector_status: "complete",
      strokes: [{ start: { x: 300, y: 200 }, end: { x: 1000, y: 200 }, end_clipped: true }] });
  });

  it("returns validated continuation metadata and separate hashed PNGs, including raster-only evidence", async () => {
    const { prepare, request, destroy, getOperatorList } = await setup();
    request.tiles.push({ ...request.tiles[0], tile_id: "second", max_strokes: 0 });
    const { metadata, pngs } = await prepare();
    expect(metadata.request_id).not.toBe(request.request_id);
    expect(metadata).toMatchObject({ identity: request.identity, step: request.step, continuation_id: request.continuation_id });
    expect(metadata.evidence).toMatchObject([
      { status: "available", vector_status: "raster_only", strokes: [], width: 85, height: 512,
        png_sha256: await sha256(await readBlobBytes(pngs.get("tile-1")!)), png_bytes: 4 },
      { status: "available", vector_status: "not_requested", strokes: [] },
    ]);
    expect([...pngs.keys()]).toEqual(["tile-1", "second"]);
    expect(getOperatorList).toHaveBeenCalledOnce();
    expect(destroy).toHaveBeenCalledOnce();
    await expect(parseOutlineReviewResponse(metadata, { ...valid.unchanged, request_id: metadata.request_id }))
      .resolves.toMatchObject({ status: "unchanged" });
  });

  it("rejects stale, expired, oversized and out-of-scope requests before opening the file", async () => {
    const { prepare, request } = await setup();
    await expect(prepare({ ...request, identity: { ...request.identity, upload_id: "new" } })).rejects.toThrow("does not match");
    await expect(prepare({ ...request, expires_at_ms: Date.now() - 1 })).rejects.toThrow("expired");
    await expect(prepare({ ...request, tiles: [{ ...request.tiles[0], max_side_px: 1537 }] })).rejects.toThrow();
    request.tiles[0].source_bounds.left = 50;
    await expect(prepare()).rejects.toThrow("outside the selected region");
    expect(pdf.getDocument).not.toHaveBeenCalled();
  });

  it("preserves the PNG on operator failure and reports individual byte and rendering failures", async () => {
    const { prepare, request, render, getOperatorList } = await setup();
    render.mockImplementationOnce(() => { throw new Error("render failed"); });
    getOperatorList.mockRejectedValueOnce(new Error("operators unavailable"));
    request.tiles.push({ ...request.tiles[0], tile_id: "small", max_png_bytes: 3 }, { ...request.tiles[0], tile_id: "last" });
    const { metadata, pngs } = await prepare();
    expect(metadata.evidence).toMatchObject([
      { status: "unavailable", reason: "render_failed" }, { status: "unavailable", reason: "limit_exceeded" },
      { status: "available", vector_status: "unavailable", strokes: [] },
    ]);
    expect([...pngs.keys()]).toEqual(["last"]);
  });

  it("reserves multipart space across PNGs and skips extraction entirely for raster requests", async () => {
    const { prepare, request, getOperatorList } = await setup();
    const bytes = new Blob([new Uint8Array(6 * 1024 * 1024)], { type: "image/png" });
    vi.mocked(HTMLCanvasElement.prototype.toBlob).mockImplementation(callback => callback(bytes));
    request.tiles = ["one", "two"].map(tile_id => ({ ...request.tiles[0], tile_id, max_strokes: 0, max_png_bytes: bytes.size }));
    const { metadata, pngs } = await prepare();
    expect(metadata.evidence).toMatchObject([
      { status: "available", vector_status: "not_requested" }, { status: "unavailable", reason: "limit_exceeded" },
    ]);
    expect([...pngs.keys()]).toEqual(["one"]);
    expect(getOperatorList).not.toHaveBeenCalled();
  });

  it("keeps missing and incompatible originals unavailable instead of reusing editor pixels", async () => {
    const { source, request, start, prepare, getViewport, render, destroy } = await setup();
    const missing = await renderOutlineReviewTiles(source, undefined, start.outline.roi.box_2d, request.tiles, new AbortController().signal);
    expect(missing.evidence).toMatchObject([{ status: "unavailable", reason: "file_unavailable" }]);
    getViewport.mockReturnValueOnce({ ...getViewport(), viewBox: [1, 1, 501, 501] });
    expect((await prepare()).metadata.evidence).toMatchObject([{ status: "unavailable", reason: "unsupported" }]);
    expect(render).not.toHaveBeenCalled();
    expect(destroy).toHaveBeenCalledOnce();
  });

  it("cancels an in-flight render, destroys the PDF and publishes no partial batch", async () => {
    const { prepare, render, destroy, controller } = await setup();
    const cancel = vi.fn();
    render.mockReturnValueOnce({ promise: new Promise<void>(() => {}), cancel });
    const operation = prepare();
    await vi.waitFor(() => expect(render).toHaveBeenCalledOnce());
    controller.abort();
    await expect(operation).rejects.toMatchObject({ name: "AbortError" });
    expect(cancel).toHaveBeenCalledOnce();
    expect(destroy).toHaveBeenCalledOnce();
  });
});
