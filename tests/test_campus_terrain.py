"""Narrow regression checks for the actual offline campus DEM and mesh grounder."""
from pathlib import Path
import sys
import unittest

import numpy as np
from shapely.geometry import Point, box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from campus_terrain import Terrain  # noqa: E402


def triangle(a, b, c):
    return np.asarray([[a, b, c]], dtype=np.float32)


def horizontal_rectangle(minx, minz, maxx, maxz, y=0.0):
    # Both faces point towards +Y.
    return np.asarray([
        [[minx, y, minz], [maxx, y, maxz], [maxx, y, minz]],
        [[minx, y, minz], [minx, y, maxz], [maxx, y, maxz]],
    ], dtype=np.float32)


class CampusTerrainTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = ROOT / "product" / "hust-campus-dem.npz"

    def setUp(self):
        self.terrain = Terrain.load(self.path)

    def test_two_real_samples_and_array_contract(self):
        # Keep raw samples accessible, but do not turn a roof return into a hill.
        row, col = self.terrain.elevation.shape[0] // 2, self.terrain.elevation.shape[1] // 2
        points = [(col, row), (col + 1, row + 1)]
        xy = [(self.terrain.x[c], self.terrain.z[r]) for c, r in points]
        expected = [float(self.terrain.elevation[r, c] - self.terrain.base) for c, r in points]
        scalar = [self.terrain.height(x, z) for x, z in xy]
        array = self.terrain.height(np.asarray([p[0] for p in xy]), np.asarray([p[1] for p in xy]))
        np.testing.assert_allclose([self.terrain.raw_relative[r, c] for c, r in points], expected, atol=1e-6)
        np.testing.assert_allclose(scalar, [self.terrain.grid[3*r, 3*c] for c, r in points], atol=1e-6)
        np.testing.assert_allclose(array, scalar, atol=1e-6)
        self.assertIsInstance(scalar[0], float)
        matrix = self.terrain.height(np.asarray([[xy[0][0]], [xy[1][0]]]), np.asarray([[xy[0][1]], [xy[1][1]]]))
        self.assertEqual(matrix.shape, (2, 1))

    def test_city_rooftops_do_not_form_hills_and_summit_remains_tied_to_the_map(self):
        t = self.terrain
        south = t.z > 830
        row, col = np.unravel_index(np.argmax(t.elevation[south]), t.elevation[south].shape)
        roof = t.elevation[south][row, col]
        road = t.height(t.x[col], t.z[south][row]) + t.base
        self.assertGreater(roof - road, 12)
        from campus_bridges import RoadWay
        from shapely.geometry import LineString
        route = RoadWay(1, {'highway': 'trunk'}, LineString([(-1670, 818), (-1562, 828)]), 13.5, 'road', ())
        t.fit_district([route], [(-1229.17, -641.69, 149.5)])
        self.assertAlmostEqual(t.height(-1229.17, -641.69) + t.base, 149.5, delta=.1)
        self.assertLess(np.max(np.abs(np.diff(t.height(np.linspace(-1670, -1562, 109),
                                                      np.linspace(818, 828, 109))))), .09)

    def test_bank_coincides_on_clipped_ground_and_skew_road(self):
        t = self.terrain
        lake = Point(-1338, 715).buffer(40)
        t.set_water(lake)
        ground = horizontal_rectangle(-1398, 652, -1268, 798)
        road = triangle((-1388, .105, 650), (-1288, .105, 774), (-1348, .105, 657))
        result, _ = t.apply({('site/ground', 'ground'): ground, ('way/1', 'road'): road}, {})
        for key, offset in [(('site/ground','ground'), 0.), (('way/1','road'), .105)]:
            faces = result[key]
            p = faces.mean(axis=1)
            np.testing.assert_allclose(p[:, 1] - offset, t._surface(p[:, 0], p[:, 2]), atol=.0001)
            x, z = faces[:, :, 0], faces[:, :, 2]
            edge = np.abs(np.hypot(x+1338, z-715)-40) < .1
            self.assertTrue(edge.any())
            np.testing.assert_allclose(faces[:, :, 1][edge], t._waters[0]['level']+offset, atol=.0001)

    def test_swimming_hall_site_has_no_dsm_roof_spike_and_retains_hillside(self):
        t = self.terrain
        x, z = np.meshgrid(np.arange(-1520, -1446, 4), np.arange(688, 768, 4))
        pond = box(-1403, 708, -1350, 744)
        t.set_water(pond)
        site = box(-1520, 688, -1447, 767)
        t.grade_sites([(site, t.platform_level(site))])
        approach = t.height(np.arange(-1447., -1403.), 730.)
        self.assertLess(np.abs(np.diff(approach)).max(), .12)
        self.assertLess(np.ptp(t.height(x, z)), .10)
        self.assertAlmostEqual(t.height(-1403, 730), t._waters[0]['level'], places=5)
        self.assertGreater(t.height(-1229, -642) - t.height(-1484, 727), 85.)

    def test_water_is_level_and_ground_cannot_cover_it(self):
        row, col = np.unravel_index(np.argmax(self.terrain.elevation), self.terrain.elevation.shape)
        x, z = float(self.terrain.x[col]), float(self.terrain.z[row])
        lake = box(x - 8, z - 8, x + 8, z + 8)
        self.terrain.set_water(lake)
        ground = horizontal_rectangle(x - 20, z - 20, x + 20, z + 20)
        batches = {
            ("site/ground", "ground"): ground,
            ("relation/99 test lake", "water"): horizontal_rectangle(x - 8, z - 8, x + 8, z + 8, 0.046),
            ("relation/99 test lake", "wateredge"): horizontal_rectangle(x - 8.5, z - 8.5, x + 8.5, z + 8.5, 0.066),
        }
        result, info = self.terrain.apply(batches, {"landmarks": {}, "stats": {}})
        water = result["relation/99 test lake", "water"]
        level = self.terrain._waters[0]["level"]
        np.testing.assert_allclose(water[:, :, 1], level, atol=1e-5)
        np.testing.assert_allclose(result["relation/99 test lake", "wateredge"][:, :, 1], level + 0.026, atol=1e-5)
        self.assertEqual(len(info["terrain"]["water_bodies"]), 1)
        # Every ground triangle centroid is outside the mapped water polygon.
        centres = result["site/ground", "ground"][:, :, (0, 2)].mean(axis=1)
        self.assertFalse(any(lake.covers(Point(p)) for p in centres))
        self.assertLessEqual(self.terrain.height(x, z), level - 0.349)

    def test_sloped_road_building_and_landmarks(self):
        # Choose the most sloped real source cell, without inventing elevations.
        differences = np.abs(np.diff(self.terrain.elevation, axis=1))[:-1, :] + np.abs(
            np.diff(self.terrain.elevation, axis=0))[:, :-1]
        row, col = np.unravel_index(np.argmax(differences), differences.shape)
        x0, x1 = float(self.terrain.x[col]), float(self.terrain.x[col + 1])
        z0, z1 = float(self.terrain.z[row]), float(self.terrain.z[row + 1])
        road = horizontal_rectangle(x0, z0, x1, z1, 0.105)
        base = 0.13
        walls = []
        for a, b in [((x0, z0), (x1, z0)), ((x1, z0), (x1, z1)),
                     ((x1, z1), (x0, z1)), ((x0, z1), (x0, z0))]:
            low0, low1 = (a[0], base, a[1]), (b[0], base, b[1])
            high0, high1 = (a[0], 6.5, a[1]), (b[0], 6.5, b[1])
            walls.extend([[low0, high0, high1], [low0, high1, low1]])
        batches = {
            ("site/ground", "ground"): horizontal_rectangle(x0, z0, x1, z1),
            ("way/77 test road", "road"): road,
            ("way/78 test court", "court"): horizontal_rectangle(x0, z0, x1, z1, 0.091),
            ("way/78 test court", "lane"): horizontal_rectangle(x0, z0, x1, z1, 0.111),
            ("way/79 test green", "greenspace"): horizontal_rectangle(x0, z0, x1, z1, 0.022),
            ("way/88 test building", "wall"): np.asarray(walls, dtype=np.float32),
            ("way/88 test building", "roof"): horizontal_rectangle(x0, z0, x1, z1, 6.5),
        }
        landmarks = {
            "west5": {"osm_type": "way", "osm_id": 88, "center": [(x0+x1)/2, 6.9, (z0+z1)/2]},
            "peak": {"osm_type": "node", "osm_id": 4, "center": [x0, 0.0, z0]},
            "lakebridge": {"osm_type": "way", "osm_id": 9, "center": [x0, 123.0, z0]},
        }
        result, info = self.terrain.apply(batches, {"landmarks": landmarks, "stats": {}})
        transformed_road = result["way/77 test road", "road"]
        offsets = transformed_road[:, :, 1] - self.terrain.height(
            transformed_road[:, :, 0], transformed_road[:, :, 2])
        np.testing.assert_allclose(offsets, 0.105, atol=2e-5)
        for owner, material, offset in (("way/78 test court", "court", 0.091),
                                        ("way/78 test court", "lane", 0.111),
                                        ("way/79 test green", "greenspace", 0.022)):
            cover = result[owner, material]
            np.testing.assert_allclose(cover[:, :, 1] - self.terrain.height(cover[:, :, 0], cover[:, :, 2]),
                                       offset, atol=2e-5)
        roof = result["way/88 test building", "roof"]
        np.testing.assert_allclose(roof[:, :, 1], roof[0, 0, 1], atol=1e-5)
        expected_base = self.terrain.grid[row*3:row*3+4, col*3:col*3+4].max() + base
        actual_base = result["way/88 test building", "wall"][:, :, 1].min()
        self.assertAlmostEqual(float(actual_base), float(expected_base), places=4)
        self.assertIn(("way/88 test building", "detail"), result)
        self.assertAlmostEqual(info["landmarks"]["west5"]["center"][1], float(roof[0, 0, 1] + 0.4), places=4)
        self.assertAlmostEqual(info["landmarks"]["peak"]["center"][1], self.terrain.height(x0, z0), places=4)
        self.assertEqual(info["landmarks"]["lakebridge"]["center"][1], 123.0)
        self.assertIn("© DLR", info["terrain"]["attribution"])

    def test_individual_trees_and_world_y_bridge(self):
        row, col = np.unravel_index(np.argmax(np.abs(np.diff(self.terrain.elevation, axis=1))),
                                    np.abs(np.diff(self.terrain.elevation, axis=1)).shape)
        x0 = float(self.terrain.x[col]); x1 = x0 + 4.0
        z = float((self.terrain.z[row] + self.terrain.z[row + 1]) * 0.5)
        trunks = []
        crowns = []
        for x, radius in ((x0, 8.0), (x1, 2.0)):
            trunks.extend(horizontal_rectangle(x - 0.2, z - 0.2, x + 0.2, z + 0.2, 0.14))
            crowns.extend([
                [[x - radius, 2.14, z], [x, 2.14, z], [x, 5.14, z + 0.2]],
                [[x, 2.14, z], [x + radius, 2.14, z], [x, 5.14, z + 0.2]],
            ])
        bridge = horizontal_rectangle(x0, z, x0 + 5, z + 5, 37.25)
        batches = {
            ("way/55 tree row", "trunk"): np.asarray(trunks, dtype=np.float32),
            ("way/55 tree row", "tree"): np.asarray(crowns, dtype=np.float32),
            ("bridge/way/56", "road"): bridge,
        }
        result, _ = self.terrain.apply(batches, {"landmarks": {}, "stats": {}})
        moved_trunks = result["way/55 tree row", "trunk"]
        # Two horizontal source squares remain rigid, each at its own ground height.
        expected = [self.terrain.height(x0, z) + 0.14, self.terrain.height(x1, z) + 0.14]
        np.testing.assert_allclose(moved_trunks[:2, :, 1], expected[0], atol=2e-5)
        np.testing.assert_allclose(moved_trunks[2:, :, 1], expected[1], atol=2e-5)
        moved_crowns = result["way/55 tree row", "tree"]
        crown_delta = moved_crowns[:, :, 1] - np.asarray(crowns)[:, :, 1]
        np.testing.assert_allclose(crown_delta[:2], self.terrain.height(x0, z), atol=2e-5)
        np.testing.assert_allclose(crown_delta[2:], self.terrain.height(x1, z), atol=2e-5)
        np.testing.assert_array_equal(result["bridge/way/56", "road"], bridge)


if __name__ == "__main__":
    unittest.main()
