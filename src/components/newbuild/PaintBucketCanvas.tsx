import { useRef, useEffect, useState, useCallback, useId, useMemo } from "react";
import { Point } from "@/types/roof";
import { floodFill, floodFillPreview, eraseFill, extractMultipleOutlines, extractInteriorHoles, buildEdgeMap, buildRegionMap } from "@/utils/floodFill";
import { findClosestEdge, findClosestVertex, findVertexMergeTarget, mergePolygonVertex, movePolygonEdge, prepareEdgeEdit, prepareOutlineEdit, prepareVertexDeletion, prepareVertexInsertion, rasterizeOutlinesWithHoles, straightenPolygonSide, type OutlineEditResult } from "@/utils/polygonAdjust";
import { Button } from "@/components/ui/button";
import type { Box2D, RoiAnnotation } from "@/types/roi";
import { buildRoiFillMask } from "@/utils/roiFillMask";
import { boxToSource } from "@/utils/roiCoordinates";
import { snapToVectors, type RedrawRegion, type VectorSnap } from "@/utils/polylineRedraw";
import { cutoutRectangle, subtractRectangles, type CutoutRectangle } from "@/utils/rectangleCutout";
import { AnnotationOverlay } from "./AnnotationOverlay";
import type { OutlineProposal } from "@/types/outline";
import type { ReviewSourceBounds } from "@/types/outlineReview";
import type { OutlineComparison, WallComparison } from "@/utils/outlineComparison";
import { OutlineProposalOverlay } from "./OutlineProposalOverlay";
import { AcceptedOutlineOverlay } from "./AcceptedOutlineOverlay";
import { useSideFit } from "@/hooks/useSideFit";
import { usePolylineRedraw } from "@/hooks/usePolylineRedraw";
import type { VectorSegment } from "@/types/outline";
import { ZoomIn, ZoomOut, Maximize, Undo2, RotateCcw, MousePointer, PaintBucket, Scissors, Move, Loader2, RectangleHorizontal, Ruler, Plus } from "lucide-react";

type PaintTool = "fill" | "cutout" | "rectangle-cutout" | "adjust" | "straighten";

interface SelectionSnapshot {
  mask: Uint8Array | null;
  cutoutMask: Uint8Array | null;
  rectangles: CutoutRectangle[];
  outlines: Point[][];
  holes: Point[][];
  restoreDrawing?: () => void;
}

interface VertexInsertion {
  outlineIndex: number;
  edgeIndex: number;
  point: Point;
  baseOutlines: Point[][];
}

interface PendingVertexInsertion extends VertexInsertion {
  context: string;
  historyLength: number;
}

interface VertexSelection {
  outlineIndex: number;
  vertexIndex: number;
  context: string;
}

interface PaintBucketCanvasProps {
  pdfCanvas: HTMLCanvasElement;
  onOutlinesExtracted: (outlines: Point[][], editedOutlineIndex?: number, edgeRemap?: number[][]) => void;
  /** Capture parent-owned IDs, scope links and drainage alongside the local geometry history. */
  captureDrawingHistory?: () => (() => void) | undefined;
  onHolesExtracted?: (holes: Point[][]) => void;
  roofOutlines: Point[][];
  interiorHoles?: Point[][];
  penetrationHoles?: Point[][];
  acceptedRegions?: RoiAnnotation[];
  regionLabels?: Record<string, string>;
  outlineTargetId?: string | null;
  outlineProposals?: OutlineProposal[];
  outlineComparison?: OutlineComparison;
  wallComparison?: WallComparison;
  outlineFocus?: ReviewSourceBounds;
  vectorSegments?: readonly VectorSegment[];
  /** Automatic outline work that committing a redraw would cancel ("running") or discard ("review"). */
  outlineGeneration?: "running" | "review" | null;
  /** Accepted roof areas without an outline yet; Redraw warns before adding roof area inside them. */
  unoutlinedRegions?: RoiAnnotation[];
}

const REDRAW_BLOCKED: Record<"running" | "review", string> = {
  running: "Finish or cancel outline generation before applying this redraw.",
  review: "Use or discard the generated outline proposal before applying this redraw.",
};

const FILL_COLOR: [number, number, number, number] = [37, 99, 235, 15];
const PREVIEW_FILL_COLOR = [50, 130, 220, 100] as const;
const PREVIEW_REMOVE_COLOR = [220, 50, 50, 80] as const;
const PREVIEW_CUTOUT_COLOR = [255, 140, 0, 100] as const;
const DEFAULT_CUTOUT_SENSITIVITY = 40;
const DEFAULT_SELECTION_SENSITIVITY = 45;
const VERTEX_PDF_SNAP_RADIUS = 10;
const ADJUST_DRAG_THRESHOLD = 2;
const INSERT_EDGE_LENGTH = 40;
const INSERT_VERTEX_CLEARANCE = 18;
const insertionContext = (outlines: Point[][], holes: Point[][], openings: Point[][]) => JSON.stringify([outlines, holes, openings]);

export const PaintBucketCanvas = ({
  pdfCanvas,
  onOutlinesExtracted,
  captureDrawingHistory,
  onHolesExtracted,
  roofOutlines,
  interiorHoles = [],
  penetrationHoles = [],
  acceptedRegions = [],
  regionLabels,
  outlineTargetId,
  outlineProposals = [],
  outlineComparison,
  wallComparison,
  outlineFocus,
  vectorSegments = [],
  outlineGeneration = null,
  unoutlinedRegions = [],
}: PaintBucketCanvasProps) => {
  // Step 4 owns these openings. Display them without folding them into Step 3's
  // editable base geometry, which would leave stale cutouts after a later move.
  const openingMask = useMemo(() => penetrationHoles.length
    ? rasterizeOutlinesWithHoles(penetrationHoles, [], pdfCanvas.width, pdfCanvas.height) : null, [penetrationHoles, pdfCanvas]);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const previewCanvasRef = useRef<HTMLCanvasElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const [displayScale, setDisplayScale] = useState(1);
  const [fitScale, setFitScale] = useState(1);
  const [fillCount, setFillCount] = useState(0);
  const [activeTool, setActiveTool] = useState<PaintTool>("fill");
  const isCutoutMode = activeTool === "cutout" || activeTool === "rectangle-cutout";
  const isAdjustMode = activeTool === "adjust" || activeTool === "straighten";
  const [cutoutSensitivity, setCutoutSensitivity] = useState(DEFAULT_CUTOUT_SENSITIVITY);
  const cutoutSensitivityId = useId();
  const [selectionSensitivity, setSelectionSensitivity] = useState(DEFAULT_SELECTION_SENSITIVITY);
  const selectionSensitivityId = useId();
  const [isInitializing, setIsInitializing] = useState(true);
  const [selectionMessage, setSelectionMessage] = useState<string | null>(null);
  // The parent recreates annotation arrays on drawing updates; only changed boxes should rebuild the mask.
  const regionBoxesKey = JSON.stringify(acceptedRegions.map((region) => region.box_2d));
  const allowedMaskRef = useRef<Uint8Array | undefined>(undefined);

  const originalImageDataRef = useRef<ImageData | null>(null);
  const filledMaskRef = useRef<Uint8Array | null>(null);
  const maskHistoryRef = useRef<SelectionSnapshot[]>([]);
  const cachedEdgeMapRef = useRef<Uint8Array | null>(null);
  const cutoutMaskRef = useRef<Uint8Array | null>(null);
  const rectangleCutsRef = useRef<CutoutRectangle[]>([]);
  const rectangleDragRef = useRef<{ start: Point; end: Point; pointerId: number; mask: Uint8Array } | null>(null);
  const rectangleFrameRef = useRef<number | null>(null);
  const regionLabelsRef = useRef<Int32Array | null>(null);
  const regionSeedsRef = useRef<Map<number, { x: number; y: number }> | null>(null);
  const regionSensitivityRef = useRef<number | null>(null);

  // Hover preview refs
  const hoverTimerRef = useRef<number | null>(null);
  const lastPreviewPosRef = useRef<{ x: number; y: number } | null>(null);
  const previewMaskRef = useRef<Uint8Array | null>(null);
  const isComputingRef = useRef(false);

  // Rectangle drag refs
  const isDraggingRef = useRef(false);
  const dragStartRef = useRef<{ x: number; y: number } | null>(null);
  const dragCurrentRef = useRef<{ x: number; y: number } | null>(null);
  const dragMaskBeforeRef = useRef<Uint8Array | null>(null);
  const justDraggedRef = useRef(false);

  const previewRafRef = useRef<number | null>(null);

  // Adjust tool state
  const [hoveredEdge, setHoveredEdge] = useState<{ outlineIndex: number; edgeIndex: number } | null>(null);
  const [hoveredVertex, setHoveredVertex] = useState<{ outlineIndex: number; vertexIndex: number } | null>(null);
  const [vertexSelection, setVertexSelection] = useState<VertexSelection | null>(null);
  const geometryContext = insertionContext(roofOutlines, interiorHoles, penetrationHoles);
  // Bind indices to the actual geometry, including openings, rather than parent array identities.
  const selectedVertex = activeTool === "adjust" && vertexSelection?.context === geometryContext ? vertexSelection : null;
  useEffect(() => { setVertexSelection(null); }, [geometryContext, pdfCanvas, regionBoxesKey]);
  const [, setAdjustmentVersion] = useState(0);
  const pendingInsertion = useRef<PendingVertexInsertion | null>(null);
  const adjustDragRef = useRef<{
    type: "edge" | "vertex";
    outlineIndex: number;
    edgeIndex?: number;
    vertexIndex?: number;
    startX: number;
    startY: number;
    originalOutlines: Point[][];
    originalHoles: Point[][];
    pointerId: number;
    previewEdit: OutlineEditResult | null;
    previewMask: Uint8Array | null;
    mergeTarget: Point | null;
    pdfSnap: VectorSnap | null;
    insertion?: VertexInsertion;
    creating?: boolean;
    coalesce?: boolean;
    context?: string;
  } | null>(null);
  const interiorHolesRef = useRef<Point[][]>([]);
  const sourceGeometry = useRef({ roofOutlines, interiorHoles });

  useEffect(() => {
    sourceGeometry.current = { roofOutlines, interiorHoles };
  }, [roofOutlines, interiorHoles]);

  const saveHistory = useCallback((mask = filledMaskRef.current) => {
    pendingInsertion.current = null;
    maskHistoryRef.current.push({
      mask: mask?.length ? new Uint8Array(mask) : null,
      cutoutMask: cutoutMaskRef.current ? new Uint8Array(cutoutMaskRef.current) : null,
      rectangles: [...rectangleCutsRef.current],
      outlines: sourceGeometry.current.roofOutlines.map(outline => outline.map(point => ({ ...point }))),
      holes: interiorHolesRef.current.map(hole => hole.map(point => ({ ...point }))),
      restoreDrawing: captureDrawingHistory?.(),
    });
  }, [captureDrawingHistory]);

  const emitOutlinesAndHoles = useCallback((mask: Uint8Array, w: number, h: number) => {
    const outlines = extractMultipleOutlines(mask, w, h, allowedMaskRef.current);
    const holes = onHolesExtracted || rectangleCutsRef.current.length
      ? extractInteriorHoles(mask, w, h, 200, allowedMaskRef.current) : [];
    // Outline cleanup closes narrow gaps in pixel masks. Reapply explicit rectangles to keep those cuts exact.
    const result = subtractRectangles(outlines, holes, rectangleCutsRef.current);
    onOutlinesExtracted(result.outlines);
    interiorHolesRef.current = result.holes;
    onHolesExtracted?.(result.holes);
  }, [onOutlinesExtracted, onHolesExtracted]);

  const ZOOM_STEP = 0.15;
  const MIN_ZOOM = 0.2;
  const MAX_ZOOM = 3;
  const HOVER_THROTTLE = 250;
  const HOVER_MOVE_THRESHOLD = 15;

  const calculateFitScale = useCallback(() => {
    if (!containerRef.current || !pdfCanvas) return 1;
    const containerWidth = containerRef.current.clientWidth - 16;
    const containerHeight = containerRef.current.clientHeight - 16;
    return Math.min(containerWidth / pdfCanvas.width, containerHeight / pdfCanvas.height);
  }, [pdfCanvas]);

  // Initialize canvas and defer heavy computation
  useEffect(() => {
    const canvas = canvasRef.current;
    const preview = previewCanvasRef.current;
    if (!canvas || !preview || !pdfCanvas) return;

    const fit = calculateFitScale();
    setFitScale(fit);
    setDisplayScale(fit);

    canvas.width = pdfCanvas.width;
    canvas.height = pdfCanvas.height;
    preview.width = pdfCanvas.width;
    preview.height = pdfCanvas.height;

    const sizeW = `${pdfCanvas.width * fit}px`;
    const sizeH = `${pdfCanvas.height * fit}px`;
    canvas.style.width = sizeW;
    canvas.style.height = sizeH;
    preview.style.width = sizeW;
    preview.style.height = sizeH;

    const ctx = canvas.getContext("2d")!;
    ctx.drawImage(pdfCanvas, 0, 0);
    originalImageDataRef.current = ctx.getImageData(0, 0, canvas.width, canvas.height);
    allowedMaskRef.current = buildRoiFillMask(JSON.parse(regionBoxesKey) as Box2D[], canvas);
    setSelectionMessage(null);
    const manual = sourceGeometry.current;
    filledMaskRef.current = manual.roofOutlines.length
      ? rasterizeOutlinesWithHoles(manual.roofOutlines, manual.interiorHoles, canvas.width, canvas.height) : null;
    cutoutMaskRef.current = manual.interiorHoles.length
      ? rasterizeOutlinesWithHoles(manual.interiorHoles, [], canvas.width, canvas.height) : null;
    interiorHolesRef.current = manual.interiorHoles.map((hole) => hole.map((point) => ({ ...point })));
    maskHistoryRef.current = [];
    pendingInsertion.current = null;
    rectangleCutsRef.current = [];
    rectangleDragRef.current = null;
    setFillCount(manual.roofOutlines.length ? 1 : 0);

    regionLabelsRef.current = null;
    regionSeedsRef.current = null;
    regionSensitivityRef.current = null;
    setIsInitializing(true);
    const edgeFrame = requestAnimationFrame(() => {
      const imgData = originalImageDataRef.current!;
      const edgeMap = buildEdgeMap(imgData.data, canvas.width, canvas.height);
      cachedEdgeMapRef.current = edgeMap;
      setIsInitializing(false);
    });
    return () => {
      cancelAnimationFrame(edgeFrame);
      if (previewRafRef.current !== null) cancelAnimationFrame(previewRafRef.current);
      if (hoverTimerRef.current !== null) clearTimeout(hoverTimerRef.current);
      if (rectangleFrameRef.current !== null) cancelAnimationFrame(rectangleFrameRef.current);
      hoverTimerRef.current = null;
      isComputingRef.current = false;
    };
  }, [pdfCanvas, calculateFitScale, regionBoxesKey]);

  // Update canvas CSS size on zoom
  useEffect(() => {
    const canvas = canvasRef.current;
    const preview = previewCanvasRef.current;
    if (!canvas || !preview || !pdfCanvas) return;
    const sizeW = `${pdfCanvas.width * displayScale}px`;
    const sizeH = `${pdfCanvas.height * displayScale}px`;
    canvas.style.width = sizeW;
    canvas.style.height = sizeH;
    preview.style.width = sizeW;
    preview.style.height = sizeH;
  }, [displayScale, pdfCanvas]);

  // Consume each zoom request once, after the canvas has its new CSS size.
  // Switching proposals then keeps exactly the same view of the source pixels.
  const handledFocus = useRef<ReviewSourceBounds>();
  useEffect(() => {
    const viewport = containerRef.current, canvas = canvasRef.current;
    if (!outlineFocus || handledFocus.current === outlineFocus || !viewport || !canvas) return;
    const { left, right, top, bottom } = outlineFocus;
    const scale = Math.max(fitScale, Math.min(MAX_ZOOM,
      viewport.clientWidth * 0.75 / Math.max(1, right - left),
      viewport.clientHeight * 0.75 / Math.max(1, bottom - top)));
    if (scale !== displayScale) { setDisplayScale(scale); return; }
    handledFocus.current = outlineFocus;
    const page = canvas.getBoundingClientRect(), frame = viewport.getBoundingClientRect();
    viewport.scrollLeft += page.left - frame.left + (left + right) * scale / 2 - frame.width / 2;
    viewport.scrollTop += page.top - frame.top + (top + bottom) * scale / 2 - frame.height / 2;
  }, [outlineFocus, displayScale, fitScale]);

  // Handle window resize
  useEffect(() => {
    const handleResize = () => {
      const fit = calculateFitScale();
      setFitScale(fit);
      setDisplayScale(fit);
    };
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, [calculateFitScale]);

  const redrawCanvas = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas || !originalImageDataRef.current) return;
    // Keep the PDF pristine. Accepted geometry is rendered by the SVG layer;
    // pixel masks remain solely for selection, cutouts and pointer previews.
    canvas.getContext("2d")!.putImageData(originalImageDataRef.current, 0, 0);
  }, []);

  useEffect(() => { redrawCanvas(); }, [roofOutlines, fillCount, redrawCanvas]);

  // Pointer previews live in a ref; the version update requests a render without
  // committing those coordinates to the saved drawing until pointer release.
  const displayedGeometry = {
    outlines: adjustDragRef.current?.previewEdit?.outlines ?? roofOutlines,
    holes: adjustDragRef.current?.previewEdit?.holes ?? interiorHoles,
    mergeTarget: adjustDragRef.current?.mergeTarget ?? null,
    pdfSnap: adjustDragRef.current?.pdfSnap ?? null,
  };
  const pending = pendingInsertion.current;
  const liveInsertion = pending && pending.context === insertionContext(roofOutlines, interiorHoles, penetrationHoles)
    && pending.historyLength === maskHistoryRef.current.length ? pending : null;
  const insertedVertex = adjustDragRef.current?.insertion && adjustDragRef.current.previewEdit ? {
    outlineIndex: adjustDragRef.current.outlineIndex, vertexIndex: adjustDragRef.current.insertion.edgeIndex + 1,
  } : liveInsertion ? { outlineIndex: liveInsertion.outlineIndex, vertexIndex: liveInsertion.edgeIndex + 1 } : null;

  // --- Preview logic ---
  const clearPreview = useCallback(() => {
    const preview = previewCanvasRef.current;
    if (!preview) return;
    preview.getContext("2d")!.clearRect(0, 0, preview.width, preview.height);
    previewMaskRef.current = null;
    lastPreviewPosRef.current = null;
  }, []);

  const renderPreviewMask = useCallback((mask: Uint8Array, color: readonly [number, number, number, number]) => {
    const preview = previewCanvasRef.current;
    if (!preview) return;
    const ctx = preview.getContext("2d")!;
    const { width, height } = preview;
    ctx.clearRect(0, 0, width, height);
    const imgData = ctx.createImageData(width, height);
    const d = imgData.data;
    for (let i = 0; i < width * height; i++) {
      if (mask[i] && !openingMask?.[i]) {
        const idx = i * 4;
        d[idx] = color[0]; d[idx + 1] = color[1]; d[idx + 2] = color[2]; d[idx + 3] = color[3];
      }
    }
    ctx.putImageData(imgData, 0, 0);
    previewMaskRef.current = mask;
  }, [openingMask]);

  const computePreview = useCallback((hx: number, hy: number) => {
    const canvas = canvasRef.current;
    if (!canvas || !originalImageDataRef.current || isComputingRef.current || isDraggingRef.current) return;

    const w = canvas.width;
    const h = canvas.height;
    if (hx < 0 || hx >= w || hy < 0 || hy >= h) { clearPreview(); return; }

    const currentMask = filledMaskRef.current;
    const origData = originalImageDataRef.current;

    isComputingRef.current = true;
    if (previewRafRef.current) cancelAnimationFrame(previewRafRef.current);

    previewRafRef.current = requestAnimationFrame(() => {
      if (activeTool === "cutout") {
        if (!currentMask || !currentMask[hy * w + hx]) {
          clearPreview(); isComputingRef.current = false; return;
        }
        const tempMask = new Uint8Array(currentMask);
        eraseFill(tempMask, w, h, hx, hy, origData, cutoutSensitivity);
        const previewMask = new Uint8Array(w * h);
        for (let i = 0; i < w * h; i++) {
          if (currentMask[i] && !tempMask[i]) previewMask[i] = 1;
        }
        renderPreviewMask(previewMask, PREVIEW_CUTOUT_COLOR);
        isComputingRef.current = false;
        return;
      }

      // Fill tool: hovering on filled area — show removal preview
      if (currentMask && currentMask[hy * w + hx]) {
        const previewMask = new Uint8Array(w * h);
        const visited = new Uint8Array(w * h);
        const stack: number[] = [hx, hy];
        while (stack.length > 0) {
          const sy = stack.pop()!;
          const sx = stack.pop()!;
          if (sx < 0 || sx >= w || sy < 0 || sy >= h) continue;
          const si = sy * w + sx;
          if (visited[si] || !currentMask[si]) continue;
          visited[si] = 1;
          previewMask[si] = 1;
          stack.push(sx + 1, sy, sx - 1, sy, sx, sy + 1, sx, sy - 1);
        }
        renderPreviewMask(previewMask, PREVIEW_REMOVE_COLOR);
        isComputingRef.current = false;
        return;
      }

      // Fill preview
      const edgeMap = cachedEdgeMapRef.current;
      if (!edgeMap) { isComputingRef.current = false; return; }

      const result = floodFillPreview(origData.data, w, h, hx, hy, edgeMap, currentMask || undefined, selectionSensitivity, allowedMaskRef.current);
      if (result.filledPixelCount < 50) { clearPreview(); isComputingRef.current = false; return; }

      const previewMask = new Uint8Array(w * h);
      for (let i = 0; i < w * h; i++) {
        if (result.filledMask[i] && (!currentMask || !currentMask[i]) && !cutoutMaskRef.current?.[i]) previewMask[i] = 1;
      }
      renderPreviewMask(previewMask, PREVIEW_FILL_COLOR);
      isComputingRef.current = false;
    });
  }, [activeTool, cutoutSensitivity, selectionSensitivity, clearPreview, renderPreviewMask]);

  const getCanvasPos = useCallback((e: Pick<React.MouseEvent, "clientX" | "clientY">) => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const x = Math.round((e.clientX - rect.left) / displayScale);
    const y = Math.round((e.clientY - rect.top) / displayScale);
    if (x < 0 || x >= canvas.width || y < 0 || y >= canvas.height) return null;
    return { x, y };
  }, [displayScale]);

  const cancelRectangleDrag = useCallback(() => {
    const drag = rectangleDragRef.current;
    rectangleDragRef.current = null;
    if (rectangleFrameRef.current !== null) cancelAnimationFrame(rectangleFrameRef.current);
    rectangleFrameRef.current = null;
    const canvas = previewCanvasRef.current;
    if (drag && canvas?.hasPointerCapture(drag.pointerId)) canvas.releasePointerCapture(drag.pointerId);
    clearPreview();
  }, [clearPreview]);

  useEffect(() => {
    const cancel = (event: KeyboardEvent) => {
      if (event.key === "Escape" && rectangleDragRef.current) {
        cancelRectangleDrag();
        setSelectionMessage("Rectangle cut cancelled.");
      }
    };
    window.addEventListener("keydown", cancel);
    window.addEventListener("blur", cancelRectangleDrag);
    return () => {
      window.removeEventListener("keydown", cancel);
      window.removeEventListener("blur", cancelRectangleDrag);
      cancelRectangleDrag();
    };
  }, [activeTool, displayScale, cancelRectangleDrag]);

  const rectanglePosition = useCallback((event: React.PointerEvent<HTMLCanvasElement>): Point => {
    const bounds = event.currentTarget.getBoundingClientRect();
    return {
      x: Math.round((event.clientX - bounds.left) / displayScale),
      y: Math.round((event.clientY - bounds.top) / displayScale),
    };
  }, [displayScale]);

  const previewRectangle = useCallback(() => {
    rectangleFrameRef.current = null;
    const drag = rectangleDragRef.current;
    const canvas = previewCanvasRef.current;
    if (!drag || !canvas) return;
    const { left, top, right, bottom } = cutoutRectangle(drag.start, drag.end, canvas.width, canvas.height);
    clearPreview();
    if (right <= left || bottom <= top) return;
    const ctx = canvas.getContext("2d")!;
    // Only allocate the rectangle's pixels while dragging on large plan images.
    const image = ctx.createImageData(right - left, bottom - top);
    for (let y = top; y < bottom; y++) for (let x = left; x < right; x++) {
      if (drag.mask[y * canvas.width + x]) {
        image.data.set(PREVIEW_CUTOUT_COLOR, ((y - top) * image.width + x - left) * 4);
      }
    }
    ctx.putImageData(image, left, top);
    ctx.strokeStyle = "rgba(230, 110, 0, 0.9)";
    ctx.lineWidth = 2 / displayScale;
    ctx.setLineDash([6 / displayScale, 4 / displayScale]);
    ctx.strokeRect(left, top, right - left, bottom - top);
    ctx.setLineDash([]);
  }, [clearPreview, displayScale]);

  const handleRectangleDown = useCallback((event: React.PointerEvent<HTMLCanvasElement>) => {
    if (activeTool !== "rectangle-cutout" || isInitializing || event.button !== 0 || rectangleDragRef.current) return;
    const canvas = event.currentTarget;
    event.preventDefault();
    canvas.setPointerCapture(event.pointerId);
    const start = rectanglePosition(event);
    rectangleDragRef.current = {
      start, end: start, pointerId: event.pointerId,
      mask: rasterizeOutlinesWithHoles(roofOutlines, interiorHolesRef.current, canvas.width, canvas.height),
    };
    setSelectionMessage(null);
    clearPreview();
  }, [activeTool, isInitializing, rectanglePosition, roofOutlines, clearPreview]);

  const handleRectangleMove = useCallback((event: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = rectangleDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    drag.end = rectanglePosition(event);
    if (rectangleFrameRef.current === null) rectangleFrameRef.current = requestAnimationFrame(previewRectangle);
  }, [rectanglePosition, previewRectangle]);

  const handleRectangleUp = useCallback((event: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = rectangleDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const canvas = event.currentTarget;
    const end = rectanglePosition(event);
    const rect = cutoutRectangle(drag.start, end, canvas.width, canvas.height);
    cancelRectangleDrag();
    // A click or accidental movement must not remove a thin strip of roof.
    if ((rect.right - rect.left) * displayScale < 3 || (rect.bottom - rect.top) * displayScale < 3) return;
    const result = subtractRectangles(roofOutlines, interiorHolesRef.current, [rect]);
    if (!result.changed) {
      setSelectionMessage("No selected area inside that rectangle.");
      return;
    }
    saveHistory();
    rectangleCutsRef.current.push(rect);
    const mask = rasterizeOutlinesWithHoles(result.outlines, result.holes, canvas.width, canvas.height);
    // Remove the rectangle from the source mask and prevent later fills from restoring it.
    if (!cutoutMaskRef.current) cutoutMaskRef.current = new Uint8Array(mask.length);
    for (let y = rect.top; y < rect.bottom; y++) {
      mask.fill(0, y * canvas.width + rect.left, y * canvas.width + rect.right);
      cutoutMaskRef.current.fill(1, y * canvas.width + rect.left, y * canvas.width + rect.right);
    }
    filledMaskRef.current = mask;
    interiorHolesRef.current = result.holes;
    onOutlinesExtracted(result.outlines);
    onHolesExtracted?.(result.holes);
    setFillCount(count => count + 1);
    setSelectionMessage("Selected area inside the rectangle removed. Use Undo to restore it.");
  }, [rectanglePosition, cancelRectangleDrag, displayScale, roofOutlines, saveHistory, onOutlinesExtracted, onHolesExtracted]);

  const fillAtPoint = useCallback((x: number, y: number): boolean => {
    const canvas = canvasRef.current;
    if (!canvas || !originalImageDataRef.current) return false;
    const w = canvas.width, h = canvas.height;
    const origData = originalImageDataRef.current;
    const currentMask = filledMaskRef.current;

    if (currentMask && currentMask[y * w + x]) return false;
    if (cutoutMaskRef.current && cutoutMaskRef.current[y * w + x]) return false;

    const imageData = new ImageData(new Uint8ClampedArray(origData.data), w, h);
    const result = floodFill(imageData, x, y, FILL_COLOR, currentMask || undefined, selectionSensitivity, true, allowedMaskRef.current);
    if (result.filledPixelCount < 50) {
      setSelectionMessage("No area found at this spot. Click a clear part of the roof away from lines and symbols.");
      return false;
    }

    const cutout = cutoutMaskRef.current;
    if (cutout) {
      for (let i = 0; i < w * h; i++) {
        if (cutout[i]) result.filledMask[i] = 0;
      }
    }

    filledMaskRef.current = result.filledMask;
    setSelectionMessage(null);
    return true;
  }, [selectionSensitivity]);

  // --- Rectangle drag for multi-select ---
  const getRegionsInRect = useCallback((x1: number, y1: number, x2: number, y2: number, w: number): Set<number> => {
    if (regionSensitivityRef.current !== selectionSensitivity) {
      const image = originalImageDataRef.current;
      const edgeMap = cachedEdgeMapRef.current;
      if (!image || !edgeMap) return new Set();
      const { regionLabels, regionSeeds } = buildRegionMap(
        image.data, image.width, image.height, edgeMap, selectionSensitivity, allowedMaskRef.current
      );
      regionLabelsRef.current = regionLabels;
      regionSeedsRef.current = regionSeeds;
      regionSensitivityRef.current = selectionSensitivity;
    }
    const labels = regionLabelsRef.current;
    const seeds = regionSeedsRef.current;
    if (!labels || !seeds) return new Set();

    const currentMask = filledMaskRef.current;
    const cutout = cutoutMaskRef.current;
    const hitRegions = new Set<number>();

    const step = Math.max(2, Math.round(Math.min(x2 - x1, y2 - y1) / 40));
    for (let y = y1; y <= y2; y += step) {
      for (let x = x1; x <= x2; x += step) {
        const pi = y * w + x;
        const regionId = labels[pi];
        if (regionId <= 0 || hitRegions.has(regionId)) continue;
        if (!seeds.has(regionId)) continue;
        if (currentMask && currentMask[pi]) continue;
        if (cutout && cutout[pi]) continue;
        hitRegions.add(regionId);
      }
    }
    return hitRegions;
  }, [selectionSensitivity]);

  const buildRegionPreviewMask = useCallback((regionIds: Set<number>, w: number, h: number): Uint8Array => {
    const labels = regionLabelsRef.current;
    const mask = new Uint8Array(w * h);
    if (!labels || regionIds.size === 0) return mask;
    const currentMask = filledMaskRef.current;
    const cutout = cutoutMaskRef.current;

    for (let i = 0; i < w * h; i++) {
      if (regionIds.has(labels[i]) && (!currentMask || !currentMask[i]) && (!cutout || !cutout[i])) {
        mask[i] = 1;
      }
    }
    return mask;
  }, []);

  const renderRectPreview = useCallback(() => {
    const preview = previewCanvasRef.current;
    const canvas = canvasRef.current;
    const start = dragStartRef.current;
    const current = dragCurrentRef.current;
    if (!preview || !canvas || !start || !current) return;

    const w = canvas.width, h = canvas.height;
    const ctx = preview.getContext("2d")!;
    ctx.clearRect(0, 0, w, h);

    const x1 = Math.max(0, Math.min(start.x, current.x));
    const y1 = Math.max(0, Math.min(start.y, current.y));
    const x2 = Math.min(w - 1, Math.max(start.x, current.x));
    const y2 = Math.min(h - 1, Math.max(start.y, current.y));

    if (x2 - x1 > 5 || y2 - y1 > 5) {
      const regionIds = getRegionsInRect(x1, y1, x2, y2, w);
      if (regionIds.size > 0) {
        const previewMask = buildRegionPreviewMask(regionIds, w, h);
        const imgData = ctx.createImageData(w, h);
        const d = imgData.data;
        for (let i = 0; i < w * h; i++) {
          if (previewMask[i]) {
            const idx = i * 4;
            d[idx] = PREVIEW_FILL_COLOR[0]; d[idx + 1] = PREVIEW_FILL_COLOR[1];
            d[idx + 2] = PREVIEW_FILL_COLOR[2]; d[idx + 3] = PREVIEW_FILL_COLOR[3];
          }
        }
        ctx.putImageData(imgData, 0, 0);
      }
    }

    ctx.strokeStyle = "rgba(50, 130, 220, 0.8)";
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 4]);
    ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
    ctx.setLineDash([]);
  }, [getRegionsInRect, buildRegionPreviewMask]);

  const commitAdjustment = useCallback((edit: OutlineEditResult, mask?: Uint8Array | null, coalesce = false) => {
    const canvas = canvasRef.current;
    if (!canvas || edit.error) { setSelectionMessage(edit.error); return; }
    const previous = sourceGeometry.current;
    const holesChanged = JSON.stringify(edit.holes) !== JSON.stringify(interiorHolesRef.current);
    if (!holesChanged && JSON.stringify(edit.outlines) === JSON.stringify(previous.roofOutlines)) return;
    setVertexSelection(null);
    if (!coalesce) saveHistory();
    filledMaskRef.current = mask ?? rasterizeOutlinesWithHoles(edit.outlines, edit.holes, canvas.width, canvas.height);
    if (holesChanged) {
      const previousHoleMask = rasterizeOutlinesWithHoles(interiorHolesRef.current, [], canvas.width, canvas.height);
      const nextHoleMask = rasterizeOutlinesWithHoles(edit.holes, [], canvas.width, canvas.height);
      const exclusions = new Uint8Array(cutoutMaskRef.current ?? previousHoleMask);
      for (let index = 0; index < exclusions.length; index++) {
        if (previousHoleMask[index]) exclusions[index] = 0;
        if (nextHoleMask[index]) exclusions[index] = 1;
      }
      for (const rectangle of rectangleCutsRef.current) {
        for (let row = rectangle.top; row < rectangle.bottom; row++) {
          exclusions.fill(1, row * canvas.width + rectangle.left, row * canvas.width + rectangle.right);
        }
      }
      cutoutMaskRef.current = exclusions;
      interiorHolesRef.current = edit.holes;
    }
    if (edit.edgeRemap) onOutlinesExtracted(edit.outlines, edit.editedOutlineIndex, edit.edgeRemap);
    else onOutlinesExtracted(edit.outlines, edit.editedOutlineIndex);
    if (holesChanged) onHolesExtracted?.(edit.holes);
    setFillCount(count => count + (coalesce ? 0 : 1));
    setSelectionMessage(edit.repaired ? "Existing boundary defects repaired." : null);
  }, [saveHistory, onOutlinesExtracted, onHolesExtracted]);

  const cancelAdjustment = useCallback(() => {
    const drag = adjustDragRef.current;
    if (!drag) return;
    adjustDragRef.current = null;
    const canvas = previewCanvasRef.current;
    if (canvas?.hasPointerCapture(drag.pointerId)) canvas.releasePointerCapture(drag.pointerId);
    setAdjustmentVersion(version => version + 1);
    setSelectionMessage(null);
  }, []);

  const sideFit = useSideFit({ enabled: isAdjustMode && !isInitializing && roofOutlines.length > 0,
    outlines: roofOutlines, holes: interiorHoles, openings: penetrationHoles, vectors: vectorSegments,
    source: pdfCanvas, scale: displayScale, onCommit: commitAdjustment,
    onActivate: () => {
      cancelAdjustment();
      setVertexSelection(null);
      pendingInsertion.current = null;
      polylineRedraw.cancel();
      setHoveredEdge(null);
      setHoveredVertex(null);
      setSelectionMessage(null);
      setActiveTool("adjust");
    } });

  const pendingRedrawRegions: RedrawRegion[] = unoutlinedRegions.map(region => {
    const rect = boxToSource(region.box_2d, pdfCanvas);
    return { id: region.id, label: regionLabels?.[region.id] ?? region.label,
      left: rect.x, top: rect.y, right: rect.x + rect.width, bottom: rect.y + rect.height };
  });
  const polylineRedraw = usePolylineRedraw({ enabled: isAdjustMode && !isInitializing && roofOutlines.length > 0,
    outlines: roofOutlines, holes: interiorHoles, openings: penetrationHoles, vectors: vectorSegments,
    source: pdfCanvas, scale: displayScale, onCommit: commitAdjustment,
    commitBlocked: outlineGeneration ? REDRAW_BLOCKED[outlineGeneration] : null, pendingRegions: pendingRedrawRegions,
    onActivate: () => {
      cancelAdjustment();
      setVertexSelection(null);
      pendingInsertion.current = null;
      sideFit.cancel();
      setHoveredEdge(null);
      setHoveredVertex(null);
      setSelectionMessage(null);
      setActiveTool("adjust");
    } });

  const selectTool = (tool: PaintTool) => {
    cancelAdjustment();
    setVertexSelection(null);
    pendingInsertion.current = null;
    sideFit.cancel();
    polylineRedraw.cancel();
    setHoveredEdge(null);
    setHoveredVertex(null);
    setSelectionMessage(null);
    setActiveTool(tool);
  };

  useEffect(() => {
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      cancelAdjustment();
      setVertexSelection(null);
      setSelectionMessage(null);
      if (activeTool === "straighten") {
        setActiveTool("adjust");
        setHoveredEdge(null);
        setHoveredVertex(null);
        setSelectionMessage(null);
      }
    };
    const blur = () => { cancelAdjustment(); setVertexSelection(null); };
    window.addEventListener("keydown", escape);
    window.addEventListener("blur", blur);
    return () => {
      window.removeEventListener("keydown", escape);
      window.removeEventListener("blur", blur);
      cancelAdjustment();
    };
  }, [activeTool, displayScale, pdfCanvas, cancelAdjustment]);

  const handleAdjustmentDown = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (event.button !== 0 || isInitializing || adjustDragRef.current || sideFit.active || polylineRedraw.active
      || (activeTool !== "adjust" && activeTool !== "straighten")) return;
    const position = getCanvasPos(event);
    if (!position) return;
    event.currentTarget.focus({ preventScroll: true });
    setVertexSelection(null);
    setSelectionMessage(null);
    const vertex = activeTool === "adjust" ? findClosestVertex(position.x, position.y, roofOutlines, 10 / displayScale) : null;
    const edge = vertex ? null : findClosestEdge(position.x, position.y, roofOutlines, 12 / displayScale);
    const outlineIndex = vertex?.outlineIndex ?? edge?.outlineIndex;
    if (outlineIndex === undefined) { pendingInsertion.current = null; setAdjustmentVersion(version => version + 1); return; }
    const insertion = liveInsertion && vertex?.outlineIndex === liveInsertion.outlineIndex
      && vertex.vertexIndex === liveInsertion.edgeIndex + 1 ? liveInsertion : undefined;
    if (!insertion) pendingInsertion.current = null;
    adjustDragRef.current = {
      type: vertex ? "vertex" : "edge", outlineIndex,
      vertexIndex: vertex?.vertexIndex, edgeIndex: edge?.edgeIndex,
      startX: position.x, startY: position.y, pointerId: event.pointerId,
      originalOutlines: roofOutlines.map(outline => outline.map(point => ({ ...point }))),
      originalHoles: interiorHolesRef.current.map(hole => hole.map(point => ({ ...point }))),
      previewEdit: null, previewMask: null, mergeTarget: null, pdfSnap: null,
      context: geometryContext,
      ...(insertion ? { insertion, coalesce: true } : {}),
    };
    event.currentTarget.setPointerCapture(event.pointerId);
    event.preventDefault();
  };

  const beginInsertion = (target: VertexInsertion, event?: React.PointerEvent<HTMLButtonElement>) => {
    if (activeTool !== "adjust" || isInitializing || outlineGeneration || adjustDragRef.current) return;
    setVertexSelection(null);
    const edit = prepareVertexInsertion(roofOutlines, interiorHolesRef.current, penetrationHoles,
      target.outlineIndex, target.edgeIndex, target.point, pdfCanvas);
    if (edit.error) { setSelectionMessage(edit.error); return; }
    if (!event) {
      commitAdjustment(edit);
      pendingInsertion.current = { ...target, context: insertionContext(edit.outlines, edit.holes, penetrationHoles),
        historyLength: maskHistoryRef.current.length };
      setHoveredEdge(null); setHoveredVertex(null);
      setSelectionMessage("Drag the new vertex to place it. Insertion and its first move share one Undo.");
      setAdjustmentVersion(version => version + 1);
      return;
    }
    if (event.button !== 0) return;
    const position = getCanvasPos(event);
    if (!position) return;
    event.preventDefault(); event.stopPropagation();
    pendingInsertion.current = null;
    adjustDragRef.current = {
      type: "vertex", outlineIndex: target.outlineIndex, vertexIndex: target.edgeIndex + 1,
      startX: position.x, startY: position.y, pointerId: event.pointerId,
      originalOutlines: edit.outlines, originalHoles: edit.holes,
      previewEdit: edit, previewMask: null, mergeTarget: null, pdfSnap: null,
      insertion: target, creating: true, context: insertionContext(roofOutlines, interiorHoles, penetrationHoles),
    };
    // The handle disappears during placement; keep capture on the stable interaction canvas.
    previewCanvasRef.current?.setPointerCapture(event.pointerId);
    setHoveredEdge(null); setHoveredVertex(null);
    setSelectionMessage("Drag to place the new vertex; release to add it. Esc cancels.");
    setAdjustmentVersion(version => version + 1);
  };

  const previewAdjustment = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = adjustDragRef.current;
    const position = getCanvasPos(event);
    const canvas = canvasRef.current;
    if (!drag || drag.pointerId !== event.pointerId || !position || !canvas) return;
    if (drag.context !== geometryContext) {
      cancelAdjustment();
      setSelectionMessage("The drawing changed during adjustment. Start the edit again.");
      return;
    }
    // Grabbing a corner must not move it onto a nearby PDF point before a drag starts.
    if (drag.type === "vertex" && Math.hypot(position.x - drag.startX, position.y - drag.startY) * displayScale < ADJUST_DRAG_THRESHOLD) {
      drag.previewEdit = drag.creating && drag.insertion
        ? prepareVertexInsertion(drag.insertion.baseOutlines, drag.originalHoles, penetrationHoles,
          drag.outlineIndex, drag.insertion.edgeIndex, drag.insertion.point, pdfCanvas) : null;
      drag.previewMask = null;
      drag.mergeTarget = null;
      drag.pdfSnap = null;
      setSelectionMessage(null);
      setAdjustmentVersion(version => version + 1);
      return;
    }
    const original = drag.originalOutlines[drag.outlineIndex];
    const prepare = (candidate: Point[], edgeMove = false): OutlineEditResult => {
      if (candidate.some(point => point.x < 0 || point.y < 0 || point.x > canvas.width || point.y > canvas.height)) {
        return { outlines: drag.originalOutlines, holes: drag.originalHoles, repaired: false,
          error: "Edit blocked: the boundary would extend outside the drawing page." };
      }
      if (drag.insertion) {
        const edit = prepareVertexInsertion(drag.insertion.baseOutlines, drag.originalHoles, penetrationHoles,
          drag.outlineIndex, drag.insertion.edgeIndex, drag.insertion.point, pdfCanvas, candidate[drag.vertexIndex!]);
        if (drag.coalesce && edit.edgeRemap) {
          // The saved drawing already has the split: remap from its two sides, not the unsplit base.
          const changedSide = edit.edgeRemap[drag.insertion.edgeIndex].length === 0;
          // Both saved halves already inherited the original marking. Keep each
          // once when sliding along the side, and drop both if its shape changes.
          edit.edgeRemap = original.map((_, index) => changedSide
            && (index === drag.insertion!.edgeIndex || index === drag.insertion!.edgeIndex + 1) ? [] : [index]);
        }
        return edit;
      }
      return edgeMove
        ? prepareEdgeEdit(drag.originalOutlines, drag.outlineIndex, drag.edgeIndex!,
          position.x - drag.startX, position.y - drag.startY, drag.originalHoles)
        : prepareOutlineEdit(drag.originalOutlines, drag.outlineIndex, candidate, drag.originalHoles);
    };
    let candidate: Point[] | null;
    drag.mergeTarget = null;
    drag.pdfSnap = null;
    if (activeTool === "straighten") {
      candidate = straightenPolygonSide(original, drag.edgeIndex!);
    } else if (drag.type === "vertex") {
      const vertexIndex = drag.vertexIndex!;
      // Snap the vertex's destination, retaining the offset where its handle was grabbed.
      const movedPosition = {
        x: original[vertexIndex].x + position.x - drag.startX,
        y: original[vertexIndex].y + position.y - drag.startY,
      };
      let destination = {
        x: Math.round(movedPosition.x),
        y: Math.round(movedPosition.y),
      };
      const target = drag.insertion || event.shiftKey || event.altKey ? null : findVertexMergeTarget(original, vertexIndex, destination, 8 / displayScale);
      if (target !== null) {
        candidate = mergePolygonVertex(original, vertexIndex, target);
        if (candidate) drag.mergeTarget = original[target];
      } else {
        const moved = (point: Point) => original.map((existing, index) => index === vertexIndex ? point : existing);
        if (event.shiftKey) {
          const previous = original[(vertexIndex + original.length - 1) % original.length];
          const next = original[(vertexIndex + 1) % original.length];
          const options = [{ x: previous.x, y: next.y }, { x: next.x, y: previous.y }]
            .sort((first, second) => Math.hypot(first.x - destination.x, first.y - destination.y) - Math.hypot(second.x - destination.x, second.y - destination.y));
          const snapped = options.find(option => !prepare(moved(option)).error);
          if (snapped) destination = snapped;
          else {
            drag.previewEdit = null;
            drag.previewMask = null;
            setSelectionMessage(prepare(moved(options[0])).error);
            setAdjustmentVersion(version => version + 1);
            return;
          }
        } else if (!event.altKey) {
          drag.pdfSnap = snapToVectors(movedPosition, vectorSegments, VERTEX_PDF_SNAP_RADIUS / displayScale);
          if (drag.pdfSnap) destination = drag.pdfSnap.point;
        }
        candidate = moved(destination);
      }
    } else {
      candidate = movePolygonEdge(original, drag.edgeIndex!, position.x - drag.startX, position.y - drag.startY);
    }
    const edit = candidate ? prepare(candidate, activeTool === "adjust" && drag.type === "edge") : null;
    if (!edit || edit.error) {
      drag.previewEdit = null;
      drag.previewMask = null;
      drag.mergeTarget = null;
      drag.pdfSnap = null;
      setSelectionMessage(edit?.error ?? "This side is not close enough to horizontal or vertical.");
    } else {
      drag.previewEdit = edit;
      drag.previewMask = rasterizeOutlinesWithHoles(edit.outlines, edit.holes, canvas.width, canvas.height);
      const targetMessage = drag.mergeTarget ? "Merge vertex" : drag.pdfSnap ? `PDF ${drag.pdfSnap.kind}` : null;
      setSelectionMessage([targetMessage, edit.repaired ? "Existing boundary defects will be repaired." : null]
        .filter(Boolean).join(". ") || null);
    }
    setAdjustmentVersion(version => version + 1);
  };

  const handleAdjustmentMove = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (isInitializing || (activeTool !== "adjust" && activeTool !== "straighten")) return;
    if (adjustDragRef.current) { previewAdjustment(event); return; }
    const position = getCanvasPos(event);
    if (!position) return;
    const vertex = activeTool === "adjust" ? findClosestVertex(position.x, position.y, roofOutlines, 10 / displayScale) : null;
    setHoveredVertex(vertex);
    setHoveredEdge(vertex ? null : findClosestEdge(position.x, position.y, roofOutlines, 12 / displayScale));
  };

  const handleAdjustmentUp = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = adjustDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    if (drag.context !== geometryContext) { cancelAdjustment(); return; }
    const position = getCanvasPos(event);
    if (!position) { cancelAdjustment(); return; }
    const moved = Math.hypot(position.x - drag.startX, position.y - drag.startY) * displayScale >= ADJUST_DRAG_THRESHOLD;
    if (moved || activeTool === "straighten" || drag.creating) previewAdjustment(event);
    else {
      cancelAdjustment();
      if (activeTool === "adjust" && drag.type === "vertex") {
        setVertexSelection({ outlineIndex: drag.outlineIndex, vertexIndex: drag.vertexIndex!, context: geometryContext });
      }
      return;
    }
    if (adjustDragRef.current !== drag) return;
    adjustDragRef.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    if (drag.previewEdit) {
      commitAdjustment(drag.previewEdit, drag.previewMask, drag.coalesce);
      pendingInsertion.current = drag.creating && !moved && drag.insertion ? {
        ...drag.insertion, context: insertionContext(drag.previewEdit.outlines, drag.previewEdit.holes, penetrationHoles),
        historyLength: maskHistoryRef.current.length,
      } : null;
      if (pendingInsertion.current) setSelectionMessage("Drag the new vertex to place it. Insertion and its first move share one Undo.");
    }
    setHoveredVertex(null);
    setHoveredEdge(null);
    setAdjustmentVersion(version => version + 1);
  };

  const handleAdjustmentKeyDown = (event: React.KeyboardEvent<HTMLCanvasElement>) => {
    if ((event.key !== "Delete" && event.key !== "Backspace") || event.repeat || event.nativeEvent.isComposing
      || event.ctrlKey || event.metaKey || event.altKey || document.activeElement !== event.currentTarget
      || activeTool !== "adjust" || sideFit.active || polylineRedraw.active || isInitializing
      || adjustDragRef.current || !selectedVertex) return;
    event.preventDefault();
    event.stopPropagation();
    if (outlineGeneration) {
      setSelectionMessage(outlineGeneration === "running"
        ? "Finish or cancel outline generation before deleting a vertex."
        : "Use or discard the generated outline proposal before deleting a vertex.");
      return;
    }
    const edit = prepareVertexDeletion(roofOutlines, interiorHolesRef.current, penetrationHoles,
      selectedVertex.outlineIndex, selectedVertex.vertexIndex);
    if (edit.error) { setSelectionMessage(edit.error); return; }
    commitAdjustment(edit);
    setHoveredVertex(null);
    setHoveredEdge(null);
  };

  // --- Mouse handlers ---
  const handleMouseDown = useCallback((e: React.MouseEvent<HTMLCanvasElement>) => {
    if (e.button !== 0 || isInitializing || activeTool === "rectangle-cutout" || activeTool === "adjust" || activeTool === "straighten") return;
    const pos = getCanvasPos(e);
    if (!pos) return;

    const canvas = canvasRef.current;
    if (!canvas || !originalImageDataRef.current) return;
    const w = canvas.width;
    const currentMask = filledMaskRef.current;

    if (activeTool === "fill" && allowedMaskRef.current && !allowedMaskRef.current[pos.y * w + pos.x]) {
      setSelectionMessage("Click inside a green roof region to select an area.");
      clearPreview();
      return;
    }
    setSelectionMessage(null);

    if (activeTool === "fill" && (!currentMask || !currentMask[pos.y * w + pos.x])) {
      dragStartRef.current = pos;
      dragCurrentRef.current = pos;
      isDraggingRef.current = true;
      justDraggedRef.current = false;

      dragMaskBeforeRef.current = currentMask ? new Uint8Array(currentMask) : new Uint8Array(0);
      clearPreview();
      return;
    }
  }, [getCanvasPos, activeTool, clearPreview, isInitializing]);

  const handleMouseMove = useCallback((e: React.MouseEvent<HTMLCanvasElement>) => {
    if (isInitializing || activeTool === "rectangle-cutout" || activeTool === "adjust" || activeTool === "straighten") return;
    const pos = getCanvasPos(e);
    if (!pos) return;

    if (isDraggingRef.current && activeTool === "fill") {
      dragCurrentRef.current = pos;
      renderRectPreview();
      return;
    }

    const last = lastPreviewPosRef.current;
    if (last && Math.abs(pos.x - last.x) < HOVER_MOVE_THRESHOLD && Math.abs(pos.y - last.y) < HOVER_MOVE_THRESHOLD) return;
    lastPreviewPosRef.current = pos;

    if (hoverTimerRef.current) return;
    hoverTimerRef.current = window.setTimeout(() => {
      hoverTimerRef.current = null;
      const p = lastPreviewPosRef.current;
      if (p) computePreview(p.x, p.y);
    }, HOVER_THROTTLE);
  }, [getCanvasPos, computePreview, activeTool, renderRectPreview, isInitializing]);

  const handleMouseUp = useCallback(() => {
    if (!isDraggingRef.current) return;
    isDraggingRef.current = false;

    const start = dragStartRef.current;
    const end = dragCurrentRef.current;
    const canvas = canvasRef.current;

    if (!start || !end || !canvas || !originalImageDataRef.current) {
      dragStartRef.current = null;
      dragCurrentRef.current = null;
      clearPreview();
      return;
    }

    const w = canvas.width, h = canvas.height;
    const x1 = Math.max(0, Math.min(start.x, end.x));
    const y1 = Math.max(0, Math.min(start.y, end.y));
    const x2 = Math.min(w - 1, Math.max(start.x, end.x));
    const y2 = Math.min(h - 1, Math.max(start.y, end.y));

    // Small rect = single click
    if (x2 - x1 < 5 && y2 - y1 < 5) {
      justDraggedRef.current = true;
      dragStartRef.current = null;
      dragCurrentRef.current = null;
      clearPreview();

      if (fillAtPoint(start.x, start.y)) {
        const beforeMask = dragMaskBeforeRef.current;
        if (beforeMask) saveHistory(beforeMask);
        setFillCount(c => c + 1);
        redrawCanvas();
        emitOutlinesAndHoles(filledMaskRef.current!, w, h);
      }
      dragMaskBeforeRef.current = null;
      requestAnimationFrame(() => { justDraggedRef.current = false; });
      return;
    }

    justDraggedRef.current = true;

    const regionIds = getRegionsInRect(x1, y1, x2, y2, w);
    let filled = false;

    if (regionIds.size > 0) {
      const regionPixels = buildRegionPreviewMask(regionIds, w, h);
      const currentMask = filledMaskRef.current || new Uint8Array(w * h);
      let newCount = 0;

      for (let i = 0; i < w * h; i++) {
        if (regionPixels[i] && !currentMask[i]) { currentMask[i] = 1; newCount++; }
      }

      if (newCount > 0) { filledMaskRef.current = currentMask; filled = true; }
    }

    if (filled) {
      const beforeMask = dragMaskBeforeRef.current;
      if (beforeMask) saveHistory(beforeMask);
      setFillCount(c => c + 1);
      redrawCanvas();
      if (filledMaskRef.current) {
        emitOutlinesAndHoles(filledMaskRef.current, w, h);
      }
    }

    dragStartRef.current = null;
    dragCurrentRef.current = null;
    dragMaskBeforeRef.current = null;
    clearPreview();
    redrawCanvas();
    requestAnimationFrame(() => { justDraggedRef.current = false; });
  }, [emitOutlinesAndHoles, clearPreview, redrawCanvas, getRegionsInRect, buildRegionPreviewMask, fillAtPoint, saveHistory]);

  const handleMouseLeave = useCallback((event: React.MouseEvent<HTMLCanvasElement>) => {
    if (event.relatedTarget instanceof Element && event.relatedTarget.closest("[data-outline-insert-handle]")) return;
    if (rectangleDragRef.current) return; // Pointer capture keeps the rectangle active until release.
    if (adjustDragRef.current) return;
    if (isDraggingRef.current) handleMouseUp();
    if (hoverTimerRef.current) { clearTimeout(hoverTimerRef.current); hoverTimerRef.current = null; }
    setHoveredEdge(null);
    setHoveredVertex(null);
    clearPreview();
  }, [clearPreview, handleMouseUp]);

  const handleContextMenu = useCallback((e: React.MouseEvent<HTMLCanvasElement>) => {
    if (activeTool !== "adjust") return;
    e.preventDefault();
    const pos = getCanvasPos(e);
    if (!pos) return;

    const edge = findClosestEdge(pos.x, pos.y, roofOutlines, 15);
    if (!edge) return;

    const outline = roofOutlines[edge.outlineIndex];
    if (outline.length <= 3) return; // Can't delete from a triangle

    // Remove the second vertex of the edge; the polygon reconnects automatically
    const vertexToRemove = (edge.edgeIndex + 1) % outline.length;
    const newOutline = outline.filter((_, i) => i !== vertexToRemove);

    commitAdjustment(prepareOutlineEdit(roofOutlines, edge.outlineIndex, newOutline, interiorHolesRef.current));
    setHoveredEdge(null);
    setHoveredVertex(null);
  }, [activeTool, getCanvasPos, roofOutlines, commitAdjustment]);

  useEffect(() => {
    // Discard work queued with the previous tool or sensitivity before the next hover.
    if (hoverTimerRef.current !== null) clearTimeout(hoverTimerRef.current);
    if (previewRafRef.current !== null) cancelAnimationFrame(previewRafRef.current);
    hoverTimerRef.current = null;
    previewRafRef.current = null;
    isComputingRef.current = false;
    clearPreview();
    setHoveredEdge(null);
    setHoveredVertex(null);
  }, [activeTool, cutoutSensitivity, selectionSensitivity, clearPreview]);

  const handleCanvasClick = useCallback((e: React.MouseEvent<HTMLCanvasElement>) => {
    if (justDraggedRef.current || isInitializing || activeTool === "adjust" || activeTool === "straighten" || activeTool === "rectangle-cutout") return;
    const pos = getCanvasPos(e);
    if (!pos) return;
    const canvas = canvasRef.current;
    if (!canvas || !originalImageDataRef.current) return;

    const origData = originalImageDataRef.current;
    const w = canvas.width, h = canvas.height;
    const currentMask = filledMaskRef.current;

    if (activeTool === "cutout") {
      if (!currentMask || !currentMask[pos.y * w + pos.x]) return;
      saveHistory();
      const beforeMask = new Uint8Array(currentMask);
      eraseFill(currentMask, w, h, pos.x, pos.y, origData, cutoutSensitivity);

      if (!cutoutMaskRef.current) cutoutMaskRef.current = new Uint8Array(w * h);
      for (let i = 0; i < w * h; i++) {
        if (beforeMask[i] && !currentMask[i]) cutoutMaskRef.current[i] = 1;
      }

      setFillCount(c => c + 1);
      emitOutlinesAndHoles(currentMask, w, h);
      clearPreview();
      return;
    }

    // Fill tool: clicking filled area removes it
    if (currentMask && currentMask[pos.y * w + pos.x]) {
      saveHistory();
      const newMask = new Uint8Array(currentMask);
      const visited = new Uint8Array(w * h);
      const stack: number[] = [pos.x, pos.y];
      while (stack.length > 0) {
        const sy = stack.pop()!;
        const sx = stack.pop()!;
        if (sx < 0 || sx >= w || sy < 0 || sy >= h) continue;
        const si = sy * w + sx;
        if (visited[si] || !newMask[si]) continue;
        visited[si] = 1;
        newMask[si] = 0;
        stack.push(sx + 1, sy, sx - 1, sy, sx, sy + 1, sx, sy - 1);
      }
      filledMaskRef.current = newMask;
      setFillCount(c => c + 1);
      emitOutlinesAndHoles(newMask, w, h);
      clearPreview();
      return;
    }
  }, [getCanvasPos, emitOutlinesAndHoles, activeTool, cutoutSensitivity, clearPreview, isInitializing, saveHistory]);

  const handleUndo = useCallback(() => {
    cancelAdjustment();
    setVertexSelection(null);
    pendingInsertion.current = null;
    if (maskHistoryRef.current.length === 0) return;
    const previous = maskHistoryRef.current.pop()!;
    filledMaskRef.current = previous.mask;
    cutoutMaskRef.current = previous.cutoutMask;
    rectangleCutsRef.current = previous.rectangles;
    interiorHolesRef.current = previous.holes;
    setFillCount(c => Math.max(0, c - 1));
    if (previous.restoreDrawing) previous.restoreDrawing();
    else {
      onOutlinesExtracted(previous.outlines);
      onHolesExtracted?.(previous.holes);
    }
    setSelectionMessage(null);
    clearPreview();
  }, [onOutlinesExtracted, onHolesExtracted, clearPreview, cancelAdjustment]);

  const handleReset = useCallback(() => {
    cancelAdjustment();
    setVertexSelection(null);
    pendingInsertion.current = null;
    filledMaskRef.current = null;
    cutoutMaskRef.current = null;
    rectangleCutsRef.current = [];
    interiorHolesRef.current = [];
    maskHistoryRef.current = [];
    setFillCount(0);
    onOutlinesExtracted([]);
    if (onHolesExtracted) onHolesExtracted([]);
    setSelectionMessage(null);
    clearPreview();
  }, [onOutlinesExtracted, onHolesExtracted, clearPreview, cancelAdjustment]);

  const handleZoomIn = () => setDisplayScale(s => Math.min(s + ZOOM_STEP, MAX_ZOOM));
  const handleZoomOut = () => setDisplayScale(s => Math.max(s - ZOOM_STEP, MIN_ZOOM));
  const handleFitToScreen = () => setDisplayScale(fitScale);
  const zoomPercent = Math.round((displayScale / fitScale) * 100);

  const handleWheel = useCallback((e: React.WheelEvent) => {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      const delta = e.deltaY > 0 ? -ZOOM_STEP : ZOOM_STEP;
      setDisplayScale(s => Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, s + delta)));
    }
  }, []);

  const hasAnyFill = fillCount > 0;
  const canUndo = maskHistoryRef.current.length > 0;
  let insertionTarget: VertexInsertion | null = null;
  if (activeTool === "adjust" && hoveredEdge && !hoveredVertex && !adjustDragRef.current && !sideFit.active && !polylineRedraw.active) {
    const polygon = roofOutlines[hoveredEdge.outlineIndex];
    const start = polygon?.[hoveredEdge.edgeIndex], end = polygon?.[(hoveredEdge.edgeIndex + 1) % polygon.length];
    if (start && end && Math.hypot(end.x - start.x, end.y - start.y) * displayScale >= INSERT_EDGE_LENGTH) {
      const midpoint = { x: (start.x + end.x) / 2, y: (start.y + end.y) / 2 };
      if (roofOutlines.every(ring => ring.every(point => Math.hypot(point.x - midpoint.x, point.y - midpoint.y) * displayScale >= INSERT_VERTEX_CLEARANCE))) {
        insertionTarget = { ...hoveredEdge, point: midpoint, baseOutlines: roofOutlines };
      }
    }
  }

  return (
    <div className="flex flex-col h-full w-full">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center gap-2 mb-2 px-1">
        <div className="flex flex-wrap items-center border border-border rounded-md overflow-hidden">
          <Button
            variant={activeTool === "fill" ? "default" : "ghost"}
            size="sm"
            onClick={() => selectTool("fill")}
            title="Select roof areas"
            className="rounded-none"
            disabled={isInitializing}
          >
            <PaintBucket className="w-4 h-4 mr-1" />
            Select
          </Button>
          <Button
            variant={isCutoutMode ? "default" : "ghost"}
            size="sm"
            onClick={() => selectTool("cutout")}
            title="Cut out areas from fill"
            aria-pressed={isCutoutMode}
            className="rounded-none"
            disabled={isInitializing}
          >
            <Scissors className="w-4 h-4 mr-1" />
            Cut Out
          </Button>
          <Button
            variant={isAdjustMode ? "default" : "ghost"}
            size="sm"
            onClick={() => selectTool("adjust")}
            title="Drag vertices to snap to PDF endpoints, intersections or lines. Alt moves freely; Shift aligns a corner. Drop onto a neighbouring vertex to merge."
            aria-pressed={isAdjustMode}
            className="rounded-none"
            disabled={isInitializing || !hasAnyFill}
          >
            <Move className="w-4 h-4 mr-1" />
            Adjust
          </Button>
        </div>

        <div className="w-px h-6 bg-border mx-1" />

        <Button variant="outline" size="sm" onClick={handleZoomOut} title="Zoom out">
          <ZoomOut className="w-4 h-4" />
        </Button>
        <span className="text-xs font-medium text-muted-foreground min-w-[48px] text-center">
          {zoomPercent}%
        </span>
        <Button variant="outline" size="sm" onClick={handleZoomIn} title="Zoom in">
          <ZoomIn className="w-4 h-4" />
        </Button>
        <Button variant="outline" size="sm" onClick={handleFitToScreen} title="Fit to screen">
          <Maximize className="w-4 h-4" />
        </Button>

        {hasAnyFill && (
          <>
            <div className="w-px h-6 bg-border mx-1" />
            <Button variant="outline" size="sm" onClick={handleUndo} disabled={!canUndo} title="Undo last action">
              <Undo2 className="w-4 h-4 mr-1" />
              Undo
            </Button>
            <Button variant="destructive" size="sm" onClick={handleReset} title="Reset all">
              <RotateCcw className="w-4 h-4 mr-1" />
              Reset
            </Button>
            <div className="w-px h-6 bg-border mx-1" />
            <span className="text-xs text-muted-foreground">
              {roofOutlines.length} roof area{roofOutlines.length !== 1 ? "s" : ""} detected
            </span>
          </>
        )}

        {isInitializing && (
          <>
            <div className="w-px h-6 bg-border mx-1" />
            <Loader2 className="w-4 h-4 animate-spin text-primary" />
            <span className="text-xs text-muted-foreground">Analyzing plan...</span>
          </>
        )}
      </div>

      {activeTool === "fill" && <div className="rounded-md border border-border bg-muted/30 px-3 py-2 mb-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <label htmlFor={selectionSensitivityId} className="text-sm font-medium">Selection sensitivity</label>
          <input id={selectionSensitivityId} type="range" min={1} max={100} step={1}
            value={selectionSensitivity} onChange={(event) => setSelectionSensitivity(Number(event.target.value))}
            disabled={isInitializing}
            className="w-48 max-w-full h-6 cursor-pointer accent-primary disabled:cursor-default disabled:opacity-50" />
          <output htmlFor={selectionSensitivityId} className="text-sm tabular-nums w-7">{selectionSensitivity}</output>
          <Button variant="ghost" size="sm" onClick={() => setSelectionSensitivity(DEFAULT_SELECTION_SENSITIVITY)}
            disabled={isInitializing || selectionSensitivity === DEFAULT_SELECTION_SENSITIVITY}>
            Default (45)
          </Button>
        </div>
      </div>}

      {isCutoutMode && <div className="px-1 mb-2">
        <div role="group" aria-label="Cut Out tools" className="flex flex-wrap items-center gap-2 min-h-10">
          <Button variant="adjustTool" size="sm"
            onClick={() => selectTool(activeTool === "rectangle-cutout" ? "cutout" : "rectangle-cutout")}
            title="Drag a rectangle to remove selected areas inside it"
            aria-pressed={activeTool === "rectangle-cutout"} disabled={isInitializing || !roofOutlines.length}>
            <RectangleHorizontal className="w-4 h-4 mr-1" />
            Cut Out rectangle
          </Button>
        </div>
      </div>}

      {activeTool === "cutout" && <div className="rounded-md border border-border bg-muted/30 px-3 py-2 mb-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <label htmlFor={cutoutSensitivityId} className="text-sm font-medium">Cut Out sensitivity</label>
          <input id={cutoutSensitivityId} type="range" min={1} max={100} step={1}
            value={cutoutSensitivity} onChange={(event) => setCutoutSensitivity(Number(event.target.value))}
            aria-describedby={`${cutoutSensitivityId}-help`} disabled={isInitializing}
            className="w-48 max-w-full h-6 cursor-pointer accent-primary disabled:cursor-default disabled:opacity-50" />
          <output htmlFor={cutoutSensitivityId} className="text-sm tabular-nums w-7">{cutoutSensitivity}</output>
          <Button variant="ghost" size="sm" onClick={() => setCutoutSensitivity(DEFAULT_CUTOUT_SENSITIVITY)}
            disabled={isInitializing || cutoutSensitivity === DEFAULT_CUTOUT_SENSITIVITY}>
            Default (40)
          </Button>
        </div>
        <p id={`${cutoutSensitivityId}-help`} className="text-xs text-muted-foreground mt-1">
          Lower values give a tighter cut; higher values allow more spread. Hover over the area to preview before clicking.
        </p>
      </div>}

      {activeTool === "rectangle-cutout" && <p className="rounded-md border border-border bg-muted/30 px-3 py-2 mb-2 text-sm">
        Drag a rectangle around unwanted fragments, starting in empty space if needed. Orange shows what will be removed.
        Release to remove everything selected inside the rectangle, including any part of the main roof. Press Esc to cancel or Undo to restore.
      </p>}

      {acceptedRegions.length > 0 && <p className="text-xs text-muted-foreground px-1 mb-2">
        Selection stays inside the green roof regions. Use Cut Out or Adjust to refine the roof boundary.
      </p>}
      {isAdjustMode ? <div className="px-1 mb-2 min-h-12">
        <div role="group" aria-label="Adjust tools" className="flex flex-wrap items-center gap-2 min-h-10">
          {sideFit.button}
          {polylineRedraw.button}
          <Button variant="adjustTool" size="sm"
            onClick={() => selectTool(activeTool === "straighten" ? "adjust" : "straighten")}
            title="Click a side to align it horizontally or vertically, including intermediate points"
            aria-pressed={activeTool === "straighten"} disabled={isInitializing || !roofOutlines.length}>
            <Ruler className="w-4 h-4 mr-1" />Straighten
          </Button>
          {sideFit.controls}
          {polylineRedraw.controls}
        </div>
        {!sideFit.active && !polylineRedraw.active && <p role="status" className="text-sm text-muted-foreground min-h-5">
          {selectionMessage ?? (activeTool === "straighten" ? "Click a side to align it horizontally or vertically. Esc returns to dragging."
            : selectedVertex ? "Vertex selected in deep magenta. Drag to snap to PDF endpoint or intersection. Press Delete or Backspace to remove it; Esc clears the selection." : null)}
        </p>}
      </div> : selectionMessage && <p role="status" className="text-sm text-muted-foreground px-1 mb-2">{selectionMessage}</p>}

      {/* Canvas area */}
      <div
        ref={containerRef}
        className="flex-1 overflow-auto border border-border rounded-lg bg-muted/30"
        onWheel={handleWheel}
      >
        <div className="min-w-fit min-h-fit p-2 relative">
          <canvas ref={canvasRef} className="block mx-auto" data-testid="paint-source-canvas" />
          {/* Keep region guides and labels behind outline boundaries and editing handles. */}
          {acceptedRegions.length > 0 && <div className="absolute top-2 left-1/2 -translate-x-1/2 pointer-events-none"
            style={{ width: pdfCanvas.width * displayScale, height: pdfCanvas.height * displayScale }}>
            <AnnotationOverlay annotations={acceptedRegions} labels={regionLabels} outlineTargetId={outlineTargetId}
              contextual={roofOutlines.length > 0 || outlineProposals.length > 0} />
          </div>}
          {displayedGeometry.outlines.length > 0 && <div className="absolute top-2 left-1/2 -translate-x-1/2 pointer-events-none"
            style={{ width: pdfCanvas.width * displayScale, height: pdfCanvas.height * displayScale }}>
            <AcceptedOutlineOverlay outlines={displayedGeometry.outlines} holes={displayedGeometry.holes}
              penetrationHoles={penetrationHoles} width={pdfCanvas.width} height={pdfCanvas.height}
              displayScale={displayScale} showVertices={activeTool === "adjust"}
              hoveredEdge={activeTool === "adjust" || activeTool === "straighten" ? hoveredEdge : null}
              hoveredVertex={activeTool === "adjust" ? hoveredVertex : null} mergeTarget={displayedGeometry.mergeTarget}
              pdfSnap={displayedGeometry.pdfSnap} selectedVertex={selectedVertex} placementVertex={insertedVertex} />
          </div>}
          <canvas
            ref={previewCanvasRef}
            data-testid="paint-interaction-canvas"
            aria-label="Roof outline adjustment canvas"
            tabIndex={activeTool === "adjust" && !sideFit.active && !polylineRedraw.active ? 0 : -1}
            onKeyDown={handleAdjustmentKeyDown}
            onBlur={() => { setVertexSelection(null); cancelAdjustment(); }}
            onClick={handleCanvasClick}
            onMouseDown={handleMouseDown}
            onMouseMove={handleMouseMove}
            onMouseUp={handleMouseUp}
            onMouseLeave={handleMouseLeave}
            onContextMenu={handleContextMenu}
            onPointerDown={event => { handleRectangleDown(event); handleAdjustmentDown(event); }}
            onPointerMove={event => { handleRectangleMove(event); handleAdjustmentMove(event); }}
            onPointerUp={event => { handleRectangleUp(event); handleAdjustmentUp(event); }}
            onPointerCancel={() => { cancelRectangleDrag(); cancelAdjustment(); }}
            onLostPointerCapture={() => { cancelRectangleDrag(); cancelAdjustment(); }}
            className={`absolute top-2 left-1/2 -translate-x-1/2 ${activeTool === "adjust" ? "cursor-move" : activeTool === "cutout" || activeTool === "straighten" ? "cursor-pointer" : "cursor-crosshair"}`}
            style={{ pointerEvents: "auto", touchAction: activeTool === "rectangle-cutout" || activeTool === "adjust" || activeTool === "straighten" ? "none" : "auto" }}
          />
          {insertionTarget && <div className="absolute top-2 left-1/2 -translate-x-1/2 pointer-events-none"
            style={{ width: pdfCanvas.width * displayScale, height: pdfCanvas.height * displayScale }}>
            <button type="button" data-testid="outline-insert-vertex" data-outline-insert-handle="true"
              aria-label="Add vertex on this edge" disabled={Boolean(outlineGeneration)}
              title={outlineGeneration ? outlineGeneration === "running"
                ? "Finish or cancel outline generation before adding a vertex."
                : "Use or discard the generated proposal before adding a vertex."
                : "Add vertex on this edge. Click then drag the new corner, or drag this handle directly. Zoom in for short edges."}
              className="absolute w-5 h-5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-sky-800 bg-white/95 text-sky-800 pointer-events-auto cursor-crosshair flex items-center justify-center focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary disabled:opacity-50"
              style={{ left: insertionTarget.point.x * displayScale, top: insertionTarget.point.y * displayScale, touchAction: "none" }}
              onPointerDown={event => beginInsertion(insertionTarget!, event)}
              onClick={event => { if (event.detail === 0) beginInsertion(insertionTarget!); }}
              onMouseLeave={() => { if (!adjustDragRef.current) setHoveredEdge(null); }}>
              <Plus className="w-3 h-3" aria-hidden="true" />
            </button>
          </div>}
          {outlineProposals.length > 0 && <div className="absolute top-2 left-1/2 -translate-x-1/2 pointer-events-none"
            style={{ width: pdfCanvas.width * displayScale, height: pdfCanvas.height * displayScale }}>
            <OutlineProposalOverlay proposals={outlineProposals} width={pdfCanvas.width} height={pdfCanvas.height}
              comparison={outlineComparison} wallComparison={wallComparison} displayScale={displayScale} />
          </div>}
          {sideFit.active && <div className="absolute top-2 left-1/2 -translate-x-1/2"
            style={{ width: pdfCanvas.width * displayScale, height: pdfCanvas.height * displayScale }}>
            {sideFit.overlay}
          </div>}
          {polylineRedraw.active && <div className="absolute top-2 left-1/2 -translate-x-1/2"
            style={{ width: pdfCanvas.width * displayScale, height: pdfCanvas.height * displayScale }}>
            {polylineRedraw.overlay}
          </div>}
        </div>
      </div>

      {activeTool !== "straighten" && !sideFit.active && !polylineRedraw.active && <div className="flex items-center justify-center gap-2 mt-2 px-4">
        <MousePointer className="w-3.5 h-3.5 text-muted-foreground" />
        <p className="text-xs text-muted-foreground">
          {activeTool === "rectangle-cutout"
            ? "Drag to preview a rectangular cut; release to apply. Esc cancels. Undo restores the selection."
            : activeTool === "adjust"
            ? `Click a vertex, then Delete / Backspace to remove it; Esc clears selection — hover an edge for + to add a vertex — drag edges or vertices${vectorSegments.length ? " — vertices snap to PDF points and lines" : " — no PDF vector lines available"} — Alt moves freely — Shift locks to 90° — Ctrl + scroll to zoom`
            : activeTool === "fill"
            ? "Hover to preview — click or hold & drag to multi-select areas — click filled area to remove — Ctrl + scroll to zoom"
            : "Hover to preview — click inside a filled area to cut out a section — Ctrl + scroll to zoom"}
        </p>
      </div>}
    </div>
  );
};
