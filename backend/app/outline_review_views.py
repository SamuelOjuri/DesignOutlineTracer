"""Local inspection views from the original, unannotated fitting raster."""
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from .outline_geometry import SourceRaster
from .outline_review_models import Affine, MAX_TILE_SIDE


Point = tuple[float, float]
Bounds = tuple[float, float, float, float]
ORIGINAL = "#035a90"
DRAFT = "#ce4500"


@dataclass(frozen=True)
class SectionImages:
    """The two tile images share the same pixel frame. The locator shows the region."""

    pristine_png: bytes
    overlay_png: bytes
    locator_png: bytes
    source_to_tile: Affine
    tile_to_source: Affine


def _png(image: Image.Image) -> bytes:
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _size(width, height, limit, zoom=1):
    scale = min(zoom, limit / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def _locator(gray: Image.Image, box: Bounds) -> bytes:
    width, height = _size(*gray.size, 384)
    with gray.resize((width, height), Image.Resampling.LANCZOS) as region, region.convert("RGB") as image:
        left, top, right, bottom = box
        x, y = width / gray.width, height / gray.height
        rect = (int(left * x), int(top * y), min(width - 1, int(right * x)), min(height - 1, int(bottom * y)))
        draw = ImageDraw.Draw(image)
        draw.rectangle(rect, outline="white", width=4)
        draw.rectangle(rect, outline=ORIGINAL, width=2)
        return _png(image)


def _label_vertices(draw, size, points, labels):
    font = ImageFont.load_default(size=12)
    used = []
    for (x, y), label in zip(points, labels):
        width, height = round(font.getlength(label)) + 8, 18
        # Try both sides of a close pair of corners before obscuring a previous label.
        for u, v in ((x + 5, y - height - 5), (x - width - 5, y - height - 5),
                     (x + 5, y + 5), (x - width - 5, y + 5)):
            if not (0 <= u <= size[0] - width and 0 <= v <= size[1] - height):
                continue
            if any(a < u + width and b < v + height and c > u and d > v for a, b, c, d in used):
                continue
            rect = (u, v, u + width, v + height)
            draw.rounded_rectangle(rect, radius=4, fill=ORIGINAL, outline="white")
            draw.text((u + width / 2, v + height / 2), label, font=font, anchor="mm", fill="white")
            used.append(rect)
            break


def render_region(source: SourceRaster, bounds: Bounds, rings: list[list[Point]]) -> bytes:
    """Index every component and corner in the same order as the model's menu."""
    left, top, right, bottom = bounds
    x0, y0 = source.origin
    box = left - x0, top - y0, right - x0, bottom - y0
    w, h = right - left, bottom - top
    size = _size(w, h, 1024)
    with source.gray.resize(size, Image.Resampling.LANCZOS, box=box) as gray, gray.convert("RGB") as image:
        draw = ImageDraw.Draw(image)
        for i, ring in enumerate(rings):
            points = [(round((x - left) * size[0] / w), round((y - top) * size[1] / h)) for x, y in ring]
            draw.line([*points, points[0]], fill="white", width=4)
            draw.line([*points, points[0]], fill=ORIGINAL, width=2)
            _label_vertices(draw, size, points, [f"P{i}.C{j}" for j in range(len(points))])
        return _png(image)


def render_section(source: SourceRaster, bounds: Bounds, path: tuple[Point, ...], labels: tuple[str, ...],
                   draft: tuple[Point, ...] | None = None, *, tile_png: bytes | None = None) -> SectionImages:
    """Mark original vertices with blue circles and proposed vertices with orange squares.

    The caller supplies a padded window in source-page coordinates. A draft
    preview may enlarge existing pixels for readability, never add evidence.
    """
    left, top, right, bottom = bounds
    x0, y0 = source.origin
    gray = source.gray
    if not (x0 <= left < right <= x0 + gray.width and y0 <= top < bottom <= y0 + gray.height):
        raise ValueError("section_outside_source")
    if len(path) != len(labels) or len(path) < 2 or (draft is not None and len(draft) < 2):
        raise ValueError("invalid_section_path")

    box = left - x0, top - y0, right - x0, bottom - y0
    w, h = right - left, bottom - top
    # A verified PDF.js tile covers exactly these bounds. Label a separate
    # copy at its native resolution, never resample it through the page PNG.
    if tile_png is not None:
        clean = Image.open(BytesIO(tile_png))
        if draft and max(clean.size) < MAX_TILE_SIDE:
            size = _size(w, h, MAX_TILE_SIDE, zoom=3)
            if max(size) > max(clean.size):
                with clean as native:
                    clean = native.resize(size, Image.Resampling.NEAREST)
                tile_png = None  # Both preview images must share the enlarged frame.
    else:
        size = _size(w, h, MAX_TILE_SIDE, zoom=3 if draft else 1)
        method = Image.Resampling.LANCZOS if max(w, h) > MAX_TILE_SIDE else Image.Resampling.NEAREST
        clean = gray.resize(size, method, box=box)
    size = clean.size
    # Compute independent factors after canvas rounding, including fractional origins.
    sx, sy = size[0] / w, size[1] / h
    forward = (sx, 0., 0., sy, -left * sx, -top * sy)
    inverse = (1 / sx, 0., 0., 1 / sy, left, top)

    def pixels(points):
        return [(round((x - left) * sx), round((y - top) * sy)) for x, y in points]

    with clean, clean.convert("RGB") as overlay:
        draw = ImageDraw.Draw(overlay)
        original = pixels(path)
        draw.line(original, fill="white", width=6)
        draw.line(original, fill=ORIGINAL, width=4)
        for x, y in original:
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=ORIGINAL, outline="white")
        if draft:
            proposed = pixels(draft)
            draw.line(proposed, fill=DRAFT, width=2)
            for x, y in proposed:
                draw.rectangle((x - 3, y - 3, x + 3, y + 3), fill=DRAFT, outline="white")
        _label_vertices(draw, size, original, labels)
        return SectionImages(tile_png or _png(clean), _png(overlay), _locator(gray, box), forward, inverse)
