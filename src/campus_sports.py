"""Evidence-led outdoor sports venues from the campus OSM extract.

The registry groups individually mapped playing surfaces into useful picking
identities without turning their larger, enclosing land-cover polygons into
oversized courts.  Geometry remains in the model's X/Z metre grid; final
terrain-aware label heights are deliberately left to the caller.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

from shapely.ops import nearest_points, unary_union


_TENNIS_NEWS = "https://news.hust.edu.cn/info/1004/60129.htm"
_OUTLINE_HALF_WIDTH = 0.18
_OUTLINE_Y = 0.13


@dataclass(frozen=True)
class _Venue:
    name: str
    members: tuple[int, ...]
    sports: tuple[str, ...]
    details: tuple[str, ...]
    aliases: tuple[str, ...] = ()
    source_url: str | None = None
    source_label: str = ""


def _ids(first: int, last: int) -> tuple[int, ...]:
    return tuple(range(first, last + 1))


# Every member is a real way in product/hust-campus-source.osm.gz.  The first
# member is the representative OSM identity used for the grouped feature.
# Directional west-campus groups are intentionally separate: their clusters
# are physically separated, so a single "西区篮球场" hit area would be vague.
_VENUES = (
    _Venue(
        "韵苑篮球场",
        _ids(1528957941, 1528957952),
        ("篮球",),
        ("韵苑生活区东侧的 12 片室外篮球场。",),
        ("东区篮球场", "东操篮球场"),
    ),
    _Venue(
        "韵苑网球场",
        _ids(1528957955, 1528957964),
        ("网球",),
        ("韵苑的 10 片室外网球场；2026 年校网球锦标赛在此举办。",),
        ("东区网球场", "东网球场", "东操网球场", "韵苑网球中心", "华中科技大学东校区-网球场"),
        _TENNIS_NEWS,
        "2026年华中科技大学网球锦标赛 · 韵苑网球场",
    ),
    _Venue(
        "韵苑排球场",
        _ids(1528957965, 1528957968),
        ("排球",),
        ("韵苑网球场东侧的 4 片室外排球场。",),
        ("东区排球场", "东操排球场"),
    ),
    _Venue(
        "韵苑五人制足球场",
        _ids(1528957953, 1528957954),
        ("足球",),
        ("韵苑的两片室外小型足球场，可用于五人制足球活动。",),
        ("东区五人制足球场", "韵苑小足球场"),
    ),
    _Venue(
        "东操场足球场",
        (1023821174,),
        ("足球",),
        ("位于东操场内的室外足球场。",),
        ("东区足球场", "东操足球场", "东足球场"),
    ),
    _Venue(
        "中心操场篮球场",
        (988817172, *_ids(1013775304, 1013775321)),
        ("篮球",),
        ("中心操场南侧和西侧的 19 片室外篮球场。",),
        ("中操篮球场", "中操场篮球场", "中心篮球场"),
    ),
    _Venue(
        "中心操场排球场",
        (988817193, *_ids(1013775299, 1013775303)),
        ("排球",),
        ("中心操场西侧的 6 片室外排球场。",),
        ("中操排球场", "中心排球场"),
    ),
    _Venue(
        "中心操场网球场",
        _ids(1023153578, 1023153582),
        ("网球",),
        ("中心操场东侧的 5 片室外网球场。",),
        ("中操网球场", "中心网球场"),
    ),
    _Venue(
        "中心操场足球场",
        (1023544701,),
        ("足球",),
        ("中心操场内的室外足球场。",),
        ("中操足球场", "中心足球场"),
    ),
    _Venue(
        "中心操场户外拓展场",
        (1528957969,),
        ("攀岩", "户外拓展"),
        ("中心操场附近的室外攀岩与户外拓展活动场地。",),
        ("中操户外拓展场", "中心操场攀岩场"),
    ),
    _Venue(
        "东一楼网球场",
        (103801724, 1015096765),
        ("网球",),
        ("东一楼西南侧的两片室外网球场，与韵苑及中心操场网球场分开定位。",),
    ),
    _Venue(
        "西操场东篮球场",
        _ids(1013143271, 1013143282),
        ("篮球",),
        ("西操场球类活动区东侧的 12 片室外篮球场。",),
        ("西区东篮球场",),
    ),
    _Venue(
        "西操场西篮球场",
        _ids(1013143283, 1013143288),
        ("篮球",),
        ("西操场球类活动区西侧的 6 片室外篮球场。",),
        ("西区西篮球场",),
    ),
    _Venue(
        "西操场排球场",
        _ids(1013143263, 1013143270),
        ("排球",),
        ("西操场西北侧的 8 片室外排球场。",),
        ("西区排球场", "西操排球场"),
    ),
    _Venue(
        "西操场东五人制足球场",
        _ids(1013143289, 1013143290),
        ("足球",),
        ("西操场东侧的两片室外小型足球场，可用于五人制足球活动。",),
        ("西区东五人制足球场",),
    ),
    _Venue(
        "西操场西五人制足球场",
        _ids(1013143291, 1013143292),
        ("足球",),
        ("西操场西侧的两片室外小型足球场，可用于五人制足球活动。",),
        ("西区西五人制足球场",),
    ),
    _Venue(
        "西操场足球场",
        (1023639994,),
        ("足球",),
        ("西操场内的室外足球场。",),
        ("西区足球场", "西操足球场", "西足球场"),
    ),
    _Venue(
        "西操场网球场",
        (687893818,),
        ("网球",),
        ("西操场西侧的室外网球场。",),
        ("西区网球场", "西操网球场", "西网球场"),
    ),
)

# These are enclosing land-cover polygons, not additional playable courts.
# They stay rendered as the paved complex below the real member surfaces, but
# do not acquire a second feature or generic court markings.
_EAST_ENVELOPES = frozenset({98867870, 103487620, 103487624, 103488143})
# The sole western tennis way is itself a multi-court envelope; it remains the
# representative feature because OSM has no separate member ways to adopt.
_COMPLEX_MEMBERS = frozenset({687893818, 1528957969})
# Only mapped playing surfaces (not the surrounding paved precincts) exclude
# older automated roof detections. The climbing site has its own structures.
OUTDOOR_PITCHES = frozenset(member for v in _VENUES for member in v.members if member != 1528957969)
_WEST_VOLLEYBALL = frozenset(_ids(1013143263, 1013143270))
_WAY_OWNER = re.compile(r"^way/(\d+)(?:\s|$)")


def _way_id(owner: str) -> int | None:
    match = _WAY_OWNER.match(owner)
    return int(match.group(1)) if match else None


def _court_xz(geometries) -> list[float]:
    """Return an interior point of a real playing surface nearest the group centre."""
    from east_campus_geometry import _polygons

    polygons = [polygon for geometry in geometries for polygon in _polygons(geometry)]
    centre = unary_union(polygons).centroid
    best_point = None
    best_distance = float("inf")
    for polygon in polygons:
        # A small inward buffer keeps the point playable even after the
        # two-decimal export rounding.  Tiny synthetic geometries still get a
        # valid interior representative point rather than a boundary vertex.
        interior = polygon.buffer(-0.35)
        if interior.is_empty:
            candidate = polygon.representative_point()
        else:
            candidate = nearest_points(interior, centre)[0]
        distance = candidate.distance(centre)
        if distance < best_distance:
            best_point = candidate
            best_distance = distance
    if best_point is None:
        raise ValueError("A registered sports venue has no polygonal playing surface")
    return [round(float(best_point.x), 2), round(float(best_point.y), 2)]


def _feature(spec: _Venue, geometries) -> dict:
    feature_id = f"way/{spec.members[0]}"
    map_source = {"label": "地图位置", "url": f"https://www.openstreetmap.org/{feature_id}"}
    sources = [map_source]
    if spec.source_url:
        sources.insert(0, {"label": spec.source_label, "url": spec.source_url})
    return {
        "id": feature_id,
        "category": "teaching",
        "name": spec.name,
        "aliases": list(spec.aliases),
        "details": list(spec.details),
        "sources": sources,
        "sourceUrl": sources[0]["url"],
        "sports": list(spec.sports),
        "courtXZ": _court_xz(geometries),
    }


def _add_outline(builder, owner: str, geometries) -> None:
    """Draw a narrow blue perimeter without consulting the ungraded terrain."""
    from east_campus_geometry import _surface

    playable = unary_union(geometries)
    outline = playable.boundary.buffer(_OUTLINE_HALF_WIDTH, quad_segs=1)
    if not outline.is_empty:
        _surface(builder, owner, "outline-teaching", outline, _OUTLINE_Y)


def add_sports(builder, sports_records, features, terrain):
    """Register grouped outdoor venues and return the records to render.

    ``sports_records`` contains ``(kind, owner, tags, geometry)`` tuples and is
    not mutated.  Every member owner references the same feature dictionary.
    ``terrain`` is accepted for the build pipeline's calling convention but is
    intentionally unused: this runs before site grading.  The parent derives
    each feature's terrain-aware centre Y from ``courtXZ`` after grading.
    """
    del terrain
    by_id = {}
    for record in sports_records:
        osm_id = _way_id(record[1])
        if osm_id is not None:
            by_id[osm_id] = record

    for spec in _VENUES:
        members = [by_id[osm_id] for osm_id in spec.members if osm_id in by_id]
        if not members:
            continue
        geometries = [record[3] for record in members]
        feature = _feature(spec, geometries)
        for _, owner, _, _ in members:
            features[owner] = feature
        representative = by_id[spec.members[0]][1]
        _add_outline(builder, representative, geometries)

    complex_ids = _EAST_ENVELOPES | _COMPLEX_MEMBERS
    rendered = []
    for kind, owner, tags, geometry in sports_records:
        osm_id = _way_id(owner)
        if osm_id in complex_ids:
            kind = "sports_complex"
        if osm_id in _WEST_VOLLEYBALL:
            # Name and dimensions consistently identify volleyball; preserving
            # basketball here would make _sport_for choose the wrong markings.
            tags = {**tags, "sport": "volleyball"}
            kind = "court"
        rendered.append((kind, owner, tags, geometry))
    return rendered


__all__ = ["add_sports"]
