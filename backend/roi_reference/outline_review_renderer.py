"""Local PDF.js source and tile adapter for paired review captures."""
from hashlib import sha256
import json
import math
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

from backend.app.models import PageContext
from backend.app.outline_review_models import OutlineReviewContinue, OutlineReviewNeedsEvidence

from .contracts import ReferenceError, load_json
from .outline_benchmark import REPOSITORY, roi_vectors


class PdfJsRenderer:
    """One pristine page per case. Cache by ordered windows, independent of run-scoped IDs."""

    def __init__(self, document: Path, source_sha256: str, page_index: int, roi_box: list[float], output: Path,
                 *, dimension_evidence: bool = False):
        self.node = shutil.which("node")
        if not self.node:
            raise ReferenceError("node_unavailable")
        self.source = dict(documentPath=str(document.resolve()), sha256=source_sha256, pageIndex=page_index, roi=roi_box)
        if dimension_evidence:
            self.source["dimensionEvidence"] = True
        self.directory, record = self._render(output, [])
        self.context = PageContext.model_validate(record["context"])
        self.png = (self.directory / "source.png").read_bytes()
        if (self.context.document_id != f"document_{source_sha256}" or self.context.page_index != page_index
                or sha256(self.png).hexdigest() != self.context.source_image_hash
                or self.context.render_scale != 2 or not self.context.render_version.startswith("pdfjs-")):
            raise ReferenceError("outline_source_hash_mismatch")
        self.vectors = roi_vectors(record["segments"], self.context.source_width, self.context.source_height, roi_box)
        self.segments = record["segments"]
        self.native = record.get("native")
        self._batches = {}
        self.last_render_ms = 0.

    def _render(self, output, tiles, version="outline-review-1"):
        request = dict(self.source, tiles=tiles, output=str(output.resolve()))
        if tiles:
            request["context"] = self.context.model_dump()
            request["reviewVersion"] = version
        try:
            result = subprocess.run([self.node, "scripts/render-outline-review-tiles.mjs"], cwd=REPOSITORY,
                                    check=True, input=json.dumps(request), encoding="utf-8",
                                    timeout=180, capture_output=True)
        except subprocess.SubprocessError as exc:
            raise ReferenceError("review_tile_renderer_failed") from exc
        folder = Path(load_json(result.stdout)["directory"]).resolve()
        if folder.parent != output.resolve():
            raise ReferenceError("unexpected_render_directory")
        record = load_json((folder / "evidence.json").read_text(encoding="utf-8"))
        if (record["schema_version"] != "outline-review-tiles-1" or record["tiles"] != tiles
                or len(record["evidence"]) != len(tiles)):
            raise ReferenceError("review_tile_mismatch")
        return folder, record

    def evidence(self, pending: OutlineReviewNeedsEvidence) -> tuple[OutlineReviewContinue, dict[str, bytes]]:
        if (pending.identity.source_image_hash != self.context.source_image_hash
                or pending.identity.page_id != self.context.page_id):
            raise ReferenceError("review_page_mismatch")
        tiles = [t.model_dump() for t in pending.tiles]
        key = pending.schema_version, tuple(t.model_dump_json(exclude={"tile_id"}) for t in pending.tiles)
        if key not in self._batches:
            directory, record = self._render(self.directory, tiles, pending.schema_version)
            if (PageContext.model_validate(record["context"]) != self.context or
                    [e["tile_id"] for e in record["evidence"]] != [t.tile_id for t in pending.tiles]):
                raise ReferenceError("review_tile_mismatch")
            self._batches[key] = (directory, record)
        directory, record = self._batches[key]
        self.last_render_ms = record["render_ms"]
        if not math.isfinite(self.last_render_ms) or self.last_render_ms < 0:
            raise ReferenceError("invalid_render_time")
        continuation = OutlineReviewContinue(
            schema_version=pending.schema_version, request_id=uuid4().hex, identity=pending.identity,
            step=pending.step, continuation_id=pending.continuation_id,
            evidence=[dict(item, tile_id=tile.tile_id) for item, tile in zip(record["evidence"], pending.tiles, strict=True)],
        )
        continuation.check_request(pending)
        parts = {}
        for i, tile in enumerate(continuation.evidence, 1):
            if tile.status == "available":
                data = (directory / f"tile-{i}.png").read_bytes()
                if len(data) != tile.png_bytes or sha256(data).hexdigest() != tile.png_sha256:
                    raise ReferenceError("review_tile_hash_mismatch")
                parts[tile.tile_id] = data
        return continuation, parts
