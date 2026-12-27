import type { PDFPageProxy } from "pdfjs-dist";
import type { OutlineRequest, VectorSegment } from "@/types/outline";
import type { DimensionLabel } from "@/types/outlineReview";
import { pdfDimensionLabel } from "./pdfVectorSegments";

/** Never keep free text or an incomplete set of potentially conflicting measurements. */
export async function readNumericLabels(page: PDFPageProxy, transform: readonly number[], width: number, height: number) {
  const labels: DimensionLabel[] = [];
  const bounds = { left: 0, top: 0, right: width, bottom: height };
  let index = 0;
  try {
    const reader = page.streamTextContent().getReader();
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) return { labels, text_status: "complete" };
        for (const item of value.items) {
          index++;
          const label = "str" in item && pdfDimensionLabel(item, index, transform, bounds);
          if (index > 100_000 || (label && labels.length >= 2048)) {
            await reader.cancel();
            return { labels: [], text_status: "truncated" };
          }
          if (label) labels.push(label);
        }
      }
    } finally {
      reader.releaseLock();
    }
  } catch {
    return { labels: [], text_status: "unavailable" };
  }
}

/** Keep short witness marks outside the length-ranked set used for fitting. */
export function outlineConstruction(segments: readonly VectorSegment[], labels: readonly DimensionLabel[],
  width: number, height: number, roi: readonly number[]): NonNullable<OutlineRequest["construction"]> {
  const empty = { version: "v9" as const, labels: [], strokes: [] };
  if (!labels.length || !segments.length || segments.length >= 30_000) return empty;
  const [top, left, bottom, right] = roi.map((v, i) => v * (i % 2 ? width : height) / 1000);
  const nearby = ({ start, end }: VectorSegment) => Math.max(start.x, end.x) >= left - 80
    && Math.min(start.x, end.x) <= right + 80 && Math.max(start.y, end.y) >= top - 80
    && Math.min(start.y, end.y) <= bottom + 80;
  const local = labels.filter(nearby);
  if (!local.length || local.length > 64) return empty;
  const strokes = segments.filter(nearby);
  return strokes.length && strokes.length <= 800 ? { version: "v9", labels: local, strokes } : empty;
}
