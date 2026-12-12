"""Geometric and evidence acceptance tests for the public campus gates."""

from __future__ import annotations

import gzip
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET

import numpy as np
from shapely.geometry import Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import campus_gates
from campus_gates import build_gates
from campus_site import project


class _Terrain:
    def height(self, x, z):
        xa, za = np.broadcast_arrays(np.asarray(x, dtype=float), np.asarray(z, dtype=float))
        result = 12.0 + 0.012 * xa - 0.008 * za
        return float(result) if result.ndim == 0 else result


class _FlatTerrain:
    def height(self, x, z):
        xa, za = np.broadcast_arrays(np.asarray(x, dtype=float), np.asarray(z, dtype=float))
        result = np.zeros_like(xa + za)
        return float(result) if result.ndim == 0 else result


_EXPECTED = {
    "gate/south-main": "南大门（南一门）",
    "node/1179083164": "南二门",
    "node/1179083162": "南三门",
    "node/1179089188": "南四门",
    "node/9311585510": "南五门",
    "node/1260855436": "西小门（紫菘门）",
    "node/4721466155": "东大门",
    "node/1124474724": "东小门（生活区门）",
    "node/1203937281": "东九门",
    "node/1203937286": "东校区西南出入口",
    "way/1009118314": "东北门",
    "node/9333584349": "湖溪门",
}


class CampusGateGeometryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1] / "product" / "hust-campus-source.osm.gz"
        with gzip.open(source, "rb") as stream:
            cls.root = ET.parse(stream).getroot()
        cls.nodes = {
            int(element.get("id", "0")): (float(element.get("lon")), float(element.get("lat")))
            for element in cls.root.findall("node")
        }
        cls.terrain = _FlatTerrain()
        cls.batches, cls.features = build_gates(cls.root, cls.nodes, cls.terrain)
        cls.ways = {int(way.get("id", "0")): way for way in cls.root.findall("way")}

    def _frame(self, owner):
        spec = next(spec for spec in campus_gates._GATES if spec.owner == owner)
        return campus_gates._frame(spec, self.nodes, self.ways, self.terrain)

    def _local_faces(self, owner):
        frame = self._frame(owner)
        lx, lz = frame.lateral
        for (batch_owner, material), faces in self.batches.items():
            if batch_owner != owner:
                continue
            for face in faces:
                delta = face[:, [0, 2]] - np.array([frame.x, frame.z])
                uv = np.column_stack((
                    delta[:, 0] * lx + delta[:, 1] * lz,
                    delta[:, 0] * frame.tx + delta[:, 1] * frame.tz,
                ))
                yield material, face, uv

    def test_recovers_only_evidenced_public_gate_set(self):
        self.assertEqual(set(self.features), set(_EXPECTED))
        self.assertEqual({owner for owner, _ in self.batches}, set(_EXPECTED))
        for owner, expected_name in _EXPECTED.items():
            feature = self.features[owner]
            self.assertEqual(feature["id"], owner)
            self.assertEqual(feature["name"], expected_name)
            self.assertEqual(feature["category"], "gate")
            self.assertGreaterEqual(len(feature["details"]), 3)
            self.assertRegex(feature["sourceUrl"], r"^https?://")
            self.assertTrue(any("估算" in line or "实景" in line for line in feature["details"]))
        for owner in ("gate/south-main", "node/1179089188", "node/4721466155", "node/9333584349"):
            self.assertRegex(self.features[owner]["photoUrl"], r"^https?://")
        # Nearby but non-campus/internal barriers must not become landmarks.
        self.assertFalse(any("喻家山庄" in feature["name"] for feature in self.features.values()))
        self.assertFalse(any("地大" in feature["name"] for feature in self.features.values()))

    def test_batches_are_finite_world_float32_and_outlined(self):
        for (owner, material), faces in self.batches.items():
            self.assertIn(owner, self.features)
            self.assertEqual(faces.dtype, np.float32)
            self.assertEqual(faces.ndim, 3)
            self.assertEqual(faces.shape[1:], (3, 3))
            self.assertGreater(len(faces), 0)
            self.assertTrue(np.isfinite(faces).all(), (owner, material))
        for owner in _EXPECTED:
            self.assertIn((owner, "outline-gate"), self.batches)

    def test_wgs84_anchors_are_not_replaced_by_commercial_map_coordinates(self):
        anchors = {
            "node/1179083164": 1179083164,
            "node/1179083162": 1179083162,
            "node/1179089188": 1179089188,
            "node/9311585510": 9311585510,
            "node/1260855436": 1260855436,
            "node/4721466155": 4721466155,
            "node/1124474724": 1124474724,
            "node/1203937281": 1203937281,
            "node/1203937286": 1203937286,
            "node/9333584349": 9333584349,
        }
        for owner, node_id in anchors.items():
            faces = np.concatenate([
                data for (batch_owner, _), data in self.batches.items() if batch_owner == owner
            ])
            centre = faces.reshape(-1, 3).mean(axis=0)
            expected = project(*self.nodes[node_id])
            distance = np.hypot(centre[0] - expected[0], centre[2] - expected[1])
            self.assertLess(distance, 35.0, owner)

    def test_world_elevation_is_sampled_once_for_post_terrain_merge(self):
        terrain = _Terrain()
        batches, _ = build_gates(self.root, self.nodes, terrain)
        for owner in ("node/1179083164", "node/1260855436", "node/9333584349"):
            node_id = int(owner.split("/")[1])
            x, z = project(*self.nodes[node_id])
            ground = terrain.height(x, z)
            faces = np.concatenate([
                data for (batch_owner, _), data in batches.items() if batch_owner == owner
            ])
            # Bases are embedded slightly, but are unmistakably already at DEM
            # elevation rather than left at Y=0 for a second Terrain.apply.
            self.assertGreater(float(faces[:, :, 1].min()), ground - 0.2, owner)
            self.assertLess(float(faces[:, :, 1].min()), ground + 0.1, owner)
            self.assertGreater(float(faces[:, :, 1].max()), ground + 1.5, owner)

    def test_all_vehicle_and_pedestrian_approaches_stay_clear(self):
        # Half-widths are inset from the actual inner support faces.  A solid
        # triangle below 2 m may flank a corridor but may not intersect it.
        half_widths = {
            "node/1179083164": 3.3,
            "node/1179083162": 3.8,
            "node/1179089188": 4.2,
            "node/9311585510": 3.2,
            "node/1260855436": 1.55,
            "node/4721466155": 4.2,
            "node/1124474724": 2.7,
            "node/1203937281": 3.45,
            "node/1203937286": 3.1,
            "way/1009118314": 3.25,
            "node/9333584349": 3.1,
        }
        for owner, half_width in half_widths.items():
            corridor = box(-half_width, -7.0, half_width, 7.0)
            ground = self._frame(owner).ground
            for material, face, uv in self._local_faces(owner):
                if face[:, 1].min() >= ground + 2.0:
                    continue
                if len({tuple(point) for point in uv}) < 3:
                    continue
                self.assertFalse(Polygon(uv).intersects(corridor), (owner, material, face.tolist()))

        # The evidenced low name stone is in the median; the official aerial
        # photograph's two side routes must remain open instead.
        owner = "gate/south-main"
        ground = self._frame(owner).ground
        for centre in (-12.0, 12.0):
            corridor = box(centre - 2.25, -7.0, centre + 2.25, 7.0)
            for material, face, uv in self._local_faces(owner):
                if face[:, 1].min() >= ground + 2.0 or len({tuple(point) for point in uv}) < 3:
                    continue
                self.assertFalse(Polygon(uv).intersects(corridor), (material, face.tolist()))

    def test_south_main_has_battered_stone_and_raised_bilingual_lettering(self):
        owner = "gate/south-main"
        stone = self.batches[owner, "gate-granite"]
        frame = self._frame(owner)
        ground = frame.ground
        self.assertLess(float(stone[:, :, 1].max() - ground), 1.6)
        gold = self.batches[owner, "gate-gold"]
        self.assertGreater(float(np.ptp(gold[:, :, 1])), 0.9)
        self.assertGreater(float(np.ptp(gold[:, :, 0])), 8.0)
        # Chinese, English and HUST strokes all have real returns, not flat decals.
        self.assertGreater(len(gold), 1500)
        normals = np.cross(gold[:, 1] - gold[:, 0], gold[:, 2] - gold[:, 0])
        lengths = np.linalg.norm(normals, axis=1)
        unit = normals[lengths > 1e-8] / lengths[lengths > 1e-8, None]
        slope = (2.56 - 3.00) / 1.48
        expected = np.array([frame.tx, -slope, frame.tz])
        expected /= np.linalg.norm(expected)
        self.assertGreater(float(np.max(unit @ expected)), 0.999)

    def test_east_main_is_a_complete_deep_portal_with_vehicle_clearance(self):
        owner = "node/4721466155"
        frame = self._frame(owner)
        ground = frame.ground
        detail = self.batches[owner, "detail"]
        self.assertGreater(float(np.ptp(detail[:, :, 1])), 6.9)
        self.assertGreater(len(self.batches[owner, "gate-red"]), 500)
        corridor = box(-4.2, -3.1, 4.2, 3.1)
        has_lintel = False
        for material, face, uv in self._local_faces(owner):
            if len({tuple(point) for point in uv}) < 3:
                continue
            if not Polygon(uv).intersects(corridor):
                continue
            if face[:, 1].min() >= ground + 4.40:
                has_lintel = True
                continue
            self.fail(f"solid below portal soffit: {material} {face.tolist()}")
        self.assertTrue(has_lintel, "the mapped building passage needs its real lintel")

    def test_south_four_is_the_open_gym_and_pond_entry_not_an_arch(self):
        owner = "node/1179089188"
        corridor = box(-4.2, -7.0, 4.2, 7.0)
        for material, face, uv in self._local_faces(owner):
            if len({tuple(point) for point in uv}) < 3:
                continue
            self.assertFalse(Polygon(uv).intersects(corridor), (owner, material))
        # The booth faces the visitor on the right; its glass must not float
        # in front of the opposite name plaque on the left.
        frame = self._frame(owner)
        glazing = self.batches[owner, "glass"].reshape(-1, 3)
        lateral = (glazing[:, [0, 2]] - [frame.x, frame.z]) @ frame.lateral
        self.assertLess(lateral.max(), -4.2)
        x, z = self.features[owner]["entryXZ"]
        np.testing.assert_allclose((x, z), (-1343.26, 810.91), atol=.6)

    def test_lake_gate_matches_modern_canopy_and_vertical_inscription(self):
        owner = "node/9333584349"
        ground = self._frame(owner).ground
        glass = self.batches[owner, "glass"]
        self.assertGreater(float(glass[:, :, 1].max() - ground), 3.10)
        inscription = self.batches[owner, "signblue"]
        self.assertGreater(float(np.ptp(inscription[:, :, 1])), 2.0)
        self.assertTrue(np.any(inscription[:, :, 1] > ground + 3.7))
        self.assertIn((owner, "metal"), self.batches)
        self.assertNotIn((owner, "clayroof"), self.batches)

    def test_missing_osm_evidence_never_falls_back_to_invented_coordinates(self):
        batches, features = build_gates(ET.fromstring("<osm/>"), {}, self.terrain)
        self.assertEqual(batches, {})
        self.assertEqual(features, {})


if __name__ == "__main__":
    unittest.main()
