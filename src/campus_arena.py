"""Optics Valley Arena, seen across the same pond as the swimming hall.

OSM way 1023153563 supplies the drum and 30 m crown. The barrel, two lower
wings and skylights are estimated from the reverse aerial view in Atelier
Sun's swimming hall photo set: https://www.gooood.cn/natatorium-of-huazhong-university-of-science-by-atelier-sun.htm
"""
from math import hypot

import numpy as np
from shapely.geometry import Polygon


def build_arena(builder, name, footprint):
    from east_campus_geometry import _extrude, _outline_ring

    # The long straight edge of the southern portico establishes the barrel axis.
    ring = list(footprint.exterior.coords)
    a, b = max(zip(ring, ring[1:]), key=lambda edge: hypot(edge[0][0]-edge[1][0], edge[0][1]-edge[1][1]))
    if a[0] > b[0]:
        a, b = b, a
    width = hypot(b[0]-a[0], b[1]-a[1])
    ux, uz = (b[0]-a[0])/width, (b[1]-a[1])/width
    cx, cz = footprint.centroid.coords[0]
    half = width * .5
    span = max(abs((z-cz)*ux - (x-cx)*uz) for x, z in ring)

    def pt(x, z, h):
        return (cx + x*ux - z*uz, h, cz + x*uz + z*ux)

    def quad(mat, a, b, c, d):
        builder.triangle(name, mat, a, b, c)
        builder.triangle(name, mat, a, c, d)

    def rect(mat, x0, z0, x1, z1, low, high):
        corners = [pt(x,z,0)[::2] for x,z in ((x0,z0),(x1,z0),(x1,z1),(x0,z1))]
        _extrude(builder, name, mat, mat, Polygon(corners), low, high)

    # Recessed glazed bowl and the lower, flat silver crescents on its ends.
    _extrude(builder, name, 'glass', 'roof', footprint, .13, 16.2)
    for top, ledge, mat in [(6.6, .6, 'detail'), (10.4, .32, 'metal'), (16.65, 1.2, 'roofunit')]:
        _extrude(builder, name, mat, mat, footprint.buffer(ledge, quad_segs=2), top-.48, top)
    _extrude(builder, name, 'outline-building', 'outline-building', _outline_ring(footprint, 1.48, .32), 16.15, 16.76)
    for side in (-1, 1):
        for x in np.linspace(-half, half, 11):
            z = side * span
            rect('detail', x-.32, z-.62, x+.32, z+.62, .13, 16.8)
        rect('metal', -half, z-.68, half, z+.68, 15.6, 17.2)

    def roof(z):
        return 30. - 13. * (z/span)**2

    def strip(mat, x1, x2, z1, z2, lift):
        quad(mat, pt(x1,z1,roof(z1)+lift), pt(x1,z2,roof(z2)+lift),
             pt(x2,z2,roof(z2)+lift), pt(x2,z1,roof(z1)+lift))

    # Continuous curved skin; its end glazing, ribs and ink follow the same section.
    stations = np.linspace(-span, span, 49)
    for z1, z2 in zip(stations, stations[1:]):
        strip('arena-shell', -half, half, z1, z2, 0.)
        for x in np.linspace(-half+2, half-2, 13):
            strip('metal', x-.07, x+.07, z1, z2, .065)
        for side in (-1, 1):
            x = side * half
            p, q = (z1, z2) if side == 1 else (z2, z1)
            quad('glass', pt(x,p,16.), pt(x,p,roof(p)), pt(x,q,roof(q)), pt(x,q,16.))
            edge = x + side * .24
            quad('outline-building', pt(edge,p,roof(p)-.80), pt(edge,p,roof(p)+.1),
                 pt(edge,q,roof(q)+.1), pt(edge,q,roof(q)-.80))
            strip('outline-building', min(x, edge)-.47, max(x, edge)+.47, z1, z2, .10)
    for side in (-1, 1):
        for z in (-19., -8., 3., 14.):
            x = side * 12.
            for p, q in ((z, z+2.6), (z+2.6, z+5.2)):
                strip('metal', x-4.7, x+4.7, p, q, .38)
                strip('glass', x-4.2, x+4.2, p+.12, q-.12, .49)
        for z in np.linspace(-span+6, span-6, 16):
            x = side * half
            rect('roofunit', x-.14, z-.14, x+.14, z+.14, 16.3, roof(z)-.35)


def build_terrace(builder, name, geometry):
    """The mapped walkable podium is not another classroom block."""
    from east_campus_geometry import _extrude, _outline_ring, _beam

    _extrude(builder, name, 'glass', 'detail', geometry, .13, 4.7)
    _extrude(builder, name, 'metal', 'detail', _outline_ring(geometry, .32, .22), 4.55, 5.11)
    for line in [geometry.exterior, *geometry.interiors]:
        for a, b in zip(line.coords, list(line.coords)[1:]):
            length = hypot(b[0]-a[0], b[1]-a[1])
            if length < 7:
                continue
            _beam(builder, name, 'metal', a, b, 5.78, 5.88, .12)
            for t in np.linspace(0., 1., int(length/3)+2):
                x, z = a[0]+t*(b[0]-a[0]), a[1]+t*(b[1]-a[1])
                _beam(builder, name, 'detail', (x-.16,z), (x+.16,z), .13, 5.82, .32)
