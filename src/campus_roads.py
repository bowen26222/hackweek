"""Topology-aware at-grade roads and paths from the clipped OSM way records.

Bridges remain the responsibility of :mod:`campus_bridges`.  This module only
adds terrain-draped road, path, paint and median geometry.  Lane paint,
junction corners, outer arterial sidewalks and divided-road medians are small
modelling inferences; mapped sidewalks and crossing ways take precedence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil, hypot

from shapely.geometry import GeometryCollection, LineString, MultiPoint, Point, Polygon
from shapely.ops import substring, unary_union
import shapely


_MAJOR = {"motorway", "trunk", "primary", "secondary", "tertiary"}
_LINKS = {"motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link"}
_MARKED = _MAJOR | _LINKS | {"unclassified", "residential", "living_street"}


def _truthy(value) -> bool:
    return str(value or "no").strip().lower() not in ("", "no", "false", "0", "none")


def _oneway(tags) -> bool:
    return str(tags.get("oneway", "no")).strip().lower() in ("yes", "true", "1", "-1", "reverse")


def _layer(tags) -> float:
    try:
        return float(tags.get("layer", "0"))
    except (TypeError, ValueError):
        return 0.0


def _union(geometries):
    geometries = [geometry for geometry in geometries if geometry is not None and not geometry.is_empty]
    if not geometries:
        return None
    result = unary_union(geometries)
    return None if result.is_empty else result


def _lines(geometry):
    if geometry is None or geometry.is_empty:
        return
    if isinstance(geometry, LineString):
        if geometry.length > 0.02:
            yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from _lines(part)


def _points(geometry):
    if geometry is None or geometry.is_empty:
        return
    if geometry.geom_type == "Point":
        yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from _points(part)


def _nearest_part(way, point):
    part = min(way.parts, key=lambda line: line.distance(point))
    return part, float(part.project(point))


def _tangent(line, station):
    station = min(line.length, max(0.0, float(station)))
    before = line.interpolate(max(0.0, station - 0.65))
    after = line.interpolate(min(line.length, station + 0.65))
    dx, dz = after.x - before.x, after.y - before.y
    length = hypot(dx, dz)
    if length < 1e-8:
        coords = list(line.coords)
        dx, dz = coords[-1][0] - coords[0][0], coords[-1][1] - coords[0][1]
        length = max(1e-8, hypot(dx, dz))
    return dx / length, dz / length


def _way_tangent(way, point):
    line, station = _nearest_part(way, point)
    return _tangent(line, station)


def _straight_axis(line):
    coords = list(line.coords)
    dx, dz = coords[-1][0] - coords[0][0], coords[-1][1] - coords[0][1]
    if hypot(dx, dz) < 0.1 and len(coords) > 2:
        middle = len(coords) // 2
        dx = coords[middle + 1][0] - coords[middle - 1][0]
        dz = coords[middle + 1][1] - coords[middle - 1][1]
    length = max(1e-8, hypot(dx, dz))
    return dx / length, dz / length


def _same_identity(first, second):
    for key in ("name", "ref"):
        a, b = first.tags.get(key, "").strip(), second.tags.get(key, "").strip()
        if a and a == b:
            return True
    return False


def _endpoint(way, point):
    return any(Point(*coord).distance(point) < 0.08
               for line in way.parts for coord in (line.coords[0], line.coords[-1]))


@dataclass
class _Way:
    osm_id: int
    tags: dict
    width: float
    material: str
    refs: frozenset
    parts: list = field(default_factory=list)
    center: object = None
    full: object = None
    visible: object = None

    def finish(self):
        self.center = unary_union(self.parts)
        return self


@dataclass
class _Junction:
    point: Point
    way_ids: set
    radius: float
    geometry: object


def _junctions(ways):
    """Use shared OSM nodes, including endpoint joins, rather than paint gaps."""
    if not ways:
        return []
    tree = shapely.STRtree([way.center for way in ways])
    raw = {}
    for index, first in enumerate(ways):
        for other_index in tree.query(first.center, predicate="intersects"):
            other_index = int(other_index)
            if other_index <= index:
                continue
            second = ways[other_index]
            if _layer(first.tags) != _layer(second.tags):
                continue
            shared_refs = not first.refs.isdisjoint(second.refs)
            intersection = first.center.intersection(second.center)
            for point in _points(intersection):
                # A geometric crossing without a shared node is not necessarily
                # an at-grade connection. Exact endpoint contact is still joined.
                if not shared_refs and not (_endpoint(first, point) and _endpoint(second, point)):
                    continue
                key = (round(point.x, 3), round(point.y, 3))
                item = raw.setdefault(key, {"point": point, "ids": set()})
                item["ids"].update((first.osm_id, second.osm_id))
    by_id = {way.osm_id: way for way in ways}
    result = []
    for item in raw.values():
        ids = item["ids"]
        point = item["point"]
        if len(ids) == 2:
            first, second = [by_id[osm_id] for osm_id in sorted(ids)]
            axis0, axis1 = _way_tangent(first, point), _way_tangent(second, point)
            aligned = abs(axis0[0] * axis1[0] + axis0[1] * axis1[1]) > 0.94
            if aligned and _same_identity(first, second):
                # An OSM split in one continuous named carriageway is not a junction.
                continue
        radius = max(4.0, min(13.0, max(by_id[osm_id].width for osm_id in ids) * 0.55 + 1.5))
        result.append(_Junction(point, ids, radius, point.buffer(radius, quad_segs=4)))
    return result


def _junction_patch(junction, by_id):
    """Close the small wedge between rounded caps at an angled endpoint join."""
    points = []
    for osm_id in junction.way_ids:
        way = by_id[osm_id]
        line, station = _nearest_part(way, junction.point)
        tx, tz = _tangent(line, station)
        nx, nz = -tz, tx
        for delta in (-0.8, 0.0, 0.8):
            sample = line.interpolate(min(line.length, max(0.0, station + delta)))
            for side in (-1.0, 1.0):
                offset = side * way.width * 0.5
                points.append((sample.x + nx * offset, sample.y + nz * offset))
    if len(points) < 3:
        return None
    patch = MultiPoint(points).convex_hull.intersection(junction.geometry)
    return patch if not patch.is_empty and patch.area > 0.02 else None


def _divided_pair(first, second):
    """Return a median strip and the side of ``first`` facing ``second``."""
    if first.tags.get("highway") != second.tags.get("highway"):
        return None
    if first.tags.get("highway") not in _MAJOR:
        return None
    if not (_oneway(first.tags) and _oneway(second.tags) and _same_identity(first, second)):
        return None
    if _layer(first.tags) != _layer(second.tags):
        return None
    a, b = max(first.parts, key=lambda line: line.length), max(second.parts, key=lambda line: line.length)
    axis0, axis1 = _straight_axis(a), _straight_axis(b)
    if abs(axis0[0] * axis1[0] + axis0[1] * axis1[1]) < 0.90:
        return None
    max_separation = (first.width + second.width) * 0.5 + 18.0
    stations = []
    for point in (a.interpolate(0.0), a.interpolate(a.length)):
        if point.distance(b) <= max_separation:
            stations.append(float(a.project(point)))
    for point in (b.interpolate(0.0), b.interpolate(b.length)):
        station = float(a.project(point))
        if point.distance(a.interpolate(station)) <= max_separation:
            stations.append(station)
    if len(stations) < 2:
        return None
    low, high = max(0.0, min(stations)), min(a.length, max(stations))
    if high - low < max(8.0, min(a.length, b.length) * 0.15):
        return None
    middle = (low + high) * 0.5
    p = a.interpolate(middle)
    q = b.interpolate(b.project(p))
    tx, tz = _tangent(a, middle)
    signed = -tz * (q.x - p.x) + tx * (q.y - p.y)
    separation = p.distance(q)
    if signed == 0 or separation < max(2.0, (first.width + second.width) * 0.30):
        return None
    if separation > max_separation:
        return None
    side = 1 if signed > 0 else -1

    count = min(80, max(3, int(ceil((high - low) / 14.0)) + 1))
    samples = []
    for index in range(count):
        station = low + (high - low) * index / (count - 1)
        p = a.interpolate(station)
        q = b.interpolate(b.project(p))
        tx, tz = _tangent(a, station)
        offset = -tz * (q.x - p.x) + tx * (q.y - p.y)
        distance = p.distance(q)
        clear = distance - (first.width + second.width) * 0.5
        if offset * side <= 0 or distance < 1e-6 or not 0.8 <= clear <= 14.0:
            samples.append(None)
            continue
        ux, uz = (q.x - p.x) / distance, (q.y - p.y) / distance
        inner0 = (p.x + ux * first.width * 0.5, p.y + uz * first.width * 0.5)
        inner1 = (q.x - ux * second.width * 0.5, q.y - uz * second.width * 0.5)
        samples.append((inner0, inner1))
    if sum(sample is not None for sample in samples) < max(2, int(count * 0.6)):
        return None
    strips = []
    for previous, current in zip(samples, samples[1:]):
        if previous is None or current is None:
            continue
        polygon = Polygon([previous[0], previous[1], current[1], current[0]])
        if polygon.is_valid and polygon.area > 0.03:
            strips.append(polygon)
    return _union(strips), side


def _divided_medians(ways):
    by_identity = {}
    for way in ways:
        if _oneway(way.tags) and way.tags.get("highway") in _MAJOR:
            key = ("name", way.tags.get("name")) if way.tags.get("name") else (
                "ref", way.tags.get("ref")) if way.tags.get("ref") else None
            if key is not None:
                by_identity.setdefault(key, []).append(way)
    strips, inner_sides, pair_count = [], {}, 0
    for group in by_identity.values():
        for index, first in enumerate(group):
            for second in group[index + 1:]:
                paired = _divided_pair(first, second)
                if paired is None:
                    continue
                strip, side = paired
                pair_count += 1
                inner_sides.setdefault(first.osm_id, set()).add(side)
                inner_sides.setdefault(second.osm_id, set()).add(-side)
                if strip is not None:
                    strips.append(strip)
    return _union(strips), inner_sides, pair_count


def _crossing_stripes(road, crossing, section):
    paint = []
    for part in _lines(section):
        distance = 0.35
        while distance < part.length - 0.15:
            point = part.interpolate(distance)
            road_line, station = _nearest_part(road, point)
            tx, tz = _tangent(road_line, station)
            half_length = min(1.5, max(0.9, crossing.width * 0.5))
            stripe = LineString([
                (point.x - tx * half_length, point.y - tz * half_length),
                (point.x + tx * half_length, point.y + tz * half_length),
            ])
            paint.append(stripe.buffer(0.17, quad_segs=1, cap_style="flat"))
            distance += 0.80
    return paint


def _zebra_at(road, line, station):
    point = line.interpolate(station)
    tx, tz = _tangent(line, station)
    nx, nz = -tz, tx
    half = road.width * 0.5
    paint = []
    offset = -half + 0.45
    while offset <= half - 0.40:
        center = Point(point.x + nx * offset, point.y + nz * offset)
        stripe = LineString([
            (center.x - tx * 1.15, center.y - tz * 1.15),
            (center.x + tx * 1.15, center.y + tz * 1.15),
        ])
        paint.append(stripe.buffer(0.17, quad_segs=1, cap_style="flat"))
        offset += 0.80
    across = LineString([
        (point.x - nx * (half + 2.5), point.y - nz * (half + 2.5)),
        (point.x + nx * (half + 2.5), point.y + nz * (half + 2.5)),
    ])
    return paint, across.buffer(1.55, quad_segs=1, cap_style="flat"), point


def _lane_count(tags):
    try:
        count = int(float(tags.get("lanes", "").split(";")[0]))
    except (TypeError, ValueError):
        return None
    return min(6, max(1, count))


def _lane_offsets(way, divided):
    tags = way.tags
    highway = tags.get("highway")
    if highway not in _MARKED and not (highway == "service" and _lane_count(tags)):
        return []
    lanes = _lane_count(tags)
    half = way.width * 0.5
    if _oneway(tags):
        if lanes is None and highway in ("trunk", "primary", "secondary") and (divided or way.width >= 8.0):
            lanes = 3 if highway in ("trunk", "primary") else 2
        if lanes is None or lanes < 2:
            return []
        result = [(-half + way.width * index / lanes, True, 0.11)
                  for index in range(1, lanes)]
        if divided or highway in ("trunk", "primary", "secondary"):
            result.extend(((-half + 0.24, False, 0.10), (half - 0.24, False, 0.10)))
        return result
    if lanes is not None and lanes >= 2:
        return [(-half + way.width * index / lanes, True, 0.11) for index in range(1, lanes)]
    if highway in _MARKED and way.width >= 5.4:
        return [(0.0, True, 0.11)]
    return []


def _dashes(line):
    distance = 1.2
    while distance < line.length - 0.35:
        end = min(line.length - 0.15, distance + 3.0)
        if end - distance > 0.35:
            yield substring(line, distance, end)
        distance += 7.5


def _tread(point, tangent, width):
    tx, tz = tangent
    nx, nz = -tz * width * 0.48, tx * width * 0.48
    dx, dz = tx * 0.08, tz * 0.08
    return Polygon([
        (point.x - nx - dx, point.y - nz - dz),
        (point.x + nx - dx, point.y + nz - dz),
        (point.x + nx + dx, point.y + nz + dz),
        (point.x - nx + dx, point.y - nz + dz),
    ])


def build_roads(builder, records, bridge_build, buildings, water):
    """Build ordinary roads and return footprints and legacy-compatible counts.

    ``road_count`` counts distinct source highway ways, including consumed
    bridges and documented hidden/skipped ways, as the former integration did.
    Footprints retain the complete at-grade ways before bridge-approach,
    building and water cuts so downstream planting exclusion stays unchanged.
    """
    from east_campus_geometry import CLIP, _clip, _extrude, _surface

    consumed = set(bridge_build.consumed_way_ids)
    all_ids = {record.osm_id for record in records if record.tags.get("highway")}
    road_count = len(all_ids)
    skipped = {"tunnel": set(), "platform": set(), "unconsumed_bridge": set(), "area": set()}
    grouped = {}
    for record in records:
        tags = record.tags
        osm_id = record.osm_id
        highway = tags.get("highway")
        if not highway:
            continue
        if tags.get("area") == "yes":
            skipped["area"].add(osm_id)
            continue
        if highway == "platform":
            skipped["platform"].add(osm_id)
            continue
        tunnel = tags.get("tunnel", "").strip().lower()
        if ((_truthy(tunnel) and tunnel != "building_passage") or
                _truthy(tags.get("culvert")) or tags.get("waterway") == "culvert"):
            skipped["tunnel"].add(osm_id)
            continue
        if osm_id in consumed:
            continue
        if _truthy(tags.get("bridge")):
            # A valid bridge should have been consumed by build_bridges. Never
            # silently turn an unconsumed elevated way into at-grade pavement.
            skipped["unconsumed_bridge"].add(osm_id)
            continue
        if record.line is None or record.line.is_empty or record.line.length < 0.02:
            continue
        way = grouped.get(osm_id)
        if way is None:
            way = _Way(osm_id, tags, record.width, record.material, frozenset(record.refs))
            grouped[osm_id] = way
        way.parts.append(record.line)

    ways = [way.finish() for way in grouped.values()]
    road_surfaces = list(bridge_build.road_footprints)
    for way in ways:
        footprint = _union([part.buffer(way.width * 0.5, quad_segs=3, cap_style="round",
                                                   join_style="round") for part in way.parts])
        way.full = _clip(footprint)
        if way.full is None:
            continue
        road_surfaces.append(way.full)
        exclusion = bridge_build.approach_exclusions.get(way.osm_id)
        way.visible = _clip(way.full.difference(exclusion)) if exclusion is not None else way.full

    building_union = _union(buildings)
    water_union = water if water is not None and not water.is_empty else None

    def hidden(geometry):
        if geometry is None or geometry.is_empty:
            return None
        if building_union is not None:
            geometry = geometry.difference(building_union)
        if water_union is not None and not geometry.is_empty:
            geometry = geometry.difference(water_union)
        return _clip(geometry)

    road_ways = [way for way in ways if way.material == "road" and way.full is not None]
    path_ways = [way for way in ways if way.material == "path" and way.full is not None]
    road_by_id = {way.osm_id: way for way in road_ways}
    junctions = _junctions(road_ways)
    junction_geometry = _union([junction.geometry for junction in junctions])
    patches = [_junction_patch(junction, road_by_id) for junction in junctions]
    patches = [patch for patch in patches if patch is not None]
    if patches:
        road_surfaces.extend(patches)

    full_road = _clip(_union([way.full for way in road_ways] + patches))
    road_before_obstacles = _union([way.visible for way in road_ways] + patches)
    visible_road = hidden(road_before_obstacles)
    median_full, inner_sides, divided_pair_count = _divided_medians(road_ways)
    divided_ids = set(inner_sides)

    # Mapped crossing ways are evidence for zebra paint. Paint is assigned to
    # each crossed carriageway, including each side of a divided road.
    crossing_ways = [way for way in path_ways if way.tags.get("footway") == "crossing" or
                     _truthy(way.tags.get("crossing"))]
    crossing_paint = {}
    explicit_corridors = []
    mapped_crossing_ids = set()
    if road_ways and crossing_ways:
        road_tree = shapely.STRtree([way.full for way in road_ways])
        for crossing in crossing_ways:
            candidates = []
            for index in road_tree.query(crossing.center, predicate="intersects"):
                road = road_ways[int(index)]
                section = crossing.center.intersection(road.full)
                stripes = _crossing_stripes(road, crossing, section)
                if stripes:
                    crossing_paint.setdefault(road.osm_id, []).extend(stripes)
                    candidates.append(stripes)
            if candidates:
                mapped_crossing_ids.add(crossing.osm_id)
                width = max(1.25, crossing.width * 0.5 + 0.35)
                explicit_corridors.append(crossing.center.buffer(width, quad_segs=2, cap_style="flat"))
    explicit_geometry = _union(explicit_corridors)

    # Where no crossing way is mapped, retain restrained zebra crossings on
    # arterial approaches to real junctions. Minor campus roads get paint only
    # from mapped evidence or their own lane tags.
    inferred_corridors = []
    inferred_crossing_count = 0
    placed = {}
    for junction in junctions:
        for osm_id in sorted(junction.way_ids):
            road = road_by_id[osm_id]
            if road.tags.get("highway") not in _MAJOR or road.width < 6.0:
                continue
            line, station = _nearest_part(road, junction.point)
            if station < 0.25:
                directions = (1,)
            elif station > line.length - 0.25:
                directions = (-1,)
            else:
                directions = (-1, 1)
            for direction in directions:
                target = station + direction * (junction.radius + 1.8)
                if target < 0.8 or target > line.length - 0.8:
                    continue
                point = line.interpolate(target)
                if junction_geometry is not None and junction_geometry.covers(point):
                    continue
                if explicit_geometry is not None and explicit_geometry.distance(point) < 4.5:
                    continue
                if any(point.distance(previous) < 5.0 for previous in placed.get(osm_id, [])):
                    continue
                stripes, corridor, point = _zebra_at(road, line, target)
                if not stripes:
                    continue
                crossing_paint.setdefault(osm_id, []).extend(stripes)
                inferred_corridors.append(corridor)
                inferred_crossing_count += 1
                placed.setdefault(osm_id, []).append(point)
    crossing_corridors = _union(explicit_corridors + inferred_corridors)

    # Map sidewalks at their actual mapped width. Add only outer arterial
    # sidewalks where mapping has none; the space between dual carriageways is
    # handled as a median, never paved as four redundant sidewalks.
    mapped_sidewalks = [way for way in path_ways if way.tags.get("footway") == "sidewalk"]
    mapped_sidewalk_full = _union([way.full for way in mapped_sidewalks])
    generated = []
    generated_ids = set()
    for road in road_ways:
        if road.tags.get("highway") not in _MAJOR or road.width < 5.5:
            continue
        for side in (-1, 1):
            if side in inner_sides.get(road.osm_id, set()):
                continue
            for part in road.parts:
                sidewalk_width = 1.8
                offset = side * (road.width * 0.5 + sidewalk_width * 0.5 + 0.02)
                try:
                    edge = part.offset_curve(offset, quad_segs=2, join_style="round")
                except (ValueError, shapely.errors.GEOSException):
                    continue
                candidate = edge.buffer(sidewalk_width * 0.5, quad_segs=2,
                                        cap_style="flat", join_style="round")
                if not candidate.is_empty:
                    generated.append(candidate)
                    generated_ids.add(road.osm_id)
    generated_full = _clip(_union(generated))
    if generated_full is not None:
        generated_full = generated_full.difference(full_road) if full_road is not None else generated_full
        if junction_geometry is not None:
            generated_full = generated_full.difference(junction_geometry)
        if mapped_sidewalk_full is not None:
            generated_full = generated_full.difference(mapped_sidewalk_full.buffer(0.20))
        generated_full = _clip(generated_full)
    if generated_full is not None:
        road_surfaces.append(generated_full)

    # Resolve all overlaps before triangulation. Roads take precedence over
    # paths; mapped/generated sidewalks take precedence over generic footways.
    sidewalk_base = _union([way.visible for way in mapped_sidewalks] +
                           ([generated_full] if generated_full is not None else []))
    if sidewalk_base is not None and full_road is not None:
        sidewalk_base = sidewalk_base.difference(full_road)
    if sidewalk_base is not None and crossing_corridors is not None:
        sidewalk_base = sidewalk_base.difference(crossing_corridors)
    visible_sidewalks = hidden(sidewalk_base)

    mapped_sidewalk_ids = {way.osm_id for way in mapped_sidewalks}
    regular_paths = [way for way in path_ways if way.osm_id not in mapped_sidewalk_ids and
                     way.tags.get("highway") != "steps"]
    regular_base = _union([way.visible for way in regular_paths])
    if regular_base is not None and full_road is not None:
        regular_base = regular_base.difference(full_road)
    if regular_base is not None and visible_sidewalks is not None:
        regular_base = regular_base.difference(visible_sidewalks)
    visible_paths = hidden(regular_base)

    step_ways = [way for way in path_ways if way.tags.get("highway") == "steps"]
    step_base = _union([way.visible for way in step_ways])
    if step_base is not None and full_road is not None:
        step_base = step_base.difference(full_road)
    if step_base is not None and visible_sidewalks is not None:
        step_base = step_base.difference(visible_sidewalks)
    visible_steps = hidden(step_base)

    all_path_full = _union([way.full for way in path_ways] +
                           ([generated_full] if generated_full is not None else []))
    median = median_full
    if median is not None:
        for obstacle in (full_road, junction_geometry, all_path_full, crossing_corridors):
            if obstacle is not None and not median.is_empty:
                median = median.difference(obstacle)
        median = hidden(median)
    if median is not None:
        road_surfaces.append(median)

    if visible_road is not None:
        _surface(builder, "roads/at-grade-carriageways", "road", visible_road, 0.105)
    if visible_paths is not None:
        _surface(builder, "paths/at-grade-walkways", "path", visible_paths, 0.118)
    if visible_sidewalks is not None:
        _extrude(builder, "paths/sidewalks-and-curbs", "path", "path",
                 visible_sidewalks, 0.0, 0.150)
    if median is not None:
        _extrude(builder, "landscape/divided-road-medians", "greenspace", "greenspace",
                 median, 0.0, 0.132)

    tread_count = 0
    if visible_steps is not None:
        _surface(builder, "paths/steps", "path", visible_steps, 0.118)
        treads = []
        for way in step_ways:
            for part in way.parts:
                distance = 0.9
                while distance < part.length:
                    point = part.interpolate(distance)
                    tread = _tread(point, _tangent(part, distance), way.width)
                    if visible_steps.intersects(tread):
                        treads.append(tread)
                    distance += 1.8
        tread_geometry = _clip(_union(treads))
        if tread_geometry is not None:
            tread_geometry = tread_geometry.intersection(visible_steps)
            tread_count = len(treads)
            _extrude(builder, "paths/step-treads", "path", "path",
                     tread_geometry, 0.118, 0.150)

    # Clip crossing paint once to the final carriageways, then remove it from
    # lane paint instead of relying on large vertical offsets to hide overlap.
    crossing_by_way = {}
    for osm_id, geometries in crossing_paint.items():
        road = road_by_id[osm_id]
        if road.visible is None or visible_road is None:
            continue
        paint = _union(geometries)
        if paint is not None:
            paint = paint.intersection(road.visible).intersection(visible_road)
            paint = _clip(paint)
        if paint is not None:
            crossing_by_way[osm_id] = paint
    all_crossing_paint = _union(list(crossing_by_way.values()))
    if all_crossing_paint is not None:
        _surface(builder, "roads/zebra-crossings", "asphaltmark", all_crossing_paint, 0.124)

    marked_ids = set(crossing_by_way)
    crossing_margin = all_crossing_paint.buffer(0.015) if all_crossing_paint is not None else None
    lane_paint = []
    for road in road_ways:
        offsets = _lane_offsets(road, road.osm_id in divided_ids)
        if not offsets or road.visible is None or visible_road is None:
            continue
        geometries = []
        for offset, dashed, width in offsets:
            for part in road.parts:
                try:
                    offset_line = part.offset_curve(offset, quad_segs=2, join_style="round")
                except (ValueError, shapely.errors.GEOSException):
                    continue
                for line in _lines(offset_line):
                    pieces = list(_lines(line.difference(junction_geometry))) if junction_geometry is not None else [line]
                    for piece in pieces:
                        selected = list(_dashes(piece)) if dashed else [piece]
                        geometries.extend(item.buffer(width * 0.5, quad_segs=1, cap_style="flat")
                                          for item in selected)
        paint = _union(geometries)
        if paint is None:
            continue
        paint = paint.intersection(road.visible)
        if paint is not None:
            lane_paint.append(paint)
            marked_ids.add(road.osm_id)
    all_lane_paint = _union(lane_paint)
    if all_lane_paint is not None:
        all_lane_paint = all_lane_paint.intersection(visible_road)
        for obstacle in (junction_geometry, crossing_margin):
            if obstacle is not None:
                all_lane_paint = all_lane_paint.difference(obstacle)
        _surface(builder, "roads/lane-markings", "asphaltmark", all_lane_paint, 0.122)

    stats = {
        "at_grade_road_way_count": sum(way.visible is not None for way in road_ways),
        "at_grade_path_way_count": sum(way.visible is not None for way in path_ways),
        "junction_count": len(junctions),
        "junction_patch_count": len(patches),
        "divided_carriageway_pair_count": divided_pair_count,
        "median_area_m2": round(median.area, 1) if median is not None else 0.0,
        "mapped_crossing_way_count": len(mapped_crossing_ids),
        "inferred_crossing_approach_count": inferred_crossing_count,
        "generated_sidewalk_road_way_count": len(generated_ids) if generated_full is not None else 0,
        "generated_sidewalk_area_m2": round(generated_full.area, 1) if generated_full is not None else 0.0,
        "step_way_count": len(step_ways) if visible_steps is not None else 0,
        "step_tread_candidate_count": tread_count,
        "road_area_m2": round(visible_road.area, 1) if visible_road is not None else 0.0,
        "path_area_m2": round(sum(g.area for g in (visible_paths, visible_sidewalks, visible_steps)
                                  if g is not None), 1),
        "marking_area_m2": round(sum(g.area for g in (all_lane_paint, all_crossing_paint)
                                     if g is not None), 1),
        "skipped": {
            "tunnel_or_culvert_way_count": len(skipped["tunnel"]),
            "platform_way_count": len(skipped["platform"]),
            "unconsumed_bridge_way_count": len(skipped["unconsumed_bridge"]),
            "area_highway_way_count": len(skipped["area"]),
        },
        "source": "clipped OSM highway ways, shared endpoint/node topology, footway=sidewalk and crossing ways",
        "inference": "arterial outer sidewalks, divided-carriageway medians and unmapped junction zebra approaches; lane paint follows class, width and lanes/oneway tags",
    }
    return road_surfaces, road_count, len(marked_ids), stats
