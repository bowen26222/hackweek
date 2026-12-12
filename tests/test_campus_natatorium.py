"""Scoped geometric checks for the reference-led HUST natatorium."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import sys
import unittest

import numpy as np
from shapely import affinity
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from campus_natatorium import _BASE, _BAYS, _frame, build_natatorium  # noqa: E402


OWNER = "way/1007360991 游泳馆"
FOOTPRINT = Polygon([
    (-1512.041625546225, 687.7906200000838),
    (-1447.472329965994, 695.137740000122),
    (-1455.6621678418624, 767.1395159999431),
    (-1520.2410533969814, 759.7923960003004),
])


class _Builder:
    def __init__(self):
        self.data = defaultdict(list)

    def triangle(self, owner, material, a, b, c):
        self.data[owner, material].append((a, b, c))

    def finish(self):
        return {key: np.asarray(value, dtype=np.float32).reshape((-1, 3, 3))
                for key, value in self.data.items()}


def _build(geometry=FOOTPRINT):
    builder = _Builder()
    build_natatorium(builder, OWNER, geometry, None)
    return builder.finish()


class CampusNatatoriumGeometryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.batches = _build()

    def test_exact_mapped_perimeter_seats_at_common_relative_base(self):
        glass = self.batches[OWNER, "glass"]
        low = np.isclose(glass[:, :, 1], _BASE, atol=1e-5)
        edges = []
        for face, mask in zip(glass, low):
            points = face[mask]
            if len(points) == 2:
                edges.append(LineString(points[:, (0, 2)]))
        base_edges = unary_union(edges)
        coords = list(FOOTPRINT.exterior.coords)
        for first, second in zip(coords, coords[1:]):
            edge = LineString((first, second))
            self.assertLess(edge.difference(base_edges.buffer(0.002)).length, 0.005)
        self.assertGreaterEqual(float(glass[:, :, 1].max()), 23.0)

    def test_nine_real_roof_crests_skylights_and_crown_ink_replace_flat_box(self):
        roof = self.batches[OWNER, "pool-pvc"]
        self.assertAlmostEqual(float(roof[:, :, 1].max()), 24.0, places=3)
        self.assertGreater(float(np.ptp(roof[:, :, 1])), 6.0)
        self.assertGreater(roof[:, :, 1].min(), self.batches[OWNER, "roof"][:, :, 1].min() + 15.)
        frame = _frame(FOOTPRINT)
        bay = frame.length / _BAYS
        for index in range(_BAYS):
            u = -frame.length * 0.5 + (index + 0.5) * bay
            crest = np.asarray(frame.point(u, 0.0, 0.0))
            distance = np.hypot(roof[:, :, 0] - crest[0], roof[:, :, 2] - crest[2])
            self.assertTrue(np.any((distance < 0.025) & (roof[:, :, 1] > 23.98)), index)
        outline = self.batches[OWNER, "outline-building"]
        self.assertLess(float(outline[:, :, 1].min()), 18.0)
        self.assertGreater(float(outline[:, :, 1].max()), 23.9)
        self.assertGreater(float(np.ptp(outline[:, :, 1])), 5.0)
        self.assertGreater(float(self.batches[OWNER, "glass"][:, :, 1].max()), 23.5)
        self.assertIn((OWNER, "roofunit"), self.batches)

    def test_landmark_detail_stays_owned_finite_and_uses_registered_palette(self):
        allowed = {"glass", "roof", "pool-pvc", "detail", "metal", "marquee", "roofunit",
                   "signblue", "clayroof", "outline-building"}
        self.assertEqual({owner for owner, _ in self.batches}, {OWNER})
        self.assertLessEqual({material for _, material in self.batches}, allowed)
        for key, faces in self.batches.items():
            self.assertEqual(faces.dtype, np.float32, key)
            self.assertEqual(faces.shape[1:], (3, 3), key)
            self.assertTrue(np.isfinite(faces).all(), key)
            self.assertGreater(len(faces), 0, key)
        # South-end Chinese sign, tan louver bays and entrance details are real mesh.
        self.assertGreater(len(self.batches[OWNER, "clayroof"]), 40)
        self.assertGreaterEqual(len(self.batches[OWNER, "marquee"]), 36)
        self.assertIn((OWNER, "signblue"), self.batches)

    def test_translation_preserves_orientation_and_does_not_sample_terrain(self):
        shifted = _build(affinity.translate(FOOTPRINT, xoff=17.0, yoff=-23.0))
        self.assertEqual(set(shifted), set(self.batches))
        for key, faces in self.batches.items():
            moved = shifted[key]
            self.assertEqual(moved.shape, faces.shape, key)
            np.testing.assert_allclose(np.sort(moved[:, :, 1], axis=1),
                                       np.sort(faces[:, :, 1], axis=1), atol=2e-5)
            np.testing.assert_allclose(moved[:, :, 0].min(), faces[:, :, 0].min() + 17.0, atol=2e-5)
            np.testing.assert_allclose(moved[:, :, 0].max(), faces[:, :, 0].max() + 17.0, atol=2e-5)
            np.testing.assert_allclose(moved[:, :, 2].min(), faces[:, :, 2].min() - 23.0, atol=2e-5)
            np.testing.assert_allclose(moved[:, :, 2].max(), faces[:, :, 2].max() - 23.0, atol=2e-5)
            np.testing.assert_allclose(moved[:, :, 0].mean(), faces[:, :, 0].mean() + 17.0, atol=0.01)
            np.testing.assert_allclose(moved[:, :, 2].mean(), faces[:, :, 2].mean() - 23.0, atol=0.01)


if __name__ == "__main__":
    unittest.main()
