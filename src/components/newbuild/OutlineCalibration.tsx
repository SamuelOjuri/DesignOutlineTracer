import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import type { ReviewCalibration } from "@/types/outlineReview";
import type { Point } from "@/types/roof";
import type { PageSession, RoiAnnotation } from "@/types/roi";
import { boxToSource } from "@/utils/roiCoordinates";
import { mmPerPixel } from "@/utils/roiDrawing";

interface Props {
  source: HTMLCanvasElement;
  page: PageSession;
  region: RoiAnnotation;
  calibration?: ReviewCalibration;
  onChange: (value?: ReviewCalibration) => void;
}

/** A local reference for dimension checking only. Never change export scale or drawing geometry. */
export function OutlineCalibration({ source, page, region, calibration, onChange }: Props) {
  const [open, setOpen] = useState(false);
  const [points, setPoints] = useState<Point[]>([]);
  const [distance, setDistance] = useState("");
  const [unit, setUnit] = useState<ReviewCalibration["unit"]>("mm");
  const [tolerance, setTolerance] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const canvas = useRef<HTMLCanvasElement>(null);
  const { x, y, width, height } = boxToSource(region.box_2d, source);
  const scale = 1536 / Math.max(width, height);
  const pixels = points.length === 2 ? Math.hypot(points[1].x - points[0].x, points[1].y - points[0].y) : 0;
  const knownMm = Number(distance) * (unit === "m" ? 1000 : 1);
  const valid = pixels >= 1 && confirmed && Number(tolerance) > 0 && Number(tolerance) < knownMm
    && Number(distance) <= 1e8 && Number(tolerance) <= 1e8;
  useEffect(() => {
    const target = canvas.current;
    if (!open || !target) return;
    const ctx = target.getContext("2d");
    if (!ctx) return;
    ctx.drawImage(source, x, y, width, height, 0, 0, target.width, target.height);
    ctx.strokeStyle = "#0f766e";
    ctx.fillStyle = "#ffffff";
    ctx.lineWidth = 4;
    ctx.beginPath();
    const local = points.map(p => [(p.x - x) * target.width / width, (p.y - y) * target.height / height] as const);
    for (const [u, v] of local) ctx.lineTo(u, v);
    ctx.stroke();
    for (const [u, v] of local) {
      ctx.beginPath();
      ctx.arc(u, v, 7, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
  }, [open, source, x, y, width, height, points]);

  return <div className="space-y-1 text-xs">
    {calibration && <p>Dimension checks enabled for this area with a tolerance of {calibration.tolerance_mm} mm.</p>}
    <Dialog open={open} onOpenChange={next => {
      if (next) {
        setPoints(calibration ? [calibration.start, calibration.end] : []);
        setDistance(calibration ? String(calibration.distance) : "");
        setUnit(calibration?.unit ?? "mm");
        setTolerance(calibration ? String(calibration.tolerance_mm) : "");
        setConfirmed(false);
      }
      setOpen(next);
    }}>
      <DialogTrigger asChild><Button variant="outline" size="sm">
        {calibration ? "Change calibration" : "Calibrate dimensions (optional)"}
      </Button></DialogTrigger>
      <DialogContent className="max-w-3xl max-h-[95vh] overflow-auto">
        <DialogTitle>Check dimensions on this roof area</DialogTitle>
        <DialogDescription>Pick both ends of an independently known distance on the drawing. Use a different span from
          the dimension being checked. Changing calibration clears the current outline comparison.</DialogDescription>
        <div className="max-h-[45vh] overflow-auto">
          <canvas ref={canvas} aria-label="Calibration drawing" className="w-full cursor-crosshair"
            width={Math.max(1, Math.round(width * scale))} height={Math.max(1, Math.round(height * scale))}
            onClick={event => {
              const box = event.currentTarget.getBoundingClientRect();
              const point = { x: x + width * (event.clientX - box.left) / box.width,
                y: y + height * (event.clientY - box.top) / box.height };
              setPoints(points.length === 1 ? [...points, point] : [point]);
              setConfirmed(false);
            }} />
        </div>
        <div className="text-sm" aria-live="polite">
          {pixels ? `Selected ${pixels.toFixed(2)} px. Paper scale estimate ${(pixels * mmPerPixel(page)).toFixed(1)} mm.`
            : points.length ? "Pick the other end." : "Pick the first end."}
        </div>
        <div className="grid grid-cols-3 gap-3 text-sm">
          <label>Known distance
            <input className="w-full rounded border p-2" type="number" min={0} step="any" value={distance}
              onChange={e => { setDistance(e.target.value); setConfirmed(false); }} /></label>
          <label>Drawing units
            <select className="w-full rounded border p-2" value={unit}
              onChange={e => { setUnit(e.target.value === "m" ? "m" : "mm"); setConfirmed(false); }}>
              <option value="mm">mm</option><option value="m">m</option>
            </select></label>
          <label>Tolerance (mm)
            <input className="w-full rounded border p-2" type="number" min={0} step="any" value={tolerance}
              onChange={e => { setTolerance(e.target.value); setConfirmed(false); }} /></label>
        </div>
        <label className="text-sm"><input type="checkbox" checked={confirmed}
          onChange={event => setConfirmed(event.target.checked)} /> I confirm this distance and tolerance.
          The selected area uses one scale.</label>
        <Button disabled={!valid} onClick={() => {
          onChange({ page_id: page.source.page_id, source_image_hash: page.source.source_image_hash,
            roi_id: region.id, roi_annotation_revision: region.revision, roi_revision: page.roi_revision,
            unit, start: points[0], end: points[1], distance: Number(distance), tolerance_mm: Number(tolerance),
            confirmed_single_scale: true });
          setOpen(false);
        }}>Use calibration for review</Button>
      </DialogContent>
    </Dialog>
    {calibration && <Button size="sm" variant="ghost" onClick={() => onChange()}>Clear calibration</Button>}
  </div>;
}
