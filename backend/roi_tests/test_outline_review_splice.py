"""Safety of draft paths composed against one frozen first-pass proposal."""
import unittest

from PIL import Image

from backend.app.outline_geometry import SourceRaster
from backend.app.outline_models import OutlineProposal
from backend.app.outline_review_models import ReviewStroke
from backend.app.outline_review_splice import Edit, validate_edits


BOX = (0, 0, 200, 200)
ROOF = ((20, 20), (120, 20), (120, 120), (20, 120))
TOP = (ROOF[0], (40, 20), (40, 15), (90, 15), (90, 20), ROOF[1])


def point(p):
    return dict(x=p[0], y=p[1])


def proposal(points=ROOF, name="roof", proposed=None):
    return OutlineProposal(
        id=name, points=list(map(point, points)), proposed_points=list(map(point, proposed or points)),
        edges=[dict(index=i, source="vector", support=1., ambiguous=False) for i in range(len(points))],
        warnings=[],
    )


def strokes(*paths):
    pairs = [pair for path in paths for pair in zip(path, path[1:])]
    return [ReviewStroke(id=f"s{i}", start=point(a), end=point(b), start_clipped=False, end_clipped=False)
            for i, (a, b) in enumerate(pairs)]


def ring(result):
    return tuple((p.x, p.y) for p in result.points)


class ReviewSpliceTests(unittest.TestCase):
    def test_wrapping_edit_removes_turns_in_either_winding(self):
        fitted = TOP + ROOF[2:]
        for reverse in (False, True):
            order = fitted[::-1] if reverse else fitted
            a, b = ROOF[1::-1] if reverse else ROOF[:2]
            start = order.index(a)
            # Place vertex zero inside the removed return.
            offset = (start + 2) % len(order)
            original = proposal(order[offset:] + order[:offset])
            saved = original.model_copy(deep=True)
            edit = Edit("roof", 6, 2, (a, b))
            result, = validate_edits([original], [edit], BOX, strokes(ROOF + ROOF[:1]))
            self.assertEqual(ring(result), (b, *ROOF[2:][::-1], a) if reverse else (b, *ROOF[2:], a))
            self.assertEqual(result.proposed_points, original.proposed_points)
            self.assertEqual(result.area_vs_fitted.removed_px2, 250)
            self.assertEqual(result.area_vs_fitted.added_px2, 0)
            self.assertEqual([edge.index for edge in result.edges], list(range(4)))
            self.assertEqual(original, saved)

    def test_add_turns_and_recheck_neighbours_preserving_distant_edge(self):
        original = proposal()
        original.edges[2].support = .79
        original.warnings.append("first_pass_note")
        # No fresh evidence for the left side, full coverage elsewhere.
        result, = validate_edits([original], [Edit("roof", 0, 0, TOP)], BOX, strokes(TOP, ROOF[1:]))
        self.assertEqual(ring(result), TOP + ROOF[2:])
        self.assertEqual(result.edges[6].support, .79)
        self.assertEqual(result.edges[7].source, "unsupported")
        self.assertTrue(result.edges[7].ambiguous)
        self.assertTrue(all(e.support == 1 for e in result.edges[:6]))
        self.assertIn("first_pass_note", result.warnings)
        self.assertIn("boundary_connections_unverified", result.warnings)
        self.assertEqual(result.area_vs_proposed.added_px2, 250)
        self.assertEqual(result.area_vs_proposed.removed_px2, 0)

    def test_subpixel_source_connectors_are_not_lost(self):
        path = tuple((x, 19.6 if y == 15 else y) for x, y in TOP)
        result, = validate_edits([proposal()], [Edit("roof", 0, 0, path)], BOX, strokes(path))
        self.assertEqual(ring(result), path + ROOF[2:])
        self.assertTrue(all(e.source == "vector" and e.support == 1 for e in result.edges[:5]))

    def test_nearly_complete_coverage_does_not_prove_a_new_corner(self):
        available = strokes(((20.5, 20), *ROOF[1:], ROOF[0]))
        original = proposal(TOP + ROOF[2:])
        with self.assertRaisesRegex(ValueError, "unsupported_review_edge"):
            validate_edits([original], [Edit("roof", 0, 4, ROOF[:2])], BOX, available)
        inferred = Edit("roof", 0, 4, ROOF[:2], (0,))
        result, = validate_edits([original], [inferred], BOX, available)
        self.assertEqual(result.edges[0].support, .995)
        self.assertTrue(result.edges[0].ambiguous)
        self.assertEqual(result.inferred_edges, [0])

    def test_missing_support_requires_explicit_inference_and_maps_new_indices(self):
        # Return and inferred edge share an anchor. The first replacement
        # changes the output index of the second, regardless of request order.
        next_path = (ROOF[1], (122, 80), ROOF[2])
        first = Edit("roof", 0, 0, TOP)
        available = strokes(TOP, next_path[:2], ROOF[2:] + ROOF[:1])
        with self.assertRaisesRegex(ValueError, "unsupported_review_edge"):
            validate_edits([proposal()], [first, Edit("roof", 1, 1, next_path)], BOX, available)
        second = Edit("roof", 1, 1, next_path, (1,))
        result, = validate_edits([proposal()], [second, first], BOX, available)
        self.assertEqual([result], validate_edits([proposal()], [first, second], BOX, available))
        self.assertEqual(result.inferred_edges, [6])
        self.assertEqual(result.edges[6].source, "unsupported")
        self.assertTrue(result.edges[6].ambiguous)
        self.assertIn("inferred_boundary_segments", result.warnings)

    def test_raster_recheck_uses_page_origin_and_does_not_bridge_gaps(self):
        fitted = TOP + ROOF[2:]
        edit = Edit("roof", 0, 4, ROOF[:2])
        with Image.new("L", (130, 130), 255) as image:
            image.paste(0, (10, 10, 111, 111))
            image.paste(255, (11, 11, 110, 110))
            source = SourceRaster(image, (10, 10), (200, 200))
            result, = validate_edits([proposal(fitted)], [edit], BOX, [], source)
            self.assertEqual(result.edges[0].source, "raster")
            self.assertFalse(result.edges[0].ambiguous)
            image.paste(255, (55, 10, 66, 11))
            with self.assertRaisesRegex(ValueError, "unsupported_review_edge"):
                validate_edits([proposal(fitted)], [edit], BOX, [], source)

    def test_conflicts_and_out_of_range_references_fail_closed(self):
        first = Edit("roof", 0, 0, TOP)
        for other, code in (
            (first, "overlapping_review_edits"),
            (Edit("roof", 3, 0, (ROOF[3], ROOF[1])), "overlapping_review_edits"),
            (Edit("roof", 1, 1, ((119, 20), ROOF[2])), "review_anchor_mismatch"),
            (Edit("roof", 1, 1, (ROOF[1], (120, 119))), "review_anchor_mismatch"),
            (Edit("roof", 3, 2, (ROOF[3], ROOF[3])), "invalid_review_span"),
            (Edit("roof", 1, 4, ROOF[1:3]), "invalid_review_span"),
            (Edit("roof", 1, 1, ROOF[1:3], (1,)), "invalid_inferred_edge"),
            (Edit("other", 1, 1, ROOF[1:3]), "unknown_review_component"),
        ):
            with self.subTest(other=other), self.assertRaisesRegex(ValueError, code):
                validate_edits([proposal()], [first, other], BOX, [])

    def test_geometry_is_checked_before_evidence_and_never_cleaned(self):
        for middle, code in (
            (((float("nan"), 15),), "invalid_review_ring"),
            (((30, 20), (30, 20)), "invalid_review_ring"),
            (((110, 25), (40, 25), (100, 17)), "invalid_review_ring"),
            (((30, -1),), "review_outside_roi"),
            (tuple((21 + i * .5, 20) for i in range(125)), "review_point_limit"),
            (((30, 20), (30, 12), (32, 12), (32, 20)), "review_displacement_limit"),
        ):
            edit = Edit("roof", 0, 0, (ROOF[0], *middle, ROOF[1]))
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, code):
                validate_edits([proposal()], [edit], BOX, [])
        reversed_ring = Edit("roof", 0, 2, (ROOF[0], (10, 20), (10, 120), ROOF[3]))
        with self.assertRaisesRegex(ValueError, "review_winding_changed"):
            validate_edits([proposal()], [reversed_ring], BOX, [])

    def test_area_and_displacement_are_shared_with_first_pass(self):
        cleaned = ((20, 22), (120, 22), *ROOF[2:])
        with self.assertRaisesRegex(ValueError, "review_area_limit"):
            validate_edits([proposal(proposed=cleaned)], [Edit("roof", 0, 0, TOP)], BOX, strokes(TOP))
        small = tuple((x, 18 if y == 15 else y) for x, y in TOP)
        result, = validate_edits([proposal(proposed=cleaned)], [Edit("roof", 0, 0, small)], BOX, strokes(small))
        self.assertEqual(result.area_vs_proposed.added_px2, 300)
        self.assertEqual(result.area_vs_fitted.added_px2, 100)

    def test_combined_scope_cannot_hide_behind_net_area(self):
        bottom = (ROOF[2], (90, 120), (90, 115), (40, 115), (40, 120), ROOF[3])
        edits = [Edit("roof", 0, 0, TOP), Edit("roof", 2, 2, bottom)]
        available = strokes(TOP, bottom)
        for edit in edits:
            validate_edits([proposal()], [edit], BOX, available)
        with self.assertRaisesRegex(ValueError, "review_symmetric_difference_limit"):
            validate_edits([proposal()], edits, BOX, available)

    def test_combined_edits_cannot_touch_neighbouring_roofs(self):
        right = tuple((x + 106, y) for x, y in ROOF)
        first = (ROOF[1], (120, 50), (123, 50), (123, 90), (120, 90), ROOF[2])
        second = (right[3], (126, 90), (123, 90), (123, 50), (126, 50), right[0])
        edits = [Edit("roof", 1, 1, first), Edit("right", 3, 3, second)]
        originals = [proposal(), proposal(right, "right")]
        available = strokes(first, second)
        for edit in edits:
            validate_edits(originals, [edit], (0, 0, 300, 300), available)
        with self.assertRaisesRegex(ValueError, "review_component_conflict"):
            validate_edits(originals, edits, (0, 0, 300, 300), available)

    def test_nested_duplicate_and_excess_components_rejected(self):
        inside = proposal(((40, 40), (70, 50), (70, 60)), "inner")
        with self.assertRaisesRegex(ValueError, "review_component_conflict"):
            validate_edits([proposal(), inside], [], BOX, [])
        for components in ([], [proposal(), proposal()], [proposal(name=f"id{i}") for i in range(9)]):
            with self.assertRaisesRegex(ValueError, "invalid_review_components"):
                validate_edits(components, [], BOX, [])
