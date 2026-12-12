"""Contract and edge tests for evidence-led campus feature classification."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET

from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from campus_features import classify
from campus_site import METRES_PER_LAT, METRES_PER_LON, ORIGIN_LAT, ORIGIN_LON, project


def _record(kind, osm_id, name="", geometry=None, **tags):
    if name:
        tags["name"] = name
    owner = f"{kind}/{osm_id}" + (f" {name}" if name else "")
    # Keep unrelated default footprints disjoint so containment tests only
    # exercise the explicitly supplied parent/part geometries.
    default_geometry = box(osm_id * 100, 0, osm_id * 100 + 20, 20)
    return kind, osm_id, owner, tags, geometry if geometry is not None else default_geometry


def _root(*pois):
    nodes = {}
    elements = []
    for osm_id, x, z, tags in pois:
        lon = ORIGIN_LON + x / METRES_PER_LON
        lat = ORIGIN_LAT - z / METRES_PER_LAT
        nodes[osm_id] = (lon, lat)
        attrs = " ".join(f'<tag k="{key}" v="{value}"/>' for key, value in tags.items())
        elements.append(f'<node id="{osm_id}">{attrs}</node>')
    return ET.fromstring("<osm>" + "".join(elements) + "</osm>"), nodes


class CampusFeatureTests(unittest.TestCase):
    def classify(self, records, pois=()):
        root, nodes = _root(*pois)
        return classify(root, nodes, records)

    def test_functional_and_teaching_annotations_require_identity_and_campus_boundary(self):
        root, nodes = _root((1,-100,-100,{}),(2,100,-100,{}),(3,100,100,{}),(4,-100,100,{}))
        way = ET.SubElement(root, "way", id="800")
        for ref in (1,2,3,4,1):
            ET.SubElement(way, "nd", ref=str(ref))
        campus = ET.SubElement(root, "relation", id="10717498")
        ET.SubElement(campus, "member", type="way", ref="800", role="outer")
        halls = [
            _record("relation",13_699_933, "西十二楼", box(-50,-20,-15,20), building="university"),
            _record("relation",20_970_638, geometry=box(10,0,40,20),building="university"),
            _record("way",104_635_265, "校史馆", box(1,30,10,50), building="yes"),
            _record("way",1338987944, "校史馆", box(210,230,260,250), building="yes"),
            _record("way",901, "西十二楼", box(35,-20,50,-10), building="yes"),
            _record("way",902, "西十教学楼附楼", box(-90,-80,-70,-60), building="yes"),
        ]
        features, ignored, _ = classify(root, nodes, halls)
        self.assertEqual(ignored, set())
        self.assertEqual(set(features), {r[2] for r in halls[:3]})
        self.assertEqual([features[r[2]]["category"] for r in halls[:3]], ["teaching","teaching","named"])
        self.assertTrue(any("公共教学楼" in s["label"] for s in features[halls[0][2]]["sources"]))
        self.assertIn("老机械厂", features[halls[2][2]]["details"][0])
        _, _, _, tags, _ = halls[2]
        moved = _record("way",104_635_265, "校史馆", box(101,10,120,30), **{k:v for k,v in tags.items() if k != "name"})
        self.assertFalse(classify(root, nodes, [moved])[0])

    def test_schools_campus_polygons_and_offices_are_not_classrooms(self):
        campus = _record("relation", 100, "华中科技大学", amenity="university", landuse="education")
        school = _record("way", 101, "东区幼儿园", building="yes", amenity="kindergarten")
        college = _record("way", 102, "环境学院", building="school", amenity="college")
        office = _record("way", 103, "财务处", building="office", office="administrative")
        south_office = _record("way", 104, "南三楼", building="yes", office="administrative")
        teaching_office = _record("way", 105, "东九教学楼管理处", building="office")
        features, ignored, _ = self.classify([campus, school, college, office, south_office, teaching_office])
        self.assertNotIn(campus[2], features)
        self.assertEqual(ignored, set())
        self.assertFalse(features)

    def test_dining_retail_and_external_businesses(self):
        records = [
            _record("way", 103_814_566, "韵苑学生食堂", building="食堂", **{"building:levels": "2"}),
            _record("way", 103_495_738, "西二食堂", building="yes", amenity="restaurant"),
            _record("way", 13_699_932, "会饮咖啡厅", building="yes"),
            _record("way", 103_813_877, "西学生超市", building="yes", shop="supermarket"),
            _record("way", 1_007_589_916, "中百仓储", building="yes", shop="supermarket"),
            _record("way", 1_462_095_267, "麦当劳", building="yes", amenity="fast_food"),
            _record("way", 1_462_095_268, "小骆川", building="yes", amenity="restaurant"),
            _record("way", 900, "未命名书店", building="yes", shop="books"),
            _record("way", 901, "", building="yes", shop="convenience"),
            _record("way", 902, "主校区图书馆", building="yes", amenity="library"),
            _record("way", 903, "", building="yes"),
        ]
        features, ignored, _ = self.classify(records)
        expected = {
            103_814_566: "dining", 103_495_738: "dining", 13_699_932: "dining",
            103_813_877: "shop", 1_007_589_916: "shop", 1_462_095_267: "dining",
            1_462_095_268: "dining", 900: "shop", 901: "shop",
        }
        self.assertEqual(ignored, set())
        for record in records[:-2]:
            self.assertEqual(features[record[2]]["category"], expected[record[1]])
        for record in records[-2:]:
            self.assertNotIn(record[2], features)
        self.assertEqual(features[records[8][2]]["name"], "商店")
        self.assertEqual(features[records[8][2]]["id"], "way/901")

    def test_student_dorm_precedence_civil_housing_and_parts(self):
        dorm = _record("way", 1_104_018_96, "紫菘公寓4栋", geometry=box(0, 0, 40, 40),
                       building="residential", operator="华中科技大学")
        dorm_part = _record("way", 2_000_001, geometry=box(0, 0, 20, 20), **{"building:part": "yes"})
        apartments = _record("way", 772_916_027, "高层小区6栋", geometry=box(100, 0, 140, 40),
                             building="apartments", residential="university", operator="华中科技大学")
        apartments_part = _record("way", 2_000_002, "A栋", geometry=box(100, 0, 120, 20),
                                  **{"building:part": "yes"})
        records = [
            dorm, dorm_part, apartments, apartments_part,
            _record("way", 110_401_145, "紫菘公寓16栋", building="apartments"),
            _record("way", 1_009_117_948, "博士生公寓1号", building="apartments", residential="university"),
            _record("way", 1_023_544_715, "韵苑一栋", building="residential"),
            _record("way", 103_495_744, "东九舍", building="residential"),
            _record("way", 105_249_713, "留学生宿舍", building="yes"),
            _record("way", 283_764_868, "研究生公寓9号楼", building="dormitory"),
            _record("way", 1_009_117_947, "2栋", building="apartments"),
            _record("way", 104_126_942, "喻园27/28/29单元", building="yes"),
            _record("way", 104_126_947, "博士后公寓1号", building="yes"),
            _record("way", 1_038_015_09, "教一舍", building="yes"),
            _record("way", 105_246_710, "厨工宿舍", building="dormitory"),
        ]
        features, ignored, _ = self.classify(records)
        for record in (dorm, dorm_part, *records[4:10]):
            self.assertEqual(features[record[2]]["category"], "dorm", record[2])
        self.assertEqual(features[dorm_part[2]]["id"], features[dorm[2]]["id"])
        self.assertEqual(features[dorm_part[2]]["name"], "紫菘公寓4栋")
        for record in (apartments, apartments_part, *records[10:]):
            self.assertIn(record[2], ignored, record[2])
            self.assertNotIn(record[2], features)
            self.assertNotEqual(features.get(record[2], {}).get("category"), "dorm")

    def test_university_operator_alone_is_not_evidence_of_student_housing(self):
        root, nodes = _root((1,-50,-50,{}),(2,50,-50,{}),(3,50,50,{}),(4,-50,50,{}))
        district = ET.SubElement(root, "way", id="50")
        for ref in (1,2,3,4,1):
            ET.SubElement(district, "nd", ref=str(ref))
        ET.SubElement(district,"tag",k="landuse",v="residential")
        zone_name = ET.SubElement(district,"tag",k="name",v="华中科技大学博士生公寓")
        flat = _record("way",51,"2栋",geometry=box(-10,-10,10,10),building="apartments",
                       residential="university",operator="华中科技大学")
        features, _, _ = classify(root,nodes,[flat])
        self.assertEqual(features[flat[2]]["category"], "dorm")
        zone_name.set("v", "喻园小区")
        features, ignored, _ = classify(root,nodes,[flat])
        self.assertNotIn(flat[2], features)
        self.assertIn(flat[2], ignored)

    def test_merchants_survive_removed_housing_as_points(self):
        housing = _record("way", 500, "高层小区8栋", geometry=box(0, 0, 40, 40),
                          building="apartments")
        housing_shop = _record("way", 501, "住宅底商", geometry=box(100, 0, 140, 40),
                               building="apartments", shop="convenience")
        pois = [
            (9001, 10, 10, {"name": "优选便利店", "shop": "convenience"}),
            (9002, 20, 10, {"name": "社区餐厅", "amenity": "restaurant"}),
        ]
        features, ignored, points = self.classify([housing, housing_shop], pois)
        self.assertEqual(ignored, {housing[2], housing_shop[2]})
        self.assertEqual(features, {})
        by_id = {feature["id"]: (feature, x, z) for feature, x, z in points}
        self.assertEqual(by_id["node/9001"][0]["category"], "shop")
        self.assertEqual(by_id["node/9002"][0]["category"], "dining")
        self.assertEqual(by_id["way/501"][0]["category"], "shop")
        self.assertAlmostEqual(by_id["node/9001"][1], 10.0)
        self.assertAlmostEqual(by_id["node/9001"][2], 10.0)
        self.assertNotIn("way/500", by_id)

    def test_independent_named_pois_with_without_and_inside_footprints(self):
        shared = _record("way", 600, "综合商业楼", geometry=box(-50, -50, 50, 50),
                         building="retail", shop="mall")
        dining_building = _record("way", 601, "韵苑学生食堂", geometry=box(100, -20, 140, 20),
                                  building="食堂")
        pois = [
            (11_395_851_432, 0, 0, {"name": "7-Eleven", "shop": "convenience"}),
            (11_395_851_429, 10, 0, {"name": "呷哺呷哺", "amenity": "restaurant"}),
            (8_000_001, 500, 500, {"name": "独秀书房", "shop": "books"}),
            (1_124_764_142, 120, 0, {"name": "韵苑学生食堂", "amenity": "restaurant"}),
            (13_357_591_183, 0, 10, {"name": "环境科学与工程学院", "amenity": "college"}),
            (8_000_002, 20, 20, {"shop": "books"}),
        ]
        features, ignored, points = self.classify([shared, dining_building], pois)
        self.assertEqual(ignored, set())
        self.assertEqual(features[shared[2]]["category"], "shop")
        by_id = {feature["id"]: feature for feature, _, _ in points}
        self.assertEqual(by_id["node/11395851432"]["category"], "shop")
        self.assertEqual(by_id["node/11395851429"]["category"], "dining")
        self.assertEqual(by_id["node/8000001"]["category"], "shop")
        self.assertEqual(by_id["node/1124764142"]["category"], "dining")
        self.assertNotIn("node/13357591183", by_id)
        self.assertEqual(by_id["node/8000002"]["category"], "shop")
        self.assertEqual(by_id["node/8000002"]["name"], "未命名商铺")

    def test_floor_labels_are_not_osm_levels_or_building_heights(self):
        cases = [({'level':'-1'}, -1), ({'level':'0'}, 1), ({'level':'4'}, 5),
                 ({'addr:floor':'3'}, 3), ({'level:ref':'1F', 'level':'1'}, 1),
                 ({'building:levels':'5'}, None), ({'level':'0;1'}, None)]
        pois = [(i,0,0,dict(tags, name='餐厅', amenity='restaurant')) for i,(tags,_) in enumerate(cases,1)]
        _, _, points = self.classify([], pois)
        self.assertEqual([f.get('floor') for f,_,_ in points], [level for _,level in cases])

    def test_point_coordinates_use_nodes_argument_and_site_bounds(self):
        # _root stores inverse-projected coordinates; explicit expected values
        # guard accidental lon/lat (rather than X/Z) output ordering.
        pois = [
            (7001, -30, 45, {"name": "书店", "shop": "books"}),
            (7002, 10_000_000, 45, {"name": "范围外商店", "shop": "books"}),
        ]
        root, nodes = _root(*pois)
        _, _, points = classify(root, nodes, [])
        self.assertEqual(len(points), 1)
        feature, x, z = points[0]
        self.assertEqual(feature["id"], "node/7001")
        self.assertAlmostEqual(x, -30.0)
        self.assertAlmostEqual(z, 45.0)
        expected_x, expected_z = project(*nodes[7001])
        self.assertAlmostEqual(x, expected_x)
        self.assertAlmostEqual(z, expected_z)


if __name__ == "__main__":
    unittest.main()
