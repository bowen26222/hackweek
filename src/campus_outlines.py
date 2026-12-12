"""Picking-friendly, physical contour meshes for classified campus features.

The input batches have already been placed by :meth:`Terrain.apply`.  Building
contours therefore follow the upper edges of the rendered wall faces instead
of applying a second terrain shift to the OSM records.  Besides keeping the
foundation datum intact, this preserves relation courtyards, clipped edges,
and the uncovered boundaries between building parts.
"""
from __future__ import annotations

from collections import defaultdict
from math import cos, pi, sin

import numpy as np

from campus_tenants import (
    ROOF_MATERIALS,
    WALL_MATERIALS,
    associated_roof_height as _associated_roof_height,
    build_tenant_meshes,
)

OUTLINE_CATEGORIES = frozenset({"teaching", "dining", "shop", "dorm", "named"})

# A real fascia, rather than a screen-space line or a wireframe overlay.  The
# 1.195 m annulus remains legible at campus-map scale without filling the roof.
# Its outer edge also clears landmark eaves, which project 0.48 m from walls.
_BAND_OUTSET = 1.25
_BAND_GAP = 0.055
_BAND_LIFT = 0.22
_BAND_DROP = 0.62
_MAX_CORNER_POSTS = 4


def _quad(output, a, b, c, d):
    output.extend(((a, b, c), (a, c, d)))


def _vertex_key(vertex):
    # World-space float32 vertices from adjoining facade panels can differ by
    # a few ulps.  A 0.1 mm grid rejoins them without simplifying real facades.
    return (round(float(vertex[0]), 4), round(float(vertex[1]), 4), round(float(vertex[2]), 4))


def _xz_key(vertex):
    return (round(float(vertex[0]), 4), round(float(vertex[2]), 4))


def _wall_top_edges(faces):
    """Return outward-oriented eave segments and the wall base at each vertex.

    Each rendered wall quad consists of two triangles.  Only one triangle has
    an upper edge with the remaining vertex below both its endpoints.  Unlike
    a same-height test this also retains genuinely sloped eaves, while roof
    triangulation diagonals and lower foundation edges cannot become outlines.
    """
    faces = np.asarray(faces, dtype=np.float64).reshape((-1, 3, 3))
    base_heights = {}
    for vertex in faces.reshape((-1, 3)):
        key = _xz_key(vertex)
        y = float(vertex[1])
        base_heights[key] = min(y, base_heights.get(key, y))

    edges = []
    seen = set()
    pairs = ((0, 1, 2), (1, 2, 0), (2, 0, 1))
    for triangle in faces:
        normal = np.cross(triangle[1] - triangle[0], triangle[2] - triangle[0])
        horizontal_normal = normal[[0, 2]]
        if np.linalg.norm(horizontal_normal) < 1e-8:
            continue
        candidates = []
        for first, second, other in pairs:
            a, b, c = triangle[first], triangle[second], triangle[other]
            if float(c[1]) >= min(float(a[1]), float(b[1])) - 1e-4:
                continue
            length = float(np.hypot(b[0] - a[0], b[2] - a[2]))
            if length >= 0.02:
                candidates.append((length, a, b))
        if not candidates:
            continue
        _, a, b = max(candidates, key=lambda item: item[0])
        right = np.asarray((b[2] - a[2], -(b[0] - a[0])))
        if float(np.dot(right, horizontal_normal)) < 0.0:
            a, b = b, a
        first_key, second_key = _vertex_key(a), _vertex_key(b)
        if first_key == second_key:
            continue
        edge_key = tuple(sorted((first_key, second_key)))
        if edge_key in seen:
            continue
        seen.add(edge_key)
        edges.append((a.copy(), b.copy()))
    return edges, base_heights


def _chain_edges(edges):
    """Join wall segments without filling holes or merging separate parts."""
    outgoing = defaultdict(list)
    for index, (a, _) in enumerate(edges):
        outgoing[_vertex_key(a)].append(index)
    used = np.zeros(len(edges), dtype=bool)
    loops = []
    for seed in range(len(edges)):
        if used[seed]:
            continue
        start = _vertex_key(edges[seed][0])
        current = start
        points = []
        closed = False
        while True:
            available = [index for index in outgoing.get(current, ()) if not used[index]]
            if not available:
                break
            index = available[0]
            used[index] = True
            a, b = edges[index]
            if not points:
                points.append(a)
            points.append(b)
            current = _vertex_key(b)
            if current == start:
                closed = True
                break
        if closed and len(points) > 1:
            points.pop()
        if len(points) >= (3 if closed else 2):
            loops.append((np.asarray(points, dtype=np.float64), closed))
    return loops


def _edge_normal(a, b):
    dx, dz = float(b[0] - a[0]), float(b[2] - a[2])
    length = float(np.hypot(dx, dz))
    if length < 1e-8:
        return np.zeros(2, dtype=np.float64)
    return np.asarray((dz / length, -dx / length))


def _miter_vectors(points, closed):
    count = len(points)
    normals = [_edge_normal(points[index], points[(index + 1) % count])
               for index in range(count if closed else count - 1)]
    vectors = np.zeros((count, 2), dtype=np.float64)
    for index in range(count):
        if not closed and index == 0:
            vectors[index] = normals[0]
            continue
        if not closed and index == count - 1:
            vectors[index] = normals[-1]
            continue
        previous = normals[(index - 1) % len(normals)]
        following = normals[index % len(normals)]
        denominator = 1.0 + float(np.dot(previous, following))
        if denominator < 0.08:
            vectors[index] = following
            continue
        vector = (previous + following) / denominator
        length = float(np.linalg.norm(vector))
        # Needle corners must not turn a modest eave stroke into a long spike.
        vectors[index] = vector * (3.0 / length) if length > 3.0 else vector
    return vectors


def _offset_loop(points, miters, distance, y_offset):
    result = points.copy()
    result[:, (0, 2)] += miters * distance
    result[:, 1] += y_offset
    return result


def _emit_band(output, inner_top, outer_top, inner_low, outer_low, closed):
    count = len(inner_top)
    for index in range(count if closed else count - 1):
        following = (index + 1) % count
        # The loop runs with the solid on its left and its outward normal on
        # its right.  These windings give +Y caps and outward fascia normals.
        _quad(output, inner_top[index], inner_top[following], outer_top[following], outer_top[index])
        _quad(output, outer_low[index], outer_top[index], outer_top[following], outer_low[following])
        _quad(output, inner_low[index], inner_low[following], inner_top[following], inner_top[index])
        _quad(output, inner_low[index], outer_low[index], outer_low[following], inner_low[following])
    if not closed:
        _quad(output, inner_low[0], inner_top[0], outer_top[0], outer_low[0])
        _quad(output, inner_low[-1], outer_low[-1], outer_top[-1], inner_top[-1])


def _signed_area_xz(points):
    a = points[:, (0, 2)]
    b = np.roll(a, -1, axis=0)
    return 0.5 * float(np.sum(a[:, 0] * b[:, 1] - b[:, 0] * a[:, 1]))


def _emit_prism(output, footprint, bottom, top):
    """Emit a small convex vertical prism; footprint is an N-by-2 X/Z array."""
    footprint = np.asarray(footprint, dtype=np.float64)
    if len(footprint) < 3 or top <= bottom:
        return
    area = 0.5 * float(np.sum(
        footprint[:, 0] * np.roll(footprint[:, 1], -1)
        - np.roll(footprint[:, 0], -1) * footprint[:, 1]
    ))
    if abs(area) < 1e-8:
        return
    if area < 0.0:
        footprint = footprint[::-1]
    low = np.column_stack((footprint[:, 0], np.full(len(footprint), bottom), footprint[:, 1]))
    high = np.column_stack((footprint[:, 0], np.full(len(footprint), top), footprint[:, 1]))
    for index in range(len(footprint)):
        following = (index + 1) % len(footprint)
        _quad(output, low[index], high[index], high[following], low[following])
    for index in range(1, len(footprint) - 1):
        output.append((low[0], low[index], low[index + 1]))
        output.append((high[0], high[index + 1], high[index]))


def _emit_corner_posts(output, points, miters, base_heights):
    if _signed_area_xz(points) <= 0.0:  # Courtyard bands need no extra clutter.
        return
    candidates = []
    count = len(points)
    for index in range(count):
        previous, current, following = points[index - 1], points[index], points[(index + 1) % count]
        first = current[[0, 2]] - previous[[0, 2]]
        second = following[[0, 2]] - current[[0, 2]]
        len0, len1 = float(np.linalg.norm(first)), float(np.linalg.norm(second))
        if min(len0, len1) < 1.5:
            continue
        turn = float(first[0] * second[1] - first[1] * second[0]) / (len0 * len1)
        if turn > 0.35:
            candidates.append(index)
    if len(candidates) > _MAX_CORNER_POSTS:
        candidates = [candidates[(index * len(candidates)) // _MAX_CORNER_POSTS]
                      for index in range(_MAX_CORNER_POSTS)]
    for index in candidates:
        point = points[index]
        outward = miters[index]
        length = float(np.linalg.norm(outward))
        if length < 1e-8:
            continue
        centre = point[[0, 2]] + outward / length * 0.17
        bottom = base_heights.get(_xz_key(point), float(points[:, 1].min())) + 0.04
        # Stop inside the fascia, never coplanar with either its cap or an eave.
        top = float(point[1]) - _BAND_DROP + 0.03
        if top <= bottom + 0.05:
            continue
        half = 0.11
        footprint = ((centre[0] - half, centre[1] - half),
                     (centre[0] + half, centre[1] - half),
                     (centre[0] + half, centre[1] + half),
                     (centre[0] - half, centre[1] + half))
        _emit_prism(output, footprint, bottom, top)


def _building_outline(batches, owner):
    walls = [np.asarray(batches[owner, material], dtype=np.float64)
             for material in WALL_MATERIALS if (owner, material) in batches]
    if not walls:
        return []
    edges, base_heights = _wall_top_edges(np.concatenate(walls, axis=0))
    output = []
    for points, closed in _chain_edges(edges):
        miters = _miter_vectors(points, closed)
        inner_top = _offset_loop(points, miters, _BAND_GAP, _BAND_LIFT)
        outer_top = _offset_loop(points, miters, _BAND_OUTSET, _BAND_LIFT)
        inner_low = _offset_loop(points, miters, _BAND_GAP, -_BAND_DROP)
        outer_low = _offset_loop(points, miters, _BAND_OUTSET, -_BAND_DROP)
        _emit_band(output, inner_top, outer_top, inner_low, outer_low, closed)
        if closed:
            _emit_corner_posts(output, points, miters, base_heights)
    return output


def _regular_polygon(x, z, radius, sides, phase=0.0):
    return np.asarray([(x + radius * cos(phase + 2.0 * pi * index / sides),
                        z + radius * sin(phase + 2.0 * pi * index / sides))
                       for index in range(sides)], dtype=np.float64)


def _point_symbol(x, z, surface_y):
    """A small octagonal ring on a stem, deliberately not a building mass."""
    output = []
    ring_bottom = surface_y + 1.15
    ring_top = surface_y + 1.50
    inner = _regular_polygon(x, z, 0.80, 8, pi / 8.0)
    outer = _regular_polygon(x, z, 1.85, 8, pi / 8.0)
    inner_low = np.column_stack((inner[:, 0], np.full(8, ring_bottom), inner[:, 1]))
    outer_low = np.column_stack((outer[:, 0], np.full(8, ring_bottom), outer[:, 1]))
    inner_top = np.column_stack((inner[:, 0], np.full(8, ring_top), inner[:, 1]))
    outer_top = np.column_stack((outer[:, 0], np.full(8, ring_top), outer[:, 1]))
    _emit_band(output, inner_top, outer_top, inner_low, outer_low, True)
    _emit_prism(output, _regular_polygon(x, z, 0.17, 6), surface_y, ring_bottom + 0.04)
    return output


def _merge_batches(batches, generated):
    for key, triangles in generated.items():
        if not triangles:
            continue
        addition = np.asarray(triangles, dtype=np.float32).reshape((-1, 3, 3))
        if key in batches and len(batches[key]):
            batches[key] = np.concatenate((np.asarray(batches[key], dtype=np.float32), addition), axis=0)
        else:
            batches[key] = addition


def decorate(batches, building_records, features_by_owner, point_features, terrain):
    """Mutate world-space batches and the owner-keyed picking feature table.

    ``building_records`` are the geometry builder's ``(kind, id, owner, tags,
    footprint)`` tuples.  ``point_features`` contains ``(feature, x, z)`` for
    point-like classifier results.  Merchant points with a rendered host become
    filled tenant units; unassociated points retain the small symbol fallback.
    Gate records are intentionally left to the independent gate slice.
    """
    generated = defaultdict(list)
    roof_cache = {}
    # A complex may consist of a parent and many physical wings. Restrict
    # height tests to that identity so overlapping neighbours cannot own a pin.
    buildings = defaultdict(list)
    for record in building_records:
        feature = features_by_owner.get(record[2])
        if feature and feature["category"] in ("teaching", "named"):
            buildings[feature["id"]].append(record)
    for record in building_records:
        owner = record[2]
        feature = features_by_owner.get(owner)
        if not feature:
            continue
        category = feature.get("category")
        if category not in OUTLINE_CATEGORIES:
            continue
        key = (owner, "outline-" + category)
        # Landmark builders supply the shape, not a competing choice of ink.
        contour = batches.pop((owner, "outline-building"), None)
        if contour is not None:
            batches[key] = contour
        else:
            generated[key].extend(_building_outline(batches, owner))
        # Place course bubbles on a real roof, never the centre of an empty courtyard.
        if category in ("teaching", "named") and feature["id"] == f"{record[0]}/{record[1]}":
            candidates = buildings[feature["id"]]
            for part in candidates:
                p = part[4].representative_point()
                roof = _associated_roof_height(p.x, p.y, candidates, batches, roof_cache)
                if roof is not None:
                    feature["courseAnchor"] = [round(p.x, 2), round(roof + .45, 2), round(p.y, 2)]
                    break

    tenant_meshes = build_tenant_meshes(batches, building_records, point_features)
    for feature, x, z in point_features:
        category = feature.get("category")
        if category not in OUTLINE_CATEGORIES:
            continue
        x, z = float(x), float(z)
        owner = "poi/" + str(feature["id"])
        tenant = tenant_meshes.get(str(feature["id"]))
        if tenant is not None:
            generated[owner, "outline-" + category].extend(tenant)
        else:
            roof_y = _associated_roof_height(x, z, building_records, batches, roof_cache)
            surface_y = roof_y + 0.18 if roof_y is not None else float(terrain.height(x, z)) + 0.16
            generated[owner, "outline-" + category].extend(_point_symbol(x, z, surface_y))
        features_by_owner[owner] = feature

    _merge_batches(batches, generated)
