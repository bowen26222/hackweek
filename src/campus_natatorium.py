"""Reference-led geometry for HUST's main-campus natatorium (way/1007360991).

The source footprint is a rotated 65 x 72 metre rectangle.  Its nine repeated
roof bays run east-west and step along the north-south axis.  The model keeps
that mapped orientation: local ``u`` points north, local ``v`` points east and
world Y remains relative to the common 0.13 m building base.  Terrain.apply()
must perform the only subsequent elevation shift.

Architectural references:
https://www.gooood.cn/natatorium-of-huazhong-university-of-science-by-atelier-sun.htm
https://app.gaokaozhitongche.com/news/h/pzMmZmrz (source: 华中科技大学)
https://www.openstreetmap.org/way/1007360991

The undulating PVC roof, nine lens skylights, intervening clerestories, white
leaf/fibre frames, horizontal louvers, perforated end walls and east stair are
modelled explicitly.  Dimensions are scaled to the published 24 m height and
the mapped footprint; small construction details are necessarily approximate.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import cos, floor, hypot, pi, sin, sqrt

import shapely
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient


_BASE = 0.13
_LOWER_TOP = 7.20
_VALLEY_Y = 17.40
_PEAK_Y = 23.45
_END_TOP = 23.90
_BAYS = 9
_ROOF_SAMPLES = 16


@dataclass(frozen=True)
class _Frame:
    x: float
    z: float
    ux: float
    uz: float
    vx: float
    vz: float
    length: float
    width: float

    def point(self, u: float, v: float, y: float):
        return (
            float(self.x + self.ux * u + self.vx * v),
            float(y),
            float(self.z + self.uz * u + self.vz * v),
        )

    def normal_u(self, side: float = 1.0):
        return side * self.ux, 0.0, side * self.uz

    def normal_v(self, side: float = 1.0):
        return side * self.vx, 0.0, side * self.vz


def _polygons(geometry):
    if geometry is None or geometry.is_empty:
        return
    if isinstance(geometry, Polygon):
        if geometry.area > 0.01:
            yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from _polygons(part)


def _frame(geometry) -> _Frame:
    rectangle = geometry.minimum_rotated_rectangle
    coords = list(rectangle.exterior.coords)[:4]
    edges = []
    for first, second in zip(coords, coords[1:] + coords[:1]):
        dx, dz = second[0] - first[0], second[1] - first[1]
        length = hypot(dx, dz)
        if length > 0.01:
            edges.append((length, dx / length, dz / length))
    length, ux, uz = max(edges, key=lambda item: item[0])
    # The real long axis is north-south.  Resolve the 180-degree ambiguity so
    # south signage and the east public stair stay on their evidenced sides.
    if uz > 0.0 or (abs(uz) < 1e-9 and ux < 0.0):
        ux, uz = -ux, -uz
    vx, vz = -uz, ux
    width = min(item[0] for item in edges)
    centre = rectangle.centroid
    return _Frame(centre.x, centre.y, ux, uz, vx, vz, length, width)


def _triangle(builder, node, material, a, b, c, normal=None):
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    ac = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    cross = (
        ab[1] * ac[2] - ab[2] * ac[1],
        ab[2] * ac[0] - ab[0] * ac[2],
        ab[0] * ac[1] - ab[1] * ac[0],
    )
    if sum(value * value for value in cross) < 1e-14:
        return
    if normal is not None and sum(cross[i] * normal[i] for i in range(3)) < 0.0:
        b, c = c, b
    builder.triangle(node, material, a, b, c)


def _quad(builder, node, material, a, b, c, d, normal=None):
    _triangle(builder, node, material, a, b, c, normal)
    _triangle(builder, node, material, a, c, d, normal)


def _surface(builder, node, material, geometry, y, up=True):
    for polygon in _polygons(geometry):
        if not polygon.is_valid:
            polygon = shapely.make_valid(polygon)
        for triangle in shapely.constrained_delaunay_triangles(polygon).geoms:
            coords = list(triangle.exterior.coords)[:3]
            cross_xz = ((coords[1][0] - coords[0][0]) * (coords[2][1] - coords[0][1])
                        - (coords[1][1] - coords[0][1]) * (coords[2][0] - coords[0][0]))
            if abs(cross_xz) < 1e-10:
                continue
            if (cross_xz > 0.0) == up:
                coords[1], coords[2] = coords[2], coords[1]
            builder.triangle(node, material, *[(x, float(y), z) for x, z in coords])


def _extrude(builder, node, wall_material, roof_material, geometry, bottom, top,
             include_bottom=False):
    if top <= bottom:
        return
    for source in _polygons(geometry):
        polygon = orient(source, sign=1.0)
        for ring in (polygon.exterior, *polygon.interiors):
            coords = list(ring.coords)
            for first, second in zip(coords, coords[1:]):
                low0 = (first[0], float(bottom), first[1])
                low1 = (second[0], float(bottom), second[1])
                high0 = (first[0], float(top), first[1])
                high1 = (second[0], float(top), second[1])
                builder.triangle(node, wall_material, low0, high0, high1)
                builder.triangle(node, wall_material, low0, high1, low1)
        _surface(builder, node, roof_material, polygon, top)
        if include_bottom:
            _surface(builder, node, wall_material, polygon, bottom, up=False)


def _local_prism(builder, node, frame, material, roof_material,
                 u0, u1, v0, v1, bottom, top):
    footprint = Polygon([
        frame.point(u0, v0, 0.0)[::2], frame.point(u1, v0, 0.0)[::2],
        frame.point(u1, v1, 0.0)[::2], frame.point(u0, v1, 0.0)[::2],
    ])
    _extrude(builder, node, material, roof_material, footprint, bottom, top)


def _beam(builder, node, frame, material, first, second, bottom, top, width):
    du, dv = second[0] - first[0], second[1] - first[1]
    length = hypot(du, dv)
    if length < 0.01:
        return
    nu, nv = -dv / length * width * 0.5, du / length * width * 0.5
    footprint = Polygon([
        frame.point(first[0] + nu, first[1] + nv, 0.0)[::2],
        frame.point(second[0] + nu, second[1] + nv, 0.0)[::2],
        frame.point(second[0] - nu, second[1] - nv, 0.0)[::2],
        frame.point(first[0] - nu, first[1] - nv, 0.0)[::2],
    ])
    _extrude(builder, node, material, material, footprint, bottom, top)


def _rod(builder, node, material, a, b, width):
    direction = tuple(b[i] - a[i] for i in range(3))
    length = sqrt(sum(value * value for value in direction))
    if length < 0.01:
        return
    direction = tuple(value / length for value in direction)
    reference = (0.0, 1.0, 0.0) if abs(direction[1]) < 0.92 else (1.0, 0.0, 0.0)
    side = (
        direction[1] * reference[2] - direction[2] * reference[1],
        direction[2] * reference[0] - direction[0] * reference[2],
        direction[0] * reference[1] - direction[1] * reference[0],
    )
    side_length = sqrt(sum(value * value for value in side))
    side = tuple(value / side_length * width * 0.5 for value in side)
    up = (
        direction[1] * side[2] - direction[2] * side[1],
        direction[2] * side[0] - direction[0] * side[2],
        direction[0] * side[1] - direction[1] * side[0],
    )
    up_length = sqrt(sum(value * value for value in up))
    up = tuple(value / up_length * width * 0.5 for value in up)

    def ring(point):
        return [
            tuple(point[i] + side[i] + up[i] for i in range(3)),
            tuple(point[i] - side[i] + up[i] for i in range(3)),
            tuple(point[i] - side[i] - up[i] for i in range(3)),
            tuple(point[i] + side[i] - up[i] for i in range(3)),
        ]

    first, second = ring(a), ring(b)
    for index in range(4):
        following = (index + 1) % 4
        normal = tuple((first[index][i] + first[following][i]) * 0.5 - a[i] for i in range(3))
        _quad(builder, node, material, first[index], first[following],
              second[following], second[index], normal)
    _quad(builder, node, material, *reversed(first), tuple(-v for v in direction))
    _quad(builder, node, material, *second, direction)


def _surface_2d(builder, node, material, polygon, mapping, normal):
    if polygon.is_empty:
        return
    if not polygon.is_valid:
        polygon = shapely.make_valid(polygon)
    for part in _polygons(polygon):
        for triangle in shapely.constrained_delaunay_triangles(part).geoms:
            coords = list(triangle.exterior.coords)[:3]
            mapped = [mapping(a, b) for a, b in coords]
            _triangle(builder, node, material, *mapped, normal)


def _ribbon(builder, node, material, points, width, mapping, normal):
    """A mitred narrow band on a curved roof or a vertical facade."""
    if len(points) < 2:
        return
    segment_normals = []
    for first, second in zip(points, points[1:]):
        da, db = second[0] - first[0], second[1] - first[1]
        length = hypot(da, db)
        segment_normals.append((-db / length, da / length) if length > 1e-9 else (0.0, 0.0))
    offsets = []
    for index in range(len(points)):
        if index == 0:
            normal2 = segment_normals[0]
            scale = 1.0
        elif index == len(points) - 1:
            normal2 = segment_normals[-1]
            scale = 1.0
        else:
            n0, n1 = segment_normals[index - 1], segment_normals[index]
            na, nb = n0[0] + n1[0], n0[1] + n1[1]
            length = hypot(na, nb)
            if length < 1e-8:
                normal2, scale = n1, 1.0
            else:
                normal2 = na / length, nb / length
                scale = 1.0 / max(0.30, normal2[0] * n1[0] + normal2[1] * n1[1])
        offsets.append((normal2[0] * width * 0.5 * scale,
                        normal2[1] * width * 0.5 * scale))
    for index in range(len(points) - 1):
        p0, p1 = points[index], points[index + 1]
        o0, o1 = offsets[index], offsets[index + 1]
        _quad(
            builder, node, material,
            mapping(p0[0] + o0[0], p0[1] + o0[1], p0[2]),
            mapping(p1[0] + o1[0], p1[1] + o1[1], p1[2]),
            mapping(p1[0] - o1[0], p1[1] - o1[1], p1[2]),
            mapping(p0[0] - o0[0], p0[1] - o0[1], p0[2]),
            normal,
        )


def _camber(frame, v):
    ratio = v / (frame.width * 0.5)
    return 0.55 * max(0.0, 1.0 - ratio * ratio)


def _main_roof_y(frame, u, v):
    bay = frame.length / _BAYS
    local = u + frame.length * 0.5
    index = min(_BAYS - 1, max(0, int(floor(local / bay))))
    centre = -frame.length * 0.5 + (index + 0.5) * bay
    t = max(-1.0, min(1.0, (u - centre) / (bay * 0.5)))
    arch = max(0.0, cos(t * pi * 0.5)) ** 0.72
    return _VALLEY_Y + (_PEAK_Y - _VALLEY_Y) * arch + _camber(frame, v)


def _crown_y(frame, u, v):
    roof = _main_roof_y(frame, u, v)
    bay = frame.length / _BAYS
    half_width = min(0.68, bay * 0.09)
    for index in range(1, _BAYS):
        boundary = -frame.length * 0.5 + index * bay
        distance = abs(u - boundary)
        if distance <= half_width:
            left = _main_roof_y(frame, boundary - half_width, v) + 0.10
            right = _main_roof_y(frame, boundary + half_width, v) + 0.10
            ridge = 21.25 + _camber(frame, v)
            edge = left if u < boundary else right
            t = distance / half_width
            roof = max(roof, ridge * (1.0 - t) + edge * t)
    return roof


def _leaf_width(y, bay):
    profile = (
        (7.25, 0.025), (7.85, 0.17), (10.0, 0.33), (13.0, 0.445),
        (17.8, 0.47), (20.7, 0.32), (23.12, 0.0),
    )
    if y <= profile[0][0]:
        return profile[0][1] * bay
    for (y0, w0), (y1, w1) in zip(profile, profile[1:]):
        if y <= y1:
            t = (y - y0) / (y1 - y0)
            t = t * t * (3.0 - 2.0 * t)
            return bay * (w0 * (1.0 - t) + w1 * t)
    return 0.0


def _leaf_band(builder, node, frame, side, centre, bay, y0, y1, material):
    v = side * (frame.width * 0.5 + 0.035)
    w0, w1 = _leaf_width(y0, bay), _leaf_width(y1, bay)
    points = [
        frame.point(centre - w0, v, y0), frame.point(centre + w0, v, y0),
        frame.point(centre + w1, v, y1), frame.point(centre - w1, v, y1),
    ]
    _quad(builder, node, material, *points, frame.normal_v(side))


def _leaf_facades(builder, node, frame):
    bay = frame.length / _BAYS
    for side in (-1.0, 1.0):
        v_back = side * (frame.width * 0.5 - 0.16)
        v_frame = side * (frame.width * 0.5 + 0.15)
        for index in range(_BAYS):
            centre = -frame.length * 0.5 + (index + 0.5) * bay
            # Opaque GRC backing closes the hall; layered panels sit proud of it.
            for step in range(_ROOF_SAMPLES):
                u0 = centre - bay * 0.5 + bay * step / _ROOF_SAMPLES
                u1 = centre - bay * 0.5 + bay * (step + 1) / _ROOF_SAMPLES
                _quad(
                    builder, node, "detail",
                    frame.point(u0, v_back, _LOWER_TOP - 0.03),
                    frame.point(u1, v_back, _LOWER_TOP - 0.03),
                    frame.point(u1, v_back, _crown_y(frame, u1, v_back) - 0.16),
                    frame.point(u0, v_back, _crown_y(frame, u0, v_back) - 0.16),
                    frame.normal_v(side),
                )
            _leaf_band(builder, node, frame, side, centre, bay, 7.25, 9.70, "glass")
            _leaf_band(builder, node, frame, side, centre, bay, 9.70, 18.00, "marquee")
            _leaf_band(builder, node, frame, side, centre, bay, 18.00, 20.70, "glass")
            _leaf_band(builder, node, frame, side, centre, bay, 20.70, 23.12, "glass")

            # The water-ripple GRC leaf is edged by a broad white structural rib.
            right = []
            for step in range(37):
                y = 7.25 + (23.12 - 7.25) * step / 36
                right.append((centre + _leaf_width(y, bay), y, 0.0))
            outline = right + [(2.0 * centre - u, y, 0.0) for u, y, _ in reversed(right)]
            outline.append(outline[0])
            _ribbon(builder, node, "detail", outline, 0.46,
                    lambda u, y, _: frame.point(u, v_frame, y), frame.normal_v(side))

            # Dense horizontal shading louvers are geometry, not a flat colour.
            for level in range(19):
                y = 9.90 + level * 0.425
                half = _leaf_width(y, bay) * 0.95
                _ribbon(builder, node, "detail", [(centre - half, y, 0.0), (centre + half, y, 0.0)],
                        0.055, lambda u, yy, _: frame.point(u, v_frame + side * 0.025, yy),
                        frame.normal_v(side))
            for level in range(6):
                y = 18.20 + level * 0.43
                half = _leaf_width(y, bay) * 0.93
                _ribbon(builder, node, "metal", [(centre - half, y, 0.0), (centre + half, y, 0.0)],
                        0.065, lambda u, yy, _: frame.point(u, v_frame + side * 0.03, yy),
                        frame.normal_v(side))
            # Radial fanlight bars below the pointed crown.
            for fraction in (-0.75, -0.375, 0.0, 0.375, 0.75):
                start_u = centre + _leaf_width(20.70, bay) * fraction
                _rod(builder, node, "metal", frame.point(start_u, v_frame, 20.72),
                     frame.point(centre, v_frame, 23.02), 0.055)


def _roof_patch(builder, node, frame):
    bay = frame.length / _BAYS
    across = (-0.5, -0.375, -0.20, 0.0, 0.20, 0.375, 0.5)
    for index in range(_BAYS):
        start = -frame.length * 0.5 + index * bay
        for i in range(_ROOF_SAMPLES):
            u0, u1 = start + bay * i / _ROOF_SAMPLES, start + bay * (i + 1) / _ROOF_SAMPLES
            for a, b in zip(across, across[1:]):
                v0, v1 = a * frame.width, b * frame.width
                _quad(
                    builder, node, "pool-pvc",
                    frame.point(u0, v0, _main_roof_y(frame, u0, v0)),
                    frame.point(u1, v0, _main_roof_y(frame, u1, v0)),
                    frame.point(u1, v1, _main_roof_y(frame, u1, v1)),
                    frame.point(u0, v1, _main_roof_y(frame, u0, v1)),
                    (0.0, 1.0, 0.0),
                )
        # Narrow standing seams on the light membrane.
        for fraction in (-0.32, -0.16, 0.16, 0.32):
            v = fraction * frame.width
            points = [(start + bay * step / _ROOF_SAMPLES, v,
                       _main_roof_y(frame, start + bay * step / _ROOF_SAMPLES, v) + 0.045)
                      for step in range(_ROOF_SAMPLES + 1)]
            _ribbon(builder, node, "roofunit", points, 0.055, frame.point, (0.0, 1.0, 0.0))


def _lens_skylights(builder, node, frame):
    bay = frame.length / _BAYS
    half_length = frame.width * 0.37
    for index in range(_BAYS):
        centre = -frame.length * 0.5 + (index + 0.5) * bay
        rows = []
        for step in range(25):
            t = step / 24
            v = -half_length + 2.0 * half_length * t
            half_width = 0.045 + 1.02 * max(0.0, sin(pi * t)) ** 0.60
            rows.append((v, half_width))
        for (v0, w0), (v1, w1) in zip(rows, rows[1:]):
            _quad(
                builder, node, "glass",
                frame.point(centre - w0, v0, _main_roof_y(frame, centre - w0, v0) + 0.14),
                frame.point(centre + w0, v0, _main_roof_y(frame, centre + w0, v0) + 0.14),
                frame.point(centre + w1, v1, _main_roof_y(frame, centre + w1, v1) + 0.14),
                frame.point(centre - w1, v1, _main_roof_y(frame, centre - w1, v1) + 0.14),
                (0.0, 1.0, 0.0),
            )
        border = [(centre - width, v, _main_roof_y(frame, centre - width, v) + 0.17)
                  for v, width in rows]
        border += [(centre + width, v, _main_roof_y(frame, centre + width, v) + 0.17)
                   for v, width in reversed(rows)]
        border.append(border[0])
        _ribbon(builder, node, "roofunit", border, 0.11, frame.point, (0.0, 1.0, 0.0))
        for v, width in rows[1:-1:2]:
            _rod(builder, node, "metal",
                 frame.point(centre - width, v, _main_roof_y(frame, centre - width, v) + 0.19),
                 frame.point(centre + width, v, _main_roof_y(frame, centre + width, v) + 0.19), 0.055)


def _clerestories(builder, node, frame):
    bay = frame.length / _BAYS
    half_u = min(0.68, bay * 0.09)
    fractions = (-0.5, -0.375, -0.20, 0.0, 0.20, 0.375, 0.5)
    for index in range(1, _BAYS):
        boundary = -frame.length * 0.5 + index * bay
        for v0f, v1f in zip(fractions, fractions[1:]):
            v0, v1 = v0f * frame.width, v1f * frame.width
            for side_u in (-1.0, 1.0):
                edge_u = boundary + side_u * half_u
                _quad(
                    builder, node, "pool-pvc",
                    frame.point(boundary, v0, 21.25 + _camber(frame, v0)),
                    frame.point(boundary, v1, 21.25 + _camber(frame, v1)),
                    frame.point(edge_u, v1, _main_roof_y(frame, edge_u, v1) + 0.10),
                    frame.point(edge_u, v0, _main_roof_y(frame, edge_u, v0) + 0.10),
                    (0.0, 1.0, 0.0),
                )
        for side in (-1.0, 1.0):
            v = side * (frame.width * 0.5 + 0.045)
            points = [
                (boundary - half_u, _main_roof_y(frame, boundary - half_u, v) + 0.11, 0.0),
                (boundary, 21.25 + _camber(frame, v), 0.0),
                (boundary + half_u, _main_roof_y(frame, boundary + half_u, v) + 0.11, 0.0),
            ]
            triangle = [(u, y) for u, y, _ in points]
            _surface_2d(builder, node, "glass", Polygon(triangle),
                        lambda u, y: frame.point(u, v, y), frame.normal_v(side))
            points.append(points[0])
            _ribbon(builder, node, "detail", points, 0.17,
                    lambda u, y, _: frame.point(u, v + side * 0.06, y), frame.normal_v(side))
            for y in (19.25, 19.72, 20.19, 20.66):
                half = half_u * max(0.0, (21.25 - y) / (21.25 - _VALLEY_Y))
                if half > 0.03:
                    _ribbon(builder, node, "metal", [(boundary - half, y, 0.0), (boundary + half, y, 0.0)],
                            0.055, lambda u, yy, _: frame.point(u, v + side * 0.07, yy),
                            frame.normal_v(side))


def _roof_contours(builder, node, frame):
    bay = frame.length / _BAYS
    half_u = min(0.68, bay * 0.09)
    samples = {-frame.length * 0.5 + frame.length * step / (_BAYS * _ROOF_SAMPLES)
               for step in range(_BAYS * _ROOF_SAMPLES + 1)}
    for index in range(1, _BAYS):
        boundary = -frame.length * 0.5 + index * bay
        samples.update((boundary - half_u, boundary, boundary + half_u))
    for side in (-1.0, 1.0):
        v = side * (frame.width * 0.5 + 0.25)
        points = [(u, v, _crown_y(frame, u, side * frame.width * 0.5) + 0.12)
                  for u in sorted(samples)]
        _ribbon(builder, node, "outline-building", points, .75, frame.point, (0.0, 1.0, 0.0))
        # A narrow roof fascia gives the crown a real edge below the stroke.
        fascia = [(u, side * frame.width * 0.5,
                   _crown_y(frame, u, side * frame.width * 0.5) + 0.025) for u in sorted(samples)]
        _ribbon(builder, node, "roof", fascia, 0.30, frame.point, (0.0, 1.0, 0.0))


def _leaf_hole(v, y, half_width, half_height, angle):
    points = []
    for index in range(12):
        t = 2.0 * pi * index / 12
        x = half_width * sin(t) * (0.72 + 0.28 * abs(sin(t)))
        yy = half_height * cos(t)
        points.append((v + x * cos(angle) - yy * sin(angle),
                       y + x * sin(angle) + yy * cos(angle)))
    return Polygon(points)


def _end_point(frame, side, v, y, offset=0.0):
    projection = 0.12 + max(0.0, y - _LOWER_TOP) * 0.045 + offset
    return frame.point(side * (frame.length * 0.5 + projection), v, y)


def _end_wall(builder, node, frame, side):
    low_width, high_width = frame.width * 0.35, frame.width * 0.46
    outer = Polygon([
        (-low_width, _LOWER_TOP), (low_width, _LOWER_TOP),
        (high_width, _END_TOP), (-high_width, _END_TOP),
    ])
    holes = []
    columns = 12 if side > 0 else 10
    rows = 6 if side > 0 else 5
    for row in range(rows):
        y = 12.0 + row * (1.72 if side > 0 else 1.75)
        for column in range(columns):
            # The published north elevation has a dense grove dissolving east.
            if column >= columns * 0.58 and (row + column) % 3 == 0:
                continue
            v = -frame.width * 0.30 + column * frame.width * 0.56 / (columns - 1)
            yy = y + 0.22 * sin(column * 1.7 + row)
            if side < 0 and yy > 19.5 and abs(v) < 6.0:
                continue
            size = 0.62 if side > 0 else (1.22 if row < 3 else 0.72)
            hole = _leaf_hole(v, yy, size * 0.64, size, (column % 3 - 1) * 0.42)
            if outer.covers(hole) and all(not hole.intersects(other) for other in holes):
                holes.append(hole)
    perforated = outer
    for hole in holes:
        perforated = perforated.difference(hole)
    normal = frame.normal_u(side)
    _surface_2d(builder, node, "glass", outer,
                lambda v, y: _end_point(frame, side, v, y, 0.0), normal)
    _surface_2d(builder, node, "detail", perforated,
                lambda v, y: _end_point(frame, side, v, y, 0.13), normal)
    _surface_2d(builder, node, "detail", perforated,
                lambda v, y: _end_point(frame, side, v, y, -0.13), frame.normal_u(-side))
    for part in _polygons(perforated):
        part = orient(part, sign=1.0)
        for ring in (part.exterior, *part.interiors):
            coords = list(ring.coords)
            for first, second in zip(coords, coords[1:]):
                _quad(
                    builder, node, "detail",
                    _end_point(frame, side, first[0], first[1], -0.13),
                    _end_point(frame, side, second[0], second[1], -0.13),
                    _end_point(frame, side, second[0], second[1], 0.13),
                    _end_point(frame, side, first[0], first[1], 0.13),
                )
    # Splayed end-wall legs continue the sculptural slab to the lower hall.
    for end_side in (-1.0, 1.0):
        path = [(end_side * frame.width * 0.34, _BASE, 0.0),
                (end_side * low_width, _LOWER_TOP, 0.0),
                (end_side * high_width, _END_TOP, 0.0)]
        _ribbon(builder, node, "detail", path, 0.82,
                lambda v, y, _: _end_point(frame, side, v, y, 0.02), normal)
    top_path = [(-high_width, _END_TOP + 0.055, 0.0),
                (high_width, _END_TOP + 0.055, 0.0)]
    _ribbon(builder, node, "outline-building", top_path, .55,
            lambda v, y, _: _end_point(frame, side, v, y, 0.17), normal)


# Fixed 20 x 20 Microsoft YaHei ink rasters, like the campus gate lettering.
_GLYPHS = {
    "游": "0000041060618403187f3fec01308042180e21fe6210e33e0c03618027ff026183661036610366106c6106c6106bcf000000",
    "泳": "0000020600303c01804009f800018040184601cc33dd810df000de000db011990311983318c3618624182607806070000000",
    "馆": "30080300c03004021ffe7f80267802447fcd440c1040c1040c107fc1040c10400107fc10404164041c404387fc3040400404",
}


def _signage(builder, node, frame):
    bottom, height, advance = 20.30, 2.20, 2.58
    text = "游泳馆"
    total = advance * len(text) - (advance - height)
    start = -total * 0.5
    cell = height / 20.0
    for index, char in enumerate(text):
        encoded = _GLYPHS[char]
        for row in range(20):
            bits = int(encoded[row * 5:(row + 1) * 5], 16)
            top = bottom + height - row * cell
            low = top - cell
            column = 0
            while column < 20:
                if not bits & (1 << (19 - column)):
                    column += 1
                    continue
                first = column
                while column < 20 and bits & (1 << (19 - column)):
                    column += 1
                v0 = start + index * advance + first * cell
                v1 = start + index * advance + column * cell
                _quad(
                    builder, node, "clayroof",
                    _end_point(frame, -1.0, v0, low, 0.32),
                    _end_point(frame, -1.0, v1, low, 0.32),
                    _end_point(frame, -1.0, v1, top, 0.32),
                    _end_point(frame, -1.0, v0, top, 0.32),
                    frame.normal_u(-1.0),
                )


def _lower_facades(builder, node, frame):
    bay = frame.length / _BAYS
    for side in (-1.0, 1.0):
        v = side * (frame.width * 0.5 + 0.08)
        for level in (3.55, 7.08):
            _beam(builder, node, frame, "metal", (-frame.length * 0.5, v),
                  (frame.length * 0.5, v), level - 0.065, level + 0.065, 0.15)
        _beam(builder, node, frame, "detail", (-frame.length * 0.5, v),
              (frame.length * 0.5, v), 6.96, 7.23, 0.34)
        for index in range(_BAYS * 4 + 1):
            u = -frame.length * 0.5 + index * bay / 4.0
            major = index % 4 == 0
            width = 0.24 if major else 0.105
            depth = 0.58 if major else 0.19
            _local_prism(builder, node, frame, "detail" if major else "metal",
                         "detail" if major else "metal", u - width * 0.5, u + width * 0.5,
                         v - depth * 0.5, v + depth * 0.5, _BASE, 7.17)
        # Short diagonal lower legs continue the upper fibre frames to ground.
        for index in range(_BAYS):
            centre = -frame.length * 0.5 + (index + 0.5) * bay
            for direction in (-1.0, 1.0):
                _rod(builder, node, "detail",
                     frame.point(centre + direction * bay * 0.13, v + side * 0.09, _BASE),
                     frame.point(centre + direction * bay * 0.30, v + side * 0.09, 9.20), 0.30)


def _entrance(builder, node, frame, roads, side, u, width, depth, height):
    if side > 0 and roads is not None and not roads.is_empty:
        probe = frame.point(u, side * (frame.width * 0.5 + depth + 0.8), 0.0)
        from shapely.geometry import Point
        clearance = roads.distance(Point(probe[0], probe[2]))
        if clearance < depth + 0.4:
            depth = max(2.55, clearance - 0.40)
    face = side * frame.width * 0.5
    v0, v1 = sorted((face - side * 0.18, face + side * depth))
    _local_prism(builder, node, frame, "glass", "roof", u - width * 0.5,
                 u + width * 0.5, v0, v1, _BASE, height)
    overhang = 0.38
    _local_prism(builder, node, frame, "roof", "roof", u - width * 0.5 - overhang,
                 u + width * 0.5 + overhang, v0 - overhang, v1 + overhang,
                 height, height + 0.20)
    outer_v = face + side * (depth + 0.025)
    for offset in range(int(width / 1.45) + 1):
        uu = u - width * 0.5 + offset * width / max(1, int(width / 1.45))
        _local_prism(builder, node, frame, "metal", "metal", uu - 0.045, uu + 0.045,
                     outer_v - 0.065, outer_v + 0.065, _BASE + 0.08, height)
    _beam(builder, node, frame, "signblue", (u - width * 0.5, outer_v),
          (u + width * 0.5, outer_v), height - 0.43, height - 0.22, 0.12)
    # Door stiles and pulls remain visible beneath the attached lobby canopy.
    door_v = face + side * 0.20
    for offset in (-2.0, 0.0, 2.0):
        _local_prism(builder, node, frame, "metal", "metal", u + offset - 0.055,
                     u + offset + 0.055, door_v - 0.07, door_v + 0.07, _BASE, 3.20)
    _beam(builder, node, frame, "metal", (u - 2.05, door_v), (u + 2.05, door_v),
          3.13, 3.24, 0.13)
    for offset in (-0.18, 0.18):
        _rod(builder, node, "marquee", frame.point(u + offset, door_v + side * 0.10, 1.10),
             frame.point(u + offset, door_v + side * 0.10, 1.65), 0.045)


def _ramp(builder, node, frame, u0, u1, v0, v1, low, high):
    top = [frame.point(u0, v0, low), frame.point(u1, v0, high),
           frame.point(u1, v1, high), frame.point(u0, v1, low)]
    _quad(builder, node, "roof", *top, (0.0, 1.0, 0.0))
    base = [frame.point(u0, v0, _BASE), frame.point(u1, v0, _BASE),
            frame.point(u1, v1, _BASE), frame.point(u0, v1, _BASE)]
    for index in range(4):
        following = (index + 1) % 4
        _quad(builder, node, "detail", base[index], base[following], top[following], top[index])


def _east_steps(builder, node, frame):
    count, run, rise = 30, 0.62, 0.122
    start = -frame.length * 0.25
    v0, v1 = frame.width * 0.5 + 0.15, frame.width * 0.5 + 4.45
    for index in range(count):
        u0, u1 = start + index * run, start + (index + 1) * run
        top = _BASE + (index + 1) * rise
        _local_prism(builder, node, frame, "detail", "roof", u0, u1, v0, v1, _BASE, top)
    end = start + count * run
    landing_top = _BASE + count * rise
    _local_prism(builder, node, frame, "detail", "roof", end, end + 2.25,
                 v0, v1, _BASE, landing_top)
    # The published east elevation pairs the broad stair with a long ramp.
    ramp_v0, ramp_v1 = v1 + 0.38, v1 + 1.85
    ramp_end = end + 6.0
    _ramp(builder, node, frame, start, ramp_end, ramp_v0, ramp_v1, _BASE + 0.10, landing_top)
    for v in (ramp_v0, ramp_v1):
        a = frame.point(start, v, _BASE + 1.02)
        b = frame.point(ramp_end, v, landing_top + 0.92)
        _rod(builder, node, "metal", a, b, 0.065)
        for index in range(9):
            t = index / 8
            u = start + (ramp_end - start) * t
            y = (_BASE + 0.10) * (1.0 - t) + landing_top * t
            _rod(builder, node, "metal", frame.point(u, v, y), frame.point(u, v, y + 0.94), 0.055)


def build_natatorium(builder, name, geometry, roads):
    """Replace generic extrusion for way/1007360991 with its actual roofscape.

    ``geometry`` and ``roads`` are local-metre Shapely geometries.  Every batch
    uses ``name`` verbatim.  The exact mapped glass perimeter begins at 0.13 m,
    the canopy uses a separate PVC finish, and no terrain sampling is done.
    """
    if geometry is None or geometry.is_empty or not any(_polygons(geometry)):
        return
    frame = _frame(geometry)

    # This is the terrain-seating and outline-derived real mapped perimeter.
    _extrude(builder, name, "glass", "roof", geometry, _BASE, _LOWER_TOP, include_bottom=True)
    _lower_facades(builder, name, frame)
    _leaf_facades(builder, name, frame)
    _roof_patch(builder, name, frame)
    _lens_skylights(builder, name, frame)
    _clerestories(builder, name, frame)
    _end_wall(builder, name, frame, -1.0)  # Luoyu Road / south sculptural wall
    _end_wall(builder, name, frame, 1.0)   # forest-side north perforated wall
    _signage(builder, name, frame)
    _east_steps(builder, name, frame)
    _entrance(builder, name, frame, roads, 1.0, frame.length * 0.23, 12.0, 4.0, 3.65)
    _entrance(builder, name, frame, roads, -1.0, -frame.length * 0.25, 20.0, 3.35, 3.95)
    _roof_contours(builder, name, frame)
