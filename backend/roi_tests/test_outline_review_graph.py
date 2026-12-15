from itertools import pairwise
from math import cos, radians, sin
import unittest
from unittest.mock import patch

from backend.app import outline_review_graph as graph
from backend.app.outline_review_geometry import Section, follows_faces, inferred_routes, path_kind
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
        complete = graph.build_graph(network, path, 5)
        self.assertFalse(complete.truncated)
        self.assertEqual(complete.limits, ())
        self.assertEqual(complete.stats["connected_anchors"], 2)
        self.assertEqual(complete.stats["finite_intersections"], len(network) - 1)
        self.assertEqual(complete.stats["raw_paths"], 1)
        self.assertGreater(complete.stats["expansions"], 2)
        for counter in ("pairs", "intersections", "expansions", "targets", "strokes"):
            with self.subTest(counter=counter), patch.object(graph, "MAX_" + counter.upper(), 2):
                limited = graph.build_graph(network, path, 5)
                self.assertTrue(limited.truncated)
                self.assertIn("graph_" + counter, limited.limits)
                if counter in ("pairs", "intersections", "expansions"):
                    self.assertEqual(limited.stats[counter], 2)
        detour = (path[0], (10, 12), (90, 12), path[-1])
        with patch.object(graph, "MAX_ROUTES", 1):
            limited = graph.build_graph(strokes((*path, *detour[::-1][1:])), path, 5)
            self.assertEqual(limited.stats["raw_paths"], 1)
            self.assertEqual(limited.limits, ("graph_routes",))

    def test_graph_counts_explain_cropping_and_disconnected_anchors(self):
        path = ((10, 10), (90, 10))
        local = graph.build_graph([stroke("a", (10, 10), (50, 10), end_clipped=True),
                                   stroke("b", (90, 10), (60, 10)),
                                   stroke("c", (60, 10), (90, 10)),
                                   stroke("d", (60, 50), (90, 50))], path, 5)
        self.assertEqual(local.limits, ())
        for key, count in dict(strokes_received=4, distinct_strokes=3, corridor_strokes=2,
                               retained_strokes=2, clipped_ends=1, connected_anchors=1, raw_paths=0).items():
            self.assertEqual(local.stats[key], count)

    def test_invalid_corridors_do_not_produce_geometry(self):
        for path, radius in (((), 1), (((0, 0), (0, 0)), 2), (((0, 0), (1, 1)), -1)):
            with self.assertRaisesRegex(ValueError, "invalid_review_corridor"):
                graph.build_graph([], path, radius)

    def test_crossing_alone_cannot_supply_a_corner_or_preview_chain(self):
        path = ((10, 20), (90, 20), (90, 80))
        horizontal = stroke("h", (10, 20), (100, 20))
        through = stroke("v", (90, 10), (90, 80))
        unrelated = stroke("x", (90, 20), (92, 22))
        for source in ([horizontal, through], [horizontal, through, unrelated]):
            local = graph.build_graph(source, path, 12)
            self.assertFalse(local.supports_path(path))
            self.assertNotIn(path, local.paths())
            self.assertGreater(local.stats["through_turns_rejected"], 0)
        t = stroke("t", (90, 20), (90, 80))
        local = graph.build_graph([horizontal, t], path, 12)
        self.assertTrue(local.supports_path(path))
        self.assertIn(path, local.paths())

    def test_dense_hatch_does_not_bury_a_genuine_step_or_spend_the_pair_cap(self):
        path = ((10, 100), (210, 100))
        step = (path[0], (45, 100), (45, 102), (161, 102), (161, 100), path[-1])
        hatch = [stroke(f"h{i}", (i/4, 90), (i/4+20, 110)) for i in range(800)]
        base = strokes(step) + [stroke("straight", *path)]
        for order in (path, path[::-1]):
            source = [*hatch, *base] if order == path else [*base, *hatch]
            local = graph.build_graph(source, order, 6)
            self.assertFalse(local.truncated)
            self.assertEqual(set(local.paths()), {order, step if order == path else step[::-1]})
            self.assertLess(local.stats["pairs"], 20)
            self.assertGreater(local.stats["off_axis_strokes"], 700)
            self.assertGreater(local.stats["faces"], 1)
            self.assertEqual(local.stats["raw_paths"], 2)

    def test_limited_route_search_reserves_separate_first_turns(self):
        path = ((100, 100), (300, 100))
        alternatives = [(path[0], (100, y), (300, y), path[-1]) for y in (102, 104, 106, 108)]
        network = [stroke("base", *path), *[s for via in alternatives for s in strokes(via)]]
        for order in (path, path[::-1]):
            with patch.object(graph, "MAX_ROUTES", 3):
                local = graph.build_graph(network, order, 10)
                self.assertEqual(local.limits, ("graph_routes",))
                self.assertEqual(len(local.paths()), 3)
                self.assertIn(order, local.paths())
                self.assertEqual(len({p[1] for p in local.paths()}), 3)
                self.assertLessEqual(local.stats["expansions"], graph.MAX_EXPANSIONS)

    def test_route_types_preserve_turns_and_distinguish_turning_from_changing_face(self):
        direct = ((0, 0), (100, 0))
        step = (direct[0], (20, 0), (20, 5), (80, 5), (80, 0), direct[-1])
        side = ((0, 10), *direct, (100, 10))
        shifted = (side[0], (0, 2), (100, 2), side[-1])
        moved_corner = ((0, 0), (100, 0), (100, 100))
        self.assertEqual(path_kind(step, step), "original")
        self.assertEqual(path_kind(step, direct), "continuous_side")
        self.assertEqual(path_kind(direct, step), "real_return")
        self.assertEqual(path_kind(side, shifted), "parallel_face")
        self.assertEqual(path_kind((direct[0], (98, 1), (100, 100)), moved_corner), "joined_corner")
        self.assertEqual(path_kind(step, direct, (0,)), "inferred_join")
        self.assertFalse(follows_faces(direct, step, {step[1]}, 10))
        self.assertTrue(follows_faces(direct, step, set(step), 10))


class InferredRouteTests(unittest.TestCase):
    def infer(self, path, ink, witnesses=(), radius=5):
        local = graph.build_graph(ink, path, 8)
        section = Section("s", "roof", "issue", tuple(range(len(path))), (0,), path,
                          ("a", "b"), (), 0., ())
        rejected = []
        routes = list(inferred_routes(section, graph.StrokeIndex(ink), witnesses, local.targets,
                                      radius, None, rejected=rejected))
        return routes, rejected

    def test_interrupted_corner_needs_both_unclipped_arms_and_two_independent_witnesses(self):
        path = ((10, 10), (99, 11), (100, 100))
        ink = [stroke("top", path[0], (98, 10)), stroke("side", (100, 13), path[-1])]
        witnesses = [stroke("a", (4, 10), (9, 10)), stroke("b", (100, 101), (100, 105))]
        expected = ((path[0], (100, 10), path[-1]), (0, 1))
        self.assertEqual(self.infer(path, ink, witnesses)[0], [expected])
        for evidence in [[], witnesses[:1], witnesses[1:]]:
            options, reasons = self.infer(path, ink, evidence)
            self.assertFalse(options)
            self.assertIn("unsupported_extension", reasons)
        ink[0].start_clipped = True
        self.assertFalse(self.infer(path, ink, witnesses)[0])

    def test_fragmented_parallel_face_requires_verified_gap_and_both_joins(self):
        path = ((10, 20), (10, 10), (100, 10), (100, 20))
        face = ((10, 20), (10, 12), (100, 12), (100, 20))
        ink = strokes(path) + [stroke("l", face[1], (34, 12)), stroke("r", (36, 12), face[2])]
        witness = stroke("w", (5, 12), (9, 12))
        self.assertEqual(self.infer(path, ink, [witness])[0], [(face, (1,))])
        options, errors = self.infer(path, ink)
        self.assertFalse(options)
        self.assertIn("unsupported_gap", errors)
        self.assertFalse(self.infer(path, ink[1:], [witness])[0])
        ink[-1].start.x = 80
        self.assertFalse(self.infer(path, ink, [witness])[0])
