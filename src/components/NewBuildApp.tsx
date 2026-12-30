import { useState, useRef, useEffect, useMemo } from "react";
import { Button } from "@/components/ui/button";
import { NewBuildStepHeader } from "./newbuild/NewBuildStepHeader";
import { PdfUpload } from "./newbuild/PdfUpload";
import { PaintBucketCanvas } from "./newbuild/PaintBucketCanvas";
import { NewBuildOutletCanvas } from "./newbuild/NewBuildOutletCanvas";
import { NewBuildSidebar } from "./newbuild/NewBuildSidebar";
import { RoofIllustrationCanvas } from "./newbuild/RoofIllustrationCanvas";
import { ProjectDetailsForm } from "./ProjectDetailsForm";
import { SpecDocumentUpload } from "./newbuild/SpecDocumentUpload";
import { PackageDownload } from "./newbuild/PackageDownload";
import { emptyProjectDetails } from "@/lib/projectDetailsFields";
import {
  NewBuildStep,
  Outlet,
  Point,
  ProjectDetails,
  RoofOutline,
  DrawingScale,
} from "@/types/roof";
import type { Box2D, PageDrawing, RenderedPdfPage } from "@/types/roi";
import { useRoiSession } from "@/hooks/useRoiSession";
import { useRoiDetection } from "@/hooks/useRoiDetection";
import { useOutlineDetection } from "@/hooks/useOutlineDetection";
import type { OutlineBoundaryPolicy } from "@/types/outline";
import type { ReviewCalibration, ReviewSourceBounds } from "@/types/outlineReview";
import { OutlineGenerationPanel } from "./newbuild/OutlineGenerationPanel";
import { roiClient } from "@/integrations/roi/client";
import { RoiReviewCanvas } from "./newbuild/RoiReviewCanvas";
import { RoiReviewSidebar } from "./newbuild/RoiReviewSidebar";
import { PenetrationSummary } from "./newbuild/PenetrationSummary";
import { combinePageDrawings, editorDrainage, reconcilePolygons, shiftPageOffset } from "@/utils/roiDrawing";
import { cloneOutlineDrawing } from "@/utils/outlineSession";
import { penetrationOpenings } from "@/utils/penetrationOpenings";
import { footprintBox, penetrationBoundary, validPenetrationRing } from "@/utils/penetrationGeometry";
import { outletFromAnnotation, pointInOutletRing, reviewPageOutlets } from "@/utils/outletScope";
import { DEFAULT_OUTLET_DIAMETER_M } from "@/utils/outletDefaults";
import { useOutletDetection } from "@/hooks/useOutletDetection";
import { OutletDetectionPanel, OutletSummary } from "./newbuild/OutletDetectionPanel";
import { nextRegionToOutline, outlinedRegionIds, preferredOutlineTarget } from "@/utils/outlineCoverage";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { FileUp } from "lucide-react";

const ignoreRenderedCanvas = () => undefined;
const formatList = (items: string[]) => items.length < 2 ? items.join("") : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;

export const NewBuildApp = () => {
  const [currentStep, setCurrentStep] = useState<NewBuildStep>("upload");
  const session = useRoiSession();
  const { state, dispatch, activePage, getActivePage } = session;
  const detection = useRoiDetection(session);
  const penetrationDetection = useRoiDetection(session, roiClient, "penetration");
  const outletDetection = useOutletDetection(session, { enabled: roiClient.enabled && currentStep === "outlets" });
  const [selectedOutletAnnotationId, setSelectedOutletAnnotationId] = useState<string | null>(null);
  const [selectedPenetrationId, setSelectedPenetrationId] = useState<string | null>(null);
  const [penetrationFocus, setPenetrationFocus] = useState<{ id: string; sequence: number } | null>(null);
  const [addingPenetration, setAddingPenetration] = useState(false);
  const penetrationAnnotations = activePage?.annotations.filter((annotation) => annotation.kind === "penetration") ?? [];
  const unconfirmedOpenings = penetrationAnnotations.filter(annotation => annotation.review_status === "accepted"
    && annotation.validity === "needs_review");
  const [penetrationWarningOpen, setPenetrationWarningOpen] = useState(false);
  useEffect(() => {
    if (currentStep !== "penetrations") return;
    const annotations = activePage?.annotations.filter(annotation => annotation.kind === "penetration") ?? [];
    if (!annotations.some(annotation => annotation.id === selectedPenetrationId)) {
      setSelectedPenetrationId(annotations[0]?.id ?? null);
    }
  }, [currentStep, activePage?.annotations, selectedPenetrationId]);
  const isReviewStep = currentStep === "roi" || currentStep === "penetrations";
  const [selectedRoiId, setSelectedRoiId] = useState<string | null>(null);
  const [addingRoi, setAddingRoi] = useState(false);
  const roofRegions = activePage?.annotations.filter((annotation) => annotation.kind === "roof_roi") ?? [];
  const regionLabels = Object.fromEntries(roofRegions.map((annotation, index) => [annotation.id, `Roof area ${index + 1}`]));
  const acceptedRegions = roofRegions.filter((annotation) => annotation.review_status === "accepted" && annotation.validity === "current");
  const outlinedRoiIds = activePage ? outlinedRegionIds(activePage, acceptedRegions) : new Set<string>();
  const outlineRoiId = acceptedRegions.find(region => region.id === selectedRoiId)?.id
    ?? acceptedRegions.find(region => !outlinedRoiIds.has(region.id))?.id ?? acceptedRegions[0]?.id ?? null;
  const unoutlinedRegions = currentStep === "paint" && roiClient.enabled
    ? acceptedRegions.filter(region => !outlinedRoiIds.has(region.id)) : [];
  // Prefer the current target so an unapplied proposal for it is not discarded.
  const unoutlinedFocus = unoutlinedRegions.find(region => region.id === outlineRoiId) ?? unoutlinedRegions[0] ?? null;
  const [unoutlinedWarningOpen, setUnoutlinedWarningOpen] = useState(false);
  const lastOutlinedRoi = useRef<Record<string, string>>({});
  const [outlinePolicy, setOutlinePolicy] = useState<OutlineBoundaryPolicy>("inner_parapet");
  const [outlineNotes, setOutlineNotes] = useState("");
  const [outlineFocus, setOutlineFocus] = useState<{ requestId: string; bounds: ReviewSourceBounds }>();
  const [paintGeneration, setPaintGeneration] = useState(0);
  const [roofPlanFiles, setRoofPlanFiles] = useState<Record<string, File>>({});
  const [knownDistance, setKnownDistance] = useState<ReviewCalibration>();
  const calibration = knownDistance && knownDistance.page_id === activePage?.source.page_id
    && knownDistance.source_image_hash === activePage.source.source_image_hash
    && knownDistance.roi_id === outlineRoiId && knownDistance.roi_revision === activePage.roi_revision
    && knownDistance.roi_annotation_revision === acceptedRegions.find(r => r.id === outlineRoiId)?.revision
    ? knownDistance : undefined;
  const outlineDetection = useOutlineDetection(session, {
    roiId: outlineRoiId, boundaryPolicy: outlinePolicy, boundaryNotes: outlineNotes,
    enabled: roiClient.enabled && currentStep === "paint",
    reviewFile: activePage ? roofPlanFiles[activePage.source.document_id] : undefined,
    calibration,
  });
  // Any geometry commit changes geometry_revision, which cancels this request or discards its proposal.
  const outlineGeneration = outlineDetection.busy ? "running" as const
    : outlineDetection.result?.proposals.length
      && ["complete", "needs_review"].includes(outlineDetection.result.status) ? "review" as const : null;
  const canvases = useRef(new Map<string, HTMLCanvasElement>());
  const [uploadScale, setUploadScale] = useState<DrawingScale>({ paperSize: "A1", scaleRatio: 100 });
  const [selectionPending, setSelectionPending] = useState(false);
  const [illustrationOffsets, setIllustrationOffsets] = useState<Record<string, Point>>({});
  const additionalReturnPage = useRef<string | null>(null);
  const pdfCanvas = activePage ? canvases.current.get(activePage.source.page_id) ?? null : null;
  const roofOutlines = activePage?.drawing.outlines.map((outline) => outline.points) ?? [];
  const interiorHoles = activePage?.drawing.holes.map((hole) => hole.points) ?? [];
  const openingHoles = activePage ? penetrationOpenings(activePage).map(opening => opening.points) : [];
  const outlets = activePage ? reviewPageOutlets(activePage) : [];
  const drainageEdges = activePage ? editorDrainage(activePage) : [];
  const drawingScale = activePage?.drawing.drawing_scale ?? uploadScale;
  const combined = combinePageDrawings(Object.values(state.pages), illustrationOffsets);
  // Only whole pages are arranged: roof areas on one page keep their true relative positions.
  const layoutPageIds = [...new Set(combined.outlineRefs.map((reference) => reference.page_id))];
  const canArrangePages = layoutPageIds.length > 1;
  const layoutMoved = layoutPageIds.some((pageId) => Boolean(illustrationOffsets[pageId]?.x || illustrationOffsets[pageId]?.y));
  const saved = combinePageDrawings(Object.values(state.pages).filter((page) => page.source.page_id !== state.active_page_id));
  const [selectedOutletRecord, setSelectedOutlet] = useState<Outlet | null>(null);
  const selectedOutlet = outlets.find(outlet => outlet.id === selectedOutletRecord?.id) ?? null;
  const [outletMode, setOutletMode] = useState<'select' | 'add-outlets' | 'drainage-edge'>('add-outlets');
  useEffect(() => {
    if (currentStep !== "outlets" || outletMode !== "select" || !activePage) return;
    const suggestions = activePage.annotations.filter(annotation => annotation.kind === "rainwater_outlet" && !annotation.deleted);
    if (!suggestions.some(annotation => annotation.id === selectedOutletAnnotationId)
      && (!selectedOutletRecord || selectedOutletRecord.annotation_id)) {
      const first = suggestions.find(annotation => annotation.review_status !== "rejected");
      setSelectedOutletAnnotationId(first?.id ?? null);
      setSelectedOutlet(first ? outletFromAnnotation(first) : null);
    }
  }, [currentStep, outletMode, activePage, selectedOutletAnnotationId, selectedOutletRecord]);
  const [showAdditionalUpload, setShowAdditionalUpload] = useState(false);
  const [projectDetails, setProjectDetails] = useState<ProjectDetails>(emptyProjectDetails);
  // Kept apart from projectDetails: the specification is packaged as provided, never merged into the form.
  const [specDocument, setSpecDocument] = useState<File | null>(null);
  const pageList = useMemo(() => Object.values(state.pages), [state.pages]);

  const handleDocumentLoaded = (documentId: string, file: File) =>
    setRoofPlanFiles((previous) => previous[documentId] ? previous : { ...previous, [documentId]: file });

  const handlePageRendered = (source: RenderedPdfPage, canvas: HTMLCanvasElement) => {
    canvases.current.set(source.page_id, canvas);
    dispatch({ type: "activate", source, scale: uploadScale });
    setSelectionPending(false);
    setSelectedOutlet(null);
    setSelectedOutletAnnotationId(null);
    setSelectedRoiId(null);
    setAddingRoi(false);
    setSelectedPenetrationId(null);
    setPenetrationFocus(null);
    setAddingPenetration(false);
  };

  const handlePageSelectionStart = () => {
    setUploadScale(drawingScale);
    setSelectionPending(true);
    setSelectedOutlet(null);
    dispatch({ type: "select", page_id: null });
  };

  const updateDrawing = (update: (drawing: PageDrawing) => PageDrawing) => {
    const page = getActivePage();
    if (!page || page.source.page_id !== activePage?.source.page_id) return;
    dispatch({ type: "drawing", page_id: page.source.page_id, drawing: update(page.drawing) });
  };

  const handleDrawingScaleChange = (scale: DrawingScale) => {
    setUploadScale(scale);
    updateDrawing((drawing) => ({ ...drawing, drawing_scale: scale }));
  };

  const captureDrawingHistory = () => {
    const page = getActivePage();
    if (!page) return undefined;
    const before = cloneOutlineDrawing(page.drawing);
    return () => dispatch({ type: "drawing", page_id: page.source.page_id, drawing: cloneOutlineDrawing(before) });
  };

  const handleOutlinesExtracted = (outlines: Point[][], editedIndex?: number, edgeRemap?: number[][]) => {
    updateDrawing((drawing) => {
      const next = reconcilePolygons(drawing.outlines, outlines, activePage!.source.page_id, editedIndex);
      const redrawId = edgeRemap && editedIndex !== undefined ? next[editedIndex]?.id : undefined;
      return { ...drawing, outlines: next, drainage_edges: drawing.drainage_edges.flatMap((edge) => {
        const previous = drawing.outlines.find((outline) => outline.id === edge.outline_id);
        const current = next.find((outline) => outline.id === edge.outline_id);
        if (!previous || !current) return [];
        if (edgeRemap && edge.outline_id === redrawId) {
          return [...new Set(edgeRemap[edge.edge_index] ?? [])]
            .filter(index => Number.isInteger(index) && index >= 0 && index < current.points.length)
            .map(edge_index => ({ ...edge, edge_index }));
        }
        return previous.points.length === current.points.length ? [edge] : [];
      }) };
    });
  };

  const handleHolesExtracted = (holes: Point[][]) => updateDrawing((drawing) => ({ ...drawing,
    holes: reconcilePolygons(drawing.holes, holes, activePage!.source.page_id) }));

  const handleAddOutlet = (x: number, y: number) => {
    const owners = activePage?.drawing.outlines.filter(outline => pointInOutletRing({ x, y }, outline.points)) ?? [];
    updateDrawing((drawing) => ({ ...drawing, outlets: [...drawing.outlets,
      { id: crypto.randomUUID(), page_id: activePage!.source.page_id, x, y, diameter: DEFAULT_OUTLET_DIAMETER_M,
        diameter_confirmed: false, ...(owners.length === 1 ? { outline_id: owners[0].id } : {}) }] }));
  };

  const handleDeleteOutlet = (id: string) => {
    const outlet = outlets.find(outlet => outlet.id === id);
    if (outlet?.annotation_id && activePage) {
      dispatch({ type: "outlet-delete", page_id: activePage.source.page_id, id: outlet.annotation_id });
      setSelectedOutletAnnotationId(null);
    } else updateDrawing((drawing) => ({ ...drawing, outlets: drawing.outlets.filter((outlet) => outlet.id !== id) }));
    if (selectedOutlet?.id === id) setSelectedOutlet(null);
  };

  const handleMoveOutlet = (id: string, x: number, y: number) => {
    const outlet = outlets.find(outlet => outlet.id === id);
    if (outlet?.annotation_id && activePage) {
      dispatch({ type: "outlet-move", page_id: activePage.source.page_id, id: outlet.annotation_id, anchor: { x, y } });
      return;
    }
    const owners = activePage?.drawing.outlines.filter(outline => pointInOutletRing({ x, y }, outline.points)) ?? [];
    updateDrawing((drawing) => ({ ...drawing, outlets: drawing.outlets.map((outlet) => outlet.id === id
      ? { ...outlet, x, y, outline_id: owners.length === 1 ? owners[0].id : undefined } : outlet) }));
    if (selectedOutlet?.id === id) {
      setSelectedOutlet((prev) => (prev ? { ...prev, x, y } : null));
    }
  };

  const handleToggleDrainageEdge = (outlineIndex: number, edgeIndex: number) => {
    updateDrawing((drawing) => {
      const outline = drawing.outlines[outlineIndex];
      if (!outline) return drawing;
      const exists = drawing.drainage_edges.find((edge) => edge.outline_id === outline.id && edge.edge_index === edgeIndex);
      return { ...drawing, drainage_edges: exists ? drawing.drainage_edges.filter((edge) => edge !== exists)
        : [...drawing.drainage_edges, { outline_id: outline.id, edge_index: edgeIndex }] };
    });
  };

  const buildOutlines = (): RoofOutline[] =>
    combined.roofOutlines.map((points) => ({
      segments: [],
      startPoint: points[0] || { x: 0, y: 0 },
      currentPoint: points[points.length - 1] || { x: 0, y: 0 },
      polygonPoints: points,
    }));

  const stepOrder: NewBuildStep[] = roiClient.enabled ? ["upload", "roi", "paint", "penetrations", "outlets", "details"]
    : ["upload", "paint", "outlets", "details"];

  const editRoi = (id: string, box_2d: Box2D) => {
    if (activePage) dispatch({ type: "review", page_id: activePage.source.page_id, id, patch: { box_2d } });
  };

  const addPenetration = (footprint: Point[]) => {
    if (!activePage) return;
    const size = { width: activePage.source.source_width, height: activePage.source.source_height };
    if (!validPenetrationRing(footprint, size)) return;
    const box = footprintBox(footprint, size), id = crypto.randomUUID();
    dispatch({ type: "add", page_id: activePage.source.page_id, annotation: {
      id, page_id: activePage.source.page_id, kind: "penetration", label: `Penetration ${penetrationAnnotations.length + 1}`,
      subtype: "unknown", box_2d: box, proposed_box_2d: box, footprint, proposed_footprint: footprint,
      footprint_source: "manual", roi_id: acceptedRegions.length === 1 ? acceptedRegions[0].id : null,
      origin: "manual", review_status: "suggested", validity: "needs_review", revision: 1, edits: [], warnings: [],
    } });
    setSelectedPenetrationId(id);
    setAddingPenetration(false);
  };

  const addRoi = (box: Box2D) => {
    if (!activePage) return;
    const id = crypto.randomUUID();
    dispatch({ type: "add", page_id: activePage.source.page_id, annotation: {
      id, page_id: activePage.source.page_id, kind: "roof_roi", label: `Roof area ${roofRegions.length + 1}`,
      box_2d: box, proposed_box_2d: box, roi_id: null, origin: "manual", review_status: "accepted", validity: "current",
      revision: 1, edits: [], warnings: [],
    } });
    setSelectedRoiId(id);
    setAddingRoi(false);
  };

  const goToStep = (step: NewBuildStep) => {
    const page = getActivePage();
    if (step === "paint" && page) setSelectedRoiId(current => preferredOutlineTarget(page, current) ?? current);
    setCurrentStep(step);
  };

  const handleNext = () => {
    detection.cancel();
    penetrationDetection.cancel();
    outlineDetection.cancel();
    outletDetection.cancel();
    setAddingPenetration(false);
    setAddingRoi(false);
    if (showAdditionalUpload) {
      setShowAdditionalUpload(false);
      goToStep(roiClient.enabled ? "roi" : "paint");
      return;
    }
    const idx = stepOrder.indexOf(currentStep);
    if (idx < stepOrder.length - 1) {
      goToStep(stepOrder[idx + 1]);
    }
  };

  const requestNext = () => {
    if (unoutlinedRegions.length) setUnoutlinedWarningOpen(true);
    else if (currentStep === "penetrations" && unconfirmedOpenings.length) setPenetrationWarningOpen(true);
    else handleNext();
  };

  const cancelAdditionalUpload = () => {
    dispatch({ type: "select", page_id: additionalReturnPage.current });
    setSelectionPending(false);
    setShowAdditionalUpload(false);
  };

  const handlePrev = () => {
    detection.cancel();
    penetrationDetection.cancel();
    outlineDetection.cancel();
    outletDetection.cancel();
    setAddingPenetration(false);
    setAddingRoi(false);
    if (showAdditionalUpload) return cancelAdditionalUpload();
    const idx = stepOrder.indexOf(currentStep);
    if (idx > 0) goToStep(stepOrder[idx - 1]);
  };

  const canProceed = (): boolean => {
    if (selectionPending || !activePage) return false;
    if (showAdditionalUpload) return activePage.source.page_id !== additionalReturnPage.current;
    switch (currentStep) {
      case "upload":
      case "roi":
        return pdfCanvas !== null;
      case "paint":
        return roofOutlines.length > 0 && roofOutlines.some((o) => o.length > 2);
      case "outlets":
      case "penetrations":
        return true;
      case "details":
        return !!(projectDetails.projectName && projectDetails.name && projectDetails.email);
      default:
        return false;
    }
  };

  const renderMainContent = () => {
    switch (currentStep) {
      case "upload":
        return null;
      case "roi":
        return pdfCanvas ? <RoiReviewCanvas key={activePage?.source.page_id} pdfCanvas={pdfCanvas} annotations={roofRegions}
          selectedId={selectedRoiId} adding={addingRoi} onAddingChange={setAddingRoi} onSelect={setSelectedRoiId}
          onEdit={editRoi} onAdd={addRoi} /> : null;
      case "penetrations":
        return pdfCanvas && activePage ? <RoiReviewCanvas key={`${activePage.source.page_id}:penetrations`} kind="penetration"
          pdfCanvas={pdfCanvas} annotations={penetrationAnnotations} contextAnnotations={acceptedRegions} drawing={activePage.drawing} page={activePage}
          contextLabels={regionLabels}
          selectedId={selectedPenetrationId} adding={addingPenetration} onAddingChange={setAddingPenetration}
          focusRequest={penetrationFocus}
          onSelect={setSelectedPenetrationId} onEdit={editRoi}
          onUndoReview={() => dispatch({ type: "undo", page_id: activePage.source.page_id })}
          onEditFootprint={(id, footprint) => dispatch({ type: "review", page_id: activePage.source.page_id, id, patch: { footprint } })}
          onAddFootprint={addPenetration}
          onAdd={(box) => addPenetration(penetrationBoundary({ box_2d: box }, {
            width: activePage.source.source_width, height: activePage.source.source_height,
          }))} /> : null;
      case "paint":
        return pdfCanvas ? (
          <PaintBucketCanvas
            key={`${activePage?.source.page_id}:${paintGeneration}`}
            pdfCanvas={pdfCanvas}
            onOutlinesExtracted={handleOutlinesExtracted}
            captureDrawingHistory={captureDrawingHistory}
            onHolesExtracted={handleHolesExtracted}
            roofOutlines={roofOutlines}
            interiorHoles={interiorHoles}
            penetrationHoles={openingHoles}
            acceptedRegions={roiClient.enabled ? acceptedRegions : undefined}
            regionLabels={regionLabels}
            outlineTargetId={roiClient.enabled ? outlineRoiId : undefined}
            outlineProposals={outlineDetection.proposals}
            outlineComparison={outlineDetection.comparison}
            wallComparison={outlineDetection.wallComparison}
            outlineFocus={outlineFocus?.requestId === outlineDetection.result?.request_id ? outlineFocus?.bounds : undefined}
            vectorSegments={activePage?.source.vector_segments}
            outlineGeneration={outlineGeneration}
            unoutlinedRegions={unoutlinedRegions}
          />
        ) : null;
      case "outlets":
        if (showAdditionalUpload) {
          return (
            <div className="flex-1 flex items-center justify-center">
              <div className="w-96">
                <PdfUpload
                  onPdfRendered={ignoreRenderedCanvas}
                  onPageRendered={handlePageRendered}
                  onPageSelectionStart={handlePageSelectionStart}
                  onDocumentLoaded={handleDocumentLoaded}
                  drawingScale={drawingScale}
                  onDrawingScaleChange={handleDrawingScaleChange}
                />
                <Button
                  variant="outline"
                  onClick={cancelAdditionalUpload}
                  className="w-full mt-3"
                >
                  Cancel
                </Button>
              </div>
            </div>
          );
        }
        return pdfCanvas ? (
          <NewBuildOutletCanvas
            key={activePage?.source.page_id}
            pdfCanvas={pdfCanvas}
            roofOutlines={roofOutlines}
            interiorHoles={[...interiorHoles, ...openingHoles]}
            outlineIds={activePage?.drawing.outlines.map(outline => outline.id)}
            outlets={outlets}
            selectedOutlet={selectedOutlet}
            onAddOutlet={handleAddOutlet}
            onSelectOutlet={outlet => { setSelectedOutlet(outlet); setSelectedOutletAnnotationId(outlet?.annotation_id ?? null); }}
            onMoveOutlet={handleMoveOutlet}
            drainageEdges={drainageEdges}
            onToggleDrainageEdge={handleToggleDrainageEdge}
            outletMode={outletMode}
          />
        ) : null;
      case "details":
        return null;
      default:
        return null;
    }
  };

  const renderSidebar = () => {
    if (currentStep === "penetrations" && activePage) {
      return <RoiReviewSidebar kind="penetration" page={activePage} selectedId={selectedPenetrationId} adding={addingPenetration}
        onSelect={setSelectedPenetrationId} onSelectNext={id => {
          setSelectedPenetrationId(id);
          setAddingPenetration(false);
          setPenetrationFocus(previous => ({ id, sequence: (previous?.sequence ?? 0) + 1 }));
        }} onAddingChange={setAddingPenetration} dispatch={dispatch} detection={penetrationDetection} />;
    }
    if (currentStep === "roi" && activePage) {
      return <RoiReviewSidebar page={activePage} selectedId={selectedRoiId} adding={addingRoi}
        onSelect={setSelectedRoiId} onAddingChange={setAddingRoi} dispatch={dispatch} detection={detection} />;
    }
    if (currentStep === "upload") {
      return <PdfUpload onPdfRendered={ignoreRenderedCanvas} onPageRendered={handlePageRendered} onDocumentLoaded={handleDocumentLoaded}
        onPageSelectionStart={handlePageSelectionStart} drawingScale={drawingScale} onDrawingScaleChange={handleDrawingScaleChange} />;
    }
    if (currentStep === "details") {
      return (
        <>
        {roiClient.enabled && <PenetrationSummary pages={pageList} />}
        {roiClient.enabled && <OutletSummary pages={pageList} />}
        <SpecDocumentUpload file={specDocument} onChange={setSpecDocument} />
        <ProjectDetailsForm
          projectDetails={projectDetails}
          onProjectDetailsChange={setProjectDetails}
          onSubmit={() => alert("Project successfully sent to TaperedPlus!")}
          outline={buildOutlines()}
          outlets={combined.outlets}
          penetrations={combined.penetrations}
          actions={<PackageDownload projectDetails={projectDetails} specDocument={specDocument}
            roofPlanFiles={roofPlanFiles} pages={pageList} illustrationOffsets={illustrationOffsets} />}
        />
        </>
      );
    }
    return (
      <>
        {currentStep === "paint" && roiClient.enabled && activePage && <OutlineGenerationPanel
          key={activePage.source.page_id} page={activePage} regions={acceptedRegions} roiId={outlineRoiId}
          regionLabels={regionLabels} outlinedIds={outlinedRoiIds}
          onRoiChange={setSelectedRoiId} policy={outlinePolicy} onPolicyChange={setOutlinePolicy}
          notes={outlineNotes} onNotesChange={setOutlineNotes} result={outlineDetection.result}
          sourceCanvas={pdfCanvas} calibration={calibration} onCalibrationChange={setKnownDistance}
          requestReview={outlineDetection.requestReview}
          wallChoice={outlineDetection.wallComparison?.selection} chooseWall={outlineDetection.chooseWall}
          zoomToWall={bounds => setOutlineFocus({ requestId: outlineDetection.result.request_id, bounds })}
          reviewControls={roiClient.outlineReviewEnabled ? {
            review: outlineDetection.review, select: outlineDetection.select, stop: outlineDetection.stop,
            zoom: bounds => setOutlineFocus({ requestId: outlineDetection.result.request_id, bounds }),
          } : undefined}
          feedback={outlineDetection.feedback} busy={outlineDetection.busy} restarting={outlineDetection.restarting}
          generate={outlineDetection.generate}
          cancel={outlineDetection.cancel} dismiss={outlineDetection.dismiss} canUndo={outlineDetection.canUndo}
          apply={replacements => {
            const error = outlineDetection.apply(replacements);
            const page = getActivePage();
            if (!error && page) {
              setPaintGeneration(generation => generation + 1);
              if (outlineRoiId) lastOutlinedRoi.current[page.source.page_id] = outlineRoiId;
              const next = nextRegionToOutline(page, outlineRoiId);
              if (next) setSelectedRoiId(next);
            }
            return error;
          }}
          undo={() => {
            const pageId = getActivePage()?.source.page_id;
            outlineDetection.undo();
            setPaintGeneration(generation => generation + 1);
            // Return to the roof area whose outline was removed, so it can be regenerated directly.
            if (pageId && lastOutlinedRoi.current[pageId]) setSelectedRoiId(lastOutlinedRoi.current[pageId]);
          }}
          onReviewRegion={() => { outlineDetection.cancel(); setCurrentStep("roi"); }}
        />}
        {currentStep === "outlets" && !showAdditionalUpload && roiClient.enabled && activePage && <OutletDetectionPanel
          page={activePage} selectedId={selectedOutletAnnotationId} dispatch={dispatch} detection={outletDetection}
          onModeChange={setOutletMode} onSelect={id => {
            setSelectedOutletAnnotationId(id);
            const annotation = activePage.annotations.find(candidate => candidate.id === id);
            setSelectedOutlet(annotation ? outletFromAnnotation(annotation) : null);
          }} />}
        <NewBuildSidebar
          currentStep={currentStep}
          roofOutlines={roofOutlines}
          outlets={outlets.filter(outlet => !outlet.annotation_id)}
          selectedOutlet={selectedOutlet?.annotation_id ? null : selectedOutlet}
          onDeleteOutlet={handleDeleteOutlet}
          drainageEdges={drainageEdges}
          outletMode={outletMode}
          onOutletModeChange={setOutletMode}
          savedOutlines={saved.roofOutlines}
          savedOutlets={saved.outlets}
          savedInteriorHoles={saved.interiorHoles}
          savedOutlineIds={saved.outlineRefs.map(outline => outline.id)}
        />
        {currentStep === "outlets" && !showAdditionalUpload && (
          <Button
            variant="outline"
            onClick={() => {
              additionalReturnPage.current = state.active_page_id;
              outletDetection.cancel();
              setUploadScale(drawingScale);
              dispatch({ type: "select", page_id: null });
              setSelectedOutlet(null);
              setShowAdditionalUpload(true);
            }}
            className="w-full mt-4"
          >
            <FileUp className="w-4 h-4 mr-2" />
            Upload Another PDF
          </Button>
        )}
      </>
    );
  };

  const hasResponsiveCanvas = isReviewStep || currentStep === "paint";

  return (
    <div className="min-h-screen bg-background">
      <NewBuildStepHeader currentStep={currentStep} steps={stepOrder} />

      <div className={`flex h-[calc(100vh-80px)] ${hasResponsiveCanvas ? "flex-col md:flex-row" : ""}`}>
        <div
          className={`${
            hasResponsiveCanvas ? "w-full md:w-80 max-h-[45vh] md:max-h-none" : currentStep === "details" || currentStep === "upload" ? "w-96" : "w-80"
          } shrink-0 border-r border-border bg-card p-4 ${hasResponsiveCanvas ? "flex flex-col overflow-hidden" : "overflow-y-auto"}`}
        >
          <div className={currentStep === "penetrations" ? "flex flex-col flex-1 min-h-0 overflow-hidden"
            : hasResponsiveCanvas ? "flex-1 min-h-0 overflow-y-auto" : undefined}>{renderSidebar()}</div>

          <div className={`${currentStep === "penetrations" ? "mt-3" : "mt-6"} flex gap-2 shrink-0`}>
            <Button
              variant="outline"
              onClick={handlePrev}
              disabled={currentStep === "upload"}
              className="flex-1"
            >
              Previous
            </Button>
            <Button
              onClick={requestNext}
              disabled={currentStep === "details" || !canProceed()}
              className="flex-1 min-w-0 whitespace-normal h-auto min-h-10 py-2"
            >
              {currentStep === "details" ? "Complete" : currentStep === "roi" ? "Set Outlines" : "Next"}
            </Button>
          </div>
          <AlertDialog open={unoutlinedWarningOpen && unoutlinedRegions.length > 0} onOpenChange={setUnoutlinedWarningOpen}>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Some roof areas have no outline</AlertDialogTitle>
                <AlertDialogDescription>
                  {formatList(unoutlinedRegions.map(region => regionLabels[region.id]))}
                  {unoutlinedRegions.length === 1 ? " has" : " have"} no outline yet. Outline
                  {unoutlinedRegions.length === 1 ? " it" : " them"} now, or continue if
                  {unoutlinedRegions.length === 1 ? " it is" : " they are"} not part of the insulation scope.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                {unoutlinedFocus && <AlertDialogCancel onClick={() => setSelectedRoiId(unoutlinedFocus.id)}>
                  Outline {regionLabels[unoutlinedFocus.id]}
                </AlertDialogCancel>}
                <AlertDialogAction onClick={() => { setUnoutlinedWarningOpen(false); handleNext(); }}>Continue anyway</AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
          <AlertDialog open={penetrationWarningOpen && currentStep === "penetrations" && unconfirmedOpenings.length > 0}
            onOpenChange={setPenetrationWarningOpen}>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Accepted openings need confirmation</AlertDialogTitle>
                <AlertDialogDescription>
                  {unconfirmedOpenings.length} previously accepted {unconfirmedOpenings.length === 1 ? "opening needs" : "openings need"} confirmation.
                  {" "}Review their boundaries and select Confirm opening for each one. Until confirmed, these openings
                  will be excluded from the final drawing and export.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <ul className="max-h-40 overflow-y-auto list-disc pl-5 text-sm text-muted-foreground" aria-label="Openings requiring confirmation">
                {unconfirmedOpenings.map(annotation => <li key={annotation.id}>
                  Penetration {penetrationAnnotations.findIndex(candidate => candidate.id === annotation.id) + 1}
                  {annotation.label ? ` — ${annotation.label}` : ""}
                </li>)}
              </ul>
              <AlertDialogFooter>
                <AlertDialogCancel onClick={() => {
                  setSelectedPenetrationId(unconfirmedOpenings[0].id);
                  setAddingPenetration(false);
                }}>Review openings</AlertDialogCancel>
                <AlertDialogAction className="h-auto min-h-10 whitespace-normal" onClick={() => {
                  setPenetrationWarningOpen(false);
                  handleNext();
                }}>Continue without these openings</AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </div>

        <div className={`flex-1 min-w-0 p-4 flex overflow-hidden ${isReviewStep ? "flex-col min-h-[360px] md:min-h-0" : currentStep === "paint" ? "flex-col min-h-[480px] md:min-h-0" : currentStep === "outlets" || currentStep === "details" ? "flex-col" : "items-center justify-center"}`}>
          {currentStep === "upload" && pdfCanvas && (
            <div className="text-center">
              <p className="text-muted-foreground mb-4">
                PDF loaded — click Next to define the roof area
              </p>
              <img
                src={pdfCanvas.toDataURL()}
                alt="PDF Preview"
                className="max-w-full max-h-[500px] border border-border rounded-lg mx-auto"
              />
            </div>
          )}
          {currentStep === "upload" && !pdfCanvas && (
            <p className="text-muted-foreground">
              Upload a PDF to get started
            </p>
          )}
          {(isReviewStep || currentStep === "paint" || currentStep === "outlets") &&
            renderMainContent()}
          {currentStep === "details" && (
            <RoofIllustrationCanvas
              roofOutlines={combined.roofOutlines}
              outlineIds={combined.outlineRefs.map(outline => outline.id)}
              outlineGroups={combined.outlineRefs.map(outline => outline.page_id)}
              interiorHoles={combined.interiorHoles}
              outlets={combined.outlets}
              drainageEdges={combined.drainageEdges}
              mmPerPixel={combined.mmPerPixel}
              onMoveGroup={canArrangePages
                ? (pageId, delta) => setIllustrationOffsets((previous) => shiftPageOffset(previous, pageId, delta))
                : undefined}
              onResetLayout={canArrangePages && layoutMoved ? () => setIllustrationOffsets({}) : undefined}
            />
          )}
        </div>
      </div>
    </div>
  );
};
