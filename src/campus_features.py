"""Bind confirmed uses to physical buildings inside HUST's main-campus boundary.
Merchants remain identifiable on either side of the boundary; uncertain buildings
stay in the background mesh without an atlas entry or a course anchor.
"""

from __future__ import annotations

from itertools import chain
import json
from pathlib import Path
from math import isfinite
import re
import unicodedata
import xml.etree.ElementTree as ET

from shapely import STRtree
from shapely.geometry import Point, Polygon

from campus_site import EAST, NORTH, SOUTH, WEST, project


_OSM = "https://www.openstreetmap.org"


def _course_buildings(product):
    timetable = json.loads((product / "hust-course-venues.json").read_text(encoding="utf-8"))
    ids = {venue["featureId"] for venue in timetable["venues"].values()}
    ids.update(row["featureId"] for row in timetable["offerings"] if row.get("featureId") and not row.get("online"))
    # The five elective filters omit some mapped classes, e.g. 思政选修课.
    public = json.loads((product.parent / "release/hust-bingyan-courses.json").read_text(encoding="utf-8"))
    ids.update(meeting["venueId"] for course in public["courses"] if not course.get("online")
               for group in course["classes"] for meeting in group["meetings"] if meeting["scope"] == "mapped")
    return ids


def _read_directory():
    product = Path(__file__).resolve().parents[1] / "product"
    directory = json.loads((product / "hust-building-directory.json").read_text(encoding="utf-8"))
    for filename in ("hust-east-academics.json", "hust-west-academics.json"):
        part = json.loads((product / filename).read_text(encoding="utf-8"))
        for group in ("sources", "buildings"):
            duplicates = directory[group].keys() & part[group].keys()
            if duplicates:
                raise ValueError(f"{filename}: duplicate {group}: {duplicates}")
            directory[group].update(part[group])
    # Resolve the building once, before its wings inherit its identity.
    for fid in _course_buildings(product) & directory["buildings"].keys():
        directory["buildings"][fid][1] = "teaching"
    return directory


_DIRECTORY = _read_directory()

_DINING_AMENITIES = {
    "bar", "biergarten", "cafe", "canteen", "fast_food", "food_court",
    "ice_cream", "juice_bar", "pub", "restaurant",
}
_CIVIL_BUILDINGS = {
    "apartments", "bungalow", "cabin", "detached", "house", "residential",
    "semidetached_house", "static_caravan", "terrace",
}
_NUMBER = "零〇一二三四五六七八九十百两0-9"
_STAFF_HOUSING_NAME = re.compile(
    rf"^(?:博士后公寓(?:[{_NUMBER}]+号)?|教[{_NUMBER}]+舍|厨工宿舍|"
    rf"(?:教职工|教工|职工)宿舍(?:[{_NUMBER}]+栋)?|.*教师公寓.*)$"
)
_CIVIL_NAME = re.compile(
    rf"^(?:喻园[{_NUMBER}]+(?:[/／、][{_NUMBER}]+)*单元|喻园[{_NUMBER}]+#|"
    rf"高层小区[{_NUMBER}]+栋|关东公寓[A-Za-z]|住宅楼?|居民住宅|"
    rf".*(?:住宅小区|家属院|家属楼).*)$"
)
_STUDENT_NAMED_RESIDENCE = re.compile(
    rf"^(?:韵苑[{_NUMBER}]+栋|紫菘公寓[{_NUMBER}]+栋|"
    rf"[东南西][{_NUMBER}]+(?:舍|宿舍)|研[{_NUMBER}]+栋)$"
)
_NON_CLASSROOM_SUFFIX = re.compile(r"配电|仓库|车棚|厕所|卫生间|门房|管理处|办公室|办公楼")
_DINING_NAME = re.compile(r"食堂|餐厅|饭店|酒楼|咖啡厅|咖啡馆|美食广场|小吃|快餐")
_SHOP_NAME = re.compile(r"超市|书店|便利店|百货|商店|商铺|商店街|专卖店|体验店|营业厅|药房")


def _normalise(value: str | None) -> str:
    value = unicodedata.normalize("NFKC", value or "")
    return re.sub(r"[\s_\-—–·]", "", value)


def _values(tags: dict[str, str], key: str) -> set[str]:
    return {part.strip().lower() for part in tags.get(key, "").split(";") if part.strip()}


def _mapped_name(tags: dict[str, str], *, operator: bool = True) -> str:
    keys = ("name", "brand", "operator") if operator else ("name", "brand")
    for key in keys:
        value = tags.get(key, "").strip()
        if value:
            return value
    return ""


def _osm_url(kind: str, osm_id: int) -> str:
    return f"{_OSM}/{kind}/{osm_id}"


def _student_dormitory(tags: dict[str, str]) -> bool:
    name = _normalise(tags.get("name"))
    buildings = _values(tags, "building") | _values(tags, "building:part")
    # 博士后/教工/厨工住宿不是学生宿舍，即使来源误用了 dormitory。
    if _STAFF_HOUSING_NAME.fullmatch(name) or _CIVIL_NAME.fullmatch(name):
        return False
    # Explicit student use wins over the ambiguous word 公寓.
    if "dormitory" in buildings or tags.get("residential") == "student":
        return True
    if _STUDENT_NAMED_RESIDENCE.fullmatch(name):
        return True
    if re.search(r"学生|研究生|博士生|留学生", name) and re.search(r"宿舍|公寓|寝室", name):
        return True
    return name in {"友谊公寓", "虹景公寓", "洪景公寓"}


def _civil_housing(tags: dict[str, str]) -> bool:
    buildings = _values(tags, "building") | _values(tags, "building:part")
    name = _normalise(tags.get("name"))
    return bool(buildings & _CIVIL_BUILDINGS) or tags.get("residential") in {"university", "apartments"} or bool(
        _CIVIL_NAME.fullmatch(name) or _STAFF_HOUSING_NAME.fullmatch(name)
    )


def _dining(tags: dict[str, str]) -> bool:
    if _values(tags, "amenity") & _DINING_AMENITIES:
        return True
    buildings = _values(tags, "building")
    if buildings & {"canteen", "restaurant", "food_court", "食堂"}:
        return True
    name = _normalise(tags.get("name"))
    return bool(_DINING_NAME.search(name)) and not bool(_NON_CLASSROOM_SUFFIX.search(name))


def _shopping(tags: dict[str, str]) -> bool:
    shops = _values(tags, "shop")
    if shops - {"no", "vacant", "closed", "disused"}:
        return True
    if "marketplace" in _values(tags, "amenity"):
        return True
    return bool(_SHOP_NAME.search(_normalise(tags.get("name"))))


def _merchant_category(tags: dict[str, str]) -> str | None:
    if _dining(tags):
        return "dining"
    if _shopping(tags):
        return "shop"
    return None


def _metadata_details(tags: dict[str, str]) -> list[str]:
    details = []
    for key, label in (("building:levels", "地上层数"), ("level", "所在楼层（地图层号）"),
                       ("operator", "运营方"), ("brand", "品牌"), ("opening_hours", "地图记录的营业时间")):
        if tags.get(key):
            details.append(f"{label}：{tags[key]}。")
    address = " ".join(tags[key] for key in ("addr:street", "addr:housenumber", "addr:place", "addr:unit") if tags.get(key))
    if address:
        details.append(f"地址：{address}。")
    if tags.get("name:en", "").strip():
        details.append(f"英文名：{tags['name:en'].strip()}。")
    return details


def _feature(kind, osm_id, tags, name, category, description, references=()):
    fid = f"{kind}/{osm_id}"
    sources = [{"label": label, "url": url} for label, url in
               (_DIRECTORY["sources"][key] for key in references)]
    sources.append({"label": "地图位置", "url": _osm_url(kind, osm_id)})
    return {"id": fid, "name": name, "category": category,
            "details": [description, *_metadata_details(tags)], "sources": sources,
            "sourceUrl": sources[0]["url"]}


def _listed_building(kind, osm_id, tags, point, boundary):
    record = _DIRECTORY["buildings"].get(f"{kind}/{osm_id}")
    if record is None or boundary is None or not boundary.covers(point):
        return None
    name, category, description, references = record
    fid = f"{kind}/{osm_id}"
    rooms = _DIRECTORY["labRooms"].get(fid)
    if rooms:
        references = [*references, "labRooms"]
    feature = _feature(kind, osm_id, tags, name, category, description, references)
    if rooms:
        feature["details"].insert(1, f"实验室（2024 年公示）：{rooms}。")
    if fid == 'way/105248532':
        feature['sports'] = ['健美', '体适能']
    elif fid == 'way/103495766':
        feature['sports'] = ['羽毛球']
    alternatives = _DIRECTORY["aliases"].get(fid)
    if alternatives:
        feature["aliases"] = alternatives
    return feature


_RETAIL = {"books": "书店", "convenience": "便利店", "supermarket": "超市",
           "bakery": "烘焙店", "clothes": "服装店", "optician": "眼镜店",
           "mall": "购物中心", "mobile_phone": "手机店", "hairdresser": "理发店"}
_FOOD = {"cafe": "咖啡馆", "fast_food": "快餐店", "restaurant": "餐厅",
         "canteen": "食堂", "food_court": "餐饮区", "ice_cream": "冰品店"}


def _merchant_description(category, name, tags):
    if category == "shop":
        return _RETAIL.get(tags.get("shop"), "零售商户") + "。"
    return ("学生食堂" if "食堂" in name else _FOOD.get(tags.get("amenity"), "餐饮场所")) + "。"


def _building_semantics(tags: dict[str, str], zone: str = ""):
    """Return (category, display name, purpose), or an ignore marker for housing."""
    name = _mapped_name(tags, operator=False)
    known_civil = _STAFF_HOUSING_NAME.fullmatch(_normalise(name)) or _CIVIL_NAME.fullmatch(_normalise(name))
    residence = _civil_housing(tags)
    if _student_dormitory(tags) or (zone and residence and not known_civil and _student_zone(zone)):
        return "dorm", name or ((zone + " · 学生宿舍") if zone else "学生宿舍（未标楼号）"), (
            f"{zone}生活区的学生宿舍。" if zone and _student_zone(zone) and not zone.endswith("公寓") else "供在校学生住宿。")
    if residence or (zone and not _student_zone(zone) and tags.get("building") == "yes" and
                     not name and not any(tags.get(k) for k in ("amenity", "shop", "office", "leisure", "tourism"))):
        return "ignored", name, ""

    category = _merchant_category(tags)
    if category:
        name = name or ("未命名餐饮店" if category == "dining" else "商店")
        return category, name, _merchant_description(category, name, tags)
    return None


def _representative_point(geometry):
    if geometry is None or geometry.is_empty:
        return None
    point = geometry.representative_point()
    return float(point.x), float(point.y)


def _is_part(tags: dict[str, str]) -> bool:
    return bool(tags.get("building:part"))


def _inherit_parent_semantics(records, features: dict, ignored: set[str]) -> None:
    """Color/remove unnamed and named parts with their actual parent building.

    A part with its own semantic evidence has already been classified and is not
    overwritten.  The smallest containing parent wins for nested OSM relations.
    """
    parts = [(index, record) for index, record in enumerate(records)
             if _is_part(record[3]) and record[2] not in features and record[2] not in ignored]
    parents = [(index, record) for index, record in enumerate(records)
               if record[3].get("building") and not _is_part(record[3])]
    if not parts or not parents:
        return
    geometries = [record[4] for _, record in parents]
    tree = STRtree(geometries)
    for _, part in parts:
        kind, osm_id, owner, tags, geometry = part
        if geometry is None or geometry.is_empty or geometry.area <= 0:
            continue
        candidates = []
        for raw_index in tree.query(geometry):
            parent_index, parent = parents[int(raw_index)]
            parent_geometry = parent[4]
            fraction = parent_geometry.intersection(geometry).area / geometry.area
            if fraction >= 0.55:
                candidates.append((parent_geometry.area, parent_index, parent))
        if not candidates:
            continue
        _, _, parent = min(candidates, key=lambda item: (item[0], item[1]))
        parent_owner = parent[2]
        if parent_owner in ignored:
            ignored.add(owner)
            continue
        parent_feature = features.get(parent_owner)
        if parent_feature is None:
            continue
        features[owner] = parent_feature


def _merchant_point_from_ignored(kind: str, osm_id: int, tags: dict[str, str], geometry):
    category = _merchant_category(tags)
    if category is None:
        return None
    point = _representative_point(geometry)
    if point is None:
        return None
    name = _mapped_name(tags, operator=False) or ("餐饮场所" if category == "dining" else "商店")
    feature = _feature(kind, osm_id, tags, name, category, _merchant_description(category, name, tags))
    return feature, point[0], point[1]


def _shop_level(tags):
    # Floor labels are human-readable; only OSM's numeric level starts at zero.
    label = (tags.get('level:ref') or tags.get('addr:floor') or '').strip().upper()
    if label:
        match = re.fullmatch(r'(B|-)?([1-9]\d?)(?:F|层|楼)?', label)
        return int(match[2]) * (-1 if match[1] else 1) if match else None
    level = tags.get('level', '')
    if re.fullmatch(r'-?\d{1,2}', level):
        return int(level) + (int(level) >= 0)
    return None


# Store numbers verified separately from the OSM building geometry. A/B/C
# indicate wings, not floors. Retain original IDs so saved reviews stay linked.
_BAISHENG = {
    11395851428: ('汉堡王华中科技大学店', 'A1-1', '暂停营业'),
    11395851430: ('排档江湖华科店', 'B6', None),
    11395851431: ('周麻婆华中科技大学东校区店', 'B5', None),
    11395851432: ('7-ELEVEn华科店', None, None),
    11395851433: ('吉野家华中科技大学店', 'C1', None),
    11395851434: ('氧气层华科店', 'C4', None),
}


def _baidu(query):
    return {'label': '百度地图', 'url': 'https://map.baidu.com/search/' + query}


# Baidu Maps address checks, 2026-12-12. Coordinates anchor the plan cells
# on the corresponding OSM rooftop; lease boundaries are not surveyed.
# Rows: existing feature ID or new slug, name, x, z, public floor, unit, category.
_TENANTS = {
    1228820963: ('东区百盛园', (
        ('baisheng-tea', '祝芝兰手作东方茶', 64, 438, None, '', 'dining'),
        ('baisheng-skewer', '夸父炸串', 53, 438, None, 'B5', 'dining'),
    )),
    1228820964: ('东区百盛园', (
        ('baisheng-coffee', '瑞幸咖啡（百盛园店）', 78, 452, 1, '2', 'dining'),
    )),
    103495735: ('喻见菘邻里', (
        ('song-pastry', '泸溪河桃酥', -2313, 32, 1, '107', 'dining'),
        ('song-light', '中百芊爽', -2317, 45, 1, '芊爽小站', 'dining'),
        ('song-grill', '夏威驿·国民西餐', -2311, 39, 2, '', 'dining'),
    )),
    105246714: ('喻见菘邻里', (
        ('song-coffee', '瑞幸咖啡（菘邻里店）', -2281, 46, 2, '01', 'dining'),
        ('song-chagee', '霸王茶姬', -2279, 54, 1, '102', 'dining'),
        ('song-pizza', '达美乐比萨', -2272, 47, 1, '', 'dining'),
        ('song-subway', '赛百味', -2270, 55, 1, '105', 'dining'),
        ('song-copy', '宏伟广告图文', -2277, 61, 3, '', 'shop'),
        ('song-beef', '大犇丼牛肉饭', -2275, 69, 4, '', 'dining'),
    )),
    110401145: ('紫菘公寓16栋', (
        ('zisong-today', '今天便利店（紫菘店）', -2547, 367, 1, '11', 'shop'),
    )),
    104126970: ('喻园步行街', (
        ('yuyuan-coffee', '瑞幸咖啡（喻园店）', -675.2, -53.4, 1, '14', 'dining'),
    )),
    1023153567: ('喻园食堂', (
        ('yuyuan-mcd', '麦当劳（华科喻园店）', -1576, -153, None, '', 'dining'),
    )),
    674170501: ('光谷世界城广场', (
        ('plaza-lai', '来菜·湖北头牌藕汤', -2495, 962, 5, 'GC529–530', 'dining'),
        ('plaza-longge', '龍歌自助小火锅', -2497, 974, -1, '', 'dining'),
        ('node/7554097977', '海底捞火锅', -2429, 938, 5, '', 'dining'),
    )),
}


def _place_tenants(points, host_id, footprint):
    area, tenants = _TENANTS[host_id]
    for key, name, x, z, floor, unit, category in tenants:
        if not footprint.covers(Point(x, z)):
            continue
        fid = key if '/' in key else 'tenant/' + key
        address = [area]
        if floor:
            address.append(f'{floor} 楼' if floor > 0 else f'B{-floor}')
        if unit:
            address.append(unit + (' 号铺' if unit.isdigit() else ''))
        if key == 'baisheng-skewer':
            address.append('周麻婆店内')
        source = _baidu('武汉' + area + name.split('（')[0])
        feature = dict(id=fid, name=name, category=category, sources=[source], sourceUrl=source['url'],
                       aliases=[area + name], details=[' · '.join(address)])
        if floor:
            feature['floor'] = floor
        if unit:
            feature['unit'] = unit
        points[fid] = (feature, float(x), float(z))


def _node_points(root: ET.Element, nodes: dict[int, tuple[float, float]], boundary):
    result = []
    poi_keys = ("amenity", "shop", "office", "craft", "tourism", "leisure", "healthcare", "building")
    for element in chain(root.iterfind("node"), root.iterfind("way")):
        try:
            osm_id = int(element.get("id", "0"))
        except ValueError:
            continue
        tags = {tag.get("k", ""): tag.get("v", "") for tag in element.findall("tag")}
        if not any(tags.get(key) for key in poi_keys):
            continue
        merchant = _merchant_category(tags)
        name = _mapped_name(tags, operator=False)
        kind = element.tag
        listed = f"{kind}/{osm_id}" in _DIRECTORY["buildings"]
        if not merchant and not listed and not _student_dormitory(tags):
            continue
        if not name and merchant:
            name = "未命名餐饮店" if merchant == "dining" else "未命名商铺"
        if kind == "way":
            if tags.get("building") or tags.get("building:part") or not (merchant or listed):
                continue
            refs = [int(nd.get("ref")) for nd in element.iterfind("nd")]
            if len(refs) < 4 or refs[0] != refs[-1] or not all(ref in nodes for ref in refs):
                continue
            interior = Polygon([nodes[ref] for ref in refs]).representative_point()
            lon, lat = interior.x, interior.y
        elif osm_id in nodes:
            lon, lat = nodes[osm_id]
        else:
            continue
        if not all(isfinite(value) for value in (lon, lat)):
            continue
        if not (WEST <= lon <= EAST and SOUTH <= lat <= NORTH):
            continue

        # Merchant nodes remain independent even inside a dormitory or an
        # excluded civil-housing footprint.  This is what disambiguates tenants.
        x, z = project(lon, lat)
        if listed:
            feature = _listed_building(kind, osm_id, tags, Point(x, z), boundary)
            if feature is None:
                continue
        elif merchant:
            feature = _feature(kind, osm_id, tags, name, merchant, _merchant_description(merchant, name, tags))
            if floor := _shop_level(tags):
                feature['floor'] = floor
            if kind == 'node' and osm_id in _BAISHENG:
                query, unit, status = _BAISHENG[osm_id]
                feature['sources'].insert(0, _baidu(query))
                feature['aliases'] = ['百盛园' + name]
                if unit:
                    feature['unit'] = unit
                    feature['aliases'].append('百盛园' + unit)
                address = '东区百盛园' + (f' · {unit} 铺' if unit else '')
                feature['details'][0] = address + (f' · {status}' if status else '')
                if status:
                    feature['unavailable'] = status
        else:
            feature = _feature(kind, osm_id, tags, name or "学生宿舍", "dorm", "供在校学生住宿。")
        result.append((feature, float(x), float(z)))
    return result


def _student_zone(name):
    return bool(re.search(r"韵苑|沁苑|紫菘学生|友谊公寓|研究生公寓|博士生公寓|学生宿舍", name))


def _districts(root, nodes):
    # "residential=university" describes university housing, including faculty
    # neighbourhoods. Only an identified student compound establishes student use.
    from east_campus_geometry import _polygon_from_way, _relation_geometry
    ways = {int(e.get("id")): e for e in root.iterfind("way")}
    districts = []
    for e in chain(ways.values(), root.iterfind("relation")):
        tags = {t.get("k"): t.get("v") for t in e.iterfind("tag")}
        if tags.get("landuse") != "residential" or not tags.get("name"):
            continue
        geom = _polygon_from_way(e, nodes) if e.tag == "way" else _relation_geometry(e, ways, nodes)
        if geom is not None and not geom.is_empty:
            districts.append((geom, tags["name"]))
    tree = STRtree([geom for geom, _ in districts])
    def lookup(footprint):
        matches = tree.query(footprint.representative_point(), predicate="within")
        return districts[min(matches, key=lambda i: districts[i][0].area)][1] if len(matches) else ""
    main = root.find("relation[@id='10717498']")
    boundary = _relation_geometry(main, ways, nodes) if main is not None else None
    return lookup, boundary


def classify(root, nodes, building_records):
    """Return semantic features, ignored mesh owners, and independent POI points.

    ``building_records`` entries are ``(kind, id, full_mesh_owner, tags, XZ
    geometry)``.  Owner strings are used verbatim so callers never need to
    reconstruct names.  Only identifiable civil housing is ignored; unnamed,
    otherwise unclassified background buildings are intentionally untouched.
    """
    records = building_records
    housing_zone, boundary = _districts(root, nodes)
    features: dict[str, dict] = {}
    ignored: set[str] = set()
    points: dict[str, tuple[dict, float, float]] = {}

    for record in records:
        kind, osm_id, owner, tags, geometry = record
        if not tags.get("building") and not tags.get("building:part"):
            # In particular, never turn an entire amenity=university campus or
            # school land-use polygon into a teaching building.
            continue
        fid = f"{kind}/{osm_id}"
        if fid in _DIRECTORY["buildings"]:
            listed = _listed_building(kind, osm_id, tags, geometry.representative_point(), boundary)
            if listed:
                features[owner] = listed
            continue
        zone = housing_zone(geometry) if _civil_housing(tags) or tags.get("building") == "yes" else ""
        semantic = _building_semantics(tags, zone)
        if semantic is None:
            continue
        category, name, evidence = semantic
        if category == "ignored":
            ignored.add(owner)
            merchant_point = _merchant_point_from_ignored(kind, osm_id, tags, geometry)
            if merchant_point is not None:
                points[merchant_point[0]["id"]] = merchant_point
            continue
        features[owner] = _feature(kind, osm_id, tags, name, category, evidence)

    _inherit_parent_semantics(records, features, ignored)
    modeled = {f["id"] for f in features.values()}
    for point in _node_points(root, nodes, boundary):
        if point[0]["id"] in modeled:
            continue
        points.setdefault(point[0]["id"], point)
    # Resolve the precinct name to the parent, not a fictitious extra shop.
    for kind, osm_id, owner, _, footprint in records:
        if kind != 'way':
            continue
        # A verified ground-floor business can occupy an unlisted residence.
        if osm_id in _TENANTS:
            _place_tenants(points, osm_id, footprint)
        if owner in ignored:
            continue
        if osm_id == 1007360977 and owner in features:
            store = features[owner]
            store.update(name='新华书店（华中科技大学店）', details=['东一路，校工会西北侧，经营教材及图书。'])
            store['sources'].insert(0, _baidu('新华书店华中科技大学店'))
            store['sourceUrl'] = store['sources'][0]['url']
        if osm_id == 1228820963 and 'node/1197937984' in points:
            precinct, _, _ = points.pop('node/1197937984')
            precinct['buildingId'] = 'way/1228820963'
            precinct['details'] = ['启明路西侧的东区餐饮街区，北侧为 B 区，南侧为 A、C 区。']
            features[owner] = precinct
        if osm_id == 1228820964:
            # https://map.baidu.com/search/呷哺呷哺华中科技大学店 lists the old shop as closed or moved.
            points.pop('node/11395851429', None)
        if osm_id == 1228820965 and 'node/11395851434' in points:
            # C4 is toward the northeast of the C wing, not next to C1's south entrance.
            points['node/11395851434'] = (points['node/11395851434'][0], 54., 451.)
    ordered_points = [points[key] for key in sorted(points)]
    return features, ignored, ordered_points
