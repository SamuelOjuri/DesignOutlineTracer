"""Synthetic source and tile responses, with real byte, identity and cache checks."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from backend.app.outline_review_models import OutlineReviewNeedsEvidence
from backend.roi_reference.contracts import ReferenceError
from backend.roi_reference.outline_review_renderer import PdfJsRenderer


def image(size):
    data = BytesIO()
    Image.new("RGB", (size, size), "white").save(data, "PNG")
    return data.getvalue()


class RendererTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "pdfjs-page"
        self.batch = self.source / "pdfjs-batch"
        self.batch.mkdir(parents=True)
        png = image(100)
        (self.source / "source.png").write_bytes(png)
        self.context = dict(document_id="document_" + "a"*64, file_name="drawing.pdf", page_id="page",
                            page_index=1, source_width=100, source_height=100, source_image_hash=sha256(png).hexdigest(),
                            render_version="pdfjs-test", render_scale=2, render_rotation=90, pdf_view_box=[0, 0, 50, 50])
        self.requests = []
        self.source_hash = self.context["source_image_hash"]

        def render(*args, input, **kwargs):
            request = json.loads(input)
            self.requests.append(request)
            folder, evidence = self.source, []
            if request["tiles"]:
                folder = self.batch
                data = image(10)
                (folder / "tile-1.png").write_bytes(data)
                tile = request["tiles"][0]
                evidence.append(dict(tile_id=tile["tile_id"], status="available", width=10, height=10,
                                     source_bounds=tile["source_bounds"], source_to_tile=[1, 0, 0, 1, 0, 0],
                                     tile_to_source=[1, 0, 0, 1, 0, 0], png_bytes=len(data),
                                     png_sha256=sha256(data).hexdigest(), strokes=[], vector_status="raster_only"))
            record = dict(schema_version="outline-review-tiles-1", tiles=request["tiles"], render_ms=15,
                          segments=[], evidence=evidence, context=self.context)
            (folder / "evidence.json").write_text(json.dumps(record))
            return unittest.mock.Mock(stdout=json.dumps(dict(directory=str(folder))))

        self.enterContext(patch("shutil.which", return_value="node"))
        self.enterContext(patch("subprocess.run", side_effect=render))

    def renderer(self):
        return PdfJsRenderer(self.root / "drawing.pdf", "a"*64, 1, [0, 0, 1000, 1000], self.root)

    def request(self, name):
        return OutlineReviewNeedsEvidence(
            schema_version="outline-review-1", request_id=name, status="needs_evidence", expires_at_ms=1000,
            continuation_id=f"step-{name}", step=1,
            identity=dict(review_id=name, base_request_id="base", page_id="page", upload_id="upload",
                          source_image_hash=self.source_hash, roi_id="roof", roi_annotation_revision=1,
                          roi_revision=1, geometry_revision=1, boundary_policy="inner_parapet", boundary_notes_hash="c"*64),
            tiles=[dict(tile_id=name, source_bounds=dict(left=0, top=0, right=10, bottom=10),
                        max_side_px=10, max_png_bytes=1024, max_strokes=50)])

    def test_same_window_reuses_pixels_and_cost_but_rebinds_to_issued_section(self):
        renderer = self.renderer()
        a, first = renderer.evidence(self.request("first"))
        b, second = renderer.evidence(self.request("second"))
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(set(self.requests[0]), {"documentPath", "sha256", "pageIndex", "roi", "tiles", "output"})
        self.assertEqual(first["first"], second["second"])
        self.assertNotEqual(a.request_id, b.request_id)
        self.assertEqual(b.identity.review_id, "second")
        self.assertEqual(renderer.last_render_ms, 15)
        (self.batch / "tile-1.png").write_bytes(b"bad")
        with self.assertRaisesRegex(ReferenceError, "review_tile_hash_mismatch"):
            renderer.evidence(self.request("third"))

    def test_mismatched_source_or_pending_page_rejected(self):
        renderer = self.renderer()
        wrong = self.request("first")
        wrong.identity.page_id = "another"
        with self.assertRaisesRegex(ReferenceError, "review_page_mismatch"):
            renderer.evidence(wrong)
        self.context["source_image_hash"] = "b"*64
        with self.assertRaisesRegex(ReferenceError, "outline_source_hash_mismatch"):
            self.renderer()
