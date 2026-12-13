from itertools import pairwise
from math import cos, radians, sin
import unittest
from unittest.mock import patch

from backend.app import outline_review_graph as graph
from backend.app.outline_review_models import ReviewStroke


def stroke(name, a, b, start_clipped=False, end_clipped=False):
    return ReviewStroke(id=name, start=dict(x=a[0], y=a[1]), end=dict(x=b[0], y=b[1]),
                        start_clipped=start_clipped, end_clipped=end_clipped)


def strokes(path):
    return [stroke(f"s{i}", a, b) for i, (a, b) in enumerate(pairwise(path))]


class EditorSnapTests(unittest.TestCase):
    """Same numeric examples as PDF vector snapping in src/utils/polylineRedraw.test.ts."""

    def test_prioritizes_a_real_endpoint_over_a_closer_projection(self):
        line = stroke("a", (10.25, 20.5), (110.25, 20.5))
        targets = graph.build_graph([line], ((12, 20.75), (12, 24)), 3).targets
        self.assertEqual([t.kind for t in targets], ["endpoint", "projection"])
        self.assertEqual(targets[0].point, (10.25, 20.5))
        self.assertLess(targets[1].gap_px, targets[0].gap_px)

    def test_finite_crossing_and_repeated_reversed_stroke_provenance(self):
        a, b = (10, 50), (90, 50)
        repeated = [stroke(str(i), a, b) if i % 2 else stroke(str(i), b, a) for i in range(2500)]
        vertical = stroke("vertical", (50, 10), (50, 90))
        local = graph.build_graph([*repeated, vertical], ((51, 51), (51, 55)), 3)
        self.assertFalse(local.truncated)
        target = local.targets[0]
        self.assertEqual((target.kind, target.point), ("finite_crossing", (50, 50)))
        self.assertEqual(set(target.stroke_ids), {s.id for s in [*repeated, vertical]})
        beyond = stroke("beyond", (100, 10), (100, 90))
        targets = graph.build_graph([repeated[0], beyond], ((100, 50), (103, 50)), 3).targets
        self.assertEqual({t.kind for t in targets}, {"projection"})

    def test_rotated_projection_and_distant_line(self):
        diagonal = stroke("a", (10.5, 10.5), (110.5, 110.5))
        targets = graph.build_graph([diagonal], ((50.25, 51.75), (46, 56)), 3).targets
        self.assertEqual(targets[0].kind, "projection")
        self.assertAlmostEqual(targets[0].point[0], 51.)
        self.assertAlmostEqual(targets[0].point[1], 51.)
        self.assertEqual(graph.build_graph([diagonal], ((150, 150), (152, 152)), 3).targets, ())


class ReviewGraphTests(unittest.TestCase):
    def test_query_preserves_source_direction_and_endpoints_across_tiles(self):
        long = stroke("long", (110, 40), (10, 40), start_clipped=True)
        short = stroke("short", (40, 40), (40, 40.05))
        diagonal = stroke("other", (10, 10), (90, 90))
        index = graph.StrokeIndex([long, diagonal, short])
        self.assertEqual(index.query((24, 35, 40, 42)), [long, diagonal, short])
        self.assertEqual(index.query((55, 36, 75, 45)), [long])
        self.assertEqual(graph.StrokeIndex([]).query((5, 5, 10, 10)), [])

    def test_t_junction_and_partial_overlap_are_split_with_shared_provenance(self):
        local = graph.build_graph([
            stroke("a", (0, 50), (65, 50)), stroke("b", (100, 50), (40, 50)),
            stroke("t", (50, 50), (50, 70))
        ], ((20, 50), (50, 50), (50, 70)), 20)
        shared = [t for t in local.targets if t.point == (50, 50)]
        self.assertEqual([t.kind for t in shared], ["endpoint", "finite_crossing"])
        self.assertTrue(all(t.stroke_ids == ("a", "b", "t") for t in shared))
        self.assertEqual(local.paths(), (((20, 50), (50, 50), (50, 70)),))
        self.assertTrue(local.supports_path(local.paths()[0]))

    def test_extension_and_clipped_end_observations_are_never_graph_junctions(self):
        path = ((10, 50), (50, 50), (50, 90))
        vertical = stroke("v", (50, 10), (50, 90))
        for end, clipped in ((49.75, False), (49.75, True), (50., True)):
            with self.subTest(end=end, clipped=clipped):
                source = [stroke("h", (10, 50), (end, 50), end_clipped=clipped), vertical]
                local = graph.build_graph(source, path, 5)
                self.assertEqual(local.paths(), ())
                self.assertFalse(local.supports_path(path))
                self.assertFalse(any(t.kind == "finite_crossing" for t in local.targets))
                target = next(t for t in local.targets if t.kind == "endpoint" and t.point == (end, 50))
                self.assertEqual(target.clipped, clipped)
                if end < 50:
                    extension = next(t for t in local.targets if t.kind == "extension")
                    self.assertEqual((extension.point, extension.clipped), ((50, 50), clipped))
                    self.assertAlmostEqual(extension.gap_px, .25)

    def test_genuine_and_alternate_paths_preserve_short_connectors_under_rotation_and_reversal(self):
        for degrees in (0, 31, 90, 147):
            c, s = cos(radians(degrees)), sin(radians(degrees))
            step = tuple((600 + c*x - s*y, 600 + s*x + c*y)
                         for x, y in [(0, 0), (60, 0), (60, .2), (100, .2), (100, 0), (180, 0)])
            source = strokes(step) + [stroke("long", step[0], step[-1])]
            for path in (step, step[::-1]):
                with self.subTest(degrees=degrees, reverse=path != step):
                    local = graph.build_graph(source, path, 5)
                    direct = path[0], path[-1]
                    self.assertEqual(set(local.paths()), {path, direct})
                    self.assertTrue(local.supports_path(path))
                    self.assertTrue(local.supports_path(direct))
                    self.assertFalse(local.supports_path(path[::-1]))
                    self.assertFalse(local.supports_path((path[0], path[2], path[-1])))
                    self.assertFalse(local.supports_path((path[0], path[4], path[1], path[-1])))
                    midpoint = tuple((x + y) / 2 for x, y in zip(*direct))
                    self.assertFalse(local.supports_path((path[0], midpoint, path[-1])))
                    self.assertEqual(local.targets, graph.build_graph(source[::-1], path, 5).targets)

    def test_parallel_face_requires_finite_connectors_to_both_anchors(self):
        path = ((10, 10), (90, 10))
        other = stroke("other", (10, 12), (90, 12))
        local = graph.build_graph([other], path, 4)
        self.assertIn("parallel_face", {t.kind for t in local.targets})
        self.assertEqual(local.paths(), ())
        via = (path[0], (10, 12), (90, 12), path[-1])
        self.assertEqual(graph.build_graph(strokes(via), path, 4).paths(), (via,))
        self.assertEqual(graph.build_graph(strokes(via), path, 1).paths(), ())

    def test_unsupported_shortcut_across_a_concave_corridor_is_excluded(self):
        path = ((10, 10), (10, 90), (90, 90), (90, 10))
        shortcut = stroke("across", path[0], path[-1])
        local = graph.build_graph(strokes(path) + [shortcut], path, 5)
        self.assertFalse(local.supports_path((path[0], path[-1])))
        self.assertEqual(local.paths(), (path,))

    def test_work_limits_are_reported(self):
        path = ((10, 10), (90, 10))
        network = strokes(path) + [stroke(f"v{x}", (x, 5), (x, 15)) for x in range(15, 80, 3)]
        self.assertFalse(graph.build_graph(network, path, 5).truncated)
        for name in ("MAX_PAIRS", "MAX_INTERSECTIONS", "MAX_EXPANSIONS", "MAX_TARGETS", "MAX_STROKES"):
            with self.subTest(name=name), patch.object(graph, name, 2):
                self.assertTrue(graph.build_graph(network, path, 5).truncated)

    def test_invalid_corridors_do_not_produce_geometry(self):
        for path, radius in (((), 1), (((0, 0), (0, 0)), 2), (((0, 0), (1, 1)), -1)):
            with self.assertRaisesRegex(ValueError, "invalid_review_corridor"):
                graph.build_graph([], path, radius)
