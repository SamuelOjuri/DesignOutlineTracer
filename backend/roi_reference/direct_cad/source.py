"""Drawing-only inputs. No benchmark manifests, labels, saved answers or annotations."""
from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
from io import BytesIO
from math import ceil, floor

from PIL import Image, ImageDraw
import pypdfium2 as pdfium
from shapely.geometry import LineString, box
from shapely.strtree import STRtree

from ..outline_benchmark import REPOSITORY, roi_vectors
from ..outline_review_renderer import PdfJsRenderer
from .dimensions import DimensionIndex
from .walls import WallIndex


ROOT = REPOSITORY / "docs/roi-evaluation/private/direct-cad"
DEVELOPMENT = REPOSITORY / "docs/validation/Development"


@dataclass(frozen=True)
class Region:
    case_id: str
    sample: str
    source_sha256: str
    # Accepted normalized [top,left,bottom,right] from the prior input protocol.
    roi: tuple[int, int, int, int]
    boundary_policy: str = "inner_parapet"
    page_index: int = 0

    def metadata(self):
        return dict(case_id=self.case_id, source_sha256=self.source_sha256, split="development",
                    roi_box=list(self.roi), boundary_policy=self.boundary_policy, page_index=self.page_index)

    @property
    def document(self):
        return DEVELOPMENT / f"{self.sample}_validation/inputs/{self.sample}_roof_plan.pdf"


_TP = "24d0686db2f06b33776292370cd29a37a7a42a6e9ffa1e69410ede2cd64ad071"
REGIONS = (
    Region("251004-terrace", "251004_WD03_C7", "f0685959462376e7766adf9aad40845688e586be44338bab4818ae294a5afef7",
           (355, 70, 741, 357)),
    Region("tp17221-roof", "TP17221_25.01_A", "e069b96aa12e4627b18b47c9a3480ecd5c7310de46a008ccc0b016a6826547ef",
           (478, 156, 797, 699)),
    Region("tp17202-north", "TP17202_25.01_A", _TP, (324, 232, 444, 281)),
    Region("tp17202-south", "TP17202_25.01_A", _TP, (532, 230, 653, 281)),
)


def digest(data):
    return sha256(data).hexdigest()


def png(image):
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def frame(bounds, width, height):
    x, y, right, bottom = bounds
    sx, sy = width / (right-x), height / (bottom-y)
    return dict(bounds=bounds, size=[width, height], source_to_image=[sx, sy, -x*sx, -y*sy],
                image_to_source=[1/sx, 1/sy, x, y])


def mapped(transform, p):
    sx, sy, x, y = transform
    return p[0]*sx+x, p[1]*sy+y


class Drawing:
    def __init__(self, source, size, roi, vectors, document=None, *, native=None, page_index=0, legacy=False):
        self.source, self.size, self.roi, self.document = source, size, roi, document
        self.page_index, self.legacy = page_index, legacy
        self.vectors = roi_vectors(vectors, *size, roi)
        width, height = size
        top, left, bottom, right = roi
        self.bounds = left*width/1000, top*height/1000, right*width/1000, bottom*height/1000
        self.inspection_bounds = self.bounds if legacy else (0, 0, width, height)
        region = box(*self.bounds)
        # Page-wide IDs survive panning. Historical replays used ROI-only IDs.
        native = native or {}
        self.construction = native.get("construction")
        self.lines = []
        clipped = set()
        for segment in native.get("strokes", vectors):
            line = LineString([(segment[k]["x"], segment[k]["y"]) for k in ("start", "end")])
            if line.length and (not legacy or region.intersects(line)):
                if segment.get("start_clipped") or segment.get("end_clipped"):
                    clipped.add(len(self.lines))
                self.lines.append(line)
        self.tree = STRtree(self.lines)
        self.dimensions = DimensionIndex(self, native, clipped)
        with Image.open(BytesIO(source)) as page:
            if page.size != size:
                raise ValueError("page_size_mismatch")
            self.gray = page.convert("L")

    @cached_property
    def walls(self):
        return WallIndex(self)

    def nearby(self, area):
        return sorted(int(i) for i in self.tree.query(area, predicate="intersects"))

    def strokes(self, bounds, limit=32):
        window = box(*bounds)
        ids = self.nearby(window)
        # Visible length first. No roof classification or route suggestions.
        ids.sort(key=lambda i: -self.lines[i].intersection(window).length)
        items = [[i, *[round(v, 4) for xy in self.lines[i].coords for v in xy]] for i in ids[:limit]]
        return dict(strokes=items, omitted=len(ids)-len(items))

    def view(self, bounds=None, *, path=(), closed=False, detail=False, region_limit=1280):
        w, h = self.size
        a, b, c, d = bounds if bounds is not None else (0, 0, w, h)
        if not (0 <= a < c <= w and 0 <= b < d <= h):
            raise ValueError("invalid_view")
        x, y, r, s = floor(a), floor(b), ceil(c), ceil(d)
        maximum = region_limit if bounds else 1024
        zoom = min(12, maximum // max(r-x, s-y)) if detail and self.document is not None else 1
        if detail and zoom > 1:
            with pdfium.PdfDocument(self.document) as pdf:
                page = pdf[self.page_index]
                if page.get_rotation() or tuple(v*2 for v in page.get_size()) != self.size:
                    raise ValueError("unsupported_pdf_frame")
                # PDFium crop order is left, bottom, right, top in PDF units.
                bitmap = page.render(scale=2*zoom, crop=(x/2, (h-s)/2, (w-r)/2, y/2))
                image = bitmap.to_pil().convert("RGB")
                if image.size != ((r-x)*zoom, (s-y)*zoom):
                    raise ValueError("detail_size_mismatch")
        else:
            with Image.open(BytesIO(self.source)) as page:
                image = page.crop((x, y, r, s)).convert("RGB")
            image.thumbnail((maximum, maximum), Image.Resampling.LANCZOS)
        info = frame([x, y, r, s], *image.size)
        info["renderer"] = "pdfium" if zoom > 1 else "pdfjs"
        if path:
            pen = ImageDraw.Draw(image)
            points = [mapped(info["source_to_image"], p) for p in path]
            if len(points) > 1:
                pen.line(points + points[:int(closed)], fill="#e60064", width=2)
            for i, (u, v) in enumerate(points):
                pen.ellipse((u-3, v-3, u+3, v+3), fill="#00ffff", outline="#003366")
                pen.text((u+4, v+3), str(i), fill="#003366", stroke_width=2, stroke_fill="white")
        return info, png(image)


def prepare(region, directory, *, legacy=False):
    data = region.document.read_bytes()
    if digest(data) != region.source_sha256:
        raise ValueError("development_input_changed")
    renderer = PdfJsRenderer(region.document, region.source_sha256, region.page_index, list(region.roi), directory,
                             dimension_evidence=not legacy)
    context = renderer.context
    if (context.render_rotation or context.render_version != "pdfjs-4.10.38-png-v1"
            or list(context.pdf_view_box) != [0, 0, context.source_width/2, context.source_height/2]):
        raise ValueError("unsupported_source_frame")
    return Drawing(renderer.png, (context.source_width, context.source_height), region.roi, renderer.segments,
                   data, native=renderer.native, page_index=region.page_index, legacy=legacy)
