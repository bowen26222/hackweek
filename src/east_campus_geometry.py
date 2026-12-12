"""Offline OSM-to-triangle geometry for the HUST east-campus scale model.

The public entry point is :func:`build`.  All modelling is done in a local
metre grid: +X is east, +Y is up and -Z is north.  No network access or
viewer-specific code belongs in this module.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from math import cos, pi, radians, sin, sqrt
import json
import re
import xml.etree.ElementTree as ET

import numpy as np
import shapely
from shapely.geometry import GeometryCollection, LineString, MultiPolygon, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import polygonize, unary_union
from shapely.validation import make_valid


from campus_site import (WEST, SOUTH, EAST, NORTH, ORIGIN_LAT, ORIGIN_LON,
                         METRES_PER_LAT, METRES_PER_LON, LANDMARK_FEATURES, WEST12,
                         project as _project)
CLIP = box(
    (WEST - ORIGIN_LON) * METRES_PER_LON,
    (ORIGIN_LAT - NORTH) * METRES_PER_LAT,
    (EAST - ORIGIN_LON) * METRES_PER_LON,
    (ORIGIN_LAT - SOUTH) * METRES_PER_LAT,
)

EAST9_ID = 1_023_544_717
CANTEEN_ID = 103_814_566
EAST_FIELD_ID = 1_023_821_172
EAST_LAKE_RELATION_ID = 13_705_236
CAMPUS_RELATION_ID = 10_717_498
# Verified non-building parcels with a distinct corroborating roof.
ROOF_PARCELS = (98_867_853, 103_495_766)  # East library, west ball hall

# These are deliberately only modelling conventions, not claims about the
# architecture.  Tagged heights/levels always take precedence.
DEFAULT_STOREY_HEIGHT = 3.25
# The government project brief for the Optoelectronics complex specifies eight floors.
LANDMARK_STOREYS = {
    EAST9_ID: 5, CANTEEN_ID: 2, WEST12: 5, 13_705_821: 8,
    # World City Plaza has a confirmed fifth-floor tenant; the untagged
    # two-storey default would put its facade sign above the eaves.
    674_170_501: 5,
    # The west retail court has 1F–4F tenants. The small Baisheng wings
    # are separate low buildings, not part of the taller adjacent library.
    105_246_714: 4, 103_495_735: 4,
    1_228_820_963: 2, 1_228_820_964: 2, 1_228_820_965: 2,
    # Approximate window rows visible behind the natatorium in the aerials.
    1_023_153_587: 4, 1_023_153_586: 4, 103_804_909: 5, 103_804_904: 5,
}
SITE_PLINTH_DEPTH = 11.76


def _tags(element: ET.Element) -> dict[str, str]:
    return {tag.get("k", ""): tag.get("v", "") for tag in element.findall("tag")}


def _number(value: str | None) -> float | None:
    if not value:
        return None
    match = re.search(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", value)
    if not match:
        return None
    try:
        result = float(match.group())
    except ValueError:
        return None
    return result if result >= 0 else None


def _object_name(kind: str, osm_id: int, tags: dict[str, str]) -> str:
    name = tags.get("name", "").strip()
    return f"{kind}/{osm_id}" + (f" {name}" if name else "")


def _polygons(geometry):
    """Yield polygons from any Shapely geometry, dropping line-like residue."""
    if geometry is None or geometry.is_empty:
        return
    if isinstance(geometry, Polygon):
        if geometry.area > 0.01:
            yield geometry
    elif isinstance(geometry, (MultiPolygon, GeometryCollection)):
        for part in geometry.geoms:
            yield from _polygons(part)


def _lines(geometry):
    if geometry is None or geometry.is_empty:
        return
    if isinstance(geometry, LineString):
        if geometry.length > 0.01:
            yield geometry
    elif isinstance(geometry, GeometryCollection) or hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from _lines(part)


def _valid(geometry):
    if geometry is None or geometry.is_empty:
        return None
    if not geometry.is_valid:
        geometry = make_valid(geometry)
    return geometry


def _clip(geometry):
    if geometry is None or geometry.is_empty:
        return None
    geometry = _valid(geometry.intersection(CLIP))
    return geometry if geometry is not None and not geometry.is_empty else None


def _oriented(polygon: Polygon) -> Polygon:
    # Exterior CCW and holes CW in the X/Z plane makes the wall-face rule
    # below point out of the solid, including into courtyard holes.
    return orient(polygon, sign=1.0)


class _BatchBuilder:
    def __init__(self):
        self.data: dict[tuple[str, str], list] = defaultdict(list)

    def triangle(self, node: str, material: str, a, b, c) -> None:
        self.data[(node, material)].append((a, b, c))

    def finish(self) -> dict[tuple[str, str], np.ndarray]:
        result = {}
        for key, triangles in self.data.items():
            if triangles:
                result[key] = np.asarray(triangles, dtype=np.float32).reshape((-1, 3, 3))
        return result


def _surface(builder: _BatchBuilder, node: str, material: str, geometry, y: float, up: bool = True) -> None:
    """Triangulate exact polygon boundaries, including courtyards and islands."""
    for polygon in _polygons(geometry):
        polygon = _valid(polygon)
        if polygon is None:
            continue
        triangles = shapely.constrained_delaunay_triangles(polygon)
        for triangle in triangles.geoms:
            coords = list(triangle.exterior.coords)[:3]
            if len(coords) != 3:
                continue
            cross_xz = (coords[1][0] - coords[0][0]) * (coords[2][1] - coords[0][1]) - (
                coords[1][1] - coords[0][1]
            ) * (coords[2][0] - coords[0][0])
            if abs(cross_xz) < 1e-8:
                continue
            # A positive X/Z signed area corresponds to a -Y world normal.
            if (cross_xz > 0) == up:
                coords[1], coords[2] = coords[2], coords[1]
            builder.triangle(
                node,
                material,
                *[(float(x), float(y), float(z)) for x, z in coords],
            )


def _ring_walls(
    builder: _BatchBuilder,
    node: str,
    material: str,
    polygon: Polygon,
    bottom: float,
    top: float,
) -> None:
    if top <= bottom:
        return
    polygon = _oriented(polygon)
    rings = [polygon.exterior, *polygon.interiors]
    for ring in rings:
        coords = list(ring.coords)
        for first, second in zip(coords, coords[1:]):
            if first == second:
                continue
            low0 = (float(first[0]), float(bottom), float(first[1]))
            low1 = (float(second[0]), float(bottom), float(second[1]))
            high0 = (float(first[0]), float(top), float(first[1]))
            high1 = (float(second[0]), float(top), float(second[1]))
            builder.triangle(node, material, low0, high0, high1)
            builder.triangle(node, material, low0, high1, low1)


def _extrude(
    builder: _BatchBuilder,
    node: str,
    wall_material: str,
    roof_material: str,
    geometry,
    bottom: float,
    top: float,
    include_bottom: bool = False,
) -> None:
    if top <= bottom:
        return
    for polygon in _polygons(geometry):
        _ring_walls(builder, node, wall_material, polygon, bottom, top)
        _surface(builder, node, roof_material, polygon, top)
        if include_bottom:
            _surface(builder, node, wall_material, polygon, bottom, up=False)


def _beam(
    builder: _BatchBuilder,
    node: str,
    material: str,
    first,
    second,
    bottom: float,
    top: float,
    width: float,
) -> None:
    dx = second[0] - first[0]
    dz = second[1] - first[1]
    length = sqrt(dx * dx + dz * dz)
    if length < 0.02 or top <= bottom:
        return
    nx = -dz / length * width * 0.5
    nz = dx / length * width * 0.5
    footprint = Polygon(
        [
            (first[0] + nx, first[1] + nz),
            (second[0] + nx, second[1] + nz),
            (second[0] - nx, second[1] - nz),
            (first[0] - nx, first[1] - nz),
        ]
    )
    _extrude(builder, node, material, material, footprint, bottom, top)


def _edge_bands(
    builder: _BatchBuilder,
    node: str,
    material: str,
    geometry,
    levels: list[float],
    thickness: float = 0.14,
    width: float = 0.22,
) -> None:
    for polygon in _polygons(geometry):
        polygon = _oriented(polygon)
        for ring in [polygon.exterior, *polygon.interiors]:
            coords = list(ring.coords)
            for first, second in zip(coords, coords[1:]):
                for level in levels:
                    _beam(
                        builder,
                        node,
                        material,
                        first,
                        second,
                        level - thickness * 0.5,
                        level + thickness * 0.5,
                        width,
                    )


def _line_string_from_way(way: ET.Element, nodes: dict[int, tuple[float, float]]):
    coords = []
    for nd in way.findall("nd"):
        ref = int(nd.get("ref", "0"))
        if ref not in nodes:
            return None
        coords.append(_project(*nodes[ref]))
    if len(coords) < 2:
        return None
    return LineString(coords)


def _polygon_from_way(way: ET.Element, nodes: dict[int, tuple[float, float]]):
    refs = [int(nd.get("ref", "0")) for nd in way.findall("nd")]
    if len(refs) < 4 or refs[0] != refs[-1] or any(ref not in nodes for ref in refs):
        return None
    coords = [_project(*nodes[ref]) for ref in refs]
    polygon = _valid(Polygon(coords))
    return polygon if polygon is not None and any(_polygons(polygon)) else None


def _polygonized(lines):
    lines = [line for line in lines if line is not None and not line.is_empty]
    if not lines:
        return None
    polygons = list(polygonize(unary_union(lines)))
    if not polygons:
        return None
    return unary_union(polygons)


def _relation_geometry(relation: ET.Element, ways: dict[int, ET.Element], nodes):
    outer_lines = []
    inner_lines = []
    for member in relation.findall("member"):
        if member.get("type") != "way":
            continue
        way = ways.get(int(member.get("ref", "0")))
        if way is None:
            continue
        line = _line_string_from_way(way, nodes)
        if line is None:
            continue
        role = member.get("role", "")
        if role == "inner":
            inner_lines.append(line)
        elif role in ("", "outer"):
            outer_lines.append(line)
    outer = _polygonized(outer_lines)
    if outer is None:
        return None
    inner = _polygonized(inner_lines)
    geometry = outer if inner is None else outer.difference(inner)
    return _valid(geometry)


def _area_kind(tags: dict[str, str]) -> str | None:
    if tags.get("building") or tags.get("building:part"):
        return "building"
    natural = tags.get("natural", "")
    landuse = tags.get("landuse", "")
    leisure = tags.get("leisure", "")
    sport = tags.get("sport", "")
    if natural == "water" or landuse in ("reservoir", "basin") or tags.get("waterway") == "riverbank":
        return "water"
    if leisure == "track":
        return "track"
    if leisure == "sports_centre" and sport == "climbing_adventure":
        return "sports_complex"
    if leisure == "pitch" or sport == "soccer":
        if ";" in sport:
            return "sports_complex"
        if sport in ("basketball", "tennis", "volleyball", "badminton"):
            return "court"
        return "field"
    if leisure in ("park", "garden", "nature_reserve") or landuse in (
        "grass",
        "meadow",
        "greenfield",
        "village_green",
        "recreation_ground",
        "flowerbed",
    ) or natural in ("grassland", "scrub", "heath"):
        return "greenspace"
    if landuse == "forest" or natural == "wood":
        return "forest"
    if tags.get("man_made") in ("bridge", "pier", "platform"):
        return "deck"
    if tags.get("highway") and tags.get("area") == "yes":
        return "path"
    if landuse in ("residential", "commercial", "industrial", "construction"):
        return "ground"
    return None


def _height_for(tags: dict[str, str], osm_id: int, ground=None, footprint=None):
    """Return base, top, storey count, floor pitch and a QA height source."""
    tagged_height = _number(tags.get("height"))
    levels = _number(tags.get("building:levels"))
    min_level = _number(tags.get("building:min_level")) or 0.0
    source = "estimated"
    if tagged_height is not None and tagged_height > 0:
        top = tagged_height
        source = "osm_height"
        if levels is None or levels <= 0:
            levels = max(1.0, round((tagged_height - min_level * DEFAULT_STOREY_HEIGHT) / DEFAULT_STOREY_HEIGHT))
    else:
        if levels is None or levels <= 0:
            levels = LANDMARK_STOREYS.get(osm_id)
            source = "assignment_levels" if levels is not None else "estimated"
        else:
            source = "osm_levels"
        if levels is None and ground is not None and footprint.area >= 160:
            levels = ground.estimated_levels(footprint, DEFAULT_STOREY_HEIGHT)
            if levels is not None:
                source = "dsm_estimate"
        if levels is None:
            levels = 1 if tags.get("amenity") == "shelter" else 2
        top = levels * DEFAULT_STOREY_HEIGHT
        roof_height = _number(tags.get("roof:height"))
        if roof_height:
            top += roof_height
    base = min_level * DEFAULT_STOREY_HEIGHT
    if top <= base + 0.2:
        top = base + DEFAULT_STOREY_HEIGHT
    storey_count = max(1, int(round(levels)))
    floor_pitch = (top - base) / max(1.0, levels)
    return base, top, storey_count, floor_pitch, source


def _label_center(geometry, top: float) -> list[float]:
    polygons = list(_polygons(geometry))
    if not polygons:
        return [0.0, float(top), 0.0]
    polygon = max(polygons, key=lambda item: item.area)
    point = polygon.centroid
    if not polygon.covers(point):
        point = polygon.representative_point()
    return [float(point.x), float(top), float(point.y)]


def _road_width(tags: dict[str, str]) -> float:
    width = _number(tags.get("width"))
    if width is not None:
        return min(24.0, max(0.8, width))
    lanes = _number(tags.get("lanes"))
    if lanes is not None and lanes > 0:
        shoulders = 1.2 if tags.get("highway") in ("trunk", "primary", "secondary") else .3
        return min(24.0, max(3.0, lanes * 3.2 + shoulders))
    highway = tags.get("highway", "")
    return {
        "motorway": 13.0,
        "trunk": 13.5 if tags.get("oneway") == "yes" else 18.,
        "trunk_link": 7.0,
        "primary": 10.0,
        "secondary": 9.0,
        "secondary_link": 6.0,
        "tertiary": 7.5,
        "unclassified": 6.0,
        "residential": 5.5,
        "living_street": 4.5,
        "service": 4.0,
        "cycleway": 2.8,
        "pedestrian": 3.0,
        "footway": 1.8,
        "path": 1.6,
        "steps": 2.0,
    }.get(highway, 3.5)


def _perimeter_line(builder, node, material, geometry, y, inset=0.45, width=0.12):
    for polygon in _polygons(geometry):
        if polygon.area < 30:
            continue
        inner = polygon.buffer(-inset)
        if inner.is_empty:
            inner = polygon
        _surface(builder, node, material, inner.boundary.buffer(width * 0.5), y)


def _track_geometry(builder, node, geometry, tags):
    """Use mapped rings first; infer an infield only for a solid track outline."""
    geometry = _clip(geometry)
    if geometry is None:
        return
    lane_count = int(_number(tags.get("lanes")) or 6)
    lane_count = min(10, max(3, lane_count))
    for polygon in _polygons(geometry):
        polygon = _oriented(polygon)
        outer = Polygon(polygon.exterior)
        if polygon.interiors:
            track = polygon
            # Use the actual inner ring to determine a plausible lane spacing.
            widths = [polygon.exterior.distance(ring) for ring in polygon.interiors]
            track_width = max(2.0, min(widths)) if widths else lane_count * 1.1
        else:
            track_width = lane_count * 1.1
            infield = outer.buffer(-track_width)
            if infield.is_empty or infield.area < outer.area * 0.15:
                track_width = lane_count * 0.8
                infield = outer.buffer(-track_width)
            track = outer.difference(infield)
            _surface(builder, node, "field", infield, 0.082)
        _surface(builder, node, "track", track, 0.105)
        if track.is_empty:
            continue
        spacing = track_width / lane_count
        for lane_index in range(1, lane_count):
            offset = lane_index * spacing
            inset = outer.buffer(-offset)
            if inset.is_empty:
                continue
            stripe = inset.boundary.buffer(0.075).intersection(track)
            _surface(builder, node, "lane", stripe, 0.125)
        _perimeter_line(builder, node, "lane", track, 0.127, inset=0.10, width=0.12)


def _tree(builder, node: str, x: float, z: float, size: float, ground=0.14):
    # A four-sided open prism reads as a trunk at map scale; the closed box
    # is invisible under the crown but doubled this batch's triangle count.
    trunk_height = 2.15 * size
    for dx, dz in ((-0.16, -0.16), (0.16, -0.16), (0.16, 0.16), (-0.16, 0.16)):
        next_dx, next_dz = (-dz, dx)
        low0 = (x + dx * size, ground, z + dz * size)
        low1 = (x + next_dx * size, ground, z + next_dz * size)
        high0 = (x + dx * size, ground + trunk_height, z + dz * size)
        high1 = (x + next_dx * size, ground + trunk_height, z + next_dz * size)
        builder.triangle(node, "trunk", low0, high0, high1)
        builder.triangle(node, "trunk", low0, high1, low1)
    sides = 5
    seed = (round(x * 10), round(z * 10))
    phase = 2 * pi * _hash01(*seed)
    rings = []
    for radius, height, twist in ((1.25, 1.9, 0), (2.15, 3.55, .19), (1.45, 5.18, -.07)):
        ring = []
        for i in range(sides):
            angle = phase + 2 * pi * i / sides + twist
            r = radius * size * (.84 + .16 * _hash01(*seed, i))
            y = height + .32 * (_hash01(*seed, i, 9) - .5)
            ring.append((x + cos(angle)*r, ground + y*size, z + sin(angle)*r))
        rings.append(ring)
    pigment = "treelight" if _hash01(*seed, 27) < .32 else "tree"
    apex = (x, ground + 5.88 * size, z)
    for i in range(sides):
        j = (i + 1) % sides
        for a, b in zip(rings, rings[1:]):
            builder.triangle(node, pigment, a[i], b[i], b[j])
            builder.triangle(node, pigment, a[i], b[j], a[j])
        builder.triangle(node, pigment, rings[-1][i], apex, rings[-1][j])


def _hash01(*values: int) -> float:
    value = 2166136261
    for item in values:
        value = ((value ^ (item & 0xFFFFFFFF)) * 16777619) & 0xFFFFFFFF
        value ^= value >> 13
    # Avalanche the final grid coordinate too: adjacent forest cells must
    # not fall into the same threshold bucket for entire rows.
    value = ((value ^ (value >> 16)) * 0x7FEB352D) & 0xFFFFFFFF
    value = ((value ^ (value >> 15)) * 0x846CA68B) & 0xFFFFFFFF
    return (value ^ (value >> 16)) / 4294967296.


def _detail_buffer(geometry, distance: float):
    """Low-vertex buffers for model details, with empty results made safe."""
    if geometry is None or geometry.is_empty:
        return None
    result = geometry.buffer(distance, quad_segs=1, join_style="mitre", mitre_limit=2.0)
    return _valid(result) if not result.is_empty else None


def _outline_ring(geometry, outset: float, inset: float):
    rings = []
    for polygon in _polygons(geometry):
        if polygon.area < 1.0:
            continue
        outer = _detail_buffer(polygon, outset)
        if outer is None:
            continue
        inner = _detail_buffer(polygon, -inset)
        if inner is None or not any(_polygons(inner)):
            inner = polygon
        ring = outer.difference(inner)
        if not ring.is_empty:
            rings.append(ring)
    return unary_union(rings) if rings else None


def _site_plinth(builder: _BatchBuilder) -> None:
    """A deep CD-model base; all site geography remains at its original level."""
    bottom = -0.04 - SITE_PLINTH_DEPTH
    _surface(builder, "site/earth-slab", "earth", CLIP, -0.04)
    _surface(builder, "site/earth-slab", "plinth", CLIP, bottom, up=False)
    _ring_walls(builder, "site/earth-slab", "plinth", CLIP, bottom, -2.05)
    _ring_walls(builder, "site/earth-slab", "signblue", CLIP, -2.05, -1.76)
    _ring_walls(builder, "site/earth-slab", "plinth", CLIP.segmentize(4.), -1.76, 0.)

    # A real inclined silver chamfer, held just clear of the navy wall so it
    # remains visible instead of becoming a coplanar painted stripe.
    min_x, min_z, max_x, max_z = CLIP.bounds
    outer = [(min_x - 0.12, min_z - 0.12), (max_x + 0.12, min_z - 0.12),
             (max_x + 0.12, max_z + 0.12), (min_x - 0.12, max_z + 0.12)]
    inner = [(min_x - 0.018, min_z - 0.018), (max_x + 0.018, min_z - 0.018),
             (max_x + 0.018, max_z + 0.018), (min_x - 0.018, max_z + 0.018)]
    for index in range(4):
        following = (index + 1) % 4
        a = (float(outer[index][0]), -0.47, float(outer[index][1]))
        b = (float(outer[following][0]), -0.47, float(outer[following][1]))
        c = (float(inner[following][0]), -0.055, float(inner[following][1]))
        d = (float(inner[index][0]), -0.055, float(inner[index][1]))
        triangles = [(a, b, c), (a, c, d)]
        normal_y = (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2])
        if normal_y < 0:
            triangles = [(triangle[0], triangle[2], triangle[1]) for triangle in triangles]
        for triangle in triangles:
            builder.triangle("site/model-plinth-detail", "metal", *triangle)

    # Segmented corner guards make the depth legible without adding site props.
    for x in (min_x, max_x):
        for z in (min_z, max_z):
            guard = box(x - 0.24, z - 0.24, x + 0.24, z + 0.24)
            for low, high in ((-10.95, -9.55), (-8.95, -7.55), (-6.95, -5.55)):
                _extrude(builder, "site/model-plinth-detail", "signblue", "metal", guard, low, high)

    # A restrained row of 100 m ticks on the south fascia; no invented labels.
    tick_z = max_z + 0.012
    for x in np.arange(min_x + 50.0, max_x - 20.0, 100.0):
        width = 0.16
        low = -1.27 if int((x - min_x) / 100.0) % 2 else -1.08
        high = -0.70
        a, b = (float(x), low, tick_z), (float(x + width), low, tick_z)
        c, d = (float(x + width), high, tick_z), (float(x), high, tick_z)
        builder.triangle("site/model-plinth-detail", "metal", a, b, c)
        builder.triangle("site/model-plinth-detail", "metal", a, c, d)


def _roof_frame(polygon: Polygon):
    rectangle = polygon.minimum_rotated_rectangle
    coords = list(rectangle.exterior.coords)[:4]
    edges = []
    for first, second in zip(coords, coords[1:] + coords[:1]):
        dx, dz = second[0] - first[0], second[1] - first[1]
        length = sqrt(dx * dx + dz * dz)
        if length > 0.01:
            edges.append((length, (dx / length, dz / length)))
    long, axis = max(edges, key=lambda item: item[0])
    short = min(item[0] for item in edges)
    return rectangle.centroid, axis, long, short


def _oriented_rectangle(center, axis, along: float, across: float):
    ux, uz = axis
    vx, vz = -uz, ux
    points = []
    for u, v in ((-along * 0.5, -across * 0.5), (along * 0.5, -across * 0.5),
                 (along * 0.5, across * 0.5), (-along * 0.5, across * 0.5)):
        points.append((center.x + ux * u + vx * v, center.y + uz * u + vz * v))
    return Polygon(points)


def _roof_anchor(polygon: Polygon, away_from=None):
    candidates = [polygon.representative_point()]
    if polygon.covers(polygon.centroid):
        candidates.append(polygon.centroid)
    min_x, min_z, max_x, max_z = polygon.bounds
    for ix in range(1, 8):
        for iz in range(1, 8):
            point = Point(min_x + (max_x - min_x) * ix / 8.0,
                          min_z + (max_z - min_z) * iz / 8.0)
            if polygon.covers(point):
                candidates.append(point)
    def score(point):
        clearance = polygon.boundary.distance(point)
        return clearance + (0.18 * point.distance(away_from) if away_from is not None else 0.0)
    return max(candidates, key=score)


def _sloped_surface(builder, node, material, geometry, height_at) -> None:
    for polygon in _polygons(geometry):
        triangles = shapely.constrained_delaunay_triangles(_valid(polygon))
        for triangle in triangles.geoms:
            coords = list(triangle.exterior.coords)[:3]
            cross_xz = ((coords[1][0] - coords[0][0]) * (coords[2][1] - coords[0][1]) -
                        (coords[1][1] - coords[0][1]) * (coords[2][0] - coords[0][0]))
            if abs(cross_xz) < 1e-8:
                continue
            if cross_xz > 0:
                coords[1], coords[2] = coords[2], coords[1]
            builder.triangle(node, material, *[
                (float(x), float(height_at(x, z)), float(z)) for x, z in coords
            ])


def _hip_roof(builder, node, material, polygon: Polygon, roof_y: float) -> None:
    """A true four-plane roof fitted to the canteen's mapped rotated outline."""
    center, axis, long, short = _roof_frame(polygon)
    ux, uz = axis
    vx, vz = -uz, ux
    overhang = 0.65
    half_l, half_w = long * 0.5 + overhang, short * 0.5 + overhang
    ridge_half = max(0.0, half_l - half_w)
    rise = min(4.4, max(2.2, short * 0.072))
    eave = _detail_buffer(polygon, overhang)
    envelope = _oriented_rectangle(center, axis, half_l * 2.0, half_w * 2.0)
    eave = eave.intersection(envelope)
    _extrude(builder, node, material, material, eave, roof_y - 0.16, roof_y + 0.16)
    base_y = roof_y + 0.16

    def world(u, v):
        return (center.x + ux * u + vx * v, center.y + uz * u + vz * v)

    local_planes = [
        [(-half_l, -half_w), (half_l, -half_w), (ridge_half, 0.0), (-ridge_half, 0.0)],
        [(half_l, half_w), (-half_l, half_w), (-ridge_half, 0.0), (ridge_half, 0.0)],
        [(half_l, -half_w), (half_l, half_w), (ridge_half, 0.0)],
        [(-half_l, half_w), (-half_l, -half_w), (-ridge_half, 0.0)],
    ]
    def height_at(x, z):
        dx, dz = x - center.x, z - center.y
        v = dx * vx + dz * vz
        return base_y + rise * max(0.0, 1.0 - abs(v) / half_w)

    for plane in local_planes:
        roof_plane = Polygon([world(u, v) for u, v in plane]).intersection(eave)
        _sloped_surface(builder, node, material, roof_plane, height_at)
    if ridge_half > 0.8:
        _beam(builder, node, material, world(-ridge_half, 0.0), world(ridge_half, 0.0),
              base_y + rise - 0.05, base_y + rise + 0.16, 0.34)
    else:
        cap = _oriented_rectangle(Point(world(0.0, 0.0)), axis, 0.72, 0.72)
        _extrude(builder, node, material, material, cap,
                 base_y + rise - 0.04, base_y + rise + 0.16)


def _roof_machine_room(builder, node, roof_material, geometry, roof_y,
                       along=10.0, across=6.0, height=2.3, away_from=None):
    """Place only fully contained plant; small/complex roofs simply get none."""
    placed = []
    for polygon in _polygons(geometry):
        if polygon.area < along * across * 2.3:
            continue
        center = _roof_anchor(polygon, away_from=away_from)
        _, axis, _, _ = _roof_frame(polygon)
        room = None
        for scale in (1.0, 0.82, 0.66, 0.52):
            candidate = _oriented_rectangle(center, axis, along * scale, across * scale)
            if polygon.covers(candidate):
                room = candidate
                break
        if room is None:
            continue
        _extrude(builder, node, "roofunit", roof_material, room,
                 roof_y, roof_y + height)
        cap = _detail_buffer(room, 0.18)
        _extrude(builder, node, roof_material, roof_material, cap,
                 roof_y + height, roof_y + height + 0.16)
        vent = _oriented_rectangle(center, axis, min(2.0, along * 0.25), min(1.0, across * 0.25))
        if room.covers(vent):
            _extrude(builder, node, "metal", "metal", vent,
                     roof_y + height + 0.16, roof_y + height + 0.58)
        placed.append(room)
    return placed


def _vertical_corner_trim(builder, node, material, geometry, bottom, top) -> None:
    for polygon in _polygons(geometry):
        polygon = _oriented(polygon)
        coords = list(polygon.exterior.coords)
        for index in range(1, len(coords) - 1):
            previous, current, following = coords[index - 1], coords[index], coords[index + 1]
            first = (current[0] - previous[0], current[1] - previous[1])
            second = (following[0] - current[0], following[1] - current[1])
            len0, len1 = sqrt(first[0] ** 2 + first[1] ** 2), sqrt(second[0] ** 2 + second[1] ** 2)
            cross = first[0] * second[1] - first[1] * second[0]
            if min(len0, len1) < 4.0 or cross <= 0.05:
                continue
            trim = box(current[0] - 0.14, current[1] - 0.14,
                       current[0] + 0.14, current[1] + 0.14)
            _extrude(builder, node, material, material, trim, bottom, top)


def _entrance_canopy(builder, node, geometry, base, roads, canteen=False) -> None:
    """Infer one main frontage from road access; the canopy is not a surveyed entrance."""
    candidates = []
    for polygon in _polygons(geometry):
        polygon = _oriented(polygon)
        coords = list(polygon.exterior.coords)
        for first, second in zip(coords, coords[1:]):
            dx, dz = second[0] - first[0], second[1] - first[1]
            length = sqrt(dx * dx + dz * dz)
            if length < 8.0:
                continue
            ux, uz = dx / length, dz / length
            outward = (uz, -ux)
            midpoint = Point((first[0] + second[0]) * 0.5, (first[1] + second[1]) * 0.5)
            probe = Point(midpoint.x + outward[0] * 0.5, midpoint.y + outward[1] * 0.5)
            road_distance = roads.distance(probe) if roads is not None else 12.0
            if roads is not None and not 2.45 <= road_distance <= 38.0:
                continue
            width = min(16.0 if canteen else 14.0, length * 0.54)
            depth = min(4.2 if canteen else 3.8, road_distance - 0.35)
            if depth < 2.1:
                continue
            vx, vz = outward
            local = [(-width * 0.5, -0.22), (width * 0.5, -0.22),
                     (width * 0.5, depth), (-width * 0.5, depth)]
            footprint = Polygon([(midpoint.x + ux * u + vx * v, midpoint.y + uz * u + vz * v)
                                 for u, v in local])
            if footprint.intersection(polygon).area > width * 0.30 + 0.2:
                continue
            score = road_distance - min(length, 32.0) * 0.075
            candidates.append((score, footprint, midpoint, ux, uz, vx, vz, width, depth))
    if not candidates:
        return
    _, footprint, midpoint, ux, uz, vx, vz, width, depth = min(candidates, key=lambda item: item[0])
    soffit = max(0.13, base) + (3.15 if canteen else 3.35)
    _extrude(builder, node, "marquee", "marquee", footprint, soffit, soffit + 0.24)
    front0 = (midpoint.x + vx * depth - ux * width * 0.5,
              midpoint.y + vz * depth - uz * width * 0.5)
    front1 = (midpoint.x + vx * depth + ux * width * 0.5,
              midpoint.y + vz * depth + uz * width * 0.5)
    _beam(builder, node, "signblue", front0, front1, soffit - 0.10, soffit + 0.24, 0.16)
    column_offsets = (-width * 0.40, 0.0, width * 0.40) if width > 12.0 else (-width * 0.40, width * 0.40)
    for offset in column_offsets:
        x = midpoint.x + vx * (depth - 0.30) + ux * offset
        z = midpoint.y + vz * (depth - 0.30) + uz * offset
        column = box(x - 0.10, z - 0.10, x + 0.10, z + 0.10)
        _extrude(builder, node, "metal", "metal", column, max(0.13, base), soffit)


def _building_plinth(builder, node, roof_material, geometry, base) -> None:
    if base > 0.5:
        return
    ring = _outline_ring(geometry, 0.28, 0.12)
    if ring is not None:
        _extrude(builder, node, "detail", roof_material, ring, 0.025, max(0.18, base + 0.10))


def _paint_line(builder, node, material, line, y, width=0.11, clip=None) -> None:
    if line is None or line.is_empty:
        return
    for part in _lines(line):
        paint = part.buffer(width * 0.5, quad_segs=1, cap_style="flat", join_style="round")
        if clip is not None:
            paint = paint.intersection(clip)
        _surface(builder, node, material, paint, y)


def _sport_for(tags: dict[str, str]) -> str | None:
    sports = {item.strip() for item in tags.get("sport", "").lower().split(";")}
    recognized = sports.intersection(("basketball", "tennis", "volleyball", "badminton", "soccer"))
    if len(recognized) == 1:
        return recognized.pop()
    if recognized:
        return None
    name = tags.get("name", "")
    matches = []
    for needle, kind in (("篮球", "basketball"), ("网球", "tennis"),
                         ("排球", "volleyball"), ("羽毛", "badminton"), ("足球", "soccer")):
        if needle in name:
            matches.append(kind)
    return matches[0] if len(matches) == 1 else None


def _standard_court(builder, node, geometry, sport, y) -> bool:
    """Draw tag-appropriate regulation markings, uniformly fitted inside runoff."""
    dimensions = {
        "basketball": (28.0, 15.0), "tennis": (23.77, 10.97),
        "volleyball": (18.0, 9.0), "badminton": (13.4, 6.1),
        "soccer": (105.0, 68.0),
    }
    if sport not in dimensions:
        return False
    standard_l, standard_w = dimensions[sport]
    marked = False
    for polygon in _polygons(geometry):
        if polygon.area < 45.0:
            continue
        center, axis, mapped_l, mapped_w = _roof_frame(polygon)
        if mapped_l > max(standard_l + 16.0, standard_l * 1.65) or mapped_w > max(standard_w + 12.0, standard_w * 1.8):
            continue
        margin = 2.0 if sport == "soccer" else 0.8
        scale = min(1.0, (mapped_l - margin * 2.0) / standard_l,
                    (mapped_w - margin * 2.0) / standard_w)
        if scale < (0.30 if sport == "soccer" else 0.58):
            continue
        ux, uz = axis
        vx, vz = -uz, ux
        def world(u, v):
            return (center.x + (ux * u + vx * v) * scale,
                    center.y + (uz * u + vz * v) * scale)
        def line(coords):
            return LineString([world(u, v) for u, v in coords])
        def circle(u, v, radius, start=0.0, end=2 * pi, steps=40):
            return line([(u + cos(start + (end - start) * index / steps) * radius,
                          v + sin(start + (end - start) * index / steps) * radius)
                         for index in range(steps + 1)])
        l, w = standard_l * 0.5, standard_w * 0.5
        lines = [line([(-l, -w), (l, -w), (l, w), (-l, w), (-l, -w)])]
        if sport in ("basketball", "tennis", "volleyball", "badminton", "soccer"):
            lines.append(line([(0.0, -w), (0.0, w)]))
        if sport in ("basketball", "soccer"):
            lines.append(circle(0.0, 0.0, 1.8 if sport == "basketball" else 9.15))
        if sport == "basketball":
            for sign in (-1.0, 1.0):
                baseline = sign * l
                inside = -sign
                free_throw = baseline + inside * 5.8
                lines.append(line([(baseline, -2.45), (free_throw, -2.45),
                                   (free_throw, 2.45), (baseline, 2.45)]))
                lines.append(circle(free_throw, 0.0, 1.8))
                basket = baseline + inside * 1.575
                join = sqrt(6.75 ** 2 - 6.6 ** 2)
                for side in (-6.6, 6.6):
                    lines.append(line([(baseline, side), (basket + inside * join, side)]))
                lines.append(line([(basket + inside * sqrt(max(0.0, 6.75 ** 2 - v ** 2)), v)
                                   for v in np.linspace(-6.6, 6.6, 37)]))
        elif sport == "tennis":
            singles = 8.23 * 0.5
            lines.extend([line([(-l, -singles), (l, -singles)]),
                          line([(-l, singles), (l, singles)]),
                          line([(-6.4, -singles), (-6.4, singles)]),
                          line([(6.4, -singles), (6.4, singles)]),
                          line([(-6.4, 0.0), (6.4, 0.0)])])
        elif sport == "volleyball":
            lines.extend([line([(-3.0, -w), (-3.0, w)]), line([(3.0, -w), (3.0, w)])])
        elif sport == "badminton":
            singles = 5.18 * 0.5
            lines.extend([line([(-l, -singles), (l, -singles)]),
                          line([(-l, singles), (l, singles)]),
                          line([(-1.98, -w), (-1.98, w)]), line([(1.98, -w), (1.98, w)]),
                          line([(-l + 0.76, -w), (-l + 0.76, w)]),
                          line([(l - 0.76, -w), (l - 0.76, w)]),
                          line([(-l, 0.0), (-1.98, 0.0)]), line([(1.98, 0.0), (l, 0.0)])])
        elif sport == "soccer":
            for sign in (-1.0, 1.0):
                baseline = sign * l
                inside = -sign
                for depth, box_width in ((16.5, 40.32), (5.5, 18.32)):
                    edge = baseline + inside * depth
                    lines.append(line([(baseline, -box_width * 0.5), (edge, -box_width * 0.5),
                                       (edge, box_width * 0.5), (baseline, box_width * 0.5)]))
                spot = baseline + inside * 11.0
                dot = Point(*world(spot, 0.0)).buffer(0.11 * scale, quad_segs=2)
                _surface(builder, node, "lane", dot.intersection(polygon), y)
                arc_half = sqrt(9.15 ** 2 - 5.5 ** 2)
                lines.append(line([(spot + inside * sqrt(max(0.0, 9.15 ** 2 - v ** 2)), v)
                                   for v in np.linspace(-arc_half, arc_half, 25)]))
        for marking in lines:
            _paint_line(builder, node, "lane", marking, y, 0.105 if sport != "soccer" else 0.12, polygon)
        marked = True
    return marked


def _street_network(ways, way_tags, nodes):
    from campus_bridges import RoadWay

    records = []
    for way_id, way in ways.items():
        tags = way_tags[way_id]
        highway = tags.get("highway")
        if not highway or highway == "platform" or tags.get("area") == "yes":
            continue
        if tags.get("tunnel") not in (None, "no", "false", "0", "building_passage"):
            continue
        if tags.get("layer", "").startswith("-") and tags.get("tunnel") != "building_passage":
            continue
        line = _line_string_from_way(way, nodes)
        if line is None:
            continue
        material = "path" if highway in ("footway", "path", "cycleway", "pedestrian", "steps") else "road"
        refs = tuple(int(nd.get("ref")) for nd in way.findall("nd"))
        for part in _lines(line.intersection(CLIP)):
            records.append(RoadWay(way_id, tags, part, _road_width(tags), material, refs))
    return records


def _shrub(builder, node, x, z, size, ground=0.14) -> None:
    sides = 6
    lower, middle = [], []
    for index in range(sides):
        angle = 2 * pi * index / sides
        lower.append((x + cos(angle) * 0.58 * size, z + sin(angle) * 0.58 * size))
        middle.append((x + cos(angle) * 0.88 * size, z + sin(angle) * 0.88 * size))
    apex = (float(x), float(ground + 1.25 * size), float(z))
    for index in range(sides):
        following = (index + 1) % sides
        low0 = (float(lower[index][0]), float(ground), float(lower[index][1]))
        low1 = (float(lower[following][0]), float(ground), float(lower[following][1]))
        mid0 = (float(middle[index][0]), float(ground + 0.62 * size), float(middle[index][1]))
        mid1 = (float(middle[following][0]), float(ground + 0.62 * size), float(middle[following][1]))
        material = "treelight" if index in (1, 2) else "forest"
        builder.triangle(node, material, low0, mid0, mid1)
        builder.triangle(node, material, low0, mid1, low1)
        builder.triangle(node, material, mid0, apex, mid1)


def _tree_size_at(point, desired, exclusion):
    if exclusion is None:
        return desired
    clearance = exclusion.geometries[exclusion.nearest(point)].distance(point)
    size = min(desired, (clearance - 0.28) / 2.15)
    return size if clearance >= 1.20 and size >= 0.50 else None


def _transfer_point_feature_to_roof(features, point_features, feature_id, mesh_owner):
    """Attach an already verified point feature to its adopted roof, if both exist."""
    point_index = next(
        (index for index, point in enumerate(point_features) if point[0].get("id") == feature_id),
        None,
    )
    if point_index is None:
        return point_features
    features[mesh_owner] = point_features[point_index][0]
    return [*point_features[:point_index], *point_features[point_index + 1:]]


def build(osm_path, terrain):
    """Return world-space triangle batches, scene metadata and selectable mesh owners.

    Geometry is deliberately static and offline.  Building heights not present
    in OSM are estimated, and the returned stats make that distinction explicit.
    """
    root = ET.parse(osm_path).getroot()
    nodes = {
        int(element.get("id", "0")): (float(element.get("lon")), float(element.get("lat")))
        for element in root.findall("node")
        if element.get("lon") is not None and element.get("lat") is not None
    }
    node_tags = {int(element.get("id", "0")): _tags(element) for element in root.findall("node")}
    ways = {int(element.get("id", "0")): element for element in root.findall("way")}
    context = json.loads(terrain.source_path.with_name("hust-campus-context.json").read_text(encoding="utf-8"))
    # The bbox omits the final edge of the 喻家湖 multipolygon: both of
    # its nodes lie beyond the north edge. Close it before cutting the map.
    link = context["shoreline"]
    if link["way_id"] not in ways:
        segment = ET.Element("way", id=str(link["way_id"]))
        for ref in link["refs"]:
            ET.SubElement(segment, "nd", ref=str(ref))
        ways[link["way_id"]] = segment
    way_tags = {osm_id: _tags(element) for osm_id, element in ways.items()}
    relations = {int(element.get("id", "0")): element for element in root.findall("relation")}
    relation_tags = {osm_id: _tags(element) for osm_id, element in relations.items()}

    road_way_records = _street_network(ways, way_tags, nodes)
    local_nodes = {node_id: _project(*lonlat) for node_id, lonlat in nodes.items()}
    terrain.fit_district(road_way_records, [(*local_nodes[nid], float(tags["ele"]))
                                          for nid, tags in node_tags.items()
                                          if tags.get("natural") == "peak" and tags.get("ele")])
    builder = _BatchBuilder()
    _site_plinth(builder)
    _surface(builder, "site/ground", "ground", CLIP, 0.0)

    # Untagged rings belong only to their relation. Explicitly mapped interior
    # courts, islands and other features retain their own land cover.
    relation_members = set()
    relation_geometries = {}
    for relation_id, relation in relations.items():
        tags = relation_tags[relation_id]
        kind = _area_kind(tags)
        if not kind or tags.get("type") not in ("multipolygon", "building"):
            continue
        geometry = _relation_geometry(relation, ways, nodes)
        if geometry is None:
            continue
        relation_geometries[relation_id] = geometry
        for member in relation.findall("member"):
            if member.get("type") != "way":
                continue
            ref = int(member.get("ref", "0"))
            member_kind = _area_kind(way_tags.get(ref, {}))
            if not member_kind or (member.get("role", "") != "inner" and member_kind == kind):
                relation_members.add(ref)

    area_records = []
    building_records = []
    for relation_id, geometry in relation_geometries.items():
        tags = relation_tags[relation_id]
        kind = _area_kind(tags)
        name = _object_name("relation", relation_id, tags)
        record = ("relation", relation_id, name, tags, geometry)
        if kind == "building":
            building_records.append(record)
        else:
            area_records.append(record)
    for way_id, way in ways.items():
        if way_id in relation_members:
            continue
        tags = way_tags[way_id]
        kind = _area_kind(tags)
        if not kind:
            continue
        geometry = _polygon_from_way(way, nodes)
        if geometry is None:
            continue
        record = ("way", way_id, _object_name("way", way_id, tags), tags, geometry)
        if kind == "building":
            building_records.append(record)
        else:
            area_records.append(record)

    # Keep only real, clipped objects for modelling and QA.
    # The 4.35 ha 楚云别院 record is a -1 layer parcel around a pond,
    # not a roof. Keep mapped waterside pavilions, even over open water.
    building_records = [r for r in building_records if _clip(r[4]) is not None
                        and not (context["buildings"].get(f"{r[0]}/{r[1]}") == "water"
                                 and (r[3].get("layer") == "-1" or r[3].get("amenity") == "restaurant"))]
    area_records = [record for record in area_records if _clip(record[4]) is not None]
    from campus_features import classify
    from campus_sports import OUTDOOR_PITCHES, add_sports
    from campus_gates import build_gates
    from campus_outlines import decorate

    features, ignored, point_features = classify(root, nodes, building_records)
    excluded_housing_records = [record for record in building_records if record[2] in ignored]
    building_records = [record for record in building_records if record[2] not in ignored]

    # Overture's OSM-derived records are not independent evidence. Add only
    # source-identified East Asian roofprints missing from retained OSM, with
    # no inferred names or uses. Only a corroborated roof within a verified
    # parcel can inherit the parcel's identity. Do not extrude the boundary.
    from campus_independent_buildings import DEFAULT_SOURCE, supplement_buildings

    campus_boundary = _clip(_relation_geometry(relations[CAMPUS_RELATION_ID], ways, nodes))
    corroborated_areas = [
        ("way", wid, _object_name("way", wid, way_tags[wid]), way_tags[wid],
         _clip(_polygon_from_way(ways[wid], nodes)))
        for wid in ROOF_PARCELS
    ]
    building_records, independent_geometry = supplement_buildings(
        building_records,
        DEFAULT_SOURCE,
        clip=CLIP,
        protected_records=excluded_housing_records,
        surface_checks=context["buildings"],
        street_edges=(road.line.buffer(road.width * .38, quad_segs=2) for road in road_way_records
                      if road.material == "road" and not road.tags.get("bridge") and not road.tags.get("tunnel")),
        outdoor_pitches=(geometry for kind, osm_id, _, _, geometry in area_records
                         if kind == "way" and osm_id in OUTDOOR_PITCHES),
        corroborated_areas=corroborated_areas,
        campus=campus_boundary,
    )
    # Keep only corroborated background massing on residential blocks. No
    # names, atlas IDs, public address targets or outlines for private homes.
    background = [r for r in excluded_housing_records
                  if context["buildings"].get(f"{r[0]}/{r[1]}") == "roof"]
    building_records.extend(background)
    adopted = {a["mesh_owner"] for a in independent_geometry["corroborated_area_adoptions"]}
    # Avoid a second selectable ground surface extending beyond the roof.
    area_records = [record for record in area_records if record[2] not in adopted]
    for adoption in independent_geometry["corroborated_area_adoptions"]:
        point_features = _transfer_point_feature_to_roof(
            features, point_features, f"{adoption['osm_type']}/{adoption['osm_id']}", adoption["mesh_owner"]
        )

    # Ground-cover surfaces are ordered by small physical offsets rather than
    # overlapping coplanar duplicates.  Relation holes survive every operation.
    water_geometries = []
    woodland = []
    plazas = []
    sports_records = []
    deck_records = []
    for object_kind, osm_id, name, tags, source_geometry in area_records:
        kind = _area_kind(tags)
        geometry = _clip(source_geometry)
        if geometry is None:
            continue
        if kind == "water":
            water_geometries.append(geometry)
            _surface(builder, name, "water", geometry, 0.046)
            shore = geometry.buffer(0.85).difference(geometry.buffer(-0.85))
            _surface(builder, name, "wateredge", _clip(shore), 0.066)
        elif kind in ("track", "court", "field", "sports_complex"):
            sports_records.append((kind, name, tags, geometry))
        elif kind == "deck":
            deck_records.append((name, tags, geometry))
        else:
            material = {"forest": "forest", "greenspace": "greenspace", "path": "path"}.get(kind, "ground")
            height = {"forest": 0.034, "greenspace": 0.022, "ground": 0.010, "path": 0.072}[kind]
            _surface(builder, name, material, geometry, height)
            if kind in ("forest", "greenspace"):
                woodland.append((osm_id, kind, geometry))
            elif kind == "path":
                plazas.append(geometry)

    # The mapped river centreline is only used where no mapped water polygon
    # already covers it.
    water_union = unary_union(water_geometries) if water_geometries else None
    for way_id, way in ways.items():
        tags = way_tags[way_id]
        if tags.get("waterway") != "river":
            continue
        line = _line_string_from_way(way, nodes)
        if line is None:
            continue
        name = _object_name("way", way_id, tags)
        river = _clip(line.buffer(max(2.5, (_number(tags.get("width")) or 5.0) * 0.5), cap_style="round"))
        if river is None:
            continue
        if water_union is not None:
            river = river.difference(water_union)
        _surface(builder, name, "water", river, 0.048)
        water_union = river if water_union is None else unary_union((water_union, river))

    sports_records = add_sports(builder, sports_records, features, terrain)
    for kind, name, tags, geometry in sports_records:
        if kind == "sports_complex":
            _surface(builder, name, "path", geometry, 0.054)
        elif kind == "track":
            _track_geometry(builder, name, geometry, tags)
        else:
            material = "court" if kind == "court" else "field"
            # The large athletics envelope sits below its mapped soccer and
            # event-area insets, avoiding coplanar duplicates of the infield.
            is_athletics_envelope = tags.get("sport") == "athletics" and geometry.area > 3000
            surface_y = 0.058 if is_athletics_envelope else (0.091 if kind == "court" else 0.083)
            _surface(builder, name, material, geometry, surface_y)
            sport = _sport_for(tags)
            if not _standard_court(builder, name, geometry, sport, surface_y + 0.020):
                _perimeter_line(builder, name, "lane", geometry, surface_y + 0.020)

    # Bridge evidence is limited to OSM bridge ways and man_made=bridge areas.
    # Platforms, piers, culverts and tunnels never become elevated bridge decks.
    # Shared carriageways/sidewalks and connected bridge pieces are emitted once.
    from campus_bridges import build_bridges
    from campus_roads import build_roads

    terrain.set_water(water_union)
    gate_batches, gate_features = build_gates(root, nodes, terrain)
    gate_points = [Point(g["entryXZ"]) for g in gate_features.values()]
    cuts = []
    platforms = []
    for _, _, _, tags, footprint in building_records:
        if tags.get("leisure") == "sports_centre" and footprint.area > 1000:
            platforms.append((footprint, terrain.platform_level(footprint)))
    for gate in gate_features.values():
        x, z = gate["entryXZ"]
        yaw = radians(gate["viewYaw"])
        # The south monument is recessed 23 m from the perimeter, behind
        # two paved walks. Open the entire forecourt rather than just the stone.
        main = gate["id"] == "gate/south-main"
        left = right = 32. if main else 9.
        if gate["id"] == "node/1179089188":
            # South Four's masonry wing replaces the boundary all the way to
            # its plaque; the opposite return meets the side of the booth.
            left, right = 10.45, 9.25
        front = 29. if main else 4.
        cut = Polygon([(x+u*cos(yaw)+v*sin(yaw), z-u*sin(yaw)+v*cos(yaw))
                       for u,v in ((-left,-4.), (right,-4.), (right,front), (-left,front))])
        cuts.append(cut)
        platforms.append((cut, terrain.height(x, z)))
    terrain.grade_sites(platforms)
    openings = unary_union(cuts)

    bridge_areas = []
    for way_id, way in ways.items():
        tags = way_tags[way_id]
        if (tags.get("man_made") != "bridge" or tags.get("tunnel", "no") not in ("no", "false", "0")
                or tags.get("culvert", "no") not in ("no", "false", "0")):
            continue
        geometry = _clip(_polygon_from_way(way, nodes))
        if geometry is not None:
            bridge_areas.append((way_id, tags, geometry))

    bridge_build = build_bridges(
        builder=builder,
        records=road_way_records,
        areas=bridge_areas,
        water=water_union,
        terrain=terrain,
        node_points=local_nodes,
    )
    bridge_landmarks = bridge_build.landmarks
    bridge_stats = bridge_build.stats
    bridge_stats["skipped"]["non_bridge_platform_or_pier_area_count"] = sum(
        tags.get("man_made") in ("pier", "platform") for _, tags, _ in deck_records
    )

    road_surfaces, road_count, marked_road_way_count, road_stats = build_roads(
        builder, road_way_records, bridge_build,
        [r[4] for r in building_records if r[1] != 104_350_466], water_union)
    road_union = unary_union(road_surfaces) if road_surfaces else None

    # Real barrier geometry, kept deliberately low so it reads as site detail.
    for way_id, way in ways.items():
        tags = way_tags[way_id]
        barrier = tags.get("barrier")
        if barrier not in ("wall", "retaining_wall", "fence", "city_wall"):
            continue
        line = _line_string_from_way(way, nodes)
        if line is None:
            continue
        name = _object_name("way", way_id, tags)
        # Some perimeter ways pass straight through a tagged gate node.
        edge = line.difference(openings)
        geometry = _clip(edge.buffer(0.16 if barrier == "fence" else 0.25, cap_style="flat"))
        height = 1.25 if barrier == "fence" else (_number(tags.get("height")) or 1.65)
        _extrude(builder, name, "metal" if barrier == "fence" else "detail", "detail", geometry, 0.08, height)

    # Build a part union for each parent.  Parts are rendered once, and only
    # the uncovered remainder of the parent mass is emitted.
    part_records = [record for record in building_records if record[3].get("building:part")]
    parent_records = [record for record in building_records if record[3].get("building") and not record[3].get("building:part")]
    part_geometries = [_clip(record[4]) for record in part_records]
    parent_geometries = [_clip(record[4]) for record in parent_records]
    part_index_tree = shapely.STRtree(part_geometries)
    parts_by_parent = {}
    covered_parts = set()
    for parent_index, parent in enumerate(parent_records):
        parent_geometry = parent_geometries[parent_index]
        matches = []
        for part_index in sorted(map(int, part_index_tree.query(parent_geometry))):
            part_geometry = part_geometries[part_index]
            if parent_geometry.intersection(part_geometry).area > part_geometry.area * 0.55:
                matches.append(part_index)
                covered_parts.add(part_index)
        if matches:
            parts_by_parent[parent_index] = matches

    height_sources = Counter()
    landmark_top = {}
    rendered_part_indices = set()
    rendered_parent_count = len(parent_records)
    heights = {}
    for _, oid, owner, tags, footprint in building_records:
        values = _height_for(tags, oid, terrain, footprint)
        # A coarse DSM commonly samples the trees beside a narrow, long
        # apartment slab. Use a mid-rise estimate rather than a 2-storey villa.
        if (owner in ignored or features.get(owner, {}).get("category") == "dorm") and (
                values[4] in ("dsm_estimate", "estimated") and values[2] < 5 and footprint.area > 390):
            values = (0., 5 * DEFAULT_STOREY_HEIGHT, 5, DEFAULT_STOREY_HEIGHT, "residential_estimate")
        heights[owner] = values
    height_sources.update(heights[r[2]][4] for r in parent_records)

    def render_building(record, geometry_override=None):
        object_kind, osm_id, name, tags, source_geometry = record
        geometry = _clip(geometry_override if geometry_override is not None else source_geometry)
        if geometry is None or geometry.area < 0.5:
            return
        if (object_kind, osm_id) == ("way", 104_350_466):
            # The entrance spanning the mapped 湖溪路 building_passage is now
            # represented by the east gate itself, not a solid apartment block.
            return
        if (object_kind, osm_id) == ("way", 1_007_360_991):
            from campus_natatorium import build_natatorium
            return build_natatorium(builder, name, geometry, road_union)
        if (object_kind, osm_id) == ("way", 1_023_153_563):
            from campus_arena import build_arena
            return build_arena(builder, name, geometry)
        if (object_kind, osm_id) == ("relation", 14_697_753):
            from campus_arena import build_terrace
            return build_terrace(builder, name, geometry)
        category = features.get(name, {}).get("category")
        base, top, storeys, floor_pitch, _ = heights[name]
        if osm_id == EAST9_ID:
            wall_material, roof_material = "djwall", "djroof"
        elif osm_id in (CANTEEN_ID, 1228820963, 1228820964, 1228820965) or category == "dining":
            wall_material, roof_material = "diningwall", "diningroof"
        elif category == "dorm":
            wall_material, roof_material = "djwall", "roof"
        elif ("glass" in tags.get("building:material", "").lower() or tags.get("shop") == "mall"
              or osm_id in (103495735, 105246714) or (storeys >= 9 and tags.get("building") == "commercial")):
            wall_material, roof_material = "glass", "roof"
        else:
            wall_material, roof_material = "wall", "roof"
            finish = tags.get("roof:material", "")
            if finish in {"tile", "roof_tiles", "clay"} or (not finish and storeys <= 2 and geometry.area < 260):
                roof_material = "clayroof"
        _extrude(builder, name, wall_material, roof_material, geometry, max(0.13, base), top)
        _building_plinth(builder, name, roof_material, geometry, max(0.13, base))
        if osm_id in (EAST9_ID, CANTEEN_ID, WEST12):
            levels = [max(0.13, base) + floor_pitch * index for index in range(1, storeys)]
            _edge_bands(builder, name, roof_material, geometry, levels, thickness=0.15, width=0.25)
            _vertical_corner_trim(builder, name, roof_material, geometry, max(0.13, base) + 0.18, top - 0.08)
            if osm_id == CANTEEN_ID:
                for polygon in _polygons(geometry):
                    _hip_roof(builder, name, roof_material, polygon, top)
            else:
                eave = _detail_buffer(geometry, 0.48)
                _extrude(builder, name, roof_material, roof_material, eave, top - 0.14, top + 0.18)
                parapet = _outline_ring(geometry, 0.12, 0.24)
                _extrude(builder, name, roof_material, roof_material, parapet, top + 0.18, top + 0.52)
                rooms = _roof_machine_room(builder, name, roof_material, geometry, top + 0.18,
                                           along=11.0, across=6.5, height=2.45)
                if rooms:
                    _roof_machine_room(builder, name, roof_material, geometry, top + 0.18,
                                       along=7.0, across=4.5, height=1.85, away_from=rooms[0].centroid)
            _entrance_canopy(builder, name, geometry, base, road_union, canteen=osm_id == CANTEEN_ID)
            # Local roof offset; terrain placement adds the building foundation datum.
            landmark_top[osm_id] = top + 0.40
        else:
            if geometry.area > 6.0:
                parapet = _outline_ring(geometry, 0.10, 0.20)
                _extrude(builder, name, roof_material, roof_material, parapet, top, top + 0.30)
            if osm_id in (103495735, 105246714, 1228820963, 1228820964, 1228820965) or tags.get("shop") == "mall":
                _edge_bands(builder, name, "metal", geometry, [floor_pitch * i for i in range(1, storeys)],
                            thickness=.26, width=.72)
                _vertical_corner_trim(builder, name, "metal", geometry, .15, top)
                _entrance_canopy(builder, name, geometry, base, road_union, canteen=True)
            elif category in ("named", "teaching", "dining", "shop") and geometry.area > 680 and not base:
                _entrance_canopy(builder, name, geometry, base, road_union, canteen=category == "dining")
                _edge_bands(builder, name, "metal", geometry,
                            [floor_pitch * i for i in range(1, storeys, 2)], thickness=.18, width=.4)
            if geometry.area > 650.0 and osm_id % 3 == 0:
                _roof_machine_room(builder, name, roof_material, geometry, top + 0.30,
                                   along=5.5, across=3.6, height=1.35)

    for parent_index, record in enumerate(parent_records):
        geometry = parent_geometries[parent_index]
        matches = parts_by_parent.get(parent_index, [])
        if matches and geometry is not None:
            parts = [part_geometries[index] for index in matches if part_geometries[index] is not None]
            if parts:
                geometry = geometry.difference(unary_union(parts))
        render_building(record, geometry)
        for part_index in matches:
            if part_index in rendered_part_indices:
                continue
            render_building(part_records[part_index], part_geometries[part_index])
            rendered_part_indices.add(part_index)
    for part_index, record in enumerate(part_records):
        if part_index not in rendered_part_indices:
            render_building(record, part_geometries[part_index])
            rendered_part_indices.add(part_index)

    # Trees on explicitly mapped nodes/rows use their actual geography.  The
    # optional woodland scatter is a generalized canopy, never a claim of
    # surveyed individual tree positions.
    building_union = unary_union(
        [geometry for geometry in [*parent_geometries, *part_geometries] if geometry is not None]
    )
    sports_union = unary_union([record[3] for record in sports_records]) if sports_records else None
    exclusion_parts = [geometry for geometry in
                       (building_union, road_union, water_union, sports_union)
                       if geometry is not None and not geometry.is_empty]
    exclusion = unary_union(exclusion_parts) if exclusion_parts else None
    exclusion_index = shapely.STRtree([*filter(lambda p: p is not None, parent_geometries),
                                      *filter(lambda p: p is not None, part_geometries),
                                      *road_surfaces, *water_geometries, *(r[3] for r in sports_records)]) if exclusion_parts else None

    # Satellite-derived landscape across the whole district, including the
    # north slopes and the blocks south of Luoyu Road. Vectors take priority.
    reserved = [g for _, _, g in woodland] + plazas + [p.buffer(20., quad_segs=4) for p in gate_points]
    for g, margin in ((building_union, 2.6), (road_union, 1.), (sports_union, 1.5), (water_union, 1.)):
        if g is not None:
            reserved.append(g.simplify(.35).buffer(margin, quad_segs=2))
    open_space = terrain.planted_land().intersection(CLIP).difference(unary_union(reserved))
    beds = open_space.buffer(-1.5, quad_segs=2).buffer(1.5, quad_segs=2).simplify(.8)
    plantings = [p for p in _polygons(beds) if p.area > 65.]
    for p in plantings:
        _surface(builder, "landscape/district-beds", "greenspace", p, .036)
    # Keep the crowns off mapped buildings and carriageways. The closer spacing
    # around ponds reflects the tree-lined banks visible in the south aerials.
    beds = MultiPolygon(plantings)
    shapely.prepare(beds)
    trees_in_beds = 0
    for row, z in enumerate(np.arange(CLIP.bounds[1], CLIP.bounds[3], 12.)):
        for col, x in enumerate(np.arange(CLIP.bounds[0], CLIP.bounds[2], 12.)):
            px = x + 8. * _hash01(row, col, 57)
            pz = z + 8. * _hash01(row, col, 63)
            if not shapely.contains_xy(beds, px, pz):
                continue
            point = Point(px, pz)
            near_pond = water_union is not None and shapely.dwithin(water_union, point, 24.)
            if _hash01(row, col, 51) > (.63 if near_pond else .32):
                continue
            size = _tree_size_at(point, 1.15 + .62 * _hash01(col, row, 71), exclusion_index)
            if size is not None:
                _tree(builder, "landscape/avenue-trees", px, pz, size, ground=-.04)
                trees_in_beds += 1

    mapped_hedge_way_count = 0
    for way_id, way in ways.items():
        if way_tags[way_id].get("barrier") != "hedge":
            continue
        line = _line_string_from_way(way, nodes)
        if line is None:
            continue
        hedge = _clip(line.buffer(0.52, quad_segs=1, cap_style="flat"))
        if hedge is None:
            continue
        if exclusion is not None:
            hedge = hedge.difference(exclusion)
        if hedge.is_empty:
            continue
        _extrude(builder, _object_name("way", way_id, way_tags[way_id]),
                 "forest", "treelight", hedge, 0.10, 1.05)
        mapped_hedge_way_count += 1

    actual_tree_nodes = 0
    for node_id, tags in node_tags.items():
        if tags.get("natural") != "tree" or node_id not in nodes:
            continue
        x, z = _project(*nodes[node_id])
        if not CLIP.covers(Point(x, z)):
            continue
        name = f"node/{node_id} mapped tree"
        size = min(1.8, max(0.65, (_number(tags.get("height")) or 6.0) / 6.0))
        size = _tree_size_at(Point(x, z), size, exclusion_index)
        if size is None:
            continue
        _tree(builder, name, x, z, size)
        actual_tree_nodes += 1

    tree_row_count = 0
    for way_id, way in ways.items():
        tags = way_tags[way_id]
        if tags.get("natural") != "tree_row":
            continue
        line = _line_string_from_way(way, nodes)
        if line is None:
            continue
        name = _object_name("way", way_id, tags)
        for part in _lines(line.intersection(CLIP)):
            count = max(1, int(part.length / 7.0))
            for index in range(count + 1):
                point = part.interpolate(part.length * index / max(1, count))
                size = 0.78 + 0.22 * _hash01(way_id, index)
                size = _tree_size_at(point, size, exclusion_index)
                if size is None:
                    continue
                _tree(builder, name, point.x, point.y, size)
            tree_row_count += 1

    generalized_trees = 0
    for area_id, kind, geometry in woodland:
        # Large woodlands receive a sparse, regularized canopy.  Parks and
        # greens receive an even lighter treatment so buildings remain legible.
        available = geometry.difference(exclusion) if exclusion is not None else geometry
        if available.is_empty:
            continue
        spacing = 15.5 if kind == "forest" else 25.0
        min_x, min_z, max_x, max_z = available.bounds
        first_x = int(np.floor(min_x / spacing))
        last_x = int(np.ceil(max_x / spacing))
        first_z = int(np.floor(min_z / spacing))
        last_z = int(np.ceil(max_z / spacing))
        node = "landscape/generalized-woodland" if kind == "forest" else "landscape/generalized-green-trees"
        for grid_x in range(first_x, last_x + 1):
            for grid_z in range(first_z, last_z + 1):
                selector = _hash01(area_id, grid_x, grid_z)
                threshold = 0.62 if kind == "forest" else 0.26
                if selector > threshold:
                    continue
                x = (grid_x + 0.12 + 0.76 * _hash01(grid_x, grid_z, area_id, 11)) * spacing
                z = (grid_z + 0.12 + 0.76 * _hash01(grid_x, grid_z, area_id, 29)) * spacing
                point = Point(x, z)
                if not available.covers(point):
                    continue
                size = (1.08 if kind == "forest" else .85) + .64 * _hash01(grid_z, grid_x, area_id)
                size = _tree_size_at(point, size, exclusion_index)
                if size is None:
                    continue
                _tree(builder, node, x, z, size)
                generalized_trees += 1

    generalized_shrubs = 0
    for area_id, kind, geometry in woodland:
        available = geometry.difference(exclusion) if exclusion is not None else geometry
        if available.is_empty:
            continue
        spacing = 19.0 if kind == "forest" else 31.0
        min_x, min_z, max_x, max_z = available.bounds
        for grid_x in range(int(np.floor(min_x / spacing)), int(np.ceil(max_x / spacing)) + 1):
            for grid_z in range(int(np.floor(min_z / spacing)), int(np.ceil(max_z / spacing)) + 1):
                threshold = 0.32 if kind == "forest" else 0.13
                if generalized_shrubs >= 240 or _hash01(area_id, grid_x, grid_z, 71) > threshold:
                    continue
                x = (grid_x + 0.25 + 0.50 * _hash01(grid_x, area_id, 73)) * spacing
                z = (grid_z + 0.25 + 0.50 * _hash01(grid_z, area_id, 79)) * spacing
                point = Point(x, z)
                if not available.covers(point) or (exclusion is not None and exclusion.distance(point) < 1.15):
                    continue
                size = 0.72 + 0.42 * _hash01(grid_z, grid_x, area_id, 83)
                _shrub(builder, "landscape/generalized-understorey", x, z, size)
                generalized_shrubs += 1

    landmarks = {}
    for key, (kind, osm_id) in LANDMARK_FEATURES.items():
        if kind == "node":
            tags = node_tags[osm_id]
            x, z = _project(*nodes[osm_id])
            center = [x, 0., z]
        else:
            if kind == "relation":
                tags, footprint = relation_tags[osm_id], relation_geometries[osm_id]
            else:
                tags, footprint = way_tags[osm_id], _polygon_from_way(ways[osm_id], nodes)
            if _area_kind(tags) == "building":
                _, roof_y, _, _, _ = heights[_object_name(kind, osm_id, tags)]
                top = landmark_top.get(osm_id, roof_y + 0.40)
            else:
                top = 0.14
            center = _label_center(_clip(footprint), top)
        landmarks[key] = {"name": tags.get("name", key), "center": center, "osm_id": osm_id, "osm_type": kind}

    info = {
        "coordinate_system": {
            "units": "metres",
            "origin_wgs84": [ORIGIN_LON, ORIGIN_LAT],
            "bbox_wgs84": [WEST, SOUTH, EAST, NORTH],
            "axes": "+X east, +Y up, -Z north",
        },
        "landmarks": {**landmarks, **bridge_landmarks},
        "bridges": bridge_stats,
        "independent_buildings": independent_geometry,
        "streets": road_stats,
        "district_review": dict(Counter(context["buildings"].get(
            r[2] if r[0] == "overture" else f"{r[0]}/{r[1]}", "uncertain") for r in parent_records)),
        "stats": {
            "building_count": rendered_parent_count,
            "independent_building_count": independent_geometry["counts"]["added"],
            "independent_campus_building_count": independent_geometry["counts"]["campus"],
            "independent_surroundings_building_count": independent_geometry["counts"]["immediate_surroundings"],
            "building_part_count": len(rendered_part_indices),
            "standalone_building_part_count": len(set(range(len(part_records))) - covered_parts),
            "height_source_counts": dict(sorted(height_sources.items())),
            "road_way_count": road_count,
            "marked_road_way_count": marked_road_way_count,
            "water_area_count": len(water_geometries),
            "east_lake_relation_preserved": EAST_LAKE_RELATION_ID in relation_geometries,
            "mapped_tree_count": actual_tree_nodes,
            "tree_row_count": tree_row_count,
            "generalized_tree_count": generalized_trees + trees_in_beds,
            "inferred_planting_area_m2": round(beds.area),
            "generalized_shrub_count": generalized_shrubs,
            "mapped_hedge_way_count": mapped_hedge_way_count,
            "site_plinth_depth_metres": SITE_PLINTH_DEPTH,
        },
        "modelling_notes": {
            "heights": "OSM height/building:levels are used when tagged; all other heights are explicit estimates.",
            "landmark_detail": "Footprint-fitted eaves, corner trim, roof plant and road-facing canopies are inferred architectural details, not surveyed facade or entrance claims; windows belong to wall UV textures.",
            "trees": "Mapped tree nodes and rows plus generalized planting on Sentinel-2 vegetation and mapped park/woodland polygons.",
            "south_sports": "Natatorium, arena and podium detail inferred from aerial photographs and mapped envelopes. https://www.gooood.cn/natatorium-of-huazhong-university-of-science-by-atelier-sun.htm",
            "optoelectronics": "Eight above-ground floors per https://www.wehdz.gov.cn/2022/zfxxgk/fdzdgk/zdxm_68672/ssqk/202211/t20221103_2081215.shtml",
            "sports": "Track lanes are stylized offsets of the mapped track boundary; ball-court markings use regulation proportions fitted uniformly inside the mapped runoff area.",
            "roads": "OSM surface streets and bridge decks. Lane paint, verge width and crossing shapes are estimates.",
            "plinth": "The deep navy presentation base, silver chamfer, cobalt waistline and metric ticks are non-geographic scale-model dressing below the site.",
            "independent_buildings": "Missing roofprints come from the recorded Overture/Zenodo evidence, never hand-drawn placeholders. Heights remain estimates unless OSM supplies them; added geometry alone does not establish a name or functional use.",
        },
    }
    batches, info = terrain.apply(builder.finish(), info)
    decorate(batches, building_records, features, point_features, terrain)
    batches.update(gate_batches)
    features.update(gate_features)
    info['stats']['excluded_residential_records'] = len(ignored) - len(background)
    info['stats']['background_only_residential_records'] = len(background)
    return batches, info, features
