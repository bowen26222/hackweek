"""Grouped picking and playable-area anchors for mapped outdoor sports."""

from __future__ import annotations

import gzip
import unicodedata
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET

import numpy as np
from shapely.geometry import MultiPoint, Point
from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from campus_sports import add_sports
from east_campus_geometry import (
    _BatchBuilder,
    _area_kind,
    _clip,
    _object_name,
    _polygon_from_way,
    _tags,
)


def _ids(first: int, last: int) -> tuple[int, ...]:
    return tuple(range(first, last + 1))


# anchor: (display name, aliases, all playable member ways, activities)
_EXPECTED = {
    1528957941: (
        "韵苑篮球场", ("东区篮球场", "东操篮球场"), _ids(1528957941, 1528957952), ("篮球",),
    ),
    1528957955: (
        "韵苑网球场", ("东区网球场", "东网球场", "东操网球场", "韵苑网球中心", "华中科技大学东校区-网球场"),
        _ids(1528957955, 1528957964), ("网球",),
    ),
    1528957965: (
        "韵苑排球场", ("东区排球场", "东操排球场"), _ids(1528957965, 1528957968), ("排球",),
    ),
    1528957953: (
        "韵苑五人制足球场", ("东区五人制足球场", "韵苑小足球场"),
        _ids(1528957953, 1528957954), ("足球",),
    ),
    1023821174: (
        "东操场足球场", ("东区足球场", "东操足球场", "东足球场"), (1023821174,), ("足球",),
    ),
    988817172: (
        "中心操场篮球场", ("中操篮球场", "中操场篮球场", "中心篮球场"),
        (988817172, *_ids(1013775304, 1013775321)), ("篮球",),
    ),
    988817193: (
        "中心操场排球场", ("中操排球场", "中心排球场"),
        (988817193, *_ids(1013775299, 1013775303)), ("排球",),
    ),
    1023153578: (
        "中心操场网球场", ("中操网球场", "中心网球场"),
        _ids(1023153578, 1023153582), ("网球",),
    ),
    1023544701: (
        "中心操场足球场", ("中操足球场", "中心足球场"), (1023544701,), ("足球",),
    ),
    1528957969: (
        "中心操场户外拓展场", ("中操户外拓展场", "中心操场攀岩场"),
        (1528957969,), ("攀岩", "户外拓展"),
    ),
    103801724: (
        "东一楼网球场", (), (103801724, 1015096765), ("网球",),
    ),
    1013143271: (
        "西操场东篮球场", ("西区东篮球场",), _ids(1013143271, 1013143282), ("篮球",),
    ),
    1013143283: (
        "西操场西篮球场", ("西区西篮球场",), _ids(1013143283, 1013143288), ("篮球",),
    ),
    1013143263: (
        "西操场排球场", ("西区排球场", "西操排球场"), _ids(1013143263, 1013143270), ("排球",),
    ),
    1013143289: (
        "西操场东五人制足球场", ("西区东五人制足球场",), _ids(1013143289, 1013143290), ("足球",),
    ),
    1013143291: (
        "西操场西五人制足球场", ("西区西五人制足球场",), _ids(1013143291, 1013143292), ("足球",),
    ),
    1023639994: (
        "西操场足球场", ("西区足球场", "西操足球场", "西足球场"), (1023639994,), ("足球",),
    ),
    687893818: (
        "西操场网球场", ("西区网球场", "西操网球场", "西网球场"), (687893818,), ("网球",),
    ),
}


class CampusSportsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1] / "product" / "hust-campus-source.osm.gz"
        with gzip.open(source, "rb") as stream:
            root = ET.parse(stream).getroot()
        nodes = {
            int(element.get("id", "0")): (float(element.get("lon")), float(element.get("lat")))
            for element in root.findall("node")
            if element.get("lon") is not None and element.get("lat") is not None
        }
        ways = {int(element.get("id", "0")): element for element in root.findall("way")}
        way_tags = {osm_id: _tags(element) for osm_id, element in ways.items()}
        cls.owners = {
            osm_id: _object_name("way", osm_id, way_tags[osm_id])
            for osm_id in ways
        }
        cls.records = []
        for osm_id, way in ways.items():
            tags = way_tags[osm_id]
            kind = _area_kind(tags)
            # The parent adds this one mapped outdoor sports_centre to the
            # sports records; it must not broaden that rule to indoor halls.
            if osm_id == 1528957969:
                kind = "sports_complex"
            if kind not in ("track", "court", "field", "sports_complex"):
                continue
            geometry = _clip(_polygon_from_way(way, nodes))
            if geometry is None:
                continue
            cls.records.append((kind, cls.owners[osm_id], tags, geometry))
        cls.geometries = {
            osm_id: _clip(_polygon_from_way(ways[osm_id], nodes))
            for osm_id in {member for _, _, members, _ in _EXPECTED.values() for member in members}
        }

        # These established landmark entries are deliberately unrelated to
        # the new court features and must survive the helper verbatim.
        cls.track_features = {
            _object_name("way", 1023821172, way_tags[1023821172]): {
                "id": "way/1023821172", "name": "东操场", "category": "named",
            },
            _object_name("way", 98865266, way_tags[98865266]): {
                "id": "way/98865266", "name": "中心操场", "category": "named",
            },
            "relation/13706665 西操场": {
                "id": "relation/13706665", "name": "西操场", "category": "named",
            },
        }
        cls.features = dict(cls.track_features)
        cls.builder = _BatchBuilder()
        cls.rendered = add_sports(cls.builder, cls.records, cls.features, object())
        cls.rendered_by_id = {
            int(owner.split(" ", 1)[0].split("/", 1)[1]): (kind, owner, tags, geometry)
            for kind, owner, tags, geometry in cls.rendered
            if owner.startswith("way/")
        }

    def test_real_member_groups_share_their_representative_feature(self):
        claimed = set()
        for anchor, (name, aliases, members, sports) in _EXPECTED.items():
            with self.subTest(anchor=anchor):
                self.assertIn(anchor, self.owners)
                feature = self.features[self.owners[anchor]]
                self.assertEqual(feature["id"], f"way/{anchor}")
                self.assertEqual(feature["category"], "teaching")
                self.assertEqual(feature["name"], name)
                self.assertEqual(feature["aliases"], list(aliases))
                self.assertEqual(feature["sports"], list(sports))
                self.assertTrue(feature["details"])
                for member in members:
                    self.assertNotIn(member, claimed)
                    self.assertIs(self.features[self.owners[member]], feature)
                    self.assertGreater(self.geometries[member].area, 0)
                claimed.update(members)
        actual = {
            feature["id"] for feature in self.features.values()
            if "sports" in feature
        }
        self.assertEqual(actual, {f"way/{anchor}" for anchor in _EXPECTED})

    def test_group_anchors_are_inside_real_playing_surfaces_near_group_centre(self):
        for anchor, (_, _, members, _) in _EXPECTED.items():
            with self.subTest(anchor=anchor):
                feature = self.features[self.owners[anchor]]
                point = Point(feature["courtXZ"])
                self.assertTrue(any(self.geometries[member].covers(point) for member in members))
                playable = unary_union([self.geometries[member] for member in members])
                self.assertLess(point.distance(playable.centroid), 35.0)

    def test_blue_outline_hit_areas_match_each_group_and_material_height(self):
        outline_keys = {
            key for key in self.builder.data if key[1] == "outline-teaching"
        }
        self.assertEqual(
            outline_keys,
            {(self.owners[anchor], "outline-teaching") for anchor in _EXPECTED},
        )
        for anchor, (_, _, members, _) in _EXPECTED.items():
            with self.subTest(anchor=anchor):
                triangles = np.asarray(
                    self.builder.data[self.owners[anchor], "outline-teaching"], dtype=float,
                )
                self.assertGreater(len(triangles), 0)
                self.assertTrue(np.allclose(triangles[:, :, 1], 0.13))
                playable = unary_union([self.geometries[member] for member in members])
                vertices = MultiPoint(triangles.reshape(-1, 3)[:, [0, 2]])
                self.assertTrue(playable.buffer(0.181).covers(vertices))

    def test_eastern_tennis_uses_all_ten_courts_and_official_provenance(self):
        feature = self.features[self.owners[1528957955]]
        self.assertEqual(feature["id"], "way/1528957955")
        self.assertEqual(
            feature["aliases"],
            ["东区网球场", "东网球场", "东操网球场", "韵苑网球中心", "华中科技大学东校区-网球场"],
        )
        self.assertEqual(
            feature["sources"][0],
            {
                "label": "2026年华中科技大学网球锦标赛 · 韵苑网球场",
                "url": "https://news.hust.edu.cn/info/1004/60129.htm",
            },
        )
        self.assertEqual(feature["sourceUrl"], "https://news.hust.edu.cn/info/1004/60129.htm")
        self.assertEqual(
            feature["sources"][1]["url"], "https://www.openstreetmap.org/way/1528957955",
        )

    def test_envelopes_do_not_become_oversized_courts_and_west_volleyball_is_corrected(self):
        for osm_id in (98867870, 103487620, 103487624, 103488143, 687893818, 1528957969):
            with self.subTest(osm_id=osm_id):
                self.assertEqual(self.rendered_by_id[osm_id][0], "sports_complex")
        for osm_id in (98867870, 103487620, 103487624, 103488143):
            self.assertNotIn(self.owners[osm_id], self.features)
        for osm_id in _ids(1013143263, 1013143270):
            kind, _, tags, _ = self.rendered_by_id[osm_id]
            self.assertEqual(kind, "court")
            self.assertEqual(tags["name"], "排球场")
            self.assertEqual(tags["sport"], "volleyball")

    def test_unrelated_or_untyped_pitches_receive_no_sports_identity(self):
        for osm_id in (
            103488147, 103488151, 104351113, 110404429,  # no defensible activity tag/name
            1023929903, 1040244804, 1040244805,          # affiliated-school grounds
            693124354, 1049100789,                        # neighbouring CUG grounds
        ):
            with self.subTest(osm_id=osm_id):
                self.assertIn(osm_id, self.rendered_by_id)
                self.assertNotIn(self.owners[osm_id], self.features)

    def test_aliases_are_specific_and_existing_track_landmarks_are_untouched(self):
        seen = set()
        generic = {"网球", "篮球", "排球", "足球", "网球场", "篮球场", "排球场", "足球场"}
        for anchor, (_, aliases, _, _) in _EXPECTED.items():
            feature = self.features[self.owners[anchor]]
            self.assertNotEqual(feature["name"], "网球场")
            for alias in aliases:
                canonical = "".join(unicodedata.normalize("NFKC", alias).lower().split())
                self.assertNotIn(canonical, seen)
                self.assertNotIn(alias, generic)
                seen.add(canonical)
        for owner, original in self.track_features.items():
            self.assertIs(self.features[owner], original)

    def test_return_preserves_all_source_records_and_owner_order(self):
        self.assertEqual(len(self.rendered), len(self.records))
        self.assertEqual(
            [record[1] for record in self.rendered],
            [record[1] for record in self.records],
        )


if __name__ == "__main__":
    unittest.main()
