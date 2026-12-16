from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageDraw
from pydantic import ValidationError

from backend.roi_reference.contracts import ReferenceError
from backend.roi_reference.outline_benchmark import (
    OutlineManifest, capture, capture_review_tiles, load_outline_manifest, markdown, review_sheets, roi_vectors, score,
)
from backend.roi_reference.outline_metrics import score_outline
from backend.roi_reference.outline_references import mask_polygon, snap_reference
from backend.roi_reference.outline_side_aware import side_aware_refine


SQUARE = [(100, 100), (300, 100), (300, 300), (100, 300)]


def segment(a, b):
    return {"start": {"x": a[0], "y": a[1]}, "end": {"x": b[0], "y": b[1]}}


def ring_segments(ring):
    return [segment(a, b) for a, b in zip(ring, ring[1:] + ring[:1])]


def offset_square(delta):
    return [(100 - delta, 100 - delta), (300 + delta, 100 - delta), (300 + delta, 300 + delta), (100 - delta, 300 + delta)]


class OutlineMetricTests(unittest.TestCase):
    def test_identical_and_shifted_outlines(self):
        exact = score_outline([SQUARE], [SQUARE])
        self.assertAlmostEqual(exact.iou, 1)
        self.assertEqual(exact.boundary_f1, {"2px": 1., "5px": 1.})
        self.assertAlmostEqual(exact.hausdorff, 0)
        self.assertEqual(exact.true_turns, {"2px": 4, "5px": 4})
        shifted = score_outline([[(x + 3, y) for x, y in SQUARE]], [SQUARE])
        self.assertAlmostEqual(shifted.iou, 197 * 200 / (203 * 200))
        self.assertLess(shifted.boundary_f1["2px"], 1)
        self.assertEqual(shifted.boundary_f1["5px"], 1.)
        self.assertAlmostEqual(shifted.hausdorff, 3, places=5)
        self.assertEqual(shifted.false_turns, {"2px": 4, "5px": 0})
        self.assertEqual(shifted.lost_turns, {"2px": 4, "5px": 0})

    def test_empty_prediction_scores_zero(self):
        empty = score_outline([], [SQUARE])
        self.assertEqual(empty.iou, 0)
        self.assertEqual(empty.false_turns["2px"], 0)
        self.assertEqual(empty.lost_turns["2px"], 4)
        self.assertEqual(empty.missing_area_px2, 40000)
        with self.assertRaises(ValueError):
            score_outline([SQUARE], [])

    def test_false_and_real_returns_even_when_boundary_f1_is_perfect(self):
        stepped = [SQUARE[0], (150, 100), (150, 101), (170, 101), (170, 100), *SQUARE[1:]]
        extra = score_outline([stepped], [SQUARE])
        missing = score_outline([SQUARE], [stepped])
        for result in (extra, missing):
            self.assertAlmostEqual(result.iou, .9995)
            self.assertEqual(result.boundary_f1["2px"], 1.)
            self.assertEqual(result.true_turns, {"2px": 4, "5px": 4})
        self.assertEqual(extra.false_turns, {"2px": 4, "5px": 4})
        self.assertEqual(extra.lost_turns["2px"], 0)
        self.assertEqual(missing.false_turns["2px"], 0)
        self.assertEqual(missing.lost_turns, {"2px": 4, "5px": 4})
        self.assertEqual(extra.missing_area_px2, missing.excess_area_px2)
        self.assertEqual(extra.missing_area_px2, 20)

    def test_moved_return_has_both_errors_at_identical_vertex_count_and_area(self):
        def notch(x):
            return [SQUARE[0], (x, 100), (x, 101), (x+20, 101), (x+20, 100), *SQUARE[1:]]

        result = score_outline([notch(150)], [notch(210)])
        self.assertEqual(result.area_error, 0)
        self.assertEqual((result.excess_area_px2, result.missing_area_px2), (20, 20))
        self.assertEqual((result.true_turns["5px"], result.false_turns["5px"], result.lost_turns["5px"]),
                         (4, 4, 4))

    def test_opposite_turns_cannot_match_just_because_corners_are_nearby(self):
        inward = [SQUARE[0], (150, 100), (150, 101), (170, 101), (170, 100), *SQUARE[1:]]
        outward = [(x, 99 if y == 101 else y) for x, y in inward]
        result = score_outline([outward], [inward])
        self.assertEqual(result.true_turns["5px"], 4)
        self.assertEqual(result.lost_turns["5px"], 4)
        self.assertEqual(result.false_turns["5px"], 4)

    def test_oblique_ring_start_winding_closure_and_collinear_samples_are_irrelevant(self):
        diamond = [(0, 25), (25, 0), (50, 25), (25, 50)]
        sampled = [diamond[2], diamond[1], (15, 10), diamond[0], diamond[0], diamond[3], diamond[2]]
        result = score_outline([sampled], [diamond], tolerances=(.5,))
        self.assertEqual(result.true_turns, {"0.5px": 4})
        self.assertEqual(result.lost_turns["0.5px"], 0)
        self.assertEqual(result.false_turns["0.5px"], 0)

    def test_shallow_noise_is_ignored_but_different_edge_headings_do_not_match(self):
        sampled = [SQUARE[0], (200, 101), *SQUARE[1:]]
        result = score_outline([sampled], [SQUARE])
        self.assertEqual(result.true_turns["2px"], 4)
        self.assertEqual(result.false_turns["2px"], 0)
        # Only the first vertex coincides. Its outgoing edge heads 45 degrees away.
        skewed = [SQUARE[0], (130, 130), (130, 160), (100, 160)]
        self.assertEqual(score_outline([skewed], [SQUARE]).true_turns["2px"], 0)

    def test_nearby_turns_have_one_to_one_matches_even_when_first_choice_blocks_another(self):
        def teeth(x):
            return [SQUARE[0], (x, 100), (x, 102), (x+1, 102), (x+1, 100),
                    (x+3, 100), (x+3, 102), (x+4, 102), (x+4, 100), *SQUARE[1:]]

        # The tooth at x=151 can use x=150 or 153. Only x=150 works for x=148.
        predicted = teeth(148)
        result = score_outline([predicted[5:] + predicted[:5]], [teeth(150)])
        self.assertEqual(result.true_turns["2px"], 12)
        one = predicted[:5] + SQUARE[1:]
        result = score_outline([predicted], [one])
        self.assertEqual(result.false_turns["5px"], 4)
        self.assertEqual(result.lost_turns["5px"], 0)

    def test_only_one_component_can_claim_each_reference_ring(self):
        other = [(x+201, y) for x, y in SQUARE]
        exact = score_outline([other[::-1], SQUARE], [SQUARE, other])
        self.assertEqual(exact.true_turns["2px"], 8)
        duplicate = score_outline([SQUARE, SQUARE], [SQUARE, other])
        self.assertEqual((duplicate.false_turns["2px"], duplicate.lost_turns["2px"]), (4, 4))
        merged = [SQUARE[0], other[1], other[2], SQUARE[3]]
        result = score_outline([merged], [SQUARE, other])
        self.assertEqual(result.true_turns["2px"], 2)
        self.assertEqual(result.lost_turns["2px"], 6)


class OutlineReferenceTests(unittest.TestCase):
    def test_edges_take_the_drawn_face_nearest_the_interior_but_ignore_interior_detail(self):
        # Faces drawn as pairs 5 px apart, plus a dimension line 12 px inside the top edge.
        segments = ring_segments(offset_square(0)) + ring_segments(offset_square(5))
        segments.append(segment((110, 112), (290, 112)))
        result = snap_reference(offset_square(1), segments)
        self.assertEqual({(round(x), round(y)) for x, y in result["points"]}, set(SQUARE))
        self.assertTrue(all(edge["source"] == "vector" for edge in result["edges"]))

    def test_paint_bleed_steps_on_a_continuous_line_are_merged(self):
        approximate = [(100, 100), (300, 100), (300, 280), (308, 280), (308, 300), (100, 300)]
        segments = ring_segments(SQUARE) + ring_segments(offset_square(5))
        result = snap_reference(approximate, segments)
        self.assertEqual({(round(x), round(y)) for x, y in result["points"]}, set(SQUARE))
        self.assertIn("vector_merged_step", {edge["source"] for edge in result["edges"]})

    def test_edges_without_lines_keep_their_approximate_position_and_say_so(self):
        result = snap_reference(SQUARE, [])
        self.assertEqual({edge["source"] for edge in result["edges"]}, {"approximate"})

    def test_mask_polygon_is_scaled_to_page_pixels(self):
        image = np.full((200, 300, 3), 255, np.uint8)
        cv2.rectangle(image, (40, 50), (139, 149), (238, 225, 173), -1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mask.png"
            cv2.imwrite(str(path), image)
            polygon = mask_polygon(path, (86, 35, 180), (106, 130, 255), .5)
        xs, ys = [x for x, _ in polygon], [y for _, y in polygon]
        self.assertEqual((min(xs), max(xs), min(ys), max(ys)), (20, 69.5, 25, 74.5))


def page(width=400, height=300, *, band=None):
    """Blank page, or one whose roof is enclosed by a hatched wall band between two rectangles."""
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    if band:
        outer, inner = band
        for offset in range(-height, width + height, 3):
            draw.line([(offset, 0), (offset + height, height)], fill="black")
        draw.rectangle((inner[0] + 1, inner[1] + 1, inner[2] - 1, inner[3] - 1), fill="white")
        draw.rectangle((0, 0, outer[0] - 1, height), fill="white")
        draw.rectangle((outer[2] + 1, 0, width, height), fill="white")
        draw.rectangle((0, 0, width, outer[1] - 1), fill="white")
        draw.rectangle((0, outer[3] + 1, width, height), fill="white")
        draw.rectangle(outer, outline="black")
        draw.rectangle(inner, outline="black")
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


class SideAwareTests(unittest.TestCase):
    def test_parallel_faces_resolve_to_the_face_with_open_roof_inside(self):
        from backend.app.outline_geometry import prepare_outline_crop, refine_outline_polygons

        outer, inner = (94, 94, 706, 506), (100, 100, 700, 500)
        png = page(800, 600, band=(outer, inner))
        box = [0, 0, 1000, 1000]
        crop = prepare_outline_crop(png, box).crop
        model = [(97, 97), (703, 97), (703, 503), (97, 503)]
        polygons = [[{"x": (x - crop["x"]) * 1000 / crop["width"], "y": (y - crop["y"]) * 1000 / crop["height"]}
                     for x, y in model]]

        def corners(r):
            return [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]

        vectors = ring_segments(corners(outer)) + ring_segments(corners(inner))
        # Two equally supported parallel faces: production keeps the model edge and flags it.
        production = refine_outline_polygons(png, box, crop, polygons, vectors, cleanup="shapely")["proposals"][0]
        self.assertEqual({(round(p["x"]), round(p["y"])) for p in production["points"]}, set(model))
        self.assertIn("ambiguous_parallel_edges", production["warnings"])
        chosen = side_aware_refine(png, box, crop, polygons, vectors)["proposals"][0]
        self.assertEqual({(round(p["x"]), round(p["y"])) for p in chosen["points"]}, set(corners(inner)))
        self.assertIn("side_aware_reselection", chosen["warnings"])


class OutlineBenchmarkTests(unittest.TestCase):
    def test_committed_manifest_is_valid_and_reviews_are_enforced(self):
        manifest = load_outline_manifest()
        registered = {c.id: c for c in manifest.cases if c.reference.registration}
        expected = {"251004-terrace": ("R1", 6), "tp17221-roof": ("R1", 12),
                    "tp17202-north": ("R1", 4), "tp17202-south": ("R2", 4)}
        for cid, (roof, corners) in expected.items():
            case = registered[cid]
            self.assertEqual((case.split, case.status, case.boundary_policy),
                             ("development", "reviewed", "inner_parapet"))
            self.assertEqual(case.reference.registration.roof_id, roof)
            self.assertEqual([len(ring) for ring in case.reference.polygons], [corners])
            self.assertTrue(case.review.role)
        data = json.loads(manifest.model_dump_json())
        for status, review in [("awaiting_review", data["cases"][0]["review"]), ("reviewed", None)]:
            data["cases"][0].update(status=status, review=review)
            with self.assertRaises(ValidationError):
                OutlineManifest.model_validate(data)

    def test_roi_vectors_mirror_the_frontend_filter(self):
        inside = segment((100, 100), (200, 100))
        near = segment((100, 315), (110, 315))  # within the 8% margin of a 200 px box
        far = segment((100, 500), (300, 500))
        kept = roi_vectors([near, far, inside], 1000, 1000, [100, 100, 300, 300])
        self.assertEqual(kept, [inside, near])

    def test_capture_requires_explicit_live_authorization(self):
        with self.assertRaises(ReferenceError):
            capture(None, 1, allow_live=False, max_calls=1)
        with self.assertRaises(ReferenceError):
            capture(None, 1, allow_live=True, max_calls=0)

    def test_review_capture_checks_source_before_dispatch_and_rejects_changed_tile_bytes(self):
        fixture = Path(__file__).resolve().parents[2] / "tests/fixtures/outline-review-valid.json"
        requests = json.loads(fixture.read_text())["needs_evidence"]["tiles"]
        with tempfile.TemporaryDirectory() as tmp, patch("shutil.which", return_value="node"), patch("subprocess.run") as run:
            cache = Path(tmp)
            pdf = cache / "roof.pdf"
            pdf.write_bytes(b"wrong file")
            case = load_outline_manifest().cases[0].model_dump(mode="json")
            digest = sha256(b"source").hexdigest()
            case.update(document=str(pdf), source_sha256=digest, page_index=1, roi_box=[0, 0, 1000, 1000])
            manifest = cache / "manifest.json"
            manifest.write_text(json.dumps({"schema_version": "outline-evaluation-v1", "policy_status": "draft",
                                            "render": {}, "cases": [case]}))
            with self.assertRaisesRegex(ReferenceError, "outline_source_hash_mismatch"):
                capture_review_tiles(case["id"], requests, manifest_path=manifest, cache=cache)
            run.assert_not_called()
            pdf.write_bytes(b"source")
            (cache / "source.png").write_bytes(page())
            (cache / "tile-1.png").write_bytes(b"changed")
            context = {"document_id": f"document_{digest}", "page_id": "page", "page_index": 1, "file_name": pdf.name,
                       "source_width": 400, "source_height": 300, "pdf_view_box": [0, 0, 200, 150],
                       "source_image_hash": sha256((cache / "source.png").read_bytes()).hexdigest(),
                       "render_version": "pdfjs-test", "render_rotation": 0, "render_scale": 2}
            evidence = json.loads(fixture.read_text())["available"]["evidence"]
            (cache / "evidence.json").write_text(json.dumps({"context": context, "evidence": evidence}))
            run.return_value.stdout = json.dumps({"directory": str(cache)})
            with self.assertRaisesRegex(ReferenceError, "review_tile_hash_mismatch"):
                capture_review_tiles(case["id"], requests, manifest_path=manifest, cache=cache)
            sent = json.loads(run.call_args.kwargs["input"])
            self.assertNotIn("reference", sent)
            self.assertEqual(sent["pageIndex"], 1)

    def test_score_reparses_captures_and_counts_parse_failures(self):
        png = page()
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            source = "a" * 64
            (cache / f"{source[:16]}-p0.png").write_bytes(png)
            square = [(100, 100), (300, 100), (300, 200), (100, 200)]
            (cache / f"{source[:16]}-p0-vectors.json").write_text(json.dumps({"segments": ring_segments(square)}))
            manifest = {"schema_version": "outline-evaluation-v1", "policy_status": "draft", "render": {}, "cases": [{
                "id": "synthetic", "document": "unused.pdf", "source_sha256": source, "page_index": 0,
                "split": "development", "tags": [], "roi_box": [0, 0, 1000, 1000], "boundary_policy": "inner_parapet",
                "status": "awaiting_review", "review": None,
                "reference": {"polygons": [[list(point) for point in square]], "method": "synthetic"}}]}
            manifest_path = cache / "manifest.json"
            manifest_path.write_text(json.dumps(manifest))
            from backend.app.outline_geometry import prepare_outline_crop

            crop = prepare_outline_crop(png, [0, 0, 1000, 1000]).crop
            outline = {"polygons": [{"points": [{"x": (x - crop["x"]) * 1000 / crop["width"],
                                                  "y": (y - crop["y"]) * 1000 / crop["height"]} for x, y in square]}],
                       "roi_too_tight": False}
            captures = cache / "captures" / "synthetic"
            captures.mkdir(parents=True)
            for name, text, json_mode in (("1", "\U0001f4ad\n" + json.dumps(outline), True),
                                          ("2", "The crop shows a roof.", False)):
                (captures / f"{name}.json").write_text(json.dumps({
                    "case_id": "synthetic", "captured_at": "2026-11-02T00:00:00", "json_mode": json_mode,
                    "crop": crop, "outcome": "rejected", "polygons": None, "error": None}))
                (captures / f"{name}.txt").write_text(text, encoding="utf-8")
            snapshot = cache / "baseline.json"
            variants = ["model", "production"]
            report = score(variants, manifest_path=manifest_path, cache=cache, baseline_path=snapshot)
            original_bytes = snapshot.read_bytes()
            score(variants, manifest_path=manifest_path, cache=cache, baseline_path=snapshot)
            self.assertEqual(snapshot.read_bytes(), original_bytes)
            baseline = json.loads(original_bytes)["cases"]["synthetic"]
            first, failed = baseline["variants"]["production"]
            self.assertEqual(first["components"][0]["ring"], baseline["reference_rings"][0])
            self.assertEqual(len(first["components"][0]["edges"]), 4)
            self.assertIn("warnings", first)
            self.assertEqual(first["scores"]["true_turns"]["2px"], 4)
            self.assertEqual(failed["components"], [])
            self.assertEqual(failed["scores"]["lost_turns"]["2px"], 4)
            self.assertNotIn(b"The crop shows a roof", original_bytes)
            json.dumps(report, allow_nan=False)
            self.assertIn("| synthetic | production | 2px | 4 | 0 | 4 |", markdown(report))

            # A valid model reply without polygons must count as a failure too.
            (captures / "2.txt").write_text('{"polygons": [], "roi_too_tight": false}')
            empty = score(["model"], manifest_path=manifest_path, cache=cache, tolerances=(3.,))
            self.assertEqual(empty["overall"]["model"]["failures"], 1)
            self.assertEqual(empty["overall"]["model"]["lost_turns_3px"], 4)
        case = report["cases"]["synthetic"]
        self.assertEqual(case["parsed_by_mode"], {"free": "0/1", "json": "1/1"})
        self.assertTrue(report["provisional"])
        for variant in ("model", "production"):
            self.assertEqual(case["variants"][variant]["n"], 2)
            self.assertEqual(case["variants"][variant]["failures"], 1)
            self.assertAlmostEqual(case["variants"][variant]["iou_success"], 1, places=3)
            for summary in (case["variants"][variant], report["overall"][variant]):
                self.assertEqual(summary["true_turns_2px"], 4)
                self.assertEqual(summary["false_turns_2px"], 0)
                self.assertEqual(summary["lost_turns_2px"], 4)
                self.assertEqual(summary["missing_area_px2_mean"], 10000)

    def test_review_sheets_render_offline_and_reject_unknown_cases(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            source = "b" * 64
            (cache / f"{source[:16]}-p0.png").write_bytes(page())
            manifest = {"schema_version": "outline-evaluation-v1", "policy_status": "draft", "render": {}, "cases": [{
                "id": "synthetic", "document": "unused.pdf", "source_sha256": source, "page_index": 0,
                "split": "development", "tags": [], "roi_box": [0, 0, 1000, 1000], "boundary_policy": "inner_parapet",
                "status": "awaiting_review", "review": None,
                "reference": {"polygons": [[[100, 100], [300, 100], [300, 200], [100, 200]]], "method": "synthetic"}}]}
            manifest_path = cache / "manifest.json"
            manifest_path.write_text(json.dumps(manifest))
            result = review_sheets(manifest_path=manifest_path, cache=cache)
            sheet = Path(result["sheets"]["synthetic"]["sheet"])
            self.assertEqual(sheet.parent, cache / "review")
            with Image.open(sheet) as image:
                self.assertGreater(image.width, 0)
            with self.assertRaises(ReferenceError):
                review_sheets(["missing"], manifest_path=manifest_path, cache=cache)
