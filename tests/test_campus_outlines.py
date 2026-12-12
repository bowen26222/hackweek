"""Synthetic, world-space checks for building contours and point-only POIs."""
from pathlib import Path
import sys
import unittest

import numpy as np
import shapely
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.geometry.polygon import orient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from campus_outlines import decorate  # noqa: E402


class FakeTerrain:
    def height(self, x, z):
        return 2.0 + 0.1 * float(x) - 0.05 * float(z)


def _extruded(owner, polygon, bottom, top, roof_material="roof"):
    polygon = orient(polygon, sign=1.0)
    walls, roofs = [], []
    for ring in (polygon.exterior, *polygon.interiors):
        coords = list(ring.coords)
        for first, second in zip(coords, coords[1:]):
            low0 = (first[0], bottom, first[1])
            low1 = (second[0], bottom, second[1])
            high0 = (first[0], top, first[1])
            high1 = (second[0], top, second[1])
            walls.extend(((low0, high0, high1), (low0, high1, low1)))
    for triangle in shapely.constrained_delaunay_triangles(polygon).geoms:
        coords = list(triangle.exterior.coords)[:3]
        cross = ((coords[1][0] - coords[0][0]) * (coords[2][1] - coords[0][1])
                 - (coords[1][1] - coords[0][1]) * (coords[2][0] - coords[0][0]))
        if cross > 0:
            coords[1], coords[2] = coords[2], coords[1]
        roofs.append(tuple((x, top, z) for x, z in coords))
    return {
        (owner, "wall"): np.asarray(walls, dtype=np.float32).reshape((-1, 3, 3)),
        (owner, roof_material): np.asarray(roofs, dtype=np.float32).reshape((-1, 3, 3)),
    }


def _record(owner, polygon, part=False):
    kind, remainder = owner.split("/", 1)
    osm_id = int(remainder.split(" ", 1)[0])
    tags = {"building:part": "yes"} if part else {"building": "yes"}
    return kind, osm_id, owner, tags, polygon


def _feature(feature_id, category):
    return {"id": feature_id, "name": feature_id, "category": category, "details": []}


def _horizontal_footprint(faces):
    triangles = []
    for face in np.asarray(faces).reshape((-1, 3, 3)):
        triangle = Polygon([(vertex[0], vertex[2]) for vertex in face])
        if triangle.area > 1e-7:
            triangles.append(triangle)
    return shapely.union_all(triangles)


class CampusOutlinesTest(unittest.TestCase):
    def test_world_eave_bands_preserve_courtyard_without_roof_diagonals(self):
        courtyard = Polygon(
            [(0, 0), (12, 0), (12, 12), (0, 12)],
            [[(4, 4), (4, 8), (8, 8), (8, 4)]],
        )
        owner = "way/1 Courtyard teaching"
        # These are already terrain-shifted world elevations, not source-Y.
        batches = _extruded(owner, courtyard, 7.25, 15.5)
        plain_owner = "way/2 Unclassified"
        batches.update(_extruded(plain_owner, box(30, 30, 35, 35), 0.13, 4.0))
        gate_owner = "way/3 Gate"
        batches.update(_extruded(gate_owner, box(40, 40, 45, 45), 0.13, 4.0))
        features = {owner: _feature("way/1", "teaching"), gate_owner: _feature("way/3", "gate")}
        records = [_record(owner, courtyard), _record(plain_owner, box(30, 30, 35, 35)),
                   _record(gate_owner, box(40, 40, 45, 45))]

        result = decorate(batches, records, features, [], FakeTerrain())

        self.assertIsNone(result)
        self.assertNotIn((plain_owner, "outline-named"), batches)
        self.assertNotIn((gate_owner, "outline-gate"), batches)
        outline = batches[owner, "outline-teaching"]
        self.assertEqual(outline.dtype, np.float32)
        self.assertEqual(outline.shape[1:], (3, 3))
        self.assertAlmostEqual(float(outline[:, :, 1].max()), 15.72, places=5)
        self.assertGreaterEqual(float(outline[:, :, 1].min()), 7.25)

        # Every horizontal cap faces up; the annular strips have no dark,
        # coplanar wireframe laid over the roof's triangulation.
        cap = outline[np.all(np.isclose(outline[:, :, 1], 15.72, atol=1e-5), axis=1)]
        self.assertTrue(len(cap))
        # A campus overview no longer reduces the coloured cap to a hairline.
        self.assertAlmostEqual(float(cap[:, :, 0].min()), -1.25, places=5)
        self.assertAlmostEqual(float(cap[:, :, 0].max()), 13.25, places=5)
        normals = np.cross(cap[:, 1] - cap[:, 0], cap[:, 2] - cap[:, 0])
        self.assertTrue(np.all(normals[:, 1] > 0.0))

        vertices = outline.reshape((-1, 3))
        hole = LineString(courtyard.interiors[0].coords)
        self.assertLess(min(hole.distance(Point(x, z)) for x, _, z in vertices), 0.06)
        for triangle in outline:
            for first, second in zip(triangle, np.roll(triangle, -1, axis=0)):
                diagonal = LineString([(first[0], first[2]), (second[0], second[2])])
                self.assertGreater(diagonal.distance(Point(2, 2)), 1e-5)

    def test_multipart_loops_keep_their_own_actual_heights(self):
        first, second = box(0, 0, 10, 10), box(20, 0, 30, 10)
        owner = "relation/20 Split dorm"
        batches = {}
        for key, value in _extruded(owner, first, 3.0, 8.0).items():
            batches[key] = value
        higher = _extruded(owner, second, 4.0, 13.0)
        for key, value in higher.items():
            batches[key] = np.concatenate((batches[key], value), axis=0)
        features = {owner: _feature("relation/20", "dorm")}
        footprint = MultiPolygon([first, second])

        decorate(batches, [_record(owner, footprint)], features, [], FakeTerrain())

        outline = batches[owner, "outline-dorm"]
        low_part = outline[np.all(outline[:, :, 0] < 15.0, axis=1)]
        high_part = outline[np.all(outline[:, :, 0] > 15.0, axis=1)]
        self.assertAlmostEqual(float(low_part[:, :, 1].max()), 8.22, places=5)
        self.assertAlmostEqual(float(high_part[:, :, 1].max()), 13.22, places=5)

    def test_point_symbols_use_actual_roof_or_terrain_and_skip_gates(self):
        building_owner = "way/10 Dormitory"
        footprint = box(-5, -5, 5, 5)
        batches = _extruded(building_owner, footprint, 4.0, 10.0)
        # A sloping actual roof proves that the marker does not just use the
        # OSM height estimate or the building's terrain foundation shift.
        roof = batches[building_owner, "roof"].astype(np.float64).copy()
        roof[:, :, 1] += 0.1 * (roof[:, :, 0] + 5.0)
        batches[building_owner, "roof"] = roof.astype(np.float32)
        records = [_record(building_owner, footprint)]
        features = {building_owner: _feature("way/10", "dorm")}
        dorm = _feature("node/501", "dorm")
        shop = _feature("node/502", "shop")
        gate = _feature("node/503", "gate")
        dining = _feature("node/504", "dining")
        uncertain = _feature("node/505", "uncertain")
        residence = _feature("node/506", "residence")
        points = [(dorm, 1.0, 1.0), (shop, 30.0, 20.0), (gate, 40.0, 40.0),
                  (dining, 34.0, 20.0), (uncertain, 38.0, 20.0), (residence, 42.0, 20.0)]

        decorate(batches, records, features, points, FakeTerrain())

        dorm_symbol = batches["poi/node/501", "outline-dorm"]
        self.assertAlmostEqual(float(dorm_symbol[:, :, 1].min()), 10.78, places=5)
        self.assertAlmostEqual(float(dorm_symbol[:, :, 1].max()), 12.28, places=5)
        ground = 2.0 + 0.1 * 30.0 - 0.05 * 20.0
        shop_symbol = batches["poi/node/502", "outline-shop"]
        self.assertAlmostEqual(float(shop_symbol[:, :, 1].min()), ground + 0.16, places=5)
        self.assertAlmostEqual(float(shop_symbol[:, :, 1].max()), ground + 1.66, places=5)
        ring_top = shop_symbol[np.all(np.isclose(shop_symbol[:, :, 1], ground + 1.66, atol=1e-5), axis=1)]
        radii = np.linalg.norm(ring_top[:, :, (0, 2)] - np.array((30.0, 20.0)), axis=2)
        self.assertAlmostEqual(float(radii.min()), 0.80, places=5)
        self.assertAlmostEqual(float(radii.max()), 1.85, places=5)
        self.assertIn(("poi/node/504", "outline-dining"), batches)
        self.assertNotIn(("poi/node/503", "outline-gate"), batches)
        self.assertNotIn("poi/node/503", features)
        self.assertNotIn("poi/node/505", features)
        self.assertNotIn("poi/node/506", features)
        self.assertEqual(features["poi/node/501"]["id"], "node/501")
        self.assertEqual(features["poi/node/502"]["category"], "shop")
        # Enriching the owner-keyed entry does not rewrite classifier records.
        self.assertEqual(dorm["details"], [])
        self.assertEqual(shop["details"], [])

    def test_adjacent_tenants_have_separate_bounded_filled_roof_units(self):
        owner = "way/70 East market"
        footprint = box(0, 0, 60, 18)
        batches = _extruded(owner, footprint, 2.0, 9.0)
        original_roof = batches[owner, "roof"].copy()
        features = {}
        points = [
            (_feature("node/701", "dining"), 12.0, 9.0),
            (_feature("node/702", "shop"), 22.0, 9.0),
            (_feature("node/703", "shop"), 45.0, 9.0),
        ]

        decorate(batches, [_record(owner, footprint)], features, points, FakeTerrain())

        units = []
        for feature, x, z in points:
            key = ("poi/" + feature["id"], "outline-" + feature["category"])
            self.assertIn(key, batches)
            self.assertEqual(feature["hostId"], "way/70")
            self.assertEqual(feature["center"][0], x)
            self.assertEqual(feature["center"][2], z)
            self.assertIs(features[key[0]], feature)
            unit = batches[key]
            self.assertGreaterEqual(float(unit[:, :, 1].min()), 9.10)
            self.assertLess(float(unit[:, :, 1].max()), 9.60)
            horizontal = _horizontal_footprint(unit)
            self.assertTrue(horizontal.covers(Point(x, z)))
            self.assertTrue(footprint.covers(horizontal))
            # A local schematic tenancy never becomes a claim to the whole mall.
            self.assertLessEqual(horizontal.bounds[2] - horizontal.bounds[0], 10.80001)
            self.assertLessEqual(horizontal.bounds[3] - horizontal.bounds[1], 8.40001)
            units.append(horizontal)
        for first in range(len(units)):
            for second in range(first + 1, len(units)):
                self.assertLess(units[first].intersection(units[second]).area, 1e-7)
        self.assertGreater(units[0].distance(units[1]), 0.10)
        np.testing.assert_array_equal(batches[owner, "roof"], original_roof)
        self.assertFalse(any(key[0].startswith("poi/") and key[1] in {"wall", "diningwall"}
                             for key in batches))

    def test_basement_and_neighbour_do_not_overlap_on_western_roofs(self):
        owner = "way/74 West shops"
        footprint = box(-2000, 790, -1960, 810)
        batches = _extruded(owner, footprint, 2.0, 9.0)
        lower = _feature("node/741", "dining")
        lower["floor"] = -1
        upper = _feature("node/742", "dining")
        decorate(batches, [_record(owner, footprint)], {},
                 [(lower, -1980, 800), (upper, -1976, 800)], FakeTerrain())
        a, b = (batches[f"poi/{t['id']}", "outline-dining"] for t in (lower, upper))
        self.assertGreater(float(a[:, :, 1].min()), 9)
        self.assertGreater(_horizontal_footprint(a).distance(_horizontal_footprint(b)), 0.1)
        self.assertTrue(_horizontal_footprint(a).covers(Point(-1980, 800)))
        self.assertTrue(_horizontal_footprint(b).covers(Point(-1976, 800)))

    def test_single_tenant_is_filled_and_bounded_on_a_large_roof(self):
        owner = "way/71 Large mall"
        footprint = box(0, 0, 100, 80)
        batches = _extruded(owner, footprint, 1.0, 8.0)
        shop = _feature("node/710", "shop")

        decorate(batches, [_record(owner, footprint)], {}, [(shop, 50.0, 40.0)], FakeTerrain())

        unit = batches["poi/node/710", "outline-shop"]
        horizontal = _horizontal_footprint(unit)
        self.assertEqual(shop["hostId"], "way/71")
        self.assertEqual(shop["center"][:3:2], [50.0, 40.0])
        self.assertTrue(horizontal.covers(Point(50.0, 40.0)))
        self.assertGreater(horizontal.area, 50.0)
        self.assertLess(horizontal.area, footprint.area * 0.02)

    def test_tenant_roof_unit_preserves_a_host_courtyard(self):
        owner = "way/72 Courtyard shops"
        courtyard = Polygon(
            [(0, 0), (16, 0), (16, 16), (0, 16)],
            [[(6, 6), (6, 11), (11, 11), (11, 6)]],
        )
        batches = _extruded(owner, courtyard, 1.0, 7.0)
        shop = _feature("node/711", "shop")

        decorate(batches, [_record(owner, courtyard)], {}, [(shop, 4.0, 8.0)], FakeTerrain())

        horizontal = _horizontal_footprint(batches["poi/node/711", "outline-shop"])
        hole = Polygon(courtyard.interiors[0])
        self.assertLess(horizontal.intersection(hole).area, 1e-7)
        self.assertTrue(horizontal.covers(Point(4.0, 8.0)))
        self.assertEqual(shop["hostId"], "way/72")

    def test_explicit_floors_stack_on_facade_bands_without_guessing_unknowns(self):
        owner = "relation/72 Stacked shops"
        footprint = box(0, 0, 24, 12)
        batches = _extruded(owner, footprint, 4.0, 13.0)
        record = _record(owner, footprint)
        record[3]["building:levels"] = "3"
        ground = _feature("node/721", "shop")
        ground["floor"] = 1
        upper = _feature("node/722", "dining")
        upper["floor"] = 3
        unknown = _feature("node/723", "shop")
        features = {}

        decorate(
            batches,
            [record],
            features,
            [(ground, 6.0, 3.0), (upper, 6.0, 3.0), (unknown, 18.0, 6.0)],
            FakeTerrain(),
        )

        first = batches["poi/node/721", "outline-shop"]
        third = batches["poi/node/722", "outline-dining"]
        self.assertEqual(ground["hostId"], "relation/72")
        self.assertEqual(upper["hostId"], "relation/72")
        self.assertNotEqual(ground["id"], upper["id"])
        self.assertAlmostEqual(float(first[:, :, 1].min()), 5.04, places=5)
        self.assertAlmostEqual(float(third[:, :, 1].min()), 11.04, places=5)
        lower_band = first[np.all(first[:, :, 1] < 13.0, axis=1)]
        self.assertLess(float(lower_band[:, :, 1].max()), float(third[:, :, 1].min()))
        # A rear wall is occluded from the front. Even coincident tenants need
        # disjoint, populated hit areas when picked from the roof plan.
        first_cell, third_cell = (_horizontal_footprint(mesh[np.all(mesh[:, :, 1] > 13.0, axis=1)])
                                  for mesh in (first, third))
        self.assertGreater(min(first_cell.area, third_cell.area), 12)
        self.assertLess(first_cell.intersection(third_cell).area, 1e-6)
        self.assertLess(ground["center"][2], 0.0)
        self.assertLess(upper["center"][2], 0.0)
        self.assertAlmostEqual(ground["center"][0], 6.0, places=2)
        self.assertAlmostEqual(upper["center"][0], 6.0, places=2)
        self.assertAlmostEqual(upper["center"][1] - ground["center"][1], 6.0, places=2)
        # No floor was invented for the unlabelled occupant: it stays a low,
        # filled roof unit rather than joining either explicit facade band.
        roof_unit = batches["poi/node/723", "outline-shop"]
        self.assertNotIn("floor", unknown)
        self.assertGreaterEqual(float(roof_unit[:, :, 1].min()), 13.10)
        self.assertEqual(unknown["hostId"], "relation/72")

    def test_sloped_eaves_keep_a_roof_hugging_fascia(self):
        owner = "way/30 Sloped teaching hall"
        # This facade's upper edge rises by a metre.  A same-height edge test
        # would silently omit it even though the remaining vertices are below.
        walls = np.asarray([
            ((0, 2, 0), (0, 12, 0), (8, 13, 0)),
            ((0, 2, 0), (8, 13, 0), (8, 2, 0)),
        ], dtype=np.float32)
        batches = {(owner, "wall"): walls}
        features = {owner: _feature("way/30", "teaching")}

        decorate(batches, [_record(owner, box(0, -1, 8, 1))], features, [], FakeTerrain())

        outline = batches[owner, "outline-teaching"]
        self.assertAlmostEqual(float(outline[:, :, 1].min()), 11.38, places=5)
        self.assertAlmostEqual(float(outline[:, :, 1].max()), 13.22, places=5)
        self.assertFalse(np.any(np.isclose(outline[:, :, 1], 2.0)))
        self.assertAlmostEqual(float(outline[:, :, 2].min()), -1.25, places=5)

    def test_handmade_landmark_outline_is_not_duplicated(self):
        owner = "way/50 Detailed swimming pool"
        footprint = box(0, 0, 20, 10)
        batches = _extruded(owner, footprint, 1.0, 6.0)
        handmade = np.asarray([
            ((0, 6.3, 0), (20, 6.3, 0), (20, 6.3, 0.8)),
        ], dtype=np.float32)
        batches[owner, "outline-building"] = handmade
        feature = _feature("way/50", "teaching")
        features = {owner: feature}

        decorate(batches, [_record(owner, footprint)], features, [], FakeTerrain())

        self.assertIs(batches[owner, "outline-teaching"], handmade)
        self.assertNotIn((owner, "outline-building"), batches)
        self.assertNotIn((owner, "outline-named"), batches)
        self.assertIn("courseAnchor", feature)

    def test_uncertain_and_residential_buildings_stay_unpainted(self):
        batches = {}
        features = {}
        records = []
        for osm_id, category in ((60, "uncertain"), (61, "residence"), (62, "residential")):
            owner = f"way/{osm_id} {category}"
            footprint = box(osm_id, 0, osm_id + 5, 5)
            batches.update(_extruded(owner, footprint, 0.0, 4.0))
            features[owner] = _feature(f"way/{osm_id}", category)
            records.append(_record(owner, footprint))

        decorate(batches, records, features, [], FakeTerrain())

        self.assertFalse(any(key[1].startswith("outline-") for key in batches))


if __name__ == "__main__":
    unittest.main()
