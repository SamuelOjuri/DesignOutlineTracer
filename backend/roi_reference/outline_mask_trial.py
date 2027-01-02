"""Can a painted mask become the outline? (docs/roi-evaluation/outline-mask-experiment.md)

Evaluation only: nothing here is used by the service. Masks are scored at three stages (painted
area, extracted polygon, polygon after production v8 fitting) beside the saved Neon v8 and v9
outlines and "ideal" masks drawn from the reference, which show the most the fitter could deliver.
"""
import asyncio
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
from pathlib import Path
import time
from statistics import fmean

import cv2
import numpy as np
from shapely.geometry import Polygon

from .contracts import ReferenceError
from .outline_area_trial import RESERVE_USD, cost
from .outline_benchmark import REPOSITORY, read_env_file, roi_vectors
from .outline_metrics import score_outline


PRIVATE = REPOSITORY / "docs/roi-evaluation/private"
MASKS = PRIVATE / "outline-mask-trial"
DEVELOPMENT_RUN = PRIVATE / "direct-cad/live-2qtcvdy6"
DEVELOPMENT_REFERENCES = PRIVATE / "step-1/manifest-reviewed.json"
DECEMBER_RUN = PRIVATE / "direct-cad/phase13/trial-d8xymo6h"
IDEAL_SIZES = (288, 512, 1024, 2048)
# Fixed before any December mask was fitted; 1.5 to 6 scored alike on development masks.
SIMPLIFY_PX = 3.
MAX_SHIFT_PX = 2.
# About the fitter's own snapping radius on the larger drawings. Set after the first overlay split.
BRIDGE_PX = 15
STAGES = ("mask", "polygon", "outline")
PROMPTS = Path(__file__).parent / "prompts"
# Each arm changes one thing from the direct black-and-white mask.
LIVE_ARMS = {"magenta": "magenta", "guided": "binary", "refine": "binary"}
# The text provider reports no usage here, so count its measured worst case.
GUIDANCE_USD = .08


@dataclass
class MaskCase:
    id: str
    group: str
    png: bytes
    size: tuple[int, int]
    roi: list[float]
    policy: str
    notes: str
    vectors: list[dict]
    reference: list[list[tuple[float, float]]]
    neon: dict[str, list[list[list[tuple[float, float]]]]] = field(default_factory=dict)

    def prepare(self):
        from backend.app.outline_area_check import area_frame
        from backend.app.outline_geometry import prepare_outline_crop

        self.crop = prepare_outline_crop(self.png, self.roi)
        self.frame = area_frame(self.crop.crop, self.roi, self.size)
        return self


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _rings(result: dict) -> list[list[tuple[float, float]]]:
    return [[(point["x"], point["y"]) for point in proposal["points"]] for proposal in result["proposals"]]


def development_cases(run: Path = DEVELOPMENT_RUN, references: Path = DEVELOPMENT_REFERENCES) -> list[MaskCase]:
    protocol = _json(run / "protocol.json")
    truth = {case["id"]: case["reference"]["polygons"] for case in _json(references)["cases"]}
    pages = {sha256(path.read_bytes()).hexdigest(): path for path in (run / "sources").glob("*/source.png")}
    cases = []
    for row in protocol["cases"]:
        page = pages[protocol["pages"][row["case_id"]]]
        evidence = _json(page.with_name("evidence.json"))
        size = evidence["context"]["source_width"], evidence["context"]["source_height"]
        cases.append(MaskCase(
            row["case_id"], "development", page.read_bytes(), size, row["roi_box"], row["boundary_policy"], "",
            roi_vectors(evidence["segments"], *size, row["roi_box"]), truth[row["case_id"]],
            {arm: [_rings(_json(run / f"{row['case_id']}-{number}-{arm}/result.json"))
                   for number in range(1, protocol["repeats"] + 1)] for arm in ("v8", "v9")}).prepare())
    return cases


def december_cases(run: Path = DECEMBER_RUN) -> list[MaskCase]:
    protocol, references = _json(run / "protocol.json"), _json(run / "references.json")
    cases = []
    for index, row in enumerate(protocol["cases"]):
        frozen = _json(run / f"{index}.json")
        request, context = frozen["request"], frozen["context"]
        pairs = [_json(run / f"pair-{number}.json") for number, block in enumerate(protocol["blocks"])
                 if block["index"] == index]
        cases.append(MaskCase(
            row["case_id"], "december", (run / f"{index}.png").read_bytes(),
            (context["source_width"], context["source_height"]), request["roi"]["box_2d"], request["boundary_policy"],
            request["boundary_notes"], request["vector_segments"], references[row["case_id"]]["rings"],
            {"v8": [_rings(pair["A"]) for pair in pairs], "v9": [_rings(pair["C"]) for pair in pairs]}).prepare())
    return cases


def decode_mask(data: bytes, style: str) -> np.ndarray | None:
    """White-on-black ("binary") or magenta fill over the drawing ("magenta") to a boolean grid."""
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if image is None or image.shape[0] != image.shape[1]:
        return None
    blue, green, red = (image[..., channel].astype(np.int16) for channel in range(3))
    if style == "magenta":
        filled = ((red - green > 70) & (blue - green > 70)).astype(np.uint8)
        # The overlay keeps the drawing's lines, which would split one roof into many pieces.
        kernel = np.ones((BRIDGE_PX, BRIDGE_PX), np.uint8)
        padded = cv2.copyMakeBorder(filled, *(BRIDGE_PX,) * 4, cv2.BORDER_CONSTANT)
        return cv2.morphologyEx(padded, cv2.MORPH_CLOSE, kernel)[BRIDGE_PX:-BRIDGE_PX, BRIDGE_PX:-BRIDGE_PX].astype(bool)
    return (red + green + blue) > 3 * 127


def _clip(mask: np.ndarray, case: MaskCase) -> np.ndarray:
    from backend.app.outline_area_check import _roi_slices

    clipped = np.zeros_like(mask)
    region = _roi_slices(case.frame, mask.shape[0])
    clipped[region] = mask[region]
    return clipped


def mask_rings(mask: np.ndarray, case: MaskCase, simplify: float | None) -> list[list[tuple[float, float]]]:
    """Outer contours in page pixels. Interior gaps (rooflights, text) are filled by design."""
    from backend.app.outline_area_check import CANVAS

    size = mask.shape[0]
    contours, _ = cv2.findContours(_clip(mask, case).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    contours = sorted((c for c in contours if len(c) >= 3), key=cv2.contourArea, reverse=True)
    largest = cv2.contourArea(contours[0]) if contours else 0
    rings = []
    for contour in contours[:8]:
        if cv2.contourArea(contour) < max(1., .01 * largest):
            continue
        points = contour
        if simplify is not None:
            tolerance = max(.75, simplify * size / CANVAS)
            points = cv2.approxPolyDP(contour, tolerance, True)
            while len(points) > 128:
                tolerance *= 1.5
                points = cv2.approxPolyDP(contour, tolerance, True)
        if len(points) < 3:
            continue
        # Contours run through pixel centres, so move them out half a pixel to the painted edge.
        shape = Polygon(points[:, 0, :].astype(float) + .5)
        shape = (shape if shape.is_valid else shape.buffer(0)).buffer(.5, join_style="mitre")
        if shape.is_empty:
            continue
        shape = max(getattr(shape, "geoms", [shape]), key=lambda part: part.area)
        zoom = CANVAS / size
        rings.append([(x * zoom / case.frame.scale_x + case.frame.x, y * zoom / case.frame.scale_y + case.frame.y)
                      for x, y in shape.exterior.coords[:-1]])
    return rings


def fit(rings, case: MaskCase) -> tuple[list | None, str]:
    """Production v8 fitting, unchanged. A rejected shape is a failure, as it would be in the app."""
    from backend.app.errors import RoiError
    from backend.app.outline_geometry import refine_outline_polygons

    crop = case.crop.crop
    left, top, right, bottom = (case.roi[1] * case.size[0] / 1000, case.roi[0] * case.size[1] / 1000,
                                case.roi[3] * case.size[0] / 1000, case.roi[2] * case.size[1] / 1000)
    polygons = [[{"x": (min(max(x, left), right) - crop["x"]) * 1000 / crop["width"],
                  "y": (min(max(y, top), bottom) - crop["y"]) * 1000 / crop["height"]} for x, y in ring]
                for ring in rings]
    try:
        result = refine_outline_polygons(case.png, case.roi, crop, polygons, case.vectors, source=case.crop.source,
                                         cleanup="shapely", boundary_policy=case.policy)
    except RoiError as error:
        return None, error.code
    return (_rings(result) or None), result["status"]


def ideal_mask(case: MaskCase, size: int, oversample: int = 4) -> np.ndarray:
    from backend.app.outline_area_check import CANVAS

    grid = np.zeros((size * oversample,) * 2, np.uint8)
    for ring in case.reference:
        points = np.array([case.frame.point(x, y) for x, y in ring]) * size * oversample / CANVAS
        cv2.fillPoly(grid, [points.round().astype(np.int32)], 255)
    # Soft low-resolution coverage, enlarged as a segmentation model's output would be.
    coverage = cv2.resize(grid, (size, size), interpolation=cv2.INTER_AREA)
    return cv2.resize(coverage, (CANVAS, CANVAS), interpolation=cv2.INTER_LINEAR) > 127


def _scores(rings, case: MaskCase) -> dict:
    if not rings:
        return {"iou": 0., "f1_2px": 0., "f1_5px": 0., "vertices": 0}
    result = score_outline(rings, case.reference)
    return {"iou": result.iou, "f1_2px": result.boundary_f1["2px"], "f1_5px": result.boundary_f1["5px"],
            "vertices": result.vertices}


def score_mask(mask: np.ndarray | None, case: MaskCase) -> dict:
    if mask is None or not _clip(mask, case).any():
        return {"status": "unusable", "stages": {name: _scores(None, case) for name in STAGES}}
    polygon = mask_rings(mask, case, SIMPLIFY_PX)
    outline, status = fit(polygon, case)
    return {"status": status, "stages": {"mask": _scores(mask_rings(mask, case, None), case),
                                          "polygon": _scores(polygon, case), "outline": _scores(outline, case)},
            "rings": outline}


def registration(data: bytes, canvas: bytes, style: str = "magenta") -> dict:
    """Shift between the drawing sent and the drawing returned, from unpainted line work only.

    Tiles are measured separately because a generated picture can stretch as well as move.
    """
    returned = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    sent = cv2.imdecode(np.frombuffer(canvas, np.uint8), cv2.IMREAD_GRAYSCALE)
    if returned is None or returned.shape[0] != returned.shape[1]:
        return {"aligned": False, "tiles": 0, "median_px": None, "worst_px": None}
    if returned.shape[0] != sent.shape[0]:
        returned = cv2.resize(returned, sent.shape[::-1], interpolation=cv2.INTER_AREA)
    keep = ~cv2.dilate(decode_mask(cv2.imencode(".png", returned)[1].tobytes(), style).astype(np.uint8),
                       np.ones((25, 25), np.uint8)).astype(bool)
    gray = cv2.cvtColor(returned, cv2.COLOR_BGR2GRAY)
    first, second = (np.where(keep, 255 - image.astype(np.float32), 0) for image in (sent, gray))
    side, shifts = sent.shape[0] // 8, []
    window = cv2.createHanningWindow((side, side), cv2.CV_32F)
    for top in range(0, side * 8, side):
        for left in range(0, side * 8, side):
            tile = slice(top, top + side), slice(left, left + side)
            if keep[tile].mean() < .6 or first[tile].std() < 12:
                continue
            (x, y), response = cv2.phaseCorrelate(first[tile], second[tile], window)
            if response > .2:
                shifts.append(float(np.hypot(x, y)))
    if not shifts:
        return {"aligned": None, "tiles": 0, "median_px": None, "worst_px": None}
    worst = float(np.percentile(shifts, 90))
    return {"aligned": worst <= MAX_SHIFT_PX, "tiles": len(shifts), "median_px": round(float(np.median(shifts)), 2),
            "worst_px": round(worst, 2)}


def saved_masks(case: MaskCase, root: Path = MASKS) -> dict[str, list[tuple[dict, bytes | None]]]:
    arms: dict[str, list] = {}
    for path in sorted((root / case.id).glob("*.json")):
        record = _json(path)
        data = path.with_suffix(".mask")
        arms.setdefault(record["arm"], []).append((record, data.read_bytes() if data.exists() else None))
    return arms


def evaluate(cases: list[MaskCase], root: Path = MASKS) -> list[dict]:
    rows = []
    for case in cases:
        base = {"case": case.id, "group": case.group}
        for arm, outlines in case.neon.items():
            rows += [{**base, "arm": f"neon_{arm}", "repeat": number, "status": "saved",
                      "stages": {"outline": _scores(rings, case)}} for number, rings in enumerate(outlines, 1)]
        exact, status = fit(case.reference, case)
        rows.append({**base, "arm": "ideal_exact", "repeat": 1, "status": status,
                     "stages": {"polygon": _scores(case.reference, case), "outline": _scores(exact, case)}})
        rows += [{**base, "arm": f"ideal_{size}", "repeat": 1, **score_mask(ideal_mask(case, size), case)}
                 for size in IDEAL_SIZES]
        for arm, masks in saved_masks(case, root).items():
            for record, data in masks:
                mask = None if data is None else decode_mask(data, record["style"])
                rows.append({**base, "arm": arm, "repeat": record["mask"], **score_mask(mask, case),
                             "usd": record.get("usd"), "registration": record.get("registration")})
    return rows


def summary(rows: list[dict], group: str) -> dict[str, dict]:
    """Equal weight per drawing region, then per attempt. Failures count as zero."""
    result = {}
    selected = [row for row in rows if row["group"] == group]
    regions = {row["case"] for row in selected}
    for arm in dict.fromkeys(row["arm"] for row in selected):
        grouped = [[row for row in selected if row["arm"] == arm and row["case"] == case] for case in sorted(regions)]
        if not all(grouped):
            continue
        attempts = [row for block in grouped for row in block]
        result[arm] = {"attempts": len(attempts), "failed": sum(row["stages"]["outline"]["vertices"] == 0 for row in attempts),
                       "stages": {stage: {name: round(fmean(fmean(row["stages"][stage][name] for row in block)
                                                            for block in grouped), 4)
                                          for name in ("iou", "f1_2px", "f1_5px", "vertices")}
                                  for stage in STAGES if stage in attempts[0]["stages"]}}
    return result


def markdown(rows: list[dict]) -> str:
    lines = []
    for group in dict.fromkeys(row["group"] for row in rows):
        lines += [f"### {group.capitalize()}", "",
                  "| Method | Attempts | Failed | Mask IoU | Polygon IoU | Outline IoU | Polygon F1 2 px | Outline F1 2 px "
                  "| Polygon F1 5 px | Outline F1 5 px | Corners |", "|" + "---|" * 11]
        for arm, value in summary(rows, group).items():
            def cell(stage, name, digits=3):
                return f"{value['stages'][stage][name]:.{digits}f}" if stage in value["stages"] else "—"
            lines.append("| " + " | ".join([arm, str(value["attempts"]), str(value["failed"]), cell("mask", "iou"),
                         cell("polygon", "iou"), cell("outline", "iou"), cell("polygon", "f1_2px"), cell("outline", "f1_2px"),
                         cell("polygon", "f1_5px"), cell("outline", "f1_5px"), cell("outline", "vertices", 1)]) + " |")
        lines.append("")
    return "\n".join(lines)


def import_mask(case_id: str, arm: str, number: int, data: bytes, style: str = "binary", root: Path = MASKS, **extra) -> None:
    """File an existing picture as trial evidence without altering the original."""
    target = root / case_id / f"{arm}-{number}.json"
    if target.exists():
        raise ReferenceError("mask_already_saved")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.with_suffix(".mask").write_bytes(data)
    target.write_text(json.dumps({"arm": arm, "mask": number, "style": style, **extra}, indent=1), encoding="utf-8")


def _prompt(name: str) -> str:
    return (PROMPTS / f"{name}-v1.txt").read_text(encoding="utf-8")


def mask_request(case: MaskCase, arm: str, number: int, guidance: str = "") -> tuple[bytes, str]:
    from backend.app.outline_area_check import MASK_PROMPT, area_canvas, area_prompt
    from backend.app.outline_service import POLICIES

    canvas = area_canvas(case.crop.png)
    prompt = area_prompt(case.frame, POLICIES[case.policy], case.notes)
    if arm == "magenta":
        prompt = prompt.replace(MASK_PROMPT, _prompt("mask-magenta"))
    elif arm == "guided":
        prompt += "\n" + _prompt("mask-guided-suffix") + guidance
    elif arm == "refine":
        image = cv2.imdecode(np.frombuffer(canvas, np.uint8), cv2.IMREAD_COLOR)
        for ring in case.neon["v8"][number - 1]:
            points = np.array([case.frame.point(x, y) for x, y in ring]).round().astype(np.int32)
            cv2.polylines(image, [points], True, (255, 255, 0), 3, cv2.LINE_AA)
        canvas = cv2.imencode(".png", image)[1].tobytes()
        prompt += "\n" + _prompt("mask-refine-suffix")
    else:
        raise ReferenceError("unknown_mask_arm")
    return canvas, prompt


async def _guidance(provider, case: MaskCase, settings) -> str:
    from backend.app.images import prepare_image
    from backend.app.outline_service import POLICIES

    overview = await asyncio.to_thread(prepare_image, case.png, settings)
    prompt = "Boundary convention: " + POLICIES[case.policy] + "\nBoundary-note data: " + json.dumps(case.notes)
    reply = await provider._generate(case.crop.png, prompt, {}, overview.png, system_prompt=_prompt("mask-guidance"))
    value = json.loads(reply.text[reply.text.index("{"):])
    if set(value) != {"include", "exclude", "edges"} or not all(isinstance(item, str) for part in value.values() for item in part):
        raise ValueError("unexpected_guidance")
    return json.dumps(value, ensure_ascii=False)


def capture(cases: list[MaskCase], arms: list[str], repeats: int, *, allow_live: bool, max_calls: int, max_usd: float,
            env_file: Path | None = None, root: Path = MASKS, provider=None) -> dict:
    """Billable. Interleaves arms, resumes by skipping saved masks and never repeats a failed call."""
    if not allow_live or max_calls < 1 or max_usd <= 0:
        raise ReferenceError("live_capture_not_authorized")
    if set(arms) - set(LIVE_ARMS):
        raise ReferenceError("unknown_mask_arm")
    if env_file:
        read_env_file(env_file)
    from backend.app.config import Settings
    from backend.app.errors import RoiError
    from backend.app.outline_area_check import CALL_TIMEOUT_SECONDS

    settings = Settings.from_env()
    if provider is None:
        from backend.app.gemini import GeminiProvider

        provider = GeminiProvider(settings)
    if not provider.ready:
        raise ReferenceError("provider_not_configured")
    summary = {"status": "complete", "calls": 0, "failed": 0, "usd": 0.}

    async def go():
        try:
            for number in range(1, repeats + 1):
                for case in cases:
                    # Requests are built without the reference, so it cannot reach a prompt.
                    blind = replace(case, reference=[]).prepare()
                    for arm in arms:
                        target = root / case.id / f"{arm}-{number}.json"
                        if target.exists():
                            continue
                        needed, reserve = (2, RESERVE_USD + GUIDANCE_USD) if arm == "guided" else (1, RESERVE_USD)
                        if summary["calls"] + needed > max_calls or summary["usd"] + reserve > max_usd:
                            summary["status"] = "partial"
                            return
                        extra, usd, started, data, error = {}, 0., time.perf_counter(), None, None
                        try:
                            async with asyncio.timeout(CALL_TIMEOUT_SECONDS * needed):
                                guidance = ""
                                if arm == "guided":
                                    summary["calls"] += 1
                                    usd += GUIDANCE_USD
                                    guidance = extra["guidance"] = await _guidance(provider, blind, settings)
                                canvas, prompt = mask_request(blind, arm, number, guidance)
                                summary["calls"] += 1
                                usd += RESERVE_USD
                                mask = await provider.generate_area_mask(canvas, prompt)
                            spent = cost(mask.usage)
                            usd += (spent - RESERVE_USD) if spent is not None else 0
                            data = mask.data
                            extra["prompt_sha256"] = sha256(prompt.encode()).hexdigest()
                            if LIVE_ARMS[arm] == "magenta":
                                extra["registration"] = registration(data, canvas)
                        except (RoiError, TimeoutError, ValueError) as failure:
                            error = getattr(failure, "code", type(failure).__name__)
                            summary["failed"] += 1
                        summary["usd"] += usd
                        target.parent.mkdir(parents=True, exist_ok=True)
                        if data is not None:
                            target.with_suffix(".mask").write_bytes(data)
                        target.write_text(json.dumps({"arm": arm, "mask": number, "style": LIVE_ARMS[arm], "usd": usd,
                                                      "duration_ms": round((time.perf_counter() - started) * 1000),
                                                      "error": error, **extra}, indent=1), encoding="utf-8")
        finally:
            await provider.close()

    asyncio.run(go())
    summary["usd"] = round(summary["usd"], 4)
    return summary
