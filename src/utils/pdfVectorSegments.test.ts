import { describe, expect, it } from "vitest";
import { OPS } from "pdfjs-dist";
import { extractPdfReviewStrokes, extractPdfVectorSegments, pdfDimensionLabel } from "./pdfVectorSegments";

describe("PDF vector evidence", () => {
  it("maps numeric baselines once through the same rotated viewport without carrying free text", () => {
    const item = { str: "12.50 m", transform: [0, 12, -12, 0, 50, 30], width: 20, dir: "ltr" };
    const local = (str: string, width = 20) => pdfDimensionLabel({ ...item, str, width }, 3, [0, 2, 2, 0, 20, 30],
      { left: 80, top: 120, right: 120, bottom: 140 });
    expect(local("12.50 m")).toEqual({ id: "pdf_text_3", start: { x: 80, y: 130 }, end: { x: 120, y: 130 },
      value: 12.5, unit: "m" });
    expect(local("2000 MM")).toMatchObject({ unit: "mm", value: 2000 });
    expect(local("12")).toMatchObject({ unit: "unknown" });
    for (const text of ["1250 private", "100 ± 5 mm", "scale 1:100", "12/20", "1,200 mm", "0", "-2", "1e12 m"]) {
      expect(local(text)).toBeUndefined();
    }
    expect(local("12.50 m", 21)).toBeUndefined();
  });

  it("applies page rotation/crop and nested PDF transforms exactly once", () => {
    const result = extractPdfVectorSegments({ fnArray: [OPS.save, OPS.transform, OPS.constructPath, OPS.stroke, OPS.restore,
      OPS.constructPath, OPS.stroke], argsArray: [[], [2, 0, 0, 2, 10, 20],
      [[OPS.moveTo, OPS.lineTo], [5, 10, 20, 10]], [], [], [[OPS.moveTo, OPS.lineTo], [0, 0, 0, 10]], []] },
    [0, 1, 1, 0, 20, 30], 300, 300);
    expect(result).toEqual([{ start: { x: 60, y: 50 }, end: { x: 60, y: 80 } },
      { start: { x: 20, y: 30 }, end: { x: 30, y: 30 } }]);
  });

  describe("local PDF review strokes", () => {
    const viewport = [1, 0, 0, 1, 0, 0];
    const source_bounds = { left: 40, top: 40, right: 60, bottom: 60 };

    it("finds a subpixel connector after the upload cap and ignores diagonals whose bounding box alone overlaps", () => {
      const commands = Array.from({ length: 15000 }, () => [OPS.moveTo, OPS.lineTo]).flat();
      const lines = [commands, Array.from({ length: 15000 }, () => [0, 1, 100, 1]).flat()];
      const list = { fnArray: [OPS.constructPath, OPS.stroke, OPS.constructPath, OPS.stroke, OPS.constructPath, OPS.stroke],
        argsArray: [lines, [], lines, [], [[OPS.moveTo, OPS.lineTo, OPS.moveTo, OPS.lineTo], [0, 70, 70, 0, 50, 50, 50.5, 50]], []] };
      expect(extractPdfVectorSegments(list, viewport, 100, 100)).toHaveLength(30000);
      expect(extractPdfReviewStrokes(list, viewport, 100, 100, { source_bounds, max_strokes: 1 })).toEqual({
        vector_status: "complete", strokes: [{ id: expect.any(String), start: { x: 50, y: 50 }, end: { x: 50.5, y: 50 },
          start_clipped: false, end_clipped: false }],
      });
    });

    it("retains PDF clips but not window clips and identifies the same stroke in overlapping selections", () => {
      const list = { fnArray: [OPS.constructPath, OPS.clip, OPS.endPath, OPS.constructPath, OPS.stroke],
        argsArray: [[[OPS.rectangle], [10, 0, 80, 100]], [], [],
          [[OPS.moveTo, OPS.lineTo, OPS.moveTo, OPS.lineTo, OPS.moveTo, OPS.lineTo], [20, 45, 42, 45, 0, 50, 85, 50, 15, 55, 110, 55]], []] };
      const local = (left: number, max_strokes: number) =>
        extractPdfReviewStrokes(list, viewport, 100, 100, { source_bounds: { ...source_bounds, left }, max_strokes });
      const full = local(40, 3);
      expect(full.vector_status).toBe("complete");
      expect(full.strokes[1]).toMatchObject({ start: { x: 10, y: 50 }, end: { x: 85, y: 50 }, start_clipped: true, end_clipped: false });
      expect(full.strokes[2]).toMatchObject({ start_clipped: false, end_clipped: true });
      expect(local(45, 1)).toEqual({ vector_status: "truncated", strokes: [full.strokes[1]] });
      expect(local(45, 2).strokes).toEqual(full.strokes.slice(1));
    });

    it("distinguishes missing straight evidence from an exhausted work budget", () => {
      const request = { source_bounds, max_strokes: 100 };
      const list = { fnArray: [OPS.constructPath, OPS.stroke], argsArray: [[[OPS.moveTo, OPS.curveTo], [40, 40, 45, 40, 50, 55, 60, 60]], []] };
      expect(extractPdfReviewStrokes(list, viewport, 100, 100, request)).toEqual({ vector_status: "raster_only", strokes: [] });
      expect(extractPdfReviewStrokes({ fnArray: Array(300).fill(OPS.save), argsArray: [] }, viewport, 100, 100, request))
        .toEqual({ vector_status: "truncated", strokes: [] });
    });
  });
  it("does not substitute Bezier chords or use dashed and clipped marks as precise lines", () => {
    const result = extractPdfVectorSegments({ fnArray: [OPS.constructPath, OPS.stroke, OPS.setDash, OPS.constructPath, OPS.stroke,
      OPS.setDash, OPS.save, OPS.clip, OPS.constructPath, OPS.stroke, OPS.restore], argsArray: [
      [[OPS.moveTo, OPS.curveTo, OPS.lineTo], [10, 10, 15, 20, 25, 20, 30, 10, 50, 10]], [], [[2, 2], 0],
      [[OPS.moveTo, OPS.lineTo], [20, 20, 80, 20]], [], [[], 0], [], [], [[OPS.moveTo, OPS.lineTo], [20, 30, 80, 30]], [], []] },
    [1, 0, 0, 1, 0, 0], 100, 100);
    expect(result).toEqual([{ start: { x: 30, y: 10 }, end: { x: 50, y: 10 } }]);
  });
  it("retains vectors inside page clips and clips transformed Form XObjects without inventing borders", () => {
    const result = extractPdfVectorSegments({ fnArray: [OPS.constructPath, OPS.clip, OPS.endPath,
      OPS.paintFormXObjectBegin, OPS.constructPath, OPS.stroke, OPS.paintFormXObjectEnd, OPS.constructPath, OPS.stroke],
    argsArray: [[[OPS.rectangle], [0, 0, 100, 100]], [], [], [[1, 0, 0, 1, 20, 10], [0, 0, 40, 40]],
      [[OPS.moveTo, OPS.lineTo], [-10, 20, 60, 20]], [], [], [[OPS.moveTo, OPS.lineTo], [0, 80, 100, 80]], []] },
    [1, 0, 0, 1, 0, 0], 100, 100);
    expect(result).toEqual([{ start: { x: 20, y: 30 }, end: { x: 60, y: 30 } },
      { start: { x: 0, y: 80 }, end: { x: 100, y: 80 } }]);
  });
  it("keeps diagonal intersections inside strict source-page bounds despite roundoff", () => {
    const result = extractPdfVectorSegments({ fnArray: [OPS.constructPath, OPS.stroke],
      argsArray: [[[OPS.moveTo, OPS.lineTo], [-11.3, -7.7, 101.1, 103.9]], []] }, [1, 0, 0, 1, 0, 0], 100, 100);
    expect(result).toHaveLength(1);
    for (const point of [result[0].start, result[0].end]) {
      expect(point.x).toBeGreaterThanOrEqual(0); expect(point.x).toBeLessThanOrEqual(100);
      expect(point.y).toBeGreaterThanOrEqual(0); expect(point.y).toBeLessThanOrEqual(100);
    }
  });
});
