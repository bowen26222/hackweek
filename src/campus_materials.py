"""Deterministic, seamless, metre-scaled materials for the campus GLB.

All images are generated locally with NumPy and Pillow.  Base-colour images are
sRGB; normal and metallic/roughness images are linear data, as required by
glTF.  Texture repeats are expressed in metres so separate triangle batches
share a continuous surface pattern.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class MaterialSpec:
    color: str
    pattern: str
    repeat: tuple[float, float]
    roughness: float
    metallic: float = 0.0
    normal: float = 0.5
    accent: str | None = None


# repeat is (horizontal metres, vertical/depth metres) for one complete tile.
# Facades use a 13 m repeat: four 3.25 m storeys, matching the geometry module.
MATERIAL_SPECS = {
    "ground": MaterialSpec("#b7b4a4", "granite", (6.4, 6.4), 0.91, normal=0.22),
    "earth": MaterialSpec("#a49b82", "soil", (5.0, 5.0), 0.97, normal=0.65),
    "greenspace": MaterialSpec("#709653", "lawn", (10.0, 10.0), 0.96, normal=0.23),
    "forest": MaterialSpec("#52754f", "foliage", (5.0, 5.0), 0.96, normal=0.55),
    "water": MaterialSpec("#256873", "water", (11.0, 11.0), 0.30, 0.03, 0.49, "#74b9a6"),
    "wateredge": MaterialSpec("#a8beb1", "stone", (2.0, 2.0), 0.80, normal=0.50),
    "road": MaterialSpec("#737874", "asphalt", (5.0, 5.0), 0.91, normal=0.62),
    "path": MaterialSpec("#d9cba9", "stone", (3.0, 3.0), 0.87, normal=0.48),
    "court": MaterialSpec("#b8785e", "sport", (5.0, 5.0), 0.83, normal=0.52),
    "track": MaterialSpec("#a95343", "sport", (4.0, 4.0), 0.89, normal=0.58),
    "lane": MaterialSpec("#eee4ce", "paint", (1.0, 1.0), 0.73, normal=0.20),
    "field": MaterialSpec("#4e8055", "grass", (8.0, 8.0), 0.93, normal=0.40),
    "wall": MaterialSpec("#d8cdb6", "facade", (12.0, 13.0), 0.79, 0.28, 0.42, "#47788f"),
    "roof": MaterialSpec("#9d9e96", "membrane", (4.8, 5.0), 0.82, normal=0.25),
    "clayroof": MaterialSpec("#a06f59", "roof", (3.0, 3.0), 0.85, normal=0.35),
    "glass": MaterialSpec("#3f7892", "glass", (12.0, 13.0), 0.20, 0.55, 0.20),
    "detail": MaterialSpec("#dfd5bd", "stone", (2.0, 2.0), 0.76, normal=0.38),
    "tree": MaterialSpec("#426c4c", "foliage", (2.0, 2.0), 0.95, normal=0.58),
    "treelight": MaterialSpec("#638653", "foliage", (2.0, 2.0), 0.95, normal=0.58),
    "trunk": MaterialSpec("#75604b", "bark", (1.5, 3.0), 0.94, normal=0.72),
    "djwall": MaterialSpec("#c58b69", "facade", (12.0, 13.0), 0.77, 0.28, 0.46, "#416f87"),
    "djroof": MaterialSpec("#af8170", "membrane", (4.8, 5.0), 0.83, normal=0.26),
    "diningwall": MaterialSpec("#d0a96f", "facade", (12.0, 13.0), 0.79, 0.28, 0.44, "#4b7b8d"),
    "diningroof": MaterialSpec("#a87540", "roof", (4.0, 4.0), 0.82, normal=0.68),
    "metal": MaterialSpec("#78909a", "metal", (3.0, 3.0), 0.38, 0.72, 0.35),
    "roofunit": MaterialSpec("#929b98", "metal", (2.0, 2.0), 0.55, 0.45, 0.38),
    "arena-shell": MaterialSpec("#d9e2e4", "metal", (3.5, 7.), .52, .20, .15),
    "pool-pvc": MaterialSpec("#f2f4f0", "membrane", (6., 9.), .68, .02, .12),
    "gate-granite": MaterialSpec("#863128", "paint", (1.5, 1.5), .46, .09, .08),
    "gate-gold": MaterialSpec("#ffdf70", "paint", (1., 1.), .38, .18, .04),
    "gate-red": MaterialSpec("#cc2015", "paint", (1., 1.), .48, .02, .04),
    "marquee": MaterialSpec("#c6a46d", "metal", (4.0, 1.2), 0.46, 0.30, 0.28),
    "asphaltmark": MaterialSpec("#e8e2cd", "paint", (1.0, 1.0), 0.77, normal=0.24),
    "plinth": MaterialSpec("#233854", "enamel", (3.0, 2.2), 0.47, 0.28, normal=0.16),
    "signblue": MaterialSpec("#245a78", "enamel", (2.0, 1.0), 0.36, 0.25, 0.18),
}


def spec_for(key: str) -> MaterialSpec:
    try:
        return MATERIAL_SPECS[key]
    except KeyError as exc:
        raise KeyError(f"No procedural campus material registered for {key!r}") from exc


def _rgb(value: str) -> np.ndarray:
    return np.array([int(value[i : i + 2], 16) / 255.0 for i in (1, 3, 5)], dtype=np.float64)


@lru_cache(maxsize=256)
def _noise_grid(cells: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).random((cells, cells))


def _noise(u: np.ndarray, v: np.ndarray, cells: int, seed: int) -> np.ndarray:
    """Smooth periodic value noise; opposite tile edges have identical data."""
    grid = _noise_grid(cells, seed)
    x, y = u * cells, v * cells
    ix, iy = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = x - ix, y - iy
    fx = fx * fx * (3.0 - 2.0 * fx)
    fy = fy * fy * (3.0 - 2.0 * fy)
    ix1, iy1 = (ix + 1) % cells, (iy + 1) % cells
    ix, iy = ix % cells, iy % cells
    a = grid[iy, ix] * (1.0 - fx) + grid[iy, ix1] * fx
    b = grid[iy1, ix] * (1.0 - fx) + grid[iy1, ix1] * fx
    return a * (1.0 - fy) + b * fy


def _cell_values(ix: np.ndarray, iy: np.ndarray, seed: int) -> np.ndarray:
    """Stable integer hash, with callers wrapping indices to the tile period."""
    n = (ix * 374761393 + iy * 668265263 + seed * 69069) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n = n ^ (n >> 16)
    return (n & 0xFFFFFF) / float(0xFFFFFF)


def _pattern(
    spec: MaterialSpec,
    u: np.ndarray,
    v: np.ndarray,
    seed: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return sRGB colour, relief height, roughness and metallic multipliers."""
    base = _rgb(spec.color)
    broad = _noise(u, v, 4, seed + 1)
    middle = _noise(u, v, 13, seed + 2)
    fine = _noise(u, v, 41, seed + 3)
    micro = _noise(u, v, 97, seed + 4)
    colour = np.empty((*u.shape, 3), dtype=np.float64)
    rough = 0.91 + 0.09 * fine
    metal = np.ones_like(u)

    if spec.pattern == "granite":
        # Alternating bands of combed granite, staggered joints and aggregate.
        y = v * 16
        row = np.floor(y).astype(np.int64)
        x = u * 8 + (row % 2) * .5
        col = np.floor(x).astype(np.int64)
        tone = _cell_values(col % 8, row % 16, seed + 12)
        edge = np.minimum(2 * np.abs((x + .5) % 1 - .5), np.abs((y + .5) % 1 - .5))
        grout = np.clip((.031 - edge) * 45, 0., 1.)
        flecks = _noise(u, v, 219, seed + 27)
        variation = (.93 + .14 * tone + .20 * (flecks - .5) + .075 * (fine - .5)
                     - .10 * (row % 8 == 0) - .35 * grout)
        colour[:] = base * variation[..., None]
        height = .58 - .33 * grout + .065 * flecks + .02 * micro
        rough -= .12 * (1 - grout) * tone
    elif spec.pattern == "stone":
        rows, cols = 8, 4
        iy = np.floor(v * rows).astype(np.int64)
        shifted = u * cols + 0.5 * (iy & 1)
        ix = np.floor(shifted).astype(np.int64)
        fx, fy = shifted - ix, v * rows - iy
        edge = np.minimum(np.minimum(fx, 1.0 - fx), np.minimum(fy, 1.0 - fy))
        joint = 1.0 - np.clip((edge - 0.012) / 0.026, 0.0, 1.0)
        values = _cell_values(ix % cols, iy % rows, seed + 11)
        tone = 0.968 + 0.048 * values + 0.030 * (middle - 0.5) + 0.034 * (micro - 0.5)
        colour[:] = base * tone[..., None]
        grout = base * 0.78
        colour = colour * (1.0 - joint[..., None]) + grout * joint[..., None]
        height = 0.58 + 0.08 * fine - 0.34 * joint
    elif spec.pattern == "asphalt":
        grit = _noise(u, v, 233, seed + 9)
        tone = .86 + .08 * broad + .07 * (fine - .5) + .17 * (grit - .5)
        aggregate = np.clip((grit - .72) * 3.5, 0., .32)
        colour[:] = base * tone[..., None] + aggregate[..., None] * .13
        height = .48 + .06 * fine + .14 * micro + .28 * grit
    elif spec.pattern == "soil":
        tone = 0.72 + 0.35 * broad + 0.18 * (fine - 0.5)
        colour[:] = base * tone[..., None]
        pebbles = np.clip((micro - 0.77) * 4.0, 0.0, 0.35)
        colour += pebbles[..., None] * 0.16
        height = 0.42 + 0.22 * middle + 0.18 * micro
    elif spec.pattern in ("grass", "lawn"):
        mowing = np.where((np.floor(u * 4.0).astype(np.int64) & 1) == 0, 1.0, -1.0)
        blades = 0.5 + 0.5 * np.sin(2.0 * np.pi * (u * 83.0 + v * 19.0))
        stripe = 0.047 if spec.pattern == "grass" else 0.019
        tone = 0.87 + stripe * mowing + 0.12 * broad + 0.075 * (fine - 0.5)
        tone += 0.055 * (blades - 0.5)
        colour[:] = base * tone[..., None]
        colour[..., 1] += 0.025 * (micro - 0.5)
        height = 0.40 + 0.18 * fine + 0.16 * blades + 0.04 * mowing
    elif spec.pattern == "foliage":
        clumps = 0.55 * broad + 0.30 * middle + 0.15 * fine
        tone = 0.63 + 0.55 * clumps + 0.12 * (micro - 0.5)
        colour[:] = base * tone[..., None]
        colour[..., 1] += 0.035 * (middle - 0.5)
        height = 0.30 + 0.38 * clumps + 0.15 * micro
    elif spec.pattern == "water":
        wave_a = np.sin(2.0 * np.pi * (3.0 * u + v) + 0.45 * np.sin(2.0 * np.pi * 2.0 * v))
        wave_b = np.sin(2.0 * np.pi * (-4.0 * u + 5.0 * v))
        wave_c = np.sin(2.0 * np.pi * (7.0 * u + 3.0 * v))
        capillary = np.sin(2 * np.pi * (u * 13 + v * 36 + 2.5 * middle + .8 * fine))
        waves = 0.33 * wave_a + 0.23 * wave_b + 0.12 * wave_c + 0.32 * capillary
        accent = _rgb(spec.accent or "#78b6b7")
        mix = np.clip(0.24 + 0.13 * waves + 0.08 * (broad - 0.5), 0.0, 0.48)
        colour[:] = base * (1.0 - mix[..., None]) + accent * mix[..., None]
        height = 0.5 + 0.32 * waves + 0.035 * (middle - 0.5)
        rough = 0.88 + 0.12 * broad
    elif spec.pattern == "sport":
        tone = 0.80 + 0.20 * broad + 0.12 * (fine - 0.5) + 0.13 * (micro - 0.5)
        colour[:] = base * tone[..., None]
        granules = np.clip((micro - 0.70) * 2.8, 0.0, 0.28)
        colour += granules[..., None] * 0.10
        height = 0.43 + 0.20 * fine + 0.22 * micro
    elif spec.pattern in ("facade", "glass"):
        rows, cols = 4, 4
        # glTF samples PNG row zero at v=0.  Treat that row as the top of a
        # periodic facade so vertical UV=y/metres still aligns real storeys.
        vertical = 1.0 - v
        iy = np.floor(vertical * rows).astype(np.int64)
        ix = np.floor(u * cols).astype(np.int64)
        fx, fy = u * cols - ix, vertical * rows - iy
        values = _cell_values(ix % cols, iy % rows, seed + 21)
        if spec.pattern == "facade":
            tile_x = (u * 48.0) % 1.0
            tile_y = (vertical * 52.0) % 1.0
            tile_edge = np.minimum(np.minimum(tile_x, 1.0 - tile_x), np.minimum(tile_y, 1.0 - tile_y))
            tile_joint = 1.0 - np.clip(tile_edge / 0.035, 0.0, 1.0)
            wall_tone = 0.88 + 0.15 * middle + 0.055 * (fine - 0.5)
            colour[:] = base * wall_tone[..., None]
            colour *= (1.0 - 0.16 * tile_joint[..., None])
            distance = np.minimum(
                np.minimum(fx - 0.10, 0.92 - fx),
                np.minimum(fy - 0.35, 0.79 - fy),
            )
            window = np.clip(distance / 0.018, 0.0, 1.0)
            glass = _rgb(spec.accent or "#47788f")
            glass_tone = 0.67 + 0.28 * values + 0.16 * fy + 0.07 * np.sin(2.0 * np.pi * (u + v))
            glass_colour = glass * glass_tone[..., None]
            mullion = (1.0 - np.clip((np.abs(fx - 0.51) - 0.006) / 0.012, 0.0, 1.0)) * window
            transom = (1.0 - np.clip((np.abs(fy - 0.57) - 0.006) / 0.012, 0.0, 1.0)) * window
            frames = np.maximum(mullion, transom)
            glass_colour = glass_colour * (1.0 - frames[..., None]) + np.array((0.33, 0.39, 0.40)) * frames[..., None]
            colour = colour * (1.0 - window[..., None]) + glass_colour * window[..., None]
            floor_band = 1.0 - np.clip(fy / 0.055, 0.0, 1.0)
            colour = colour * (1.0 - 0.18 * floor_band[..., None])
            height = 0.62 - 0.24 * window + 0.10 * frames - 0.08 * tile_joint
            rough = rough * (1.0 - window) + np.minimum(1.0, 0.27 / spec.roughness) * window
            metal = window
        else:
            panel_edge = np.minimum(np.minimum(fx, 1.0 - fx), np.minimum(fy, 1.0 - fy))
            mullion = 1.0 - np.clip((panel_edge - 0.012) / 0.022, 0.0, 1.0)
            reflection = 0.5 + 0.5 * np.sin(2.0 * np.pi * (u + 0.5 * v))
            tone = 0.69 + 0.25 * values + 0.12 * reflection + 0.10 * fy
            colour[:] = base * tone[..., None]
            frame = np.array((0.26, 0.34, 0.36))
            colour = colour * (1.0 - mullion[..., None]) + frame * mullion[..., None]
            height = 0.58 - 0.26 * mullion
            rough = 0.86 + 0.14 * reflection
    elif spec.pattern == "membrane":
        # Waterproof strip seams on flat roofs, not repeating curved clay tiles.
        strip = (u * 4) % 1
        course = (v + .5 * (np.floor(u * 4).astype(np.int64) % 2)) % 1
        seam = np.maximum(1 - np.clip(np.minimum(strip, 1-strip) * 32, 0, 1),
                          1 - np.clip(np.minimum(course, 1-course) * 90, 0, 1))
        tone = .99 + .04 * (middle-.5) + .035 * (micro-.5) - .105 * seam
        colour[:] = base * tone[..., None]
        height = .48 + .08 * seam + .025 * fine
    elif spec.pattern == "roof":
        rows, cols = 8, 6
        iy = np.floor(v * rows).astype(np.int64)
        shifted = u * cols + 0.5 * (iy & 1)
        ix = np.floor(shifted).astype(np.int64)
        fx, fy = shifted - ix, v * rows - iy
        values = _cell_values(ix % cols, iy % rows, seed + 31)
        curve = np.maximum(0.0, np.sin(np.pi * fx)) ** 0.42
        row_joint = 1.0 - np.clip(np.minimum(fy, 1.0 - fy) / 0.055, 0.0, 1.0)
        tone = (0.76 + 0.28 * values) * (0.79 + 0.25 * curve) + 0.05 * (fine - 0.5)
        colour[:] = base * tone[..., None]
        colour *= 1.0 - 0.26 * row_joint[..., None]
        height = 0.26 + 0.48 * curve - 0.18 * row_joint + 0.025 * fine
    elif spec.pattern in ("metal", "enamel"):
        brush = 0.5 + 0.5 * np.sin(2.0 * np.pi * v * 113.0)
        seams = 1.0 - np.clip(np.minimum((u * 4.0) % 1.0, 1.0 - (u * 4.0) % 1.0) / 0.018, 0.0, 1.0)
        tone = 0.83 + 0.20 * broad + 0.055 * (brush - 0.5) + 0.04 * (fine - 0.5)
        colour[:] = base * tone[..., None]
        colour *= 1.0 - 0.18 * seams[..., None]
        height = 0.53 + 0.035 * brush - 0.22 * seams
        rough = 0.83 + 0.17 * fine
    elif spec.pattern == "bark":
        grooves = 0.5 + 0.5 * np.sin(2.0 * np.pi * (u * 13.0 + 0.24 * (broad - 0.5)))
        tone = 0.64 + 0.31 * grooves + 0.17 * (middle - 0.5) + 0.08 * (fine - 0.5)
        colour[:] = base * tone[..., None]
        height = 0.26 + 0.48 * grooves + 0.12 * fine
    elif spec.pattern == "paint":
        tone = 0.91 + 0.075 * broad + 0.045 * (fine - 0.5)
        colour[:] = base * tone[..., None]
        wear = np.clip((0.24 - micro) * 1.5, 0.0, 0.18)
        colour *= 1.0 - wear[..., None]
        height = 0.51 + 0.055 * fine + 0.025 * micro
    else:  # A registration typo must fail rather than silently changing PBR.
        raise ValueError(f"Unknown procedural pattern {spec.pattern!r}")

    return np.clip(colour, 0.0, 1.0), height, np.clip(rough, 0.0, 1.0), np.clip(metal, 0.0, 1.0)


def _png(rgb: np.ndarray) -> bytes:
    stream = BytesIO()
    Image.fromarray(np.rint(np.clip(rgb, 0.0, 1.0) * 255.0).astype(np.uint8), "RGB").save(
        stream, format="PNG", compress_level=6
    )
    return stream.getvalue()


def procedural_maps(key: str, size: int = 256) -> dict[str, bytes]:
    """Generate baseColor, normal and metallicRoughness PNG byte strings."""
    spec = spec_for(key)
    if size < 16 or size & (size - 1):
        raise ValueError("Material texture size must be a power of two of at least 16")
    axis = (np.arange(size, dtype=np.float64) + 0.5) / size
    v, u = np.meshgrid(axis, axis, indexing="ij")
    seed = int.from_bytes(sha256(key.encode("utf-8")).digest()[:4], "little")
    colour, height, rough, metal = _pattern(spec, u, v, seed)
    dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 3.5
    dy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 3.5
    normal = np.stack((-dx, -dy, np.ones_like(dx)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    orm = np.stack((np.ones_like(rough), rough, metal), axis=-1)
    return {
        "baseColor": _png(colour),
        "normal": _png(normal * 0.5 + 0.5),
        "metallicRoughness": _png(orm),
    }


def material(key: str, add_texture) -> dict:
    """Create one glTF material; add_texture(bytes, label) returns its index."""
    spec = spec_for(key)
    maps = procedural_maps(key, 512 if key in ("ground", "road", "path", "greenspace", "water", "wall") else 256)
    return {
        "name": key,
        "pbrMetallicRoughness": {
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "baseColorTexture": {"index": add_texture(maps["baseColor"], f"{key}/baseColor"), "texCoord": 0},
            "metallicFactor": spec.metallic,
            "roughnessFactor": spec.roughness,
            "metallicRoughnessTexture": {
                "index": add_texture(maps["metallicRoughness"], f"{key}/metallicRoughness"),
                "texCoord": 0,
            },
        },
        "normalTexture": {
            "index": add_texture(maps["normal"], f"{key}/normal"),
            "texCoord": 0,
            "scale": spec.normal,
        },
        "extras": {
            "sourceMaterial": key,
            "proceduralPattern": spec.pattern,
            "uvMetresPerRepeat": list(spec.repeat),
            "previewSRGB": spec.color,
        },
    }


def metric_uv(xyz: np.ndarray, normals: np.ndarray, key: str) -> np.ndarray:
    """Project triangle vertices to continuous metre-scaled TEXCOORD_0.

    Land cover uses world X/Z even on slopes: neighbouring terrain cells must
    agree on the texture coordinates of their shared edge. Walls and sloping
    roofs use a local contour axis and an up-slope axis.
    """
    repeat_u, repeat_v = spec_for(key).repeat
    uv = np.empty((*xyz.shape[:2], 2), dtype=np.float32)
    horizontal_length = np.linalg.norm(normals[:, (0, 2)], axis=1)
    horizontal = horizontal_length < 1e-6
    if key in ('ground', 'greenspace', 'forest', 'road', 'path', 'water', 'wateredge',
               'track', 'court', 'field', 'lane', 'asphaltmark'):
        horizontal |= normals[:, 1] > .45
    uv[horizontal, :, 0] = xyz[horizontal, :, 0] / repeat_u
    uv[horizontal, :, 1] = xyz[horizontal, :, 2] / repeat_v
    if np.any(~horizontal):
        n = normals[~horizontal]
        points = xyz[~horizontal]
        tangent = np.stack((-n[:, 2], np.zeros(len(n)), n[:, 0]), axis=-1)
        tangent /= np.linalg.norm(tangent, axis=-1, keepdims=True)
        upslope = np.cross(tangent, n)
        uv[~horizontal, :, 0] = np.einsum("tvc,tc->tv", points, tangent) / repeat_u
        uv[~horizontal, :, 1] = np.einsum("tvc,tc->tv", points, upslope) / repeat_v
    return uv
