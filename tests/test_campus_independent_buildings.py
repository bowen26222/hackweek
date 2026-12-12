"""Scoped checks for independent roofprint provenance and conservative application."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from shapely.geometry import box
from shapely.ops import transform

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from campus_independent_buildings import (  # noqa: E402
    DEFAULT_SOURCE,
    MIN_CLIPPED_AREA_M2,
    SOURCE_DATASET,
    supplement_buildings,
)
from campus_site import (  # noqa: E402
    METRES_PER_LAT,
    METRES_PER_LON,
    ORIGIN_LAT,
    ORIGIN_LON,
)


def _feature(gers_id: str, geometry, *, dataset=SOURCE_DATASET, license_name="CC-BY-4.0"):
    geographic = transform(
        lambda x, z, y=None: (
            ORIGIN_LON + x / METRES_PER_LON,
            ORIGIN_LAT - z / METRES_PER_LAT,
        ),
        geometry,
    )
    source = {
        "dataset": "OpenStreetMap",
        "license": "ODbL-1.0",
        "record_id": "w123@1",
    } if dataset == "OpenStreetMap" else {
        "dataset": dataset,
        "license": license_name,
        "provider": "zenodo",
        "resource": "east_asian_buildings",
        "version": "2024-11-01",
    }
    return {
        "type": "Feature",
        "id": gers_id,
        "geometry": geographic.__geo_interface__,
        "properties": {"sources": [source], "is_underground": False, "has_parts": False},
    }


def _write_features(path: Path, features):
    path.write_text(
        "".join(json.dumps(feature, separators=(",", ":")) + "\n" for feature in features),
        encoding="utf-8",
    )


class IndependentBuildingProviderTest(unittest.TestCase):
    def test_small_detections_duplicates_and_housing_are_not_reintroduced(self):
        retained = ("way", 1, "way/1", {"building": "yes"}, box(0, 0, 100, 100))
        protected = ("way", 2, "way/2", {"building": "residential"}, box(600, 0, 650, 50))
        features = [
            _feature("00000000-0000-4000-8000-000000000001", box(0, 0, 100, 100)),
            _feature("00000000-0000-4000-8000-000000000002", box(200, 0, 240, 40)),
            _feature("00000000-0000-4000-8000-000000000003", box(240, 0, 280, 40)),
            _feature("00000000-0000-4000-8000-000000000004", box(400, 0, 404, 4)),
            _feature("00000000-0000-4000-8000-000000000005", box(600, 0, 650, 50)),
            _feature("00000000-0000-4000-8000-000000000006", box(800, 0, 850, 50)),
            _feature("00000000-0000-4000-8000-000000000007", box(800, 0, 850, 50)),
            _feature("00000000-0000-4000-8000-000000000008", box(900, 0, 950, 50), dataset="OpenStreetMap"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "roofprints.geojsonseq"
            _write_features(source, features)
            records, evidence = supplement_buildings(
                [retained], source, clip=box(-1000, -1000, 1000, 1000), protected_records=[protected]
            )

        additions = records[1:]
        self.assertEqual(records[0], retained)
        self.assertEqual(
            {record[3]["geometry:source:id"] for record in additions},
            {
                "00000000-0000-4000-8000-000000000002",
                "00000000-0000-4000-8000-000000000003",
                "00000000-0000-4000-8000-000000000006",
            },
        )
        # Touching roofs are not unioned or mistaken for duplicates.
        self.assertEqual(len(additions), 3)
        self.assertTrue(all(record[4].area >= MIN_CLIPPED_AREA_M2 for record in additions))
        self.assertTrue(all("name" not in record[3] for record in additions))
        self.assertEqual(evidence["counts"]["inherited_osm"], 1)
        self.assertEqual(evidence["counts"]["rejected"]["below_24_square_metres"], 1)
        self.assertEqual(evidence["counts"]["rejected"]["protected_civil_housing"], 1)
        self.assertEqual(evidence["counts"]["rejected"]["near_identical_independent_duplicate"], 1)
        self.assertEqual(evidence["counts"]["rejected"]["duplicate_of_retained_osm"], 1)

    def test_verified_point_feature_moves_to_roof_without_leaving_a_parcel_ring(self):
        from east_campus_geometry import _transfer_point_feature_to_roof

        feature = {"id": "way/55", "name": "East Library", "category": "named", "details": ["Verified library"]}
        point = (feature, 50.0, 40.0)
        features = {}
        remaining = _transfer_point_feature_to_roof(
            features, [point], "way/55", "way/55 East Library"
        )
        self.assertEqual(remaining, [])
        self.assertEqual(features["way/55 East Library"]["id"], "way/55")
        self.assertEqual(features["way/55 East Library"]["details"], ["Verified library"])
        self.assertEqual(point[0]["details"], ["Verified library"])

        unchanged = [point]
        unassigned_features = {}
        result = _transfer_point_feature_to_roof(
            unassigned_features, unchanged, "way/999", "way/999 Unknown"
        )
        self.assertIs(result, unchanged)
        self.assertEqual(unassigned_features, {})

    def test_corroborated_library_keeps_stable_id_without_merging_roofs(self):
        mapped_area = box(0, 0, 160, 100)
        first = box(10, 10, 90, 80)
        second = box(100, 10, 140, 50)
        area_record = ("way", 55, "way/55 East Library", {"amenity": "library", "name": "East Library"}, mapped_area)
        features = [
            _feature("00000000-0000-4000-8000-000000000011", first),
            _feature("00000000-0000-4000-8000-000000000012", second),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "roofprints.geojsonseq"
            _write_features(source, features)
            records, evidence = supplement_buildings(
                [], source, clip=box(-1000, -1000, 1000, 1000), corroborated_areas=[area_record]
            )

        adopted = next(record for record in records if record[0] == "way")
        independent = next(record for record in records if record[0] == "overture")
        self.assertEqual(adopted[1], 55)
        self.assertEqual(adopted[2], "way/55 East Library")
        self.assertEqual(adopted[3]["name"], "East Library")
        self.assertEqual(adopted[3]["geometry:source:id"], "00000000-0000-4000-8000-000000000011")
        self.assertLess(adopted[4].symmetric_difference(first).area, 1e-6)
        self.assertLess(independent[4].symmetric_difference(second).area, 1e-6)
        self.assertNotIn("name", independent[3])
        self.assertAlmostEqual(sum(record[4].area for record in records), first.area + second.area)
        adoption = evidence["corroborated_area_adoptions"][0]
        self.assertEqual(adoption["separate_corroborating_roofprints"], 1)
        self.assertFalse(adoption["merged"])


class ActualCampusGeometryEvidenceTest(unittest.TestCase):
    """Read the shipped evidence without baking the expensive triangle model."""

    @classmethod
    def setUpClass(cls):
        from campus_features import classify
        from east_campus_geometry import (
            CLIP,
            _area_kind,
            _clip,
            _object_name,
            _polygon_from_way,
            _relation_geometry,
            _tags,
        )

        source = ROOT / "product" / "hust-campus-source.osm.gz"
        cls.root = ET.fromstring(gzip.open(source, "rb").read())
        cls.nodes = {
            int(element.get("id")): (float(element.get("lon")), float(element.get("lat")))
            for element in cls.root.findall("node")
        }
        cls.ways = {int(element.get("id")): element for element in cls.root.findall("way")}
        relations = {int(element.get("id")): element for element in cls.root.findall("relation")}
        records = []
        for kind, elements in (("way", cls.ways), ("relation", relations)):
            for osm_id, element in elements.items():
                tags = _tags(element)
                if _area_kind(tags) != "building":
                    continue
                geometry = _polygon_from_way(element, cls.nodes) if kind == "way" else _relation_geometry(
                    element, cls.ways, cls.nodes
                )
                geometry = _clip(geometry)
                if geometry is not None:
                    records.append((kind, osm_id, _object_name(kind, osm_id, tags), tags, geometry))
        _, ignored, _ = classify(cls.root, cls.nodes, records)
        retained = [record for record in records if record[2] not in ignored]
        protected = [record for record in records if record[2] in ignored]
        parcels = []
        for wid in (98867853, 103495766):
            tags = _tags(cls.ways[wid])
            area = _clip(_polygon_from_way(cls.ways[wid], cls.nodes))
            parcels.append(("way", wid, _object_name("way", wid, tags), tags, area))
        campus = _clip(_relation_geometry(relations[10717498], cls.ways, cls.nodes))
        cls.retained = retained
        from campus_sports import OUTDOOR_PITCHES
        cls.pitches = {wid: _polygon_from_way(cls.ways[wid], cls.nodes) for wid in OUTDOOR_PITCHES}
        cls.records, cls.evidence = supplement_buildings(
            retained,
            DEFAULT_SOURCE,
            clip=CLIP,
            protected_records=protected,
            outdoor_pitches=cls.pitches.values(),
            corroborated_areas=parcels,
            campus=campus,
        )
        cls.additions = cls.records[len(retained):]

    def test_automated_roofprints_leave_outdoor_playing_surfaces_open(self):
        for pitch in self.pitches.values():
            for *_, roof in self.additions:
                if roof.intersects(pitch):
                    self.assertLessEqual(roof.intersection(pitch).area, min(roof.area, pitch.area) * 0.1)
        for wid in range(1528957955, 1528957965):
            centre = self.pitches[wid].centroid
            self.assertFalse(any(roof.covers(centre) for *_, roof in self.records))

    def test_real_asset_adds_independent_campus_and_surrounding_roofprints(self):
        self.assertEqual(self.evidence["counts"]["inherited_osm"], 1199)
        self.assertEqual(self.evidence["counts"]["independent_source"], 1346)
        self.assertEqual(self.evidence["counts"]["added"], len(self.additions))
        self.assertGreater(self.evidence["counts"]["campus"], 300)
        self.assertGreater(self.evidence["counts"]["immediate_surroundings"], 800)
        self.assertEqual(self.records[: len(self.retained)], self.retained)
        self.assertTrue(all(record[4].is_valid for record in self.additions))
        self.assertTrue(all(record[4].area >= MIN_CLIPPED_AREA_M2 for record in self.additions))
        neutral = [record for record in self.additions if record[0] == "overture"]
        self.assertTrue(all("name" not in record[3] for record in neutral))
        self.assertTrue(all(record[3]["geometry:source:license"] == "CC-BY-4.0" for record in self.additions))

    def test_ball_hall_is_a_distinct_roof_not_the_whole_sports_area(self):
        from east_campus_geometry import _polygon_from_way
        hall = next(r for r in self.additions if r[:2] == ("way", 103495766))
        parcel = _polygon_from_way(self.ways[103495766], self.nodes)
        overlap = hall[4].intersection(parcel).area
        self.assertGreater(overlap / hall[4].area, 0.9)
        self.assertGreater(hall[4].symmetric_difference(parcel).area, 1.0)

    def test_real_east_library_uses_three_measured_roofs_not_its_parcel(self):
        # Select by the mapped area rather than assuming a particular triangle or centroid.
        from east_campus_geometry import _clip, _polygon_from_way

        mapped = _clip(_polygon_from_way(self.ways[98867853], self.nodes))
        library = [record for record in self.additions if mapped.intersection(record[4]).area / record[4].area >= 0.8]
        self.assertEqual(len(library), 3)
        primary = next(record for record in library if record[0] == "way")
        self.assertEqual(primary[1], 98867853)
        self.assertLess(primary[4].area, mapped.area)
        self.assertAlmostEqual(primary[4].area, 864.2577, places=3)
        self.assertEqual(sum(record[0] == "overture" for record in library), 2)
        adoption = self.evidence["corroborated_area_adoptions"][0]
        self.assertEqual(adoption["osm_id"], 98867853)
        self.assertEqual(adoption["separate_corroborating_roofprints"], 2)
        self.assertFalse(adoption["merged"])


if __name__ == "__main__":
    unittest.main()
