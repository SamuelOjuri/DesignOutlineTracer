import type { PDFPageProxy, RenderTask } from "pdfjs-dist";
import {
  MAX_REVIEW_BYTES, MAX_REVIEW_LABELS, MAX_REVIEW_PIXELS, outlineReviewContinueSchema, outlineReviewIdentity,
  outlineReviewResponseSchema, reviewTileRequestsSchema,
} from "@/integrations/roi/outlineReviewContracts";
import type {
  AvailableReviewTile, DimensionLabel, OutlineReviewContinue, OutlineReviewNeedsEvidence, OutlineReviewStart,
  ReviewTileRequest, UnavailableReviewTile,
} from "@/types/outlineReview";
import type { Box2D, PageContext } from "@/types/roi";
import { getDocument, PDF_RENDER_VERSION, readPdfFile } from "./pdfSource";
import { extractPdfReviewStrokes, pdfDimensionLabel, type ReviewVectors } from "./pdfVectorSegments";
import { boxToSource } from "./roiCoordinates";
import { canvasPng, readBlobBytes, sha256 } from "./roiSource";

interface TileBatch {
  evidence: OutlineReviewContinue["evidence"];
  pngs: Map<string, Blob>;
}

function tileFrame({ source_bounds, max_side_px }: ReviewTileRequest) {
  const { left, top, right, bottom } = source_bounds;
  const w = right - left, h = bottom - top;
  const scale = max_side_px / Math.max(w, h);
  const width = Math.max(1, Math.round(w * scale)), height = Math.max(1, Math.round(h * scale));
  // PDF.js already applied rotation and the crop box to the source viewport.
  // Rounding the short side changes its scale independently of the long side.
  const sx = width / w, sy = height / h;
  if (!(Math.abs(right * sx - left * sx - width) <= 1e-6 && Math.abs(bottom * sy - top * sy - height) <= 1e-6)) {
    throw new Error("Unrepresentable review window");
  }
  return { source_bounds, width, height, source_to_tile: [sx, 0, 0, sy, -left * sx, -top * sy],
    tile_to_source: [1 / sx, 0, 0, 1 / sy, left, top] } as const;
}

type Viewport = ReturnType<PDFPageProxy["getViewport"]>;

async function renderPng(page: PDFPageProxy, viewport: Viewport, frame: ReturnType<typeof tileFrame>, signal: AbortSignal) {
  const canvas = document.createElement("canvas");
  canvas.width = frame.width;
  canvas.height = frame.height;
  const canvasContext = canvas.getContext("2d");
  if (!canvasContext) throw new Error("Unable to create review canvas");
  let task: RenderTask | undefined;
  const cancel = () => task?.cancel();
  try {
    task = page.render({ canvasContext, viewport, transform: [...frame.source_to_tile] });
    signal.addEventListener("abort", cancel, { once: true });
    await task.promise;
    signal.throwIfAborted();
    return await canvasPng(canvas);
  } finally {
    signal.removeEventListener("abort", cancel);
    canvas.width = canvas.height = 0;
  }
}

/** Discard the entire text result on overflow. Truncation could hide a conflicting label. */
async function dimensionLabels(page: PDFPageProxy, viewport: Viewport, requests: ReviewTileRequest[], signal: AbortSignal) {
  const reader = page.streamTextContent().getReader();
  const cancel = () => { void reader.cancel().catch(() => undefined); };
  signal.addEventListener("abort", cancel, { once: true });
  try {
    const labels = new Map(requests.filter(r => r.max_strokes).map(r => [r.tile_id, [] as DimensionLabel[]]));
    let index = 0;
    while (true) {
      const { done, value } = await reader.read();
      signal.throwIfAborted();
      if (done) return labels;
      for (const item of (value as Awaited<ReturnType<PDFPageProxy["getTextContent"]>>).items) {
        if (++index > 100_000) { cancel(); return new Map<string, DimensionLabel[]>(); }
        if (!("str" in item)) continue;
        for (const request of requests) {
          const local = labels.get(request.tile_id);
          if (!local) continue;
          const label = pdfDimensionLabel(item, index, viewport.transform, request.source_bounds);
          if (label) {
            if (local.length === MAX_REVIEW_LABELS) labels.delete(request.tile_id);
            else local.push(label);
          }
        }
      }
    }
  } finally {
    signal.removeEventListener("abort", cancel);
    reader.releaseLock();
  }
}

async function renderBatch(page: PDFPageProxy, viewport: Viewport, requests: ReviewTileRequest[], signal: AbortSignal,
  includeLabels: boolean): Promise<TileBatch> {
  const evidence: TileBatch["evidence"] = [];
  const pngs = new Map<string, Blob>();
  let operators: ReturnType<PDFPageProxy["getOperatorList"]> | undefined;
  let labels: Map<string, DimensionLabel[]> | undefined;
  let pixels = 0;
  // Reserve room for the continuation envelope and multipart headers, then count each tile's metadata.
  let bytes = 8192;
  for (const request of requests) {
    signal.throwIfAborted();
    const { tile_id } = request;
    const frame = tileFrame(request);
    const overLimit: UnavailableReviewTile = { status: "unavailable", tile_id, reason: "limit_exceeded" };
    if (pixels + frame.width * frame.height > MAX_REVIEW_PIXELS) {
      evidence.push(overLimit);
      continue;
    }
    let png: Blob, hash: string;
    try {
      png = await renderPng(page, viewport, frame, signal);
      if (!png.size || png.type !== "image/png") throw new Error("Invalid review PNG");
      if (png.size > request.max_png_bytes || bytes + png.size > MAX_REVIEW_BYTES) {
        evidence.push(overLimit);
        continue;
      }
      hash = await sha256(await readBlobBytes(png));
    } catch {
      signal.throwIfAborted();
      evidence.push({ status: "unavailable", tile_id, reason: "render_failed" });
      continue;
    }
    signal.throwIfAborted();
    let vectors: ReviewVectors = { vector_status: "not_requested", strokes: [] };
    if (request.max_strokes) {
      try {
        operators ??= page.getOperatorList();
        const list = await operators;
        signal.throwIfAborted();
        // The upload canvas truncates fractional viewport dimensions. Use
        // the same page clip so a long stroke cannot end beyond the stored PNG.
        vectors = extractPdfReviewStrokes(list, viewport.transform, Math.floor(viewport.width), Math.floor(viewport.height), request);
      } catch {
        signal.throwIfAborted();
        vectors = { vector_status: "unavailable", strokes: [] };
      }
    }
    const tile: AvailableReviewTile = { status: "available", tile_id, ...frame,
      png_bytes: png.size, png_sha256: hash, ...vectors };
    if (includeLabels && vectors.vector_status === "complete") {
      labels ??= await dimensionLabels(page, viewport, requests, signal).catch(() => new Map<string, DimensionLabel[]>());
      signal.throwIfAborted();
      if (labels.has(tile_id)) tile.labels = labels.get(tile_id);
    }
    const size = png.size + new TextEncoder().encode(JSON.stringify(tile)).length;
    if (bytes + size > MAX_REVIEW_BYTES) {
      evidence.push(overLimit);
      continue;
    }
    pixels += frame.width * frame.height;
    bytes += size;
    pngs.set(tile_id, png);
    evidence.push(tile);
  }
  return { evidence, pngs };
}

/** Local only. A failed or missing PDF leaves the server's pristine page PNG as the fallback. */
export async function renderOutlineReviewTiles(source: PageContext, file: File | undefined, roi: Box2D,
  tiles: ReviewTileRequest[], signal: AbortSignal, version: OutlineReviewStart["schema_version"] = "outline-review-1"): Promise<TileBatch> {
  signal.throwIfAborted();
  const requests = reviewTileRequestsSchema.parse(tiles);
  const region = boxToSource(roi, { width: source.source_width, height: source.source_height });
  for (const { source_bounds: box } of requests) {
    if (box.left < region.x || box.top < region.y || box.right > region.x + region.width + 1e-7
      || box.bottom > region.y + region.height + 1e-7 || box.right > source.source_width || box.bottom > source.source_height) {
      throw new Error("Review window outside the selected region");
    }
  }
  const unavailable = (reason: UnavailableReviewTile["reason"]): TileBatch => ({
    evidence: requests.map(({ tile_id }) => ({ status: "unavailable", tile_id, reason })), pngs: new Map(),
  });
  if (!file) return unavailable("file_unavailable");
  if (source.render_version !== PDF_RENDER_VERSION) return unavailable("unsupported");
  let pdf: Awaited<ReturnType<typeof readPdfFile>>;
  try {
    pdf = await readPdfFile(file);
  } catch {
    signal.throwIfAborted();
    return unavailable("file_unavailable");
  }
  signal.throwIfAborted();
  if (pdf.documentId !== source.document_id) return unavailable("file_unavailable");

  let loading: ReturnType<typeof getDocument> | undefined;
  let abort: () => void;
  const cancelled = new Promise<never>((_, reject) => {
    abort = () => reject(signal.reason);
    signal.addEventListener("abort", abort, { once: true });
  });
  try {
    let page: PDFPageProxy;
    try {
      loading = getDocument({ data: pdf.data });
      const doc = await Promise.race([loading.promise, cancelled]);
      page = await Promise.race([doc.getPage(source.page_index + 1), cancelled]);
    } catch {
      signal.throwIfAborted();
      return unavailable("render_failed");
    }
    const viewport = page.getViewport({ scale: source.render_scale });
    if (viewport.rotation !== source.render_rotation || Math.floor(viewport.width) !== source.source_width
      || Math.floor(viewport.height) !== source.source_height || viewport.viewBox.length !== source.pdf_view_box.length
      || viewport.viewBox.some((v, i) => v !== source.pdf_view_box[i])) return unavailable("unsupported");
    return await Promise.race([renderBatch(page, viewport, requests, signal, version === "outline-review-2"), cancelled]);
  } finally {
    signal.removeEventListener("abort", abort);
    await loading?.destroy();
  }
}

export async function prepareReviewEvidence(source: PageContext, file: File | undefined, start: OutlineReviewStart,
  pending: OutlineReviewNeedsEvidence, signal: AbortSignal) {
  const request = outlineReviewResponseSchema.parse(pending);
  const identity = await outlineReviewIdentity(start);
  if (request.status !== "needs_evidence" || request.schema_version !== start.schema_version || source.page_id !== identity.page_id
    || source.source_image_hash !== identity.source_image_hash
    || Object.entries(identity).some(([key, value]) => request.identity[key] !== value)) {
    throw new Error("Review evidence request does not match the selected outline");
  }
  const remaining = request.expires_at_ms - Date.now();
  if (remaining <= 0) throw new Error("Review evidence request expired");
  const timeout = new AbortController();
  const timer = setTimeout(() => timeout.abort(new DOMException("Review evidence request expired", "TimeoutError")),
    Math.min(remaining, 2_147_483_647));
  try {
    const active = AbortSignal.any([signal, timeout.signal]);
    const { evidence, pngs } = await renderOutlineReviewTiles(source, file, start.outline.roi.box_2d, request.tiles, active,
      start.schema_version);
    active.throwIfAborted();
    if (Date.now() >= request.expires_at_ms) throw new Error("Review evidence request expired");
    const metadata = outlineReviewContinueSchema.parse({ schema_version: start.schema_version, request_id: crypto.randomUUID(),
      identity, step: request.step, continuation_id: request.continuation_id, evidence });
    return { metadata, pngs };
  } finally {
    clearTimeout(timer);
  }
}
