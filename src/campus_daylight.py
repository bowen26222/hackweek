"""Fixed afternoon daylight for the east-campus diorama (local metres, +Y up).

The RGBE panorama lights the actual PBR materials. Ground receivers use a
second UV set with cast-sun visibility from the very same triangle geometry;
the AO map leaves skylight in the shade. Neither texture is a photograph.
"""
from io import BytesIO
from pathlib import Path
import argparse

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

SUN = np.array((-0.60, 0.82, 0.53))
SUN /= np.linalg.norm(SUN)
RECEIVER_MATERIALS = frozenset(('ground', 'greenspace', 'forest', 'water', 'wateredge', 'road',
                                'path', 'court', 'track', 'lane', 'field', 'asphaltmark'))


ROOFS = frozenset(('roof', 'djroof', 'diningroof', 'clayroof'))


def _draw_tris(draw, coords, origin, scale):
    pixels = np.rint((coords - origin) * scale).astype(np.int32).reshape(-1, 6).tolist()
    for tri in pixels:
        draw.polygon(tri, fill=255)


def _png(image):
    result = BytesIO()
    image.save(result, format='PNG', compress_level=6)
    return result.getvalue()


def ground_lightmap(batches, terrain, resolution=4096):
    ground = batches['site/ground', 'ground'].reshape(-1, 3)
    x0, z0 = ground[:, (0, 2)].min(axis=0)
    x1, z1 = ground[:, (0, 2)].max(axis=0)
    bounds = tuple(map(float, (x0, z0, x1, z1)))
    scale = np.array(((resolution - 1) / (x1 - x0), (resolution - 1) / (z1 - z0)))
    origin = np.array((x0, z0))
    size = resolution, resolution
    cast = Image.new('L', size)
    contact = Image.new('L', size)
    silhouette, footprint = ImageDraw.Draw(cast), ImageDraw.Draw(contact)
    sun_slope = SUN[[0, 2]] / SUN[1]
    for (owner, key), faces in batches.items():
        if key.startswith('outline-') or owner.startswith(('site/', 'poi/')) or (key in RECEIVER_MATERIALS and not owner.startswith('bridge/') and key != 'forest'):
            continue
        xz = faces[:, :, (0, 2)]
        clearance = faces[:, :, 1] - terrain.height(xz[:, :, 0], xz[:, :, 1])
        raised = clearance.max(axis=1) > .48
        if not raised.any():
            continue
        xz = xz[raised]
        shadow = xz - clearance[raised, :, None] * sun_slope
        # A hillside receiver is not necessarily at the caster's ground height.
        hit_height = terrain.height(shadow[:, :, 0], shadow[:, :, 1])
        shadow = xz - np.maximum(0, faces[raised, :, 1] - hit_height)[:, :, None] * sun_slope
        _draw_tris(silhouette, shadow, origin, scale)
        if key in ROOFS or key == 'trunk':
            _draw_tris(footprint, xz, origin, scale)
    texels_per_metre = float(scale.mean())
    direct = np.asarray(cast.filter(ImageFilter.GaussianBlur(max(.45, .58 * texels_per_metre))), dtype=np.float32) / 255
    ambient = np.asarray(contact.filter(ImageFilter.GaussianBlur(2.15 * texels_per_metre)), dtype=np.float32) / 255
    visibility = (1.0 - .56 * direct) * (1.0 - .20 * ambient)
    return _png(Image.fromarray(np.rint(255 * visibility).astype(np.uint8))), bounds


def roof_lightmap(batches, bounds, resolution=2048):
    """Project rooftop plant onto its own deck, never onto its top or the next building."""
    xmin, zmin, xmax, zmax = bounds
    scale = (resolution - 1) / np.array((xmax-xmin, zmax-zmin))
    origin = np.array((xmin, zmin))
    image = Image.new('L', (resolution, resolution))
    planes = {}
    by_owner = {}
    for (owner, key), triangles in batches.items():
        by_owner.setdefault(owner, {})[key] = triangles
    for owner, parts in by_owner.items():
        if 'roofunit' not in parts:
            continue
        for key in ROOFS.intersection(parts):
            faces = parts[key]
            area2 = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])[:, 1]
            flat = (area2 > .001) & (np.ptp(faces[:,:,1], axis=1) < .01)
            if not flat.any():
                continue
            levels, idx = np.unique(faces[flat,0,1], return_inverse=True)
            deck = levels[np.bincount(idx, weights=area2[flat]).argmax()]
            deck_xz = faces[flat & (abs(faces[:,0,1] - deck) <= .55)][:,:,(0,2)]
            points = (deck_xz.reshape(-1, 2) - origin) * scale
            lo = np.maximum(0, np.floor(points.min(axis=0)).astype(int)-2)
            hi = np.minimum(resolution, np.ceil(points.max(axis=0)).astype(int)+3)
            size = tuple(map(int, hi-lo))
            if min(size) < 1:
                continue
            local_origin = origin + lo / scale
            footprint, cast = Image.new('L', size), Image.new('L', size)
            _draw_tris(ImageDraw.Draw(footprint), deck_xz, local_origin, scale)
            pen = ImageDraw.Draw(cast)
            for tris in parts.values():
                heights = tris[:,:,1] - deck
                raised = tris[(heights.min(axis=1) >= -.55) & (heights.max(axis=1) > .6)]
                if len(raised):
                    proj = raised[:,:,(0,2)] - (raised[:,:,1:2] - deck) * (SUN[[0,2]] / SUN[1])
                    _draw_tris(pen, proj, local_origin, scale)
            if cast.getbbox():
                shadow = ImageChops.multiply(footprint, cast.filter(ImageFilter.GaussianBlur(.68)))
                region = tuple(map(int, (*lo, *hi)))
                image.paste(ImageChops.lighter(image.crop(region), shadow), tuple(map(int, lo)))
                planes[owner, key] = deck
    return _png(image.point(lambda v: round(255 - .54*v))), planes


def _pack_channel(seq):
    # Radiance scanline packets: literals up to 128 bytes, runs up to 127.
    data, n = bytearray(), len(seq)
    pos = 0
    while pos < n:
        end = pos + 1
        while end < min(pos + 127, n) and seq[end] == seq[pos]:
            end += 1
        if end - pos >= 4:
            data.extend((128 + end - pos, seq[pos]))
        else:
            end = min(end, pos + 128)
            while end < min(pos + 128, n) and not (end + 3 < n and seq[end] == seq[end+1] == seq[end+2] == seq[end+3]):
                end += 1
            data.append(end - pos)
            data.extend(seq[pos:end])
        pos = end
    return data


def write_environment(path, width=768, height=384):
    # Lat-long world-space convention of Three.js equirectUv: +X at u=.5,
    # +Z at .75; rows in the file progress from the zenith to the nadir.
    lon = ((np.arange(width) + .5) / width - .5) * (2 * np.pi)
    lat = (.5 - (np.arange(height) + .5) / height) * np.pi
    y = np.sin(lat)[:, None]
    cosine = np.cos(lat)[:, None] * (SUN[0] * np.cos(lon) + SUN[2] * np.sin(lon)) + SUN[1] * y
    alt = np.maximum(y, 0)[:, :, None] ** .55
    horizon, zenith = np.array((.82,.91,1.00)), np.array((.24,.47,.86))
    sky = horizon + (zenith - horizon) * alt
    bounce = np.array((.20,.24,.21)) + (horizon - (.20,.24,.21)) * np.exp(np.minimum(0,y)[:, :, None] * 9)
    # A resolved solar lobe survives the renderer's mobile PMREM filtering.
    # Energy remains concentrated at one angle instead of a studio ring light.
    sun = 182.0 * np.exp((cosine - 1) / .0022) + 2.1 * np.exp((cosine - 1) / .034)
    radiance = np.where(y[:, :, None] >= 0, sky, bounce) + sun[:, :, None] * np.array((1.0,.875,.69))
    mantissa, exponent = np.frexp(radiance.max(axis=2))
    rgbe = np.empty((height, width, 4), dtype=np.uint8)
    rgbe[:, :, :3] = np.clip(np.ldexp(radiance, 8 - exponent[:, :, None]), 0, 255).astype(np.uint8)
    rgbe[:, :, 3] = np.where(mantissa > 0, exponent + 128, 0)
    with Path(path).open('wb') as dest:
        dest.write(f'#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y {height} +X {width}\n'.encode('ascii'))
        for row in rgbe:
            dest.write(bytes((2, 2, width >> 8, width & 255)))
            for channel in row.T:
                dest.write(_pack_channel(channel.tobytes()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    write_environment(parser.parse_args().output)
