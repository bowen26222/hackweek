"""Small geometric acceptance tests for the OSM bridge builder."""

from __future__ import annotations

from collections import defaultdict
import gzip
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET

import numpy as np
from shapely.geometry import LineString, Point, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from campus_bridges import LAKEBRIDGE_OSM_ID, RoadWay, build_bridges
from campus_site import project


class _Builder:
    def __init__(self):
        self.triangles = defaultdict(list)

    def triangle(self, node, material, a, b, c):
        self.triangles[(node, material)].append((a, b, c))


class _Terrain:
    def __init__(self, water):
        self.water = water
        self.water_was_set = False

    def set_water(self, water):
        # The production integration calls this before invoking the builder.
        self.water_was_set = water is self.water

    def height(self, x, z):
        arrays = np.broadcast_arrays(np.asarray(x), np.asarray(z))
        points = np.stack(arrays, axis=-1).reshape(-1, 2)
        values = [(-1.6 if self.water.covers(Point(float(px), float(pz)))
                   else 0.2 + 0.001 * float(px)) for px, pz in points]
        result = np.asarray(values).reshape(arrays[0].shape)
        return float(result) if result.ndim == 0 else result


def _way(osm_id, coords, refs, highway="unclassified", **tags):
    all_tags = {"highway": highway, **tags}
    material = "path" if highway in ("footway", "path", "cycleway", "pedestrian", "steps") else "road"
    width = 1.8 if highway == "footway" else 6.0
    return RoadWay(osm_id, all_tags, LineString(coords), width, material, tuple(refs))


def _lake_ways(with_approaches=True):
    records = [
        _way(LAKEBRIDGE_OSM_ID, [(0, 0), (40, 0)], [1, 2], bridge="yes", layer="1", name="喻家路"),
        _way(1483567144, [(0, -11), (40, -11)], [11, 12], highway="footway",
             footway="sidewalk", bridge="yes", layer="1"),
        _way(1483567158, [(40, 11), (0, 11)], [22, 21], highway="footway",
             footway="sidewalk", bridge="yes", layer="1"),
    ]
    points = {1: (0, 0), 2: (40, 0), 11: (0, -11), 12: (40, -11), 21: (0, 11), 22: (40, 11)}
    if with_approaches:
        connectors = [
            (200, [(-20, 0), (0, 0)], [100, 1], "unclassified", 100),
            (201, [(40, 0), (60, 0)], [2, 101], "unclassified", 101),
            (210, [(-20, -11), (0, -11)], [110, 11], "footway", 110),
            (211, [(40, -11), (60, -11)], [12, 111], "footway", 111),
            (220, [(-20, 11), (0, 11)], [120, 21], "footway", 120),
            (221, [(40, 11), (60, 11)], [22, 121], "footway", 121),
        ]
        for osm_id, coords, refs, highway, outer in connectors:
            extra = {"name": "喻家路"} if highway == "unclassified" else {"footway": "sidewalk"}
            records.append(_way(osm_id, coords, refs, highway=highway, **extra))
            points[outer] = coords[0]
    return records, points


def _sample_height(triangles, x, z):
    """Sample the highest triangle containing an X/Z test point."""
    heights = []
    point = np.asarray([x, z])
    for triangle in triangles:
        vertices = np.asarray(triangle)
        a, b, c = vertices[:, [0, 2]]
        matrix = np.column_stack((b - a, c - a))
        if abs(np.linalg.det(matrix)) < 1e-9:
            continue
        weights = np.linalg.solve(matrix, point - a)
        if min(weights) >= -1e-7 and sum(weights) <= 1 + 1e-7:
            heights.append(float(vertices[0, 1] + weights[0] * (vertices[1, 1] - vertices[0, 1])
                                 + weights[1] * (vertices[2, 1] - vertices[0, 1])))
    if not heights:
        raise AssertionError(f"No triangle covers {(x, z)}")
    return max(heights)


class BridgeGeometryTest(unittest.TestCase):
    def setUp(self):
        self.water = box(13, -20, 27, 20)
        self.terrain = _Terrain(self.water)

    def test_shared_deck_endpoints_midspan_and_waterbed(self):
        records, points = _lake_ways()
        builder = _Builder()
        self.terrain.set_water(self.water)  # production integration uses this same ordering
        result = build_bridges(builder=builder, records=records, areas=[], water=self.water,
                               terrain=self.terrain, node_points=points)
        self.assertTrue(self.terrain.water_was_set)
        self.assertEqual({LAKEBRIDGE_OSM_ID, 1483567144, 1483567158}, result.consumed_way_ids)
        self.assertEqual(1, result.stats["span_count"])
        self.assertEqual(6, result.stats["approach_count"])
        self.assertLessEqual(result.stats["max_endpoint_error_metres"], 1e-5)
        self.assertEqual("喻家路跨水桥", result.landmarks["lakebridge"]["name"])
        self.assertTrue(result.landmarks["lakebridge"]["mesh_owner"].startswith("bridge/1228820957"))
        self.assertTrue(all(node.startswith("bridge/") for node, _ in builder.triangles))

        row = result.stats["spans"][0]
        self.assertGreaterEqual(row["minimum_water_freeboard_metres"], 0.579)
        self.assertEqual(2, row["support_count"])
        for support in row["supports"]:
            self.assertTrue(support["in_mapped_water"])
            self.assertLess(support["bottom_y"], support["bed_y"])
            self.assertGreater(support["top_y"], support["bed_y"])
            self.assertGreaterEqual(support["bed_y"] - support["bottom_y"], 0.84)
        self.assertLess(row["midspan"]["terrain_or_bed_y"], -1.5)
        self.assertGreater(row["midspan"]["deck_y"], 0.6)

        deck_paving = [faces for (node, material), faces in builder.triangles.items()
                       if node.endswith("/paving") and material == "road" and "/approach-" not in node]
        deck_triangles = [triangle for faces in deck_paving for triangle in faces]
        start_y = _sample_height(deck_triangles, 0.0, 0.0)
        middle_y = _sample_height(deck_triangles, 20.0, 0.0)
        end_y = _sample_height(deck_triangles, 40.0, 0.0)
        self.assertAlmostEqual(start_y, self.terrain.height(0, 0) + 0.105, places=4)
        self.assertAlmostEqual(end_y, self.terrain.height(40, 0) + 0.105, places=4)
        self.assertAlmostEqual(middle_y, row["midspan"]["deck_y"], places=3)
        # Flat caps, not the former round, hovering road buffers.
        self.assertTrue(all(-1e-6 <= vertex[0] <= 40 + 1e-6
                            for triangle in deck_triangles for vertex in triangle))

        approach_key = next(key for key in builder.triangles
                            if "/approach-1228820957-a/" in key[0] and key[1] == "road")
        approach_triangles = builder.triangles[approach_key]
        self.assertAlmostEqual(_sample_height(approach_triangles, 0.0, 0.0), start_y, places=4)
        self.assertAlmostEqual(_sample_height(approach_triangles, -7.0, 0.0),
                               self.terrain.height(-7, 0) + 0.105, places=4)
        self.assertLess(result.approach_exclusions[200].intersection(result.road_footprints[0]).area, 1e-6)

        vertical_extents = defaultdict(list)
        for (node, material), faces in builder.triangles.items():
            if node.endswith("/railing") and material == "metal":
                for triangle in faces:
                    for x, y, z in triangle:
                        vertical_extents[(round(x, 5), round(z, 5))].append(y)
        self.assertTrue(any(max(levels) - min(levels) > 1.0 for levels in vertical_extents.values()))
        self.assertFalse(any(material == "bridgeglass" for _, material in builder.triangles))

    def test_nearby_independent_ways_and_non_bridges_stay_separate(self):
        records, points = _lake_ways(with_approaches=False)
        records.extend([
            _way(300, [(0, 30), (40, 30)], [31, 32], bridge="yes", layer="1"),
            _way(301, [(0, 8), (40, 8)], [41, 42], highway="footway", bridge="yes", layer="1"),
            _way(400, [(0, 50), (40, 50)], [51, 52], bridge="yes", tunnel="yes"),
            _way(401, [(0, 60), (40, 60)], [61, 62], bridge="yes", culvert="yes"),
            _way(402, [(0, 0), (40, 0)], [1, 2], highway="footway", embankment="yes"),
        ])
        points.update({31: (0, 30), 32: (40, 30), 41: (0, 8), 42: (40, 8),
                       51: (0, 50), 52: (40, 50), 61: (0, 60), 62: (40, 60)})
        result = build_bridges(builder=_Builder(), records=records,
                               areas=[(500, {"man_made": "platform"}, box(0, 70, 10, 80)),
                                      (501, {"man_made": "pier"}, box(0, 90, 10, 100))],
                               water=self.water, terrain=self.terrain, node_points=points)
        self.assertEqual(3, result.stats["span_count"])
        self.assertNotIn(300, next(row["osm_ids"] for row in result.stats["spans"]
                                   if LAKEBRIDGE_OSM_ID in row["osm_ids"]))
        self.assertNotIn(301, next(row["osm_ids"] for row in result.stats["spans"]
                                   if LAKEBRIDGE_OSM_ID in row["osm_ids"]))
        self.assertFalse({400, 401, 402} & result.consumed_way_ids)
        self.assertEqual(2, result.stats["skipped"]["tunnel_or_culvert_way_count"])
        self.assertEqual(2, result.stats["skipped"]["non_bridge_platform_or_pier_area_count"])

    def test_local_osm_identifies_road_and_both_sidewalks(self):
        source = Path(__file__).resolve().parents[1] / "product" / "hust-campus-source.osm.gz"
        with gzip.open(source, "rb") as stream:
            root = ET.parse(stream).getroot()
        nodes = {int(element.get("id")): (float(element.get("lon")), float(element.get("lat")))
                 for element in root.findall("node") if element.get("lon")}
        ways = {int(element.get("id")): element for element in root.findall("way")}
        records = []
        points = {}
        for osm_id in (LAKEBRIDGE_OSM_ID, 1483567144, 1483567158):
            element = ways[osm_id]
            tags = {tag.get("k"): tag.get("v") for tag in element.findall("tag")}
            refs = tuple(int(nd.get("ref")) for nd in element.findall("nd"))
            coords = [project(*nodes[ref]) for ref in refs]
            points.update({ref: project(*nodes[ref]) for ref in refs})
            highway = tags["highway"]
            records.append(RoadWay(osm_id, tags, LineString(coords), 1.8 if highway == "footway" else 6.0,
                                   "path" if highway == "footway" else "road", refs))
        main = records[0]
        dx = main.line.coords[-1][0] - main.line.coords[0][0]
        dz = main.line.coords[-1][1] - main.line.coords[0][1]
        self.assertEqual("喻家路", main.tags.get("name"))
        self.assertGreater(abs(dx), 3 * abs(dz))  # east-west, matching the mapped crossing
        self.assertTrue(all(record.tags.get("bridge") == "yes" for record in records))
        self.assertTrue(all(record.tags.get("footway") == "sidewalk" for record in records[1:]))
        middle = main.line.interpolate(0.5, normalized=True)
        water = box(middle.x - 2, middle.y - 30, middle.x + 2, middle.y + 30)
        result = build_bridges(builder=_Builder(), records=records, areas=[], water=water,
                               terrain=_Terrain(water), node_points=points)
        self.assertEqual(1, result.stats["span_count"])
        self.assertEqual({LAKEBRIDGE_OSM_ID, 1483567144, 1483567158},
                         set(result.stats["spans"][0]["osm_ids"]))
        self.assertEqual("喻家路跨水桥", result.landmarks["lakebridge"]["name"])

    def test_short_connector_continues_onto_receiving_road(self):
        water = box(13, -8, 27, 8)
        terrain = _Terrain(water)
        records = [
            _way(100, [(0, 0), (40, 0)], [1, 2], bridge="yes", layer="1"),
            _way(200, [(-0.5, 0), (0, 0)], [100, 1]),
            _way(201, [(-20, 0), (-0.5, 0)], [101, 100]),
            _way(202, [(40, 0), (60, 0)], [2, 102]),
        ]
        points = {1: (0, 0), 2: (40, 0), 100: (-0.5, 0), 101: (-20, 0), 102: (60, 0)}
        result = build_bridges(builder=_Builder(), records=records, areas=[], water=water,
                               terrain=terrain, node_points=points)
        approach = next(item for item in result.stats["spans"][0]["approaches"]
                        if item["connected_way_id"] == 200)
        self.assertEqual([200, 201], approach["connected_way_ids"])
        self.assertAlmostEqual(7.0, approach["length_metres"])
        self.assertLessEqual(approach["grade"], 0.075)

    def test_standalone_bridge_polygon_is_real_evidence(self):
        water = box(13, -8, 27, 8)
        terrain = _Terrain(water)
        area = box(0, -3, 40, 3)
        result = build_bridges(builder=_Builder(), records=[],
                               areas=[(600, {"man_made": "bridge", "layer": "1"}, area)],
                               water=water, terrain=terrain, node_points={})
        self.assertEqual(1, result.stats["span_count"])
        self.assertEqual([600], result.stats["spans"][0]["osm_ids"])
        self.assertEqual(600, result.stats["spans"][0]["explicit_extent_osm_id"])

    def test_explicit_bridge_polygon_controls_structural_extent(self):
        records, points = _lake_ways(with_approaches=False)
        records = [records[0]]
        points = {1: (0, 0), 2: (40, 0)}
        area = box(5, -4, 35, 4)
        builder = _Builder()
        result = build_bridges(builder=builder, records=records,
                               areas=[(693454656, {"man_made": "bridge", "layer": "1"}, area)],
                               water=self.water, terrain=self.terrain, node_points=points)
        row = result.stats["spans"][0]
        self.assertEqual(693454656, row["explicit_extent_osm_id"])
        self.assertAlmostEqual(30.0, row["structural_length_metres"])
        paving = [triangle for (node, material), faces in builder.triangles.items()
                  if node.endswith("/paving") for triangle in faces]
        self.assertAlmostEqual(_sample_height(paving, 20, 0), row["midspan"]["deck_y"], places=3)
        self.assertTrue(all(node.startswith("bridge/") for node, _ in builder.triangles))


if __name__ == "__main__":
    unittest.main()
