"""Offline diagnosis must not turn hindsight matches into offered corrections."""
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from PIL import Image

from backend.app.outline_geometry import SourceRaster
from backend.app.outline_models import OutlineProposal
from backend.app.outline_review_graph import StrokeIndex
from backend.app.outline_review_models import ReviewStroke
from backend.roi_reference import outline_review_failures as failures
from backend.roi_reference.contracts import ReferenceError
from backend.roi_reference.outline_review_stretches import Stretch


STEPPED = ((10, 10), (90, 10), (90, 15), (95, 15), (95, 80), (90, 80), (90, 90), (10, 90))
WALL = ((10, 10), (95, 10), (95, 90), (10, 90))


def stroke_index(path):
    return StrokeIndex([ReviewStroke(id=f"ink_{i}", start=dict(x=a[0], y=a[1]), end=dict(x=b[0], y=b[1]),
                                     start_clipped=False, end_clipped=False)
                        for i, (a, b) in enumerate(pairwise(path))])


def label(tolerance=2):
    target = [list(p) for p in WALL]
    return Stretch(case_id="case", stretch_id="side", source_sha256="a"*64, reviewer="tester",
                   face="inner_parapet", classification="correction_required", status="confirmed",
                   tolerance_px=tolerance, association_px=16, scope=target, acceptable=[target])


class FailureTests(unittest.TestCase):
    def setUp(self):
        points = [dict(x=x, y=y) for x, y in STEPPED]
        self.proposal = OutlineProposal(id="roof", points=points, proposed_points=points,
                                       edges=[dict(index=i, source="vector", support=1., ambiguous=False)
                                              for i in range(len(points))], warnings=[])
        self.base = SimpleNamespace(proposals=[self.proposal])

    def test_projection_matches_after_scoring_but_is_unsupported_and_never_offered(self):
        before = self.proposal.model_copy(deep=True)
        image = Image.new("L", (120, 120), 255)
        source = SourceRaster(image, (0, 0), image.size)
        indices = list(range(len(STEPPED)))
        observation = dict(view_id="view", section_indices=indices, audit_reasons=["short_return"])
        diagnostic = failures._probe(observation, STEPPED, stroke_index(STEPPED), self.proposal,
                                     (0, 0, 120, 120), source, "inner_parapet")
        projection, = diagnostic["projections"]
        self.assertEqual(projection["ring"], list(WALL))
        self.assertIsNone(projection["geometry_rejection"])
        self.assertEqual(projection["boundary_rejection"], "unsupported_join")
        self.assertEqual([(t["edge"], t["support"]) for t in projection["transitions"]],
                         [(1, "drawn"), (2, "drawn"), (4, "drawn"), (5, "drawn")])
        self.assertEqual([e["missing_px"] for e in projection["edges"]], [5, 15, 5])
        view = dict(indices=indices, blocker="unsupported_gap", alternatives=[], wider_spans=[], **diagnostic)
        row = dict(views=[view])
        failures._compare(row, self.base, 2, dict(rings=[WALL]), [label()])
        self.assertEqual(row["problems"], ["side"])
        self.assertEqual(projection["matches_missing"], ["side"])
        self.assertFalse(view["alternatives"])
        self.assertEqual(self.proposal, before)
        self.assertEqual(list(failures._joined_faces(STEPPED[::-1])), [(3, WALL[::-1])])
        self.assertFalse(list(failures._joined_faces(WALL)))

    def test_locked_points_and_reference_geometry_are_checked_independently_of_tolerance(self):
        row = dict(views=[dict(indices=list(range(8)), blocker="unstable_anchors",
                               alternatives=[], projections=[], wider_spans=[])])
        failures._compare(row, self.base, 2, dict(rings=[WALL]), [label()])
        self.assertEqual(row["fixed_misses"], {"side": [2, 5]})
        wrong = label(5)
        wrong.acceptable[0][1][0] -= 1
        with self.assertRaisesRegex(ReferenceError, "diagnostic_label_reference_mismatch"):
            failures._compare(row, self.base, 2, dict(rings=[WALL]), [wrong])

    def test_spans_require_reliable_outside_edges_and_cannot_close_the_ring(self):
        self.assertEqual(list(failures._wider_spans([0, 1, 2], [True]*5)), [[4, 0, 1, 2], [0, 1, 2, 3]])
        self.assertEqual(list(failures._wider_spans([0, 1, 2], [False]*5)), [])
        self.assertEqual(list(failures._wider_spans([2, 3, 0, 1], [True]*4)), [])
        graph = SimpleNamespace(_adjacent={0: {1}, 1: {0}, 2: {3}, 3: {2}})
        self.assertEqual(failures._component(graph, 0), {0, 1})

    def test_movement_is_spent_from_cleaned_proposal_including_first_fit(self):
        cleaned = [(x-2 if x >= 90 else x, y) for x, y in STEPPED]
        movement = failures._displacement(WALL, cleaned, 2)
        self.assertEqual((movement["max_px"], movement["limit_px"]), (7., 6.))
        self.assertEqual(failures._geometry_rejection(list(WALL), list(STEPPED), cleaned, (0, 0, 120, 120)),
                         "review_displacement_limit")

    def test_mismatched_initial_evidence_fails_before_graph_analysis(self):
        pair = dict(pair_id="case", arms={"A": {}, "B": {}, "T": {}}, initial_evidence_sha256="a"*64,
                    initial_evidence_by_arm={"B": "a"*64, "T": "b"*64})
        with self.assertRaisesRegex(ReferenceError, "unequal_initial_diagnostics"):
            failures._trace(Path(), pair, None, None, None, {})

    def test_zoom_checks_only_visible_missing_intervals_with_tile_transform(self):
        tile = SimpleNamespace(source_to_tile=(2, 0, 0, 2, -10, -10), width=60, height=60)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.png"
            gray = Image.new("L", (60, 60), 255)
            gray.paste(0, (10, 10, 31, 11))
            gray.save(path)
            gaps = [((10, 10), (20, 10)), ((10, 20), (20, 20)), ((10, 10), (40, 10))]
            results = failures._zoom_support([dict(leg=3, edges=[dict(gaps=gaps)])], tile, path)
        self.assertEqual([z["contrast"] for z in results], [1., 0.])

    def test_rejects_live_heldout_nonisolated_and_draft_before_reading_drawings(self):
        protocol = dict(mode="scripted", checkpoint="evidence", isolate=True, cases=[dict(split="development")])
        for change in (dict(mode="live"), dict(cases=[dict(split="heldout")]), dict(isolate=False),
                       dict(checkpoint="routes")):
            with self.assertRaisesRegex(ReferenceError, "diagnostic_requires_isolated_development_replay"):
                failures.diagnose(None, protocol | change, [], {}, {})
        draft = label().model_dump() | dict(status="draft")
        with self.assertRaisesRegex(ReferenceError, "diagnostic_requires_confirmed_labels"):
            failures.diagnose(None, protocol, [], {"case": {}},
                              dict(schema_version="outline-review-stretches-1", stretches=[draft]))
