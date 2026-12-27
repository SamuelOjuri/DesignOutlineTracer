import type { PDFPageProxy } from "pdfjs-dist";
import { describe, expect, it, vi } from "vitest";
import { outlineConstruction, readNumericLabels } from "./outlineConstruction";

const segment = { start: { x: 150, y: 145 }, end: { x: 200, y: 145 } };
const label = { ...segment, id: "pdf_text_1", value: 600, unit: "mm" as const };
const distant = { start: { x: 30, y: 5 }, end: { x: 50, y: 5 } };
const box = [200, 100, 500, 300];
const empty = { version: "v9", labels: [], strokes: [] };

describe("single-pass evidence", () => {
  it("retains nearby witnesses outside a non-square crop and omits other views", () => {
    expect(outlineConstruction([segment, distant], [label, { ...label, ...distant }], 2000, 1000, box))
      .toEqual({ version: "v9", labels: [label], strokes: [segment] });
  });

  it("drops incomplete and crowded windows as a whole", () => {
    expect(outlineConstruction([segment], Array(65).fill(label), 2000, 1000, box)).toEqual(empty);
    expect(outlineConstruction(Array(801).fill(segment), [label], 2000, 1000, box)).toEqual(empty);
    expect(outlineConstruction([segment, ...Array(29999).fill(distant)], [label], 2000, 1000, box)).toEqual(empty);
    expect(outlineConstruction([segment], [], 2000, 1000, box)).toEqual(empty);
  });

  it("reads only numbers and discards partial PDF text after an error or truncation", async () => {
    const item = { str: "600 mm", transform: [1, 0, 0, 1, 150, 145], width: 50, dir: "ltr" };
    const read = vi.fn();
    const reader = { read, cancel: vi.fn(), releaseLock: vi.fn() };
    const page = { streamTextContent: () => ({ getReader: () => reader }) } as unknown as PDFPageProxy;
    const scan = () => readNumericLabels(page, [1, 0, 0, 1, 0, 0], 2000, 1000);
    const block = { value: { items: [item, { ...item, str: "confidential note" }] } };
    read.mockResolvedValueOnce(block).mockResolvedValueOnce({ done: true });
    expect(await scan()).toEqual({ text_status: "complete", labels: [label] });
    read.mockResolvedValueOnce(block).mockRejectedValueOnce(new Error("bad font"));
    expect(await scan()).toEqual({ text_status: "unavailable", labels: [] });
    read.mockResolvedValueOnce({ value: { items: Array(2049).fill(item) } });
    expect(await scan()).toEqual({ text_status: "truncated", labels: [] });
    expect(reader.cancel).toHaveBeenCalledOnce();
    expect(reader.releaseLock).toHaveBeenCalledTimes(3);
  });
});
