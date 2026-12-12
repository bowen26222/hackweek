"""Schematic, selectable merchant units fitted to rendered campus buildings.

OSM points establish tenant positions, not surveyed lease boundaries. On
each roof a Voronoi plan clipped to the actual footprint keeps all shops
selectable from above. Verified storeys also have individual facade bands
so vertical neighbours stay distinct. The textured inset and its coloured rim
share a pick ID. Neither creates GPS containment walls.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from numbers import Integral

import numpy as np
import shapely
from shapely.geometry import Point, Polygon, box
from shapely.geometry.polygon import orient

WALL_MATERIALS = frozenset({"wall", "djwall", "diningwall", "glass"})
ROOF_MATERIALS = frozenset({"roof", "djroof", "diningroof", "clayroof", "roofunit", "pool-pvc", "arena-shell"})

_UNIT_HALF_WIDTH = 5.4
_UNIT_HALF_DEPTH = 4.2
# The raised lips occlude narrow gaps at oblique camera angles. Leave enough
# roof exposed to distinguish even neighbours with the same category colour.
_UNIT_GAP = 0.90
_FACADE_WIDTH = 5.8
_DEFAULT_STOREY_HEIGHT = 3.25


def _quad(output, a, b, c, d):
    output.extend(((a, b, c), (a, c, d)))


def _polygons(geometry):
    if geometry is None or geometry.is_empty:
        return
    if isinstance(geometry, Polygon):
        if geometry.area > 1e-7:
            yield geometry
        return
    if hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from _polygons(part)


def _component(geometry, x, z):
    """Keep the piece tied to the source POI, never a detached roof island."""
    candidates = list(_polygons(geometry))
    if not candidates:
        return None
    point = Point(x, z)
    return max(candidates, key=lambda p: (p.covers(point), -p.distance(point), p.area))


def _height_on_roof(faces, x, z):
    faces = np.asarray(faces, dtype=np.float64).reshape((-1, 3, 3))
    if not len(faces):
        return None
    xz = faces[:, :, (0, 2)]
    a, b, c = xz[:, 0], xz[:, 1], xz[:, 2]
    v0, v1 = b - a, c - a
    denominator = v0[:, 0] * v1[:, 1] - v1[:, 0] * v0[:, 1]
    valid = np.abs(denominator) > 1e-9
    if not valid.any():
        return None
    a, v0, v1, denominator = a[valid], v0[valid], v1[valid], denominator[valid]
    px, pz = x - a[:, 0], z - a[:, 1]
    u = (px * v1[:, 1] - v1[:, 0] * pz) / denominator
    v = (v0[:, 0] * pz - px * v0[:, 1]) / denominator
    w = 1.0 - u - v
    inside = (u >= -1e-7) & (v >= -1e-7) & (w >= -1e-7)
    if not inside.any():
        return None
    selected = faces[valid][inside]
    heights = (w[inside] * selected[:, 0, 1] + u[inside] * selected[:, 1, 1]
               + v[inside] * selected[:, 2, 1])
    return float(heights.max())


def associated_roof_height(x, z, building_records, batches, roof_cache):
    point = Point(x, z)
    heights = []
    wall_tops = []
    for record in building_records:
        owner, geometry = record[2], record[4]
        if geometry is None or geometry.is_empty:
            continue
        minx, minz, maxx, maxz = geometry.bounds
        if not (minx <= x <= maxx and minz <= z <= maxz) or not geometry.covers(point):
            continue
        if owner not in roof_cache:
            roof_cache[owner] = [batches[owner, material] for material in ROOF_MATERIALS
                                 if (owner, material) in batches]
        for faces in roof_cache[owner]:
            height = _height_on_roof(faces, x, z)
            if height is not None:
                heights.append(height)
        for material in WALL_MATERIALS:
            faces = batches.get((owner, material))
            if faces is not None and len(faces):
                wall_tops.append(float(np.asarray(faces)[:, :, 1].max()))
    if heights:
        return max(heights)
    # A missing roof patch must not drop a mapped POI through its actual walls.
    return max(wall_tops) if wall_tops else None


def _emit_polygon_prism(output, polygon, bottom, top):
    """Triangulate a possibly concave polygon and emit a closed vertical prism."""
    if polygon is None or top <= bottom:
        return
    for piece in _polygons(polygon):
        piece = orient(piece, sign=1.0)
        low_z = float(bottom)
        high_z = float(top)
        for triangle in shapely.constrained_delaunay_triangles(piece).geoms:
            coords = list(triangle.exterior.coords)[:3]
            area = ((coords[1][0] - coords[0][0]) * (coords[2][1] - coords[0][1])
                    - (coords[1][1] - coords[0][1]) * (coords[2][0] - coords[0][0]))
            if abs(area) < 1e-10:
                continue
            if area < 0.0:
                coords[1], coords[2] = coords[2], coords[1]
            low = [(x, low_z, z) for x, z in coords]
            high = [(x, high_z, z) for x, z in coords]
            output.append((low[0], low[1], low[2]))
            output.append((high[0], high[2], high[1]))
        for ring in (piece.exterior, *piece.interiors):
            coords = list(ring.coords)
            for first, second in zip(coords, coords[1:]):
                low0 = (first[0], low_z, first[1])
                low1 = (second[0], low_z, second[1])
                high0 = (first[0], high_z, first[1])
                high1 = (second[0], high_z, second[1])
                _quad(output, low0, high0, high1, low1)


def _emit_filled_unit(polygon, bottom, top, rim_height=0.12):
    """A solid interactive top with an inward, separately raised perimeter."""
    output = []
    _emit_polygon_prism(output, polygon, bottom, top)
    inner = polygon.buffer(-0.17, join_style=2)
    rim = polygon if inner.is_empty else polygon.difference(inner)
    _emit_polygon_prism(output, rim, top, top + rim_height)
    return output


@dataclass(eq=False)
class _Host:
    record: tuple
    batches: dict

    def __post_init__(self):
        owner = self.record[2]
        self.owner = owner
        self.geometry = self.record[4]
        self.host_id = f"{self.record[0]}/{self.record[1]}"
        self.roofs = [np.asarray(self.batches[owner, material], dtype=np.float64)
                      for material in ROOF_MATERIALS if (owner, material) in self.batches]
        walls = [np.asarray(self.batches[owner, material], dtype=np.float64)
                 for material in WALL_MATERIALS if (owner, material) in self.batches]
        self.walls = np.concatenate(walls, axis=0) if walls else np.empty((0, 3, 3), dtype=np.float64)
        self.wall_base = float(self.walls[:, :, 1].min()) if len(self.walls) else None
        self.wall_top = float(self.walls[:, :, 1].max()) if len(self.walls) else None
        self.segments = []
        self._roof_clip = None
        for polygon in _polygons(self.geometry):
            polygon = orient(polygon, sign=1.0)
            for ring in (polygon.exterior, *polygon.interiors):
                coords = list(ring.coords)
                for first, second in zip(coords, coords[1:]):
                    dx, dz = second[0] - first[0], second[1] - first[1]
                    length = float(np.hypot(dx, dz))
                    if length < 0.25:
                        continue
                    tangent = np.asarray((dx / length, dz / length), dtype=np.float64)
                    # Oriented exterior and courtyard rings both keep solid on
                    # their left, so the right normal points out of the wall.
                    outward = np.asarray((tangent[1], -tangent[0]), dtype=np.float64)
                    self.segments.append((np.asarray(first, dtype=np.float64), tangent, outward, length))

    def roof_clip(self):
        """Intersect the source envelope with triangulated rendered roof cover."""
        if self._roof_clip is not None:
            return self._roof_clip
        triangles = []
        for faces in self.roofs:
            for face in np.asarray(faces).reshape((-1, 3, 3)):
                triangle = Polygon([(vertex[0], vertex[2]) for vertex in face])
                if triangle.area > 1e-8:
                    triangles.append(triangle)
        if triangles:
            cover = shapely.union_all(triangles)
            clipped = self.geometry.intersection(cover)
            self._roof_clip = self.geometry if clipped.is_empty else clipped
        else:
            # Wall-only synthetic hosts and legacy geometry still have a
            # defensible building envelope, but never expand beyond it.
            self._roof_clip = self.geometry
        return self._roof_clip

    def height_at(self, x, z):
        heights = [height for faces in self.roofs
                   if (height := _height_on_roof(faces, x, z)) is not None]
        if heights:
            return max(heights)
        return self.wall_top

    def height_over(self, polygon, x, z):
        samples = {(round(float(x), 6), round(float(z), 6))}
        point = polygon.representative_point()
        samples.add((round(point.x, 6), round(point.y, 6)))
        for ring in (polygon.exterior, *polygon.interiors):
            samples.update((round(float(px), 6), round(float(pz), 6)) for px, pz in ring.coords)
        heights = [height for px, pz in samples
                   if (height := self.height_at(px, pz)) is not None]
        # Include interior roof ridges, which need not occur at a cell vertex.
        for faces in self.roofs:
            vertices = np.asarray(faces).reshape((-1, 3))
            if not len(vertices):
                continue
            inside = shapely.contains_xy(polygon, vertices[:, 0], vertices[:, 2])
            if inside.any():
                heights.extend(map(float, vertices[inside, 1]))
        if heights:
            return max(heights)
        return self.wall_top


@dataclass(eq=False)
class _Tenant:
    feature: dict
    x: float
    z: float
    floor: int | None
    host: _Host
    plan_x: float = 0.0
    plan_z: float = 0.0

    def __post_init__(self):
        self.plan_x = self.x
        self.plan_z = self.z

    @property
    def feature_id(self):
        return str(self.feature["id"])


def _explicit_floor(value):
    # Zero is deliberately not reinterpreted as either 1F or B1.  The parent
    # supplies the verified Chinese display convention: positive 1=1F, -1=B1.
    if isinstance(value, Integral) and not isinstance(value, bool) and value:
        return int(value)
    return None


def _half_plane(px, pz, qx, qz, gap):
    """Return the POI side of a bisector, moved back by half a visible gap."""
    dx, dz = qx - px, qz - pz
    distance = float(np.hypot(dx, dz))
    if distance < 1e-9:
        return None
    nx, nz = dx / distance, dz / distance
    normal = np.asarray((nx, nz), dtype=np.float64)
    tangent = np.asarray((-nz, nx), dtype=np.float64)
    # Centre the finite clip at this pair, not the campus origin. Western
    # storefronts can lie kilometres along the tangent to their bisector.
    origin = np.array(((px + qx) / 2, (pz + qz) / 2)) - normal * (gap / 2)
    size = max(100.0, distance * 2.0 + 30.0)
    return Polygon((origin - normal * size - tangent * size,
                    origin - tangent * size,
                    origin + tangent * size,
                    origin - normal * size + tangent * size))


def _roof_cell(tenant, group, separated=True):
    local = box(tenant.x - _UNIT_HALF_WIDTH, tenant.z - _UNIT_HALF_DEPTH,
                tenant.x + _UNIT_HALF_WIDTH, tenant.z + _UNIT_HALF_DEPTH)
    roof = tenant.host.roof_clip()
    inset = roof.buffer(-0.26, join_style=2)
    # Leave existing parapets and fascia ink unobscured, except when doing so
    # would detach a mapped POI from its own clickable region.
    if inset.covers(Point(tenant.x, tenant.z)):
        roof = inset
    # The market wings are rotated relative to the map; split the entire
    # commercial strip along its own axes. A shop in a dorm gets only a bay.
    wing = tenant.host.host_id
    axis = None
    if wing in {'way/1228820963', 'way/1228820964', 'way/1228820965'} and len(group) > 1:
        cell = roof.buffer(-.55, join_style=2)
        # B runs along the row of storefronts. A and C run from the
        # northern door to the southern door. Use parallel party walls.
        corners = np.array(roof.minimum_rotated_rectangle.exterior.coords)[:3]
        vectors = np.diff(corners, axis=0)
        axis = vectors[np.argmax(np.abs(vectors[:, 0 if wing == 'way/1228820963' else 1]))]
        axis /= np.linalg.norm(axis)
    else:
        cell = local.intersection(roof)
    for other in group:
        if other is tenant:
            continue
        dx, dz = other.plan_x - tenant.plan_x, other.plan_z - tenant.plan_z
        distance = float(np.hypot(dx, dz))
        if distance < 1e-9:
            continue
        gap = min(_UNIT_GAP, distance * 0.32) if separated else 0.0
        if axis is not None:
            along = dx * axis[0] + dz * axis[1]
            if abs(along) > .5:
                dx, dz = axis * along
        divider = _half_plane(tenant.plan_x, tenant.plan_z, tenant.plan_x + dx, tenant.plan_z + dz, gap)
        if divider is not None:
            cell = cell.intersection(divider)
        if cell.is_empty:
            break
    result = _component(cell, tenant.x, tenant.z)
    if result is None and separated:
        return _roof_cell(tenant, group, separated=False)
    return result


def _spread_coincident_points(group):
    """Give exact duplicate POIs deterministic schematic partition anchors."""
    clusters = defaultdict(list)
    for tenant in group:
        clusters[tenant.x, tenant.z].append(tenant)
    for members in clusters.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda tenant: tenant.feature_id)
        for index, tenant in enumerate(members):
            tenant.plan_x += (index - (len(members) - 1) * 0.5) * 0.10


def _number(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if np.isfinite(result) else None


def _floor_metrics(tenant):
    host = tenant.host
    tags = host.record[3]
    levels = _number(tags.get("building:levels"))
    if levels is not None and levels > 0 and host.wall_top > host.wall_base:
        pitch = (host.wall_top - host.wall_base) / levels
    else:
        pitch = _DEFAULT_STOREY_HEIGHT
    min_level = _number(tags.get("building:min_level")) or 0.0
    floor_index = tenant.floor - 1 if tenant.floor > 0 else tenant.floor
    centre = host.wall_base + (floor_index - min_level + 0.5) * pitch
    return centre, pitch


def _facade_placements(group):
    """Allocate separated along-wall intervals without mixing floor levels."""
    by_segment = defaultdict(list)
    for tenant in group:
        point = np.asarray((tenant.x, tenant.z), dtype=np.float64)
        nearest = None
        for index, segment in enumerate(tenant.host.segments):
            origin, tangent, _, length = segment
            along = float(np.clip(np.dot(point - origin, tangent), 0.0, length))
            projected = origin + tangent * along
            distance = float(np.dot(point - projected, point - projected))
            candidate = (distance, index, along)
            if nearest is None or candidate < nearest:
                nearest = candidate
        if nearest is not None:
            _, index, along = nearest
            by_segment[index].append([tenant, along])

    placements = []
    for index, entries in sorted(by_segment.items()):
        entries.sort(key=lambda entry: (entry[1], entry[0].feature_id))
        # Exact duplicates get tiny ordering anchors only for schematic width
        # allocation; their public POI coordinates remain untouched.
        for position, entry in enumerate(entries):
            duplicates = [other for other in entries if abs(other[1] - entry[1]) < 1e-8]
            if len(duplicates) > 1:
                rank = duplicates.index(entry)
                entry[1] += (rank - (len(duplicates) - 1) * 0.5) * 0.02
        entries.sort(key=lambda entry: (entry[1], entry[0].feature_id))
        origin, tangent, outward, length = entries[0][0].host.segments[index]
        margin = min(0.55, length * 0.15)
        start, end = margin, length - margin
        left = [start] * len(entries)
        right = [end] * len(entries)
        for position in range(len(entries) - 1):
            first, second = entries[position][1], entries[position + 1][1]
            gap = min(0.28, max(0.02, (second - first) * 0.20))
            midpoint = (first + second) * 0.5
            right[position] = min(right[position], midpoint - gap * 0.5)
            left[position + 1] = max(left[position + 1], midpoint + gap * 0.5)
        for position, (tenant, along) in enumerate(entries):
            available = max(0.04, right[position] - left[position])
            width = min(_FACADE_WIDTH, available)
            low, high = left[position] + width * 0.5, right[position] - width * 0.5
            centre_along = min(max(along, low), high) if low <= high else (left[position] + right[position]) * 0.5
            centre = origin + tangent * centre_along
            placements.append((tenant, centre, tangent, outward, width))
    return placements


def _rectangle(centre, tangent, outward, width, near, far):
    half = width * 0.5
    return Polygon((centre - tangent * half + outward * near,
                    centre + tangent * half + outward * near,
                    centre + tangent * half + outward * far,
                    centre - tangent * half + outward * far))


def _facade_unit(tenant, centre, tangent, outward, width):
    if tenant.host.wall_base is None or tenant.host.wall_top is None:
        return []
    band_centre, pitch = _floor_metrics(tenant)
    if not tenant.host.wall_base < band_centre < tenant.host.wall_top:
        # An underground store or floor missing from the building envelope
        # needs a pickable plan cell, not a sign under the terrain or in air.
        return []
    # Scale the complete band below one storey even for unusually short host
    # geometry; neighbouring explicit floors can never collapse into one mesh.
    band_height = min(0.92, pitch * 0.42)
    canopy_gap = min(0.035, pitch * 0.03)
    canopy_thickness = min(0.125, pitch * 0.10)
    rim_height = min(0.08, pitch * 0.06)
    bottom, top = band_centre - band_height * 0.5, band_centre + band_height * 0.5
    panel = _rectangle(centre, tangent, outward, width, 0.10, 0.23)
    output = []
    _emit_polygon_prism(output, panel, bottom, top)
    # A shallow filled canopy makes the facade zone legible and clickable from
    # the same oblique atlas view as the roof units, without using wall ink.
    awning = _rectangle(centre, tangent, outward, width, 0.08, 0.82)
    canopy_bottom = top + canopy_gap
    canopy_top = canopy_bottom + canopy_thickness
    output.extend(_emit_filled_unit(awning, canopy_bottom, canopy_top, rim_height=rim_height))
    centre_y = canopy_top + rim_height
    public_centre = centre + outward * 0.45
    tenant.feature["center"] = [round(float(public_centre[0]), 2), round(float(centre_y), 2),
                                round(float(public_centre[1]), 2)]
    return output


def _roof_unit(tenant, polygon):
    roof = tenant.host.height_over(polygon, tenant.x, tenant.z)
    if roof is None:
        return []
    top = roof + 0.28
    output = _emit_filled_unit(polygon, roof + 0.10, top)
    # Leave a luminous rim, not a fluorescent slab. The cap inherits the
    # shop's picking ID, so its entire area still opens the right tenant.
    inset = polygon.buffer(-.38, join_style=2)
    if not inset.is_empty:
        cap = []
        _emit_polygon_prism(cap, inset, top + .012, top + .052)
        material = 'diningroof' if tenant.feature['category'] == 'dining' else 'roof'
        tenant.host.batches['poi/' + tenant.feature_id, material] = np.asarray(cap, dtype=np.float32)
    point = Point(tenant.x, tenant.z)
    if not polygon.covers(point):
        point = polygon.representative_point()
    tenant.feature.setdefault("center", [round(float(point.x), 2), round(float(top + 0.12), 2),
                                         round(float(point.y), 2)])
    return output


def _roof_group(group):
    meshes = {}
    _spread_coincident_points(group)
    for tenant in group:
        polygon = _roof_cell(tenant, group)
        if polygon is None:
            # A valid covered POI normally always has a cell.  This bounded
            # rectangular fallback also avoids restoring a circular POI ring.
            local = box(tenant.x - 0.8, tenant.z - 0.8, tenant.x + 0.8, tenant.z + 0.8)
            polygon = _component(local.intersection(tenant.host.roof_clip()), tenant.x, tenant.z)
        if polygon is None:
            continue
        triangles = _roof_unit(tenant, polygon)
        if triangles:
            meshes[tenant.feature_id] = triangles
    return meshes


def build_tenant_meshes(batches, building_records, point_features):
    """Return ``feature id -> triangles`` for merchants with a rendered host.

    Unassociated merchants are absent and remain the caller's standalone POI
    fallback.  The supplied feature dictionaries are enriched in place with
    ``hostId`` and a centre on the resulting clickable mesh.
    """
    indexed = [(index, record) for index, record in enumerate(building_records)
               if record[4] is not None and not record[4].is_empty and record[4].area > 0.0]
    if not indexed:
        return {}
    tree = shapely.STRtree([record[4] for _, record in indexed])
    host_cache = {}
    groups = defaultdict(list)

    for feature, raw_x, raw_z in point_features:
        if feature.get("category") not in ("dining", "shop"):
            continue
        x, z = float(raw_x), float(raw_z)
        point = Point(x, z)
        candidates = []
        for tree_index in tree.query(point):
            record_index, record = indexed[int(tree_index)]
            geometry = record[4]
            if not geometry.covers(point):
                continue
            owner = record[2]
            if not any((owner, material) in batches for material in (*WALL_MATERIALS, *ROOF_MATERIALS)):
                continue
            # A smaller building part is a better physical roof than its parent;
            # equal-area ties prefer the parent identity for the switcher.
            candidates.append((geometry.area, bool(record[3].get("building:part")),
                               record[0], int(record[1]), record_index))
        if not candidates:
            continue
        record_index = min(candidates)[-1]
        if record_index not in host_cache:
            host_cache[record_index] = _Host(building_records[record_index], batches)
        host = host_cache[record_index]
        tenant = _Tenant(feature, x, z, _explicit_floor(feature.get("floor")), host)
        feature["hostId"] = host.host_id
        groups[record_index, tenant.floor].append(tenant)

    meshes = {}
    plan_units = defaultdict(list)
    for (index, floor), group in groups.items():
        if floor is not None:
            for tenant, centre, tangent, outward, width in _facade_placements(group):
                triangles = _facade_unit(tenant, centre, tangent, outward, width)
                if triangles:
                    meshes[tenant.feature_id] = triangles
        plan_units[index].extend(group)
    for group in plan_units.values():
        for fid, triangles in _roof_group(sorted(group, key=lambda tenant: tenant.feature_id)).items():
            meshes.setdefault(fid, []).extend(triangles)
    return meshes
