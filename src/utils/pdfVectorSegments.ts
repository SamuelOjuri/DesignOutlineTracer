import { OPS } from "pdfjs-dist";
import type { Point } from "@/types/roof";
import type { VectorSegment } from "@/types/outline";
import type { AvailableReviewTile, DimensionLabel, ReviewSourceBounds, ReviewStroke, ReviewTileRequest } from "@/types/outlineReview";

type Matrix = [number, number, number, number, number, number];
interface OperatorList { fnArray: number[]; argsArray: unknown[][] }
const identity: Matrix = [1, 0, 0, 1, 0, 0];
const multiply = (a: Matrix, b: number[]): Matrix => [
  a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1],
  a[0] * b[2] + a[2] * b[3], a[1] * b[2] + a[3] * b[3],
  a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5],
];
const transform = (m: readonly number[], x: number, y: number): Point => ({ x: m[0] * x + m[2] * y + m[4], y: m[1] * x + m[3] * y + m[5] });

const cross = (a: Point, b: Point, p: Point) => (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x);
function clipSegment(segment: VectorSegment, polygon: Point[]): VectorSegment | null {
  const orientation = Math.sign(polygon.reduce((sum, p, i) => {
    const q = polygon[(i + 1) % polygon.length]; return sum + p.x * q.y - q.x * p.y;
  }, 0));
  if (!orientation) return null;
  let from = 0, to = 1;
  for (let i = 0; i < polygon.length; i++) {
    const a = polygon[i], b = polygon[(i + 1) % polygon.length];
    const start = orientation * cross(a, b, segment.start), end = orientation * cross(a, b, segment.end);
    if (start < 0 && end < 0) return null;
    if (start < 0) from = Math.max(from, start / (start - end));
    if (end < 0) to = Math.min(to, start / (start - end));
    if (from > to) return null;
  }
  const at = (t: number) => ({ x: segment.start.x + t * (segment.end.x - segment.start.x),
    y: segment.start.y + t * (segment.end.y - segment.start.y) });
  return { start: at(from), end: at(to) };
}

/** Extract bounded straight stroke evidence using the PDF.js public operator list.
 * Curves, dashed strokes and arbitrary clipping remain available through raster evidence.
 * This is not a semantic roof extractor and never substitutes a curve's chord.
 */
export function extractPdfVectorSegments(list: OperatorList, viewportTransform: readonly number[], width: number, height: number): VectorSegment[] {
  const result: VectorSegment[] = [];
  walkStrokes(list, viewportTransform, width, height, segment => {
    if (Math.hypot(segment.end.x - segment.start.x, segment.end.y - segment.start.y) >= 2) result.push(segment);
    return result.length < 30000;
  });
  return result;
}

export type ReviewVectors = Pick<AvailableReviewTile, "strokes" | "vector_status">;

/** Numeric PDF text only. Item width is in PDF user space, independent of font scale. */
export function pdfDimensionLabel(item: { str: string; transform: number[]; width: number; dir: string },
  index: number, viewport: readonly number[], box: ReviewSourceBounds): DimensionLabel | undefined {
  if (item.str.length > 24 || item.dir !== "ltr") return;
  const match = /^(\d{1,8}(?:\.\d{1,4})?)\s*(mm|m)?$/i.exec(item.str.trim());
  if (!match || Number(match[1]) <= 0) return;
  const [dx, dy, , , x, y] = item.transform;
  const advance = item.width / Math.hypot(dx, dy);
  if (!Number.isFinite(advance) || advance <= 0) return;
  const start = transform(viewport, x, y);
  const end = transform(viewport, x + dx * advance, y + dy * advance);
  if (![start, end].every(p => p.x >= box.left && p.x <= box.right && p.y >= box.top && p.y <= box.bottom)
    || Math.hypot(start.x - end.x, start.y - end.y) < 1) return;
  return { id: `pdf_text_${index}`, start, end, value: Number(match[1]),
    unit: match[2] ? match[2].length === 2 ? "mm" : "m" : "unknown" };
}

export function extractPdfReviewStrokes(list: OperatorList, viewportTransform: readonly number[], width: number, height: number,
  { source_bounds, max_strokes }: Pick<ReviewTileRequest, "source_bounds" | "max_strokes">): ReviewVectors {
  if (!max_strokes) return { strokes: [], vector_status: "not_requested" };
  const strokes: ReviewStroke[] = [];
  const moved = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y) > 1e-7;
  const truncated = walkStrokes(list, viewportTransform, width, height, (segment, original, op, index) => {
    if (!moved(segment.start, segment.end)) return true;
    if (strokes.length >= max_strokes) return false;
    // Source operator and subpath position, never the index within a particular window.
    strokes.push({ ...segment, id: `pdf_${op}_${index}`,
      start_clipped: moved(original.start, segment.start), end_clipped: moved(original.end, segment.end) });
    return true;
  }, source_bounds);
  return { strokes, vector_status: truncated ? "truncated" : strokes.length ? "complete" : "raster_only" };
}

/** Returns true if the visitor or work budget stopped the scan early. */
function walkStrokes(list: OperatorList, viewportTransform: readonly number[], width: number, height: number,
  visit: (segment: VectorSegment, original: VectorSegment, op: number, index: number) => boolean, bounds?: ReviewSourceBounds): boolean {
  const window = bounds && [{ x: bounds.left, y: bounds.top }, { x: bounds.right, y: bounds.top },
    { x: bounds.right, y: bounds.bottom }, { x: bounds.left, y: bounds.bottom }];
  // A PDF.js operator can contain many path commands. Bound both, independently of local stroke count.
  let work = 1_000_000;
  let matrix: Matrix = [...identity], dashed = false, clipped = false;
  let clips: Point[][] = [[{ x: 0, y: 0 }, { x: width, y: 0 }, { x: width, y: height }, { x: 0, y: height }]];
  const stack: { matrix: Matrix; dashed: boolean; clipped: boolean; clips: Point[][] }[] = [];
  let path: VectorSegment[] = [], current: Point | null = null, first: Point | null = null;
  const viewport = [...viewportTransform] as Matrix;
  const mapped = (x: number, y: number) => transform(multiply(viewport, matrix), x, y);
  const append = (end: Point) => { if (current) path.push({ start: current, end }); current = end; };
  const close = () => { if (first && current) append(first); };
  const clear = () => { path = []; current = null; first = null; };
  const save = () => stack.push({ matrix: [...matrix], dashed, clipped, clips: [...clips] });
  const restore = () => { const saved = stack.pop(); if (saved) { matrix = saved.matrix; dashed = saved.dashed; clipped = saved.clipped; clips = saved.clips; } };
  const clipPath = () => {
    const edges = path.filter(edge => Math.hypot(edge.end.x - edge.start.x, edge.end.y - edge.start.y) > 1e-7);
    const corners = edges.map(edge => edge.start);
    const turns = corners.map((p, i) => cross(p, corners[(i + 1) % corners.length], corners[(i + 2) % corners.length]));
    if (edges.length === 4 && edges.every((edge, i) => {
      const next = edges[(i + 1) % edges.length];
      return Math.hypot(edge.end.x - next.start.x, edge.end.y - next.start.y) < 1e-7;
    }) && (turns.every(turn => turn > 0) || turns.every(turn => turn < 0))) clips = [...clips, corners];
    else clipped = true;
  };
  const stroke = (op: number) => {
    if (!dashed && !clipped) for (let index = 0; index < path.length; index++) {
      const original = path[index];
      if (bounds && (work -= clips.length) < 0) return false;
      if (![original.start, original.end].every(p => Number.isFinite(p.x) && Number.isFinite(p.y))) continue;
      if (bounds && (Math.max(original.start.x, original.end.x) < bounds.left || Math.min(original.start.x, original.end.x) > bounds.right
        || Math.max(original.start.y, original.end.y) < bounds.top || Math.min(original.start.y, original.end.y) > bounds.bottom)) continue;
      let segment: VectorSegment | null = original;
      for (const clip of clips) { if (segment) segment = clipSegment(segment, clip); }
      if (segment) {
        // The page clip is always present; remove interpolation roundoff at its boundary.
        const bounded = (p: Point): Point => ({ x: Math.min(width, Math.max(0, p.x)), y: Math.min(height, Math.max(0, p.y)) });
        segment = { start: bounded(segment.start), end: bounded(segment.end) };
        // Test intersection, but never replace real endpoints with intersections at the tile border.
        if ((!window || clipSegment(segment, window)) && !visit(segment, original, op, index)) return false;
      }
    }
    clear();
    return true;
  };
  for (let i = 0; i < list.fnArray.length; i++) {
    if (bounds ? --work < 0 || stack.length > 256 || clips.length > 256 : i >= 500000) return true;
    const op = list.fnArray[i], args = list.argsArray[i] ?? [];
    if (op === OPS.save) save();
    else if (op === OPS.restore) restore();
    else if (op === OPS.transform) matrix = multiply(matrix, args as number[]);
    else if (op === OPS.setDash) dashed = Boolean((args[0] as number[])?.length);
    else if (op === OPS.clip || op === OPS.eoClip) {
      if (bounds && (work -= path.length) < 0) return true;
      clipPath();
    }
    else if (op === OPS.paintFormXObjectBegin) {
      save();
      if (args[0]) matrix = multiply(matrix, args[0] as number[]);
      if (args[1]) {
        const [left, top, right, bottom] = args[1] as number[];
        clips = [...clips, [mapped(left, top), mapped(right, top), mapped(right, bottom), mapped(left, bottom)]];
      }
    } else if (op === OPS.paintFormXObjectEnd) restore();
    else if (op === OPS.beginGroup) {
      save();
      const group = args[0] as { matrix?: number[] };
      if (group?.matrix) matrix = multiply(matrix, group.matrix);
      clipped = true;
    } else if (op === OPS.endGroup) restore();
    else if (op === OPS.beginAnnotation) { save(); clipped = true; }
    else if (op === OPS.endAnnotation) restore();
    else if (op === OPS.constructPath) {
      const operations = args[0] as number[], coordinates = args[1] as number[];
      let j = 0;
      for (const command of operations) {
        if (bounds && --work < 0) return true;
        if (command === OPS.moveTo) { current = mapped(coordinates[j++], coordinates[j++]); first = current; }
        else if (command === OPS.lineTo) append(mapped(coordinates[j++], coordinates[j++]));
        else if (command === OPS.rectangle) {
          const x = coordinates[j++], y = coordinates[j++], w = coordinates[j++], h = coordinates[j++];
          current = mapped(x, y); first = current;
          append(mapped(x + w, y)); append(mapped(x + w, y + h)); append(mapped(x, y + h)); close();
        } else if (command === OPS.closePath) close();
        else if (command === OPS.curveTo) { current = mapped(coordinates[j + 4], coordinates[j + 5]); j += 6; }
        else if (command === OPS.curveTo2 || command === OPS.curveTo3) { current = mapped(coordinates[j + 2], coordinates[j + 3]); j += 4; }
        else { if (bounds) return true; clear(); break; }
        if (bounds && path.length > 200000) return true;
        if (!bounds && path.length > 30000) { clear(); break; }
      }
    } else if (op === OPS.closePath) close();
    else if (op === OPS.stroke || op === OPS.fillStroke || op === OPS.eoFillStroke) {
      if (!stroke(i)) return true;
    } else if (op === OPS.closeStroke || op === OPS.closeFillStroke || op === OPS.closeEOFillStroke) {
      close();
      if (!stroke(i)) return true;
    } else if (op === OPS.fill || op === OPS.eoFill || op === OPS.endPath) clear();
  }
  return false;
}
