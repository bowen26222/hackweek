"""OSM-evidenced bridge decks, approaches and supports in local campus metres.

The source supplies centre lines, explicit bridge extents and layer/connectivity
metadata.  Deck levels, structural bays and open metal railings are deliberately
only modelling estimates; OSM ``layer`` is never interpreted as a height.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil, hypot
from typing import Callable

import numpy as np
import shapely
from shapely.geometry import GeometryCollection, LineString, MultiPolygon, Point, Polygon
from shapely.ops import linemerge, substring, unary_union


LAKEBRIDGE_OSM_ID = 1_228_820_957
_PEDESTRIAN = {"footway", "path", "cycleway", "pedestrian", "steps"}


@dataclass(frozen=True)
class RoadWay:
    """One clipped, simple part of an OSM highway way."""

    osm_id: int
    tags: dict[str, str]
    line: LineString
    width: float
    material: str
    refs: tuple[int, ...]


@dataclass
class BridgeResult:
    consumed_way_ids: set[int]
    approach_exclusions: dict[int, object]
    road_footprints: list[object]
    landmarks: dict
    stats: dict


@dataclass
class _Span:
    key: str
    records: list[RoadWay]
    line: LineString
    main: RoadWay
    terrain: object
    water: object
    area: Polygon | None = None
    stations: np.ndarray | None = None
    heights: np.ndarray | None = None
    bands: list[tuple[float, float, str, float]] = field(default_factory=list)
    support_rows: list[dict] = field(default_factory=list)
    approach_rows: list[dict] = field(default_factory=list)
    endpoint_errors: list[float] = field(default_factory=list)
    structure_start: float = 0.0
    structure_end: float = 0.0
    water_crossing: bool = False
    water_datum: float | None = None
    road_width: float = 0.0
    deck_width: float = 0.0

    @property
    def node(self) -> str:
        return f"bridge/{self.key}"

    @property
    def length(self) -> float:
        return float(self.line.length)

    def height(self, station: float) -> float:
        return float(np.interp(station, self.stations, self.heights))

    def frame(self, station: float):
        station = min(self.length, max(0.0, float(station)))
        point = self.line.interpolate(station)
        before = self.line.interpolate(max(0.0, station - 0.15))
        after = self.line.interpolate(min(self.length, station + 0.15))
        dx, dz = after.x - before.x, after.y - before.y
        length = max(1e-8, hypot(dx, dz))
        tangent = (dx / length, dz / length)
        normal = (-tangent[1], tangent[0])
        return point, tangent, normal


def _truthy(value: str | None) -> bool:
    return (value or "no").strip().lower() not in ("", "no", "false", "0", "none")


def _layer(tags: dict[str, str]) -> float:
    try:
        return float(tags.get("layer", "1"))
    except ValueError:
        return 1.0


def _polygons(geometry):
    if geometry is None or geometry.is_empty:
        return
    if isinstance(geometry, Polygon):
        if geometry.area > 0.01:
            yield geometry
    elif isinstance(geometry, (MultiPolygon, GeometryCollection)) or hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from _polygons(part)


def _lines(geometry):
    if geometry is None or geometry.is_empty:
        return
    if isinstance(geometry, LineString):
        if geometry.length > 0.05:
            yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from _lines(part)


def _reverse(line: LineString) -> LineString:
    return LineString(list(line.coords)[::-1])


def _height(terrain, x: float, z: float) -> float:
    return float(np.asarray(terrain.height(float(x), float(z))).reshape(-1)[0])


def _triangle(builder, node: str, material: str, a, b, c, normal=None):
    if normal is not None:
        ab = np.subtract(b, a)
        ac = np.subtract(c, a)
        if float(np.dot(np.cross(ab, ac), normal)) < 0:
            b, c = c, b
    builder.triangle(node, material, tuple(map(float, a)), tuple(map(float, b)), tuple(map(float, c)))


def _quad(builder, node: str, material: str, a, b, c, d, normal=None):
    _triangle(builder, node, material, a, b, c, normal)
    _triangle(builder, node, material, a, c, d, normal)


def _point_at(span: _Span, station: float, offset: float, y: float):
    point, _, normal = span.frame(station)
    return (point.x + normal[0] * offset, float(y), point.y + normal[1] * offset)


def _prism(
    builder,
    span: _Span,
    material: str,
    start: float,
    end: float,
    offset: float,
    width: float,
    bottom_start: float,
    bottom_end: float,
    top_start: float,
    top_end: float,
    suffix: str,
):
    """A straight eight-corner structural segment following the deck profile."""
    if end - start < 0.015 or top_start <= bottom_start or top_end <= bottom_end:
        return
    a0 = _point_at(span, start, offset - width * 0.5, bottom_start)
    b0 = _point_at(span, start, offset + width * 0.5, bottom_start)
    a1 = _point_at(span, end, offset - width * 0.5, bottom_end)
    b1 = _point_at(span, end, offset + width * 0.5, bottom_end)
    at0 = _point_at(span, start, offset - width * 0.5, top_start)
    bt0 = _point_at(span, start, offset + width * 0.5, top_start)
    at1 = _point_at(span, end, offset - width * 0.5, top_end)
    bt1 = _point_at(span, end, offset + width * 0.5, top_end)
    node = f"{span.node}/{suffix}"
    _quad(builder, node, material, at0, bt0, bt1, at1, (0, 1, 0))
    _quad(builder, node, material, a0, a1, b1, b0, (0, -1, 0))
    _quad(builder, node, material, a0, at0, at1, a1)
    _quad(builder, node, material, b0, b1, bt1, bt0)
    _quad(builder, node, material, a0, b0, bt0, at0)
    _quad(builder, node, material, a1, at1, bt1, b1)


def _cuboid(builder, node: str, material: str, center, tangent, along: float, across: float,
            bottom: float, top: float):
    if top <= bottom:
        return
    tx, tz = tangent
    nx, nz = -tz, tx
    cx, cz = center
    footprint = []
    for a, b in ((-1, -1), (-1, 1), (1, 1), (1, -1)):
        footprint.append((cx + tx * along * 0.5 * a + nx * across * 0.5 * b,
                          cz + tz * along * 0.5 * a + nz * across * 0.5 * b))
    low = [(x, float(bottom), z) for x, z in footprint]
    high = [(x, float(top), z) for x, z in footprint]
    _quad(builder, node, material, high[0], high[1], high[2], high[3], (0, 1, 0))
    _quad(builder, node, material, low[0], low[3], low[2], low[1], (0, -1, 0))
    for index in range(4):
        following = (index + 1) % 4
        _quad(builder, node, material, low[index], low[following], high[following], high[index])


def _surface_variable(builder, node: str, material: str, geometry, height_at: Callable, up=True):
    for polygon in _polygons(geometry):
        triangles = list(shapely.constrained_delaunay_triangles(polygon).geoms)
        if not triangles:
            continue
        longest = max(Point(*a).distance(Point(*b)) for triangle in triangles
                      for a, b in zip(list(triangle.exterior.coords), list(triangle.exterior.coords)[1:]))
        # Shared midpoint subdivision retains conforming triangle edges while
        # adding enough samples for a bridge's longitudinal vertical profile.
        depth = min(5, max(0, int(ceil(np.log2(longest / 4.0)))) if longest > 4.0 else 0)
        for triangle in triangles:
            level = [list(triangle.exterior.coords)[:3]]
            for _ in range(depth):
                refined = []
                for a, b, c in level:
                    ab = ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)
                    bc = ((b[0] + c[0]) * 0.5, (b[1] + c[1]) * 0.5)
                    ca = ((c[0] + a[0]) * 0.5, (c[1] + a[1]) * 0.5)
                    refined.extend(((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)))
                level = refined
            for coords in level:
                vertices = [(float(x), float(height_at(x, z)), float(z)) for x, z in coords]
                _triangle(builder, node, material, *vertices, normal=(0, 1 if up else -1, 0))


def _area_walls(builder, span: _Span, polygon: Polygon):
    node = f"{span.node}/deck-edge"
    for ring in [polygon.exterior, *polygon.interiors]:
        coords = list(ring.coords)
        for first, second in zip(coords, coords[1:]):
            if first == second:
                continue
            y0 = span.height(span.line.project(Point(*first)))
            y1 = span.height(span.line.project(Point(*second)))
            low0 = (first[0], y0 - 0.38, first[1])
            low1 = (second[0], y1 - 0.38, second[1])
            high0 = (first[0], y0 - 0.02, first[1])
            high1 = (second[0], y1 - 0.02, second[1])
            _quad(builder, node, "detail", low0, low1, high1, high0)


def _is_bridge(record: RoadWay) -> bool:
    tags = record.tags
    if not _truthy(tags.get("bridge")):
        return False
    return not (_truthy(tags.get("tunnel")) or _truthy(tags.get("culvert")) or
                tags.get("tunnel") == "culvert" or tags.get("waterway") == "culvert")


def _terminal_ref(record: RoadWay, node_points: dict[int, tuple[float, float]], start: bool):
    if not record.refs:
        return None
    ref = record.refs[0] if start else record.refs[-1]
    point = node_points.get(ref)
    if point is None:
        return None
    endpoint = record.line.coords[0] if start else record.line.coords[-1]
    return ref if hypot(point[0] - endpoint[0], point[1] - endpoint[1]) < 0.08 else None


def _straight_axis(line: LineString):
    coords = list(line.coords)
    dx = coords[-1][0] - coords[0][0]
    dz = coords[-1][1] - coords[0][1]
    if hypot(dx, dz) < 0.1 and len(coords) > 2:
        mid = len(coords) // 2
        dx = coords[mid + 1][0] - coords[mid - 1][0]
        dz = coords[mid + 1][1] - coords[mid - 1][1]
    length = max(1e-8, hypot(dx, dz))
    return (dx / length, dz / length)


def _sidewalk_match(road: RoadWay, walk: RoadWay) -> tuple[float, float] | None:
    if road.tags.get("highway") in _PEDESTRIAN or walk.tags.get("footway") != "sidewalk":
        return None
    if _layer(road.tags) != _layer(walk.tags):
        return None
    road_axis = _straight_axis(road.line)
    walk_axis = _straight_axis(walk.line)
    dot = road_axis[0] * walk_axis[0] + road_axis[1] * walk_axis[1]
    if abs(dot) < 0.94:
        return None
    road_mid = road.line.interpolate(0.5, normalized=True)
    walk_mid = walk.line.interpolate(0.5, normalized=True)
    dx, dz = walk_mid.x - road_mid.x, walk_mid.y - road_mid.y
    lateral = -road_axis[1] * dx + road_axis[0] * dz
    longitudinal = road_axis[0] * dx + road_axis[1] * dz
    if abs(lateral) < road.width * 0.45 or abs(lateral) > 22.0:
        return None
    if abs(longitudinal) > road.line.length * 0.22 + 2.0:
        return None
    ratio = walk.line.length / max(road.line.length, 0.1)
    if not 0.60 <= ratio <= 1.65:
        return None
    # Endpoint correspondence, rather than mere proximity, keeps nearby
    # independent footbridges out of a road/sidewalk group.
    road_start = Point(*road.line.coords[0])
    road_end = Point(*road.line.coords[-1])
    walk_ends = [Point(*walk.line.coords[0]), Point(*walk.line.coords[-1])]
    endpoint_error = min(max(road_start.distance(walk_ends[0]), road_end.distance(walk_ends[1])),
                         max(road_start.distance(walk_ends[1]), road_end.distance(walk_ends[0])))
    if endpoint_error > abs(lateral) + 5.0:
        return None
    score = abs(longitudinal) + abs(walk.line.length - road.line.length) * 0.2 + abs(lateral) * 0.25
    return score, lateral


def _group_records(records: list[RoadWay], node_points) -> list[list[RoadWay]]:
    candidates = [record for record in records if _is_bridge(record)]
    parent = list(range(len(candidates)))

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(a, b):
        a, b = root(a), root(b)
        if a != b:
            parent[b] = a

    # Explicit sidewalk mapping is the only cross-carriageway merge.  At most
    # one walk on either side is absorbed into a road deck.
    roads = [i for i, record in enumerate(candidates) if record.tags.get("highway") not in _PEDESTRIAN]
    walks = [i for i, record in enumerate(candidates) if record.tags.get("footway") == "sidewalk"]
    occupied: dict[int, set[int]] = {}
    matches = []
    for walk_index in walks:
        options = []
        for road_index in roads:
            match = _sidewalk_match(candidates[road_index], candidates[walk_index])
            if match is not None:
                options.append((match[0], road_index, match[1]))
        if options:
            score, road_index, lateral = min(options)
            matches.append((score, road_index, walk_index, lateral))
    for _, road_index, walk_index, lateral in sorted(matches):
        side = 1 if lateral > 0 else -1
        if side in occupied.setdefault(road_index, set()):
            continue
        union(road_index, walk_index)
        occupied[road_index].add(side)

    # Connected pieces of the same mapped carriageway are one continuous span.
    # Highway and layer checks prevent accidental merges at road crossings.
    terminals: dict[int, list[int]] = {}
    for index, record in enumerate(candidates):
        for start in (True, False):
            ref = _terminal_ref(record, node_points, start)
            if ref is not None:
                terminals.setdefault(ref, []).append(index)
    for indices in terminals.values():
        for first, second in zip(indices, indices[1:]):
            a, b = candidates[first], candidates[second]
            if (a.tags.get("highway") == b.tags.get("highway") and
                    _layer(a.tags) == _layer(b.tags) and
                    a.tags.get("name", "") == b.tags.get("name", "") and
                    a.tags.get("footway", "") == b.tags.get("footway", "")):
                union(first, second)

    groups: dict[int, list[RoadWay]] = {}
    for index, record in enumerate(candidates):
        groups.setdefault(root(index), []).append(record)
    return list(groups.values())


def _merged_main_line(records: list[RoadWay]) -> LineString | None:
    nonwalk = [r for r in records if r.tags.get("highway") not in _PEDESTRIAN]
    selected = nonwalk or records
    merged = linemerge(unary_union([r.line for r in selected])) if len(selected) > 1 else selected[0].line
    parts = list(_lines(merged))
    return max(parts, key=lambda line: line.length) if parts else None


def _make_bands(span: _Span):
    main = span.main
    half = main.width * 0.5
    road_min, road_max = -half, half
    walks = []
    if main.tags.get("highway") not in _PEDESTRIAN:
        mid = span.line.interpolate(0.5, normalized=True)
        _, tangent, normal = span.frame(span.length * 0.5)
        for record in span.records:
            if record is main or record.tags.get("footway") != "sidewalk":
                continue
            point = record.line.interpolate(0.5, normalized=True)
            offset = (point.x - mid.x) * normal[0] + (point.y - mid.y) * normal[1]
            walks.append((offset, record.width))
        for offset, width in walks:
            if offset < 0:
                road_min = min(road_min, offset + width * 0.5)
            else:
                road_max = max(road_max, offset - width * 0.5)
    if road_max <= road_min:
        road_min, road_max = -half, half
        walks = []
    span.road_width = road_max - road_min
    if main.tags.get("highway") in _PEDESTRIAN:
        span.bands = [(-half, half, "path", 0.0)]
        span.deck_width = main.width
        return
    bands = [(road_min, road_max, "road", 0.0)]
    for offset, width in sorted(walks):
        bands.append((offset - width * 0.5, offset + width * 0.5, "path", 0.14))
    bands.sort()
    span.bands = bands
    span.deck_width = max(end for _, end, _, _ in bands) - min(start for start, _, _, _ in bands)


def _stations(line: LineString, water) -> np.ndarray:
    values = {0.0, float(line.length)}
    spacing = 4.0 if line.length <= 160 else 8.0
    values.update(np.arange(0.0, line.length, spacing).tolist())
    values.update(line.project(Point(*coord)) for coord in line.coords)
    if water is not None and not water.is_empty:
        crossing = line.intersection(water)
        for part in _lines(crossing):
            for coord in (part.coords[0], part.coords[-1]):
                station = line.project(Point(*coord))
                values.update((station, max(0.0, station - 1.0), min(line.length, station + 1.0)))
    return np.asarray(sorted(value for value in values if 0 <= value <= line.length), dtype=float)


def _deck_profile(span: _Span):
    line = span.line
    span.stations = _stations(line, span.water)
    points = [line.interpolate(float(station)) for station in span.stations]
    ground = np.asarray([_height(span.terrain, point.x, point.y) for point in points])
    offset = 0.118 if span.main.material == "path" else 0.105
    baseline = np.linspace(ground[0] + offset, ground[-1] + offset, len(points))
    required = baseline.copy()
    span.water_crossing = bool(span.water is not None and not span.water.is_empty and
                               (line.intersection(span.water).length > 0.2 or
                                (span.area is not None and span.area.intersects(span.water))))
    if span.water_crossing:
        banks = []
        for station, point, elevation in zip(span.stations, points, ground):
            location = Point(point.x, point.y)
            if not span.water.covers(location) and span.water.distance(location) <= 2.0:
                banks.append(float(elevation))
        if not banks:
            banks = [float(ground[0]), float(ground[-1])]
        inside = [index for index, point in enumerate(points)
                  if span.water.covers(Point(point.x, point.y))]
        # The terrain contract exposes bed elevations, not a water-level field.
        # A 0.35 m bed allowance plus the median dry-bank sample gives a stable,
        # explicitly inferred local water datum without treating OSM layer as Y.
        bed_datum = max((float(ground[index]) for index in inside), default=-np.inf) + 0.35
        water_datum = max(float(np.median(banks)) - 0.03, bed_datum)
        span.water_datum = float(water_datum)
        freeboard = 0.42 if span.main.material == "path" else 0.58
        for index, point in enumerate(points):
            if span.water.covers(Point(point.x, point.y)):
                required[index] = max(required[index], water_datum + freeboard)
            else:
                required[index] = max(required[index], ground[index] + offset)
        max_grade = 0.10 if span.main.material == "path" else 0.075
    else:
        clearance = 5.2 if span.main.tags.get("bridge") == "viaduct" else (2.4 if span.main.material == "path" else 3.2)
        required = np.maximum(required, ground + clearance + offset)
        max_grade = 0.065
    # Lowest continuous envelope satisfying both clearance and maximum grade.
    heights = required.copy()
    for index in range(1, len(heights)):
        distance = span.stations[index] - span.stations[index - 1]
        heights[index] = max(heights[index], heights[index - 1] - max_grade * distance)
    for index in range(len(heights) - 2, -1, -1):
        distance = span.stations[index + 1] - span.stations[index]
        heights[index] = max(heights[index], heights[index + 1] - max_grade * distance)
    span.heights = heights


def _in_mapped_area(span: _Span, station: float) -> bool:
    return span.area is not None and span.structure_start - 0.02 <= station <= span.structure_end + 0.02


def _render_strip(span: _Span, builder):
    lower = min(start for start, _, _, _ in span.bands)
    upper = max(end for _, end, _, _ in span.bands)
    for start, end in zip(span.stations, span.stations[1:]):
        middle = (start + end) * 0.5
        if _in_mapped_area(span, middle):
            continue
        h0, h1 = span.height(start), span.height(end)
        _prism(builder, span, "detail", start, end, (lower + upper) * 0.5, upper - lower,
               h0 - 0.38, h1 - 0.38, h0 - 0.02, h1 - 0.02, "deck")
        for band_start, band_end, material, raise_y in span.bands:
            _prism(builder, span, material, start, end, (band_start + band_end) * 0.5,
                   band_end - band_start, h0 + raise_y - 0.025, h1 + raise_y - 0.025,
                   h0 + raise_y, h1 + raise_y, "paving")
        for offset in (lower, upper):
            _prism(builder, span, "detail", start, end, offset, 0.24,
                   h0 - 0.66, h1 - 0.66, h0 + 0.10, h1 + 0.10, "side-beam")
        # Raised curbs occur only at actual carriageway/walkway interfaces.
        if len(span.bands) > 1:
            for first, second in zip(span.bands, span.bands[1:]):
                if first[2] != second[2]:
                    _prism(builder, span, "detail", start, end, first[1], 0.14,
                           h0, h1, h0 + 0.18, h1 + 0.18, "curb")

    if span.area is not None:
        for polygon in _polygons(span.area):
            height_at = lambda x, z: span.height(span.line.project(Point(x, z)))
            _surface_variable(builder, f"{span.node}/deck", "detail", polygon,
                              lambda x, z: height_at(x, z) - 0.02)
            _surface_variable(builder, f"{span.node}/paving", span.main.material, polygon, height_at)
            _area_walls(builder, span, polygon)


def _continuous_handrail(builder, span: _Span, offset: float, start: float, end: float, raise_y: float):
    """One conforming long-span rail mesh, without a closed box every 2 m."""
    stations = [float(station) for station in span.stations if start < station < end]
    stations = [start, *stations, end]
    sections = []
    for station in stations:
        deck = span.height(station) + raise_y
        sections.append((
            _point_at(span, station, offset - 0.055, deck + 1.02),
            _point_at(span, station, offset + 0.055, deck + 1.02),
            _point_at(span, station, offset - 0.055, deck + 1.14),
            _point_at(span, station, offset + 0.055, deck + 1.14),
        ))
    node = f"{span.node}/handrail"
    for first, second in zip(sections, sections[1:]):
        a0, b0, at0, bt0 = first
        a1, b1, at1, bt1 = second
        _quad(builder, node, "metal", at0, bt0, bt1, at1, (0, 1, 0))
        _quad(builder, node, "metal", a0, a1, b1, b0, (0, -1, 0))
        _quad(builder, node, "metal", a0, at0, at1, a1)
        _quad(builder, node, "metal", b0, b1, bt1, bt0)
    for section, reverse in ((sections[0], False), (sections[-1], True)):
        a, b, at, bt = section
        if reverse:
            _quad(builder, node, "metal", a, at, bt, b)
        else:
            _quad(builder, node, "metal", a, b, bt, at)


def _render_rail_line(builder, span: _Span, offset: float, start=0.0, end=None, raise_y=0.0):
    end = span.length if end is None else end
    if end - start < 1.0:
        return
    long_span = span.structure_end - span.structure_start > 60.0
    # Short bridges retain the original 2 m detail.  Long spans use 4.75 m
    # balusters and a continuous profile-following handrail mesh.
    stations = np.arange(start, end, 4.75 if long_span else 2.0).tolist() + [end]
    if long_span:
        _continuous_handrail(builder, span, offset, start, end, raise_y)
    else:
        # Continuous handrail plus open vertical balusters; no unverified glass
        # or architectural style is inferred from a photograph.
        for a, b in zip(stations, stations[1:]):
            if _in_mapped_area(span, (a + b) * 0.5) and span.area is not None:
                continue
            h0, h1 = span.height(a) + raise_y, span.height(b) + raise_y
            _prism(builder, span, "metal", a, b, offset, 0.11,
                   h0 + 1.02, h1 + 1.02, h0 + 1.14, h1 + 1.14, "handrail")
    for station in stations:
        if _in_mapped_area(span, station) and span.area is not None:
            continue
        point, tangent, _ = span.frame(station)
        _, _, normal = span.frame(station)
        center = (point.x + normal[0] * offset, point.y + normal[1] * offset)
        deck = span.height(station) + raise_y
        _cuboid(builder, f"{span.node}/railing", "metal", center, tangent,
                0.10, 0.10, deck + 0.02, deck + 1.14)


def _render_area_rails(builder, span: _Span):
    if span.area is None:
        return
    for polygon in _polygons(span.area):
        for ring in [polygon.exterior, *polygon.interiors]:
            for first, second in zip(list(ring.coords), list(ring.coords)[1:]):
                dx, dz = second[0] - first[0], second[1] - first[1]
                length = hypot(dx, dz)
                if length < 1.0:
                    continue
                midpoint = Point((first[0] + second[0]) * 0.5, (first[1] + second[1]) * 0.5)
                station = span.line.project(midpoint)
                _, tangent, _ = span.frame(station)
                alignment = abs(dx / length * tangent[0] + dz / length * tangent[1])
                if alignment < 0.60:
                    continue
                post_spacing = 4.75 if span.structure_end - span.structure_start > 60.0 else 2.0
                count = max(1, ceil(length / post_spacing))
                y0 = span.height(span.line.project(Point(*first)))
                y1 = span.height(span.line.project(Point(*second)))
                # Side beams and handrails follow the explicit polygon edge.
                edge_span = _Span(key=span.key, records=span.records, main=span.main,
                                  line=LineString([first, second]), terrain=span.terrain, water=span.water,
                                  stations=np.asarray([0.0, length]), heights=np.asarray([y0, y1]))
                _prism(builder, edge_span, "detail", 0.0, length, 0.0, 0.24,
                       y0 - 0.66, y1 - 0.66, y0 + 0.10, y1 + 0.10, "side-beam")
                _prism(builder, edge_span, "metal", 0.0, length, 0.0, 0.11,
                       y0 + 1.02, y1 + 1.02, y0 + 1.14, y1 + 1.14, "handrail")
                for index in range(count + 1):
                    ratio = index / count
                    x = first[0] + dx * ratio
                    z = first[1] + dz * ratio
                    deck = y0 + (y1 - y0) * ratio
                    _cuboid(builder, f"{span.node}/railing", "metal", (x, z), (dx / length, dz / length),
                            0.10, 0.10, deck + 0.02, deck + 1.14)


def _render_supports(builder, span: _Span):
    start, end = span.structure_start, span.structure_end
    structural_length = max(0.0, end - start)
    if structural_length < 2.0:
        return
    if span.main.tags.get("bridge") == "viaduct":
        bay = 26.0
    elif span.water_crossing:
        bay = 22.0 if structural_length > 32.0 else structural_length
    else:
        bay = 24.0
    internal = []
    if structural_length >= 30.0:
        count = max(1, int(ceil(structural_length / bay)) - 1)
        internal = [start + structural_length * index / (count + 1) for index in range(1, count + 1)]
    offsets = [0.0]
    if span.road_width >= 4.0:
        offsets = [-span.road_width * 0.5 + 0.55, span.road_width * 0.5 - 0.55]
    elif span.deck_width >= 2.4:
        offsets = [-span.deck_width * 0.5 + 0.35, span.deck_width * 0.5 - 0.35]
    for station in internal:
        deck = span.height(station)
        for offset in offsets:
            point, tangent, normal = span.frame(station)
            x, z = point.x + normal[0] * offset, point.y + normal[1] * offset
            bed = _height(span.terrain, x, z)
            bottom = bed - 0.85
            top = deck - 0.30
            _cuboid(builder, f"{span.node}/pier", "detail", (x, z), tangent,
                    1.45 if span.main.tags.get("bridge") == "viaduct" else 1.10,
                    0.78, bottom, top)
            span.support_rows.append({
                "station_metres": round(station, 3), "x": round(x, 3), "z": round(z, 3),
                "bed_y": round(bed, 3), "bottom_y": round(bottom, 3), "top_y": round(top, 3),
                "embedment_metres": 0.85,
                "in_mapped_water": bool(span.water is not None and span.water.covers(Point(x, z))),
            })
    for station in (start, end):
        deck = span.height(station)
        point, tangent, _ = span.frame(station)
        ground = _height(span.terrain, point.x, point.y)
        width = max(1.0, span.deck_width - 0.45)
        _cuboid(builder, f"{span.node}/abutment", "detail", (point.x, point.y), tangent,
                0.85, width, ground - 0.55, deck - 0.28)


def _outgoing_options(record: RoadWay, ref: int, node_points):
    """Return both outgoing directions when a mapped junction is mid-way."""
    point = node_points.get(ref)
    if point is None:
        return []
    station = record.line.project(Point(*point))
    length = record.line.length
    if station <= 0.08:
        return [(record.line, _terminal_ref(record, node_points, False))]
    if length - station <= 0.08:
        return [(_reverse(record.line), _terminal_ref(record, node_points, True))]
    forward = substring(record.line, station, length)
    backward = _reverse(substring(record.line, 0.0, station))
    options = []
    if forward is not None and not forward.is_empty:
        options.append((forward, _terminal_ref(record, node_points, False)))
    if backward is not None and not backward.is_empty:
        options.append((backward, _terminal_ref(record, node_points, True)))
    return options


def _route_approach(span: _Span, source: RoadWay, start: bool, ref: int,
                    records: list[RoadWay], consumed: set[int], node_points, desired: float):
    source_coords = list(source.line.coords)
    if start:
        direction = (source_coords[0][0] - source_coords[1][0],
                     source_coords[0][1] - source_coords[1][1])
    else:
        direction = (source_coords[-1][0] - source_coords[-2][0],
                     source_coords[-1][1] - source_coords[-2][1])
    direction_length = max(1e-8, hypot(*direction))
    direction = (direction[0] / direction_length, direction[1] / direction_length)
    used = {record.osm_id for record in span.records}
    current_ref = ref
    current_tags = source.tags
    remaining = desired
    pieces = []
    connected_ids = []
    # Follow short connector ways through aligned junctions rather than ending
    # a ramp after a few centimetres with a large residual step.
    for _ in range(12):
        options = []
        for candidate in records:
            if (candidate.osm_id in consumed or candidate.osm_id in used or
                    current_ref not in candidate.refs or _truthy(candidate.tags.get("tunnel")) or
                    _truthy(candidate.tags.get("culvert"))):
                continue
            for line, end_ref in _outgoing_options(candidate, current_ref, node_points):
                if line.length < 0.05:
                    continue
                coords = list(line.coords)
                dx = coords[1][0] - coords[0][0]
                dz = coords[1][1] - coords[0][1]
                length = max(1e-8, hypot(dx, dz))
                alignment = direction[0] * dx / length + direction[1] * dz / length
                if not pieces and alignment < 0.15 and source.material != "path":
                    continue
                # Once a short footway connector reaches a mapped junction its
                # approach may turn onto the receiving path/road; requiring a
                # straight continuation would leave a vertical step there.
                score = (-alignment * (0.25 if pieces else 1.0) +
                         0.12 * (candidate.tags.get("highway") != current_tags.get("highway")) +
                         0.04 * (candidate.tags.get("name", "") != current_tags.get("name", "")))
                options.append((score, candidate, line, end_ref))
        if not options:
            break
        _, candidate, line, end_ref = min(options, key=lambda item: item[0])
        if line.length > remaining:
            line = substring(line, 0.0, remaining)
            end_ref = None
        pieces.append((candidate.osm_id, line))
        connected_ids.append(candidate.osm_id)
        used.add(candidate.osm_id)
        remaining -= line.length
        coords = list(line.coords)
        dx = coords[-1][0] - coords[-2][0]
        dz = coords[-1][1] - coords[-2][1]
        length = max(1e-8, hypot(dx, dz))
        direction = (dx / length, dz / length)
        current_tags = candidate.tags
        if remaining <= 0.05 or end_ref is None:
            break
        current_ref = end_ref
    if not pieces:
        return None, []
    coords = []
    for _, line in pieces:
        for coord in line.coords:
            if coords and hypot(coords[-1][0] - coord[0], coords[-1][1] - coord[1]) < 1e-7:
                continue
            coords.append(coord)
    return (LineString(coords) if len(coords) >= 2 else None), connected_ids


def _approach_line(builder, span: _Span, source: RoadWay, start: bool, connected_ids: list[int],
                   line: LineString, width: float, start_y: float):
    end_point = line.interpolate(1.0, normalized=True)
    surface_offset = 0.118 if source.material == "path" else 0.105
    end_y = _height(span.terrain, end_point.x, end_point.y) + surface_offset
    stations = _stations(line, None)
    approach = _Span(key=f"{span.key}/approach-{source.osm_id}-{'a' if start else 'b'}",
                     records=[source], main=source, line=line, terrain=span.terrain, water=span.water,
                     stations=stations, heights=np.linspace(start_y, end_y, len(stations)))
    for first, second in zip(stations, stations[1:]):
        h0, h1 = approach.height(first), approach.height(second)
        _prism(builder, approach, source.material, first, second, 0.0, width,
               h0 - 0.12, h1 - 0.12, h0, h1, "paving")
    grade = abs(end_y - start_y) / max(line.length, 0.01)
    span.approach_rows.append({
        "bridge_way_id": source.osm_id, "connected_way_id": connected_ids[0],
        "connected_way_ids": connected_ids,
        "length_metres": round(line.length, 3), "start_y": round(start_y, 4),
        "end_y": round(end_y, 4), "grade": round(grade, 5),
        "design_grade_limit": 0.10 if source.material == "path" else 0.075,
        "join_error_metres": 0.0, "terrain_end_error_metres": 0.0,
    })
    return line.buffer(width * 0.5 + 0.035, cap_style="flat", join_style="round")


def _render_approaches(builder, span: _Span, records: list[RoadWay], consumed: set[int], node_points):
    exclusions: dict[int, object] = {}
    terminal_ends = []
    for record in span.records:
        for start in (True, False):
            ref = _terminal_ref(record, node_points, start)
            if ref is not None:
                terminal_ends.append((record, start, ref))
    for source, start, ref in terminal_ends:
        # A ref internal to the merged carriageway is not an approach endpoint.
        sharing = [other for other in span.records if other is not source and ref in other.refs]
        if sharing:
            continue
        source_point = node_points[ref]
        station = span.line.project(Point(*source_point))
        start_y = span.height(station)
        if source.material == "path" and span.main.tags.get("highway") not in _PEDESTRIAN:
            start_y += 0.14
        ground = _height(span.terrain, *source_point) + (0.118 if source.material == "path" else 0.105)
        max_grade = 0.10 if source.material == "path" else 0.075
        minimum = 7.0 if span.water_crossing else 12.0
        desired = min(180.0, max(minimum, abs(start_y - ground) / max_grade + 2.0))
        line = None
        connected_ids = []
        for _ in range(4):
            line, connected_ids = _route_approach(span, source, start, ref, records, consumed,
                                                   node_points, desired)
            if line is None or line.length < 0.5:
                break
            endpoint = line.interpolate(1.0, normalized=True)
            end_ground = _height(span.terrain, endpoint.x, endpoint.y) + (
                0.118 if source.material == "path" else 0.105)
            needed = abs(start_y - end_ground) / max_grade
            if needed <= line.length + 0.05 or line.length < desired - 0.05 or desired >= 180.0:
                break
            desired = min(180.0, needed + 1.0)
        if line is None or line.length < 0.5:
            span.endpoint_errors.append(abs(start_y - ground))
            continue
        width = source.width
        if source is span.main and span.road_width > 0:
            width = span.road_width
        footprint = _approach_line(builder, span, source, start, connected_ids, line, width, start_y)
        for osm_id in connected_ids:
            exclusions[osm_id] = (footprint if osm_id not in exclusions else
                                  unary_union((exclusions[osm_id], footprint)))
        span.endpoint_errors.append(0.0)
    return exclusions


def _footprint(span: _Span):
    pieces = []
    if span.area is not None:
        pieces.append(span.area)
        outside = []
        if span.structure_start > 0.05:
            outside.append(substring(span.line, 0.0, span.structure_start))
        if span.length - span.structure_end > 0.05:
            outside.append(substring(span.line, span.structure_end, span.length))
        pieces.extend(line.buffer(span.deck_width * 0.5, cap_style="flat") for line in outside)
    else:
        pieces.append(span.line.buffer(span.deck_width * 0.5, cap_style="flat", join_style="round"))
    return unary_union(pieces)


def _unmatched_area_span(area_id: int, tags: dict, geometry: Polygon, terrain, water) -> _Span | None:
    rectangle = geometry.minimum_rotated_rectangle
    coords = list(rectangle.exterior.coords)[:4]
    edges = []
    for first, second in zip(coords, coords[1:] + coords[:1]):
        edges.append((Point(*first).distance(Point(*second)), first, second))
    length, first, second = max(edges)
    if length < 1.0:
        return None
    center = geometry.representative_point()
    dx, dz = second[0] - first[0], second[1] - first[1]
    scale = length / max(1e-8, hypot(dx, dz))
    start = (center.x - dx * 0.5 * scale, center.y - dz * 0.5 * scale)
    end = (center.x + dx * 0.5 * scale, center.y + dz * 0.5 * scale)
    line = LineString([start, end])
    record = RoadWay(area_id, tags, line, max(1.2, geometry.area / length), "path", ())
    span = _Span(key=f"area-{area_id}", records=[record], main=record, line=line,
                 terrain=terrain, water=water, area=geometry)
    _make_bands(span)
    _deck_profile(span)
    span.structure_start, span.structure_end = 0.0, span.length
    return span


def build_bridges(*, builder, records: list[RoadWay], areas: list[tuple[int, dict, Polygon]],
                  water, terrain, node_points: dict[int, tuple[float, float]]) -> BridgeResult:
    """Render all evidenced bridges once and return QA/road-exclusion metadata.

    ``areas`` must contain only ``man_made=bridge`` polygons.  Platforms, piers,
    culverts and tunnels never enter this function as bridge evidence.
    """
    rejected_areas = [item for item in areas
                      if item[1].get("man_made") != "bridge" or _truthy(item[1].get("tunnel"))
                      or _truthy(item[1].get("culvert"))]
    areas = [item for item in areas if item not in rejected_areas]
    groups = _group_records(records, node_points)
    spans: list[_Span] = []
    for index, group in enumerate(groups):
        line = _merged_main_line(group)
        if line is None:
            continue
        nonwalk = [record for record in group if record.tags.get("highway") not in _PEDESTRIAN]
        main = max(nonwalk or group, key=lambda record: (record.width, record.line.length))
        ids = sorted({record.osm_id for record in group})
        key = "-".join(map(str, ids)) if len(ids) <= 3 else f"{ids[0]}-group-{index}"
        span = _Span(key=key, records=group, main=main, line=line, terrain=terrain, water=water,
                     structure_end=line.length)
        _make_bands(span)
        _deck_profile(span)
        spans.append(span)

    # Explicit man_made=bridge extents take precedence over inferred buffers.
    # Assign each polygon once, preferring its mapped layer and greatest
    # centre-line containment; upper/lower roads remain independent.
    unmatched_areas = []
    for area_id, tags, geometry in areas:
        best = None
        for span in spans:
            if _layer(span.main.tags) != _layer(tags):
                continue
            length = span.line.intersection(geometry).length
            if length > 0.5 and (best is None or length > best[0]):
                best = (length, span)
        if best is None:
            unmatched_areas.append((area_id, tags, geometry))
            continue
        span = best[1]
        span.area = geometry
        crossing = span.line.intersection(geometry)
        stations = [span.line.project(Point(*coord)) for part in _lines(crossing) for coord in part.coords]
        if stations:
            span.structure_start, span.structure_end = min(stations), max(stations)
            old_stations, old_heights = span.stations, span.heights
            span.stations = np.asarray(sorted(set(old_stations.tolist()) |
                                              {span.structure_start, span.structure_end}))
            span.heights = np.interp(span.stations, old_stations, old_heights)
            if water is not None and not water.is_empty:
                span.water_crossing = span.water_crossing or geometry.intersects(water)

    for area_id, tags, geometry in unmatched_areas:
        for polygon in _polygons(geometry):
            span = _unmatched_area_span(area_id, tags, polygon, terrain, water)
            if span is not None:
                spans.append(span)

    consumed = {record.osm_id for span in spans for record in span.records if _is_bridge(record)}
    exclusions: dict[int, object] = {}
    footprints = []
    rows = []
    landmarks = {}
    for span in spans:
        if span.stations is None or span.heights is None:
            _deck_profile(span)
        _render_strip(span, builder)
        if span.area is None:
            lower = min(start for start, _, _, _ in span.bands)
            upper = max(end for _, end, _, _ in span.bands)
            for edge in (lower, upper):
                raised = any(abs(start - edge) < 0.01 and material == "path"
                             for start, _, material, _ in span.bands)
                _render_rail_line(builder, span, edge, raise_y=0.14 if raised else 0.0)
        else:
            _render_area_rails(builder, span)
        _render_supports(builder, span)
        for osm_id, geometry in _render_approaches(builder, span, records, consumed, node_points).items():
            exclusions[osm_id] = geometry if osm_id not in exclusions else unary_union((exclusions[osm_id], geometry))
        footprint = _footprint(span)
        footprints.append(footprint)
        mid = span.length * 0.5
        midpoint = span.line.interpolate(mid)
        mid_ground = _height(span.terrain, midpoint.x, midpoint.y)
        errors = [float(value) for value in span.endpoint_errors]
        row = {
            "osm_ids": sorted({record.osm_id for record in span.records}),
            "length_metres": round(span.length, 3),
            "structural_length_metres": round(span.structure_end - span.structure_start, 3),
            "deck_width_metres": round(span.deck_width, 3),
            "carriageway_width_metres": round(span.road_width, 3),
            "water_crossing": span.water_crossing,
            "inferred_water_y": (round(span.water_datum, 4) if span.water_datum is not None else None),
            "minimum_water_freeboard_metres": (round(min(
                (span.height(station) - span.water_datum for station in span.stations
                 if span.water.covers(span.line.interpolate(float(station)))),
                default=0.0), 4) if span.water_datum is not None else None),
            "explicit_extent_osm_id": next((area_id for area_id, _, geometry in areas if geometry is span.area), None),
            "supports": span.support_rows,
            "support_count": len(span.support_rows),
            "abutment_count": 2 if span.structure_end - span.structure_start >= 2.0 else 0,
            "approaches": span.approach_rows,
            "approach_count": len(span.approach_rows),
            "endpoint_errors_metres": [round(value, 5) for value in errors],
            "max_endpoint_error_metres": round(max(errors, default=0.0), 5),
            "midspan": {"x": round(midpoint.x, 3), "z": round(midpoint.y, 3),
                        "deck_y": round(span.height(mid), 4), "terrain_or_bed_y": round(mid_ground, 4)},
            "evidence": "OSM bridge-tagged centre line/shared sidewalk geometry" +
                        ("; explicit man_made=bridge extent" if span.area is not None else ""),
            "inferred": "terrain/bed-referenced deck elevations and water datum, paving widths between mapped walks, open railings, abutments and support bays",
        }
        rows.append(row)
        if LAKEBRIDGE_OSM_ID in row["osm_ids"]:
            landmarks["lakebridge"] = {
                "name": "喻家路跨水桥",
                "center": [float(midpoint.x), float(span.height(mid)), float(midpoint.y)],
                "osm_id": LAKEBRIDGE_OSM_ID,
                "mesh_owner": span.node,
                "source_osm_ids": row["osm_ids"],
                "identity_basis": "OSM way/1228820957 name=喻家路, its water crossing and two mapped parallel sidewalks; descriptive label, not a surveyed proper bridge name",
            }

    skipped = {
        "tunnel_or_culvert_way_count": len({record.osm_id for record in records
                                             if _truthy(record.tags.get("bridge")) and not _is_bridge(record)}),
        "non_bridge_platform_or_pier_area_count": sum(
            item[1].get("man_made") in ("pier", "platform") for item in rejected_areas
        ),
    }
    stats = {
        "span_count": len(rows),
        "support_count": sum(row["support_count"] for row in rows),
        "abutment_count": sum(row["abutment_count"] for row in rows),
        "approach_count": sum(row["approach_count"] for row in rows),
        "max_approach_grade": round(max((approach["grade"] for row in rows
                                         for approach in row["approaches"]), default=0.0), 5),
        "over_grade_approach_count": sum(
            approach["grade"] > approach["design_grade_limit"] + 1e-4
            for row in rows for approach in row["approaches"]
        ),
        "max_endpoint_error_metres": round(max((row["max_endpoint_error_metres"] for row in rows), default=0.0), 5),
        "water_span_count": sum(row["water_crossing"] for row in rows),
        "spans": rows,
        "skipped": skipped,
        "source": "local OSM bridge ways, shared footway=sidewalk ways and man_made=bridge polygons; OSM layer used only for vertical ordering",
        "inference": "terrain-referenced deck profiles, bank approaches, open vertical metal railings, side beams and non-surveyed support spacing",
    }
    return BridgeResult(consumed, exclusions, footprints, landmarks, stats)
