#!/usr/bin/env python3
"""Render the HUST campus GLB as a deterministic architectural plate."""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import struct
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from campus_daylight import SUN as SUN_DIRECTION


OUTPUT_WIDTH = 2400
OUTPUT_HEIGHT = 1800
SUPERSAMPLE = 1.5
SKY_COLOR = np.array((0.80, 0.88, 1.00), dtype=np.float32)
SUN_COLOR = np.array((1.00, 0.93, 0.82), dtype=np.float32)


@dataclass
class Texture:
    pixels: np.ndarray  # (row, column, linear RGB), glTF's top-left UV origin
    wrap_s: int
    wrap_t: int


@dataclass
class Model:
    triangles: np.ndarray  # (triangle, vertex, xyz), metres
    colors: np.ndarray  # linear RGB baseColorFactor per triangle
    info: dict
    uvs: np.ndarray | None = None  # (triangle, vertex, uv)
    texture_indices: np.ndarray | None = None  # glTF-independent texture index per triangle
    textures: tuple[Texture, ...] = ()


@dataclass
class Projection:
    right: np.ndarray
    up: np.ndarray
    view: np.ndarray
    scale: float
    center_u: float
    center_v: float
    center_x: float
    center_y: float
    supersample: float

    def project(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        points = np.asarray(points)
        u = points @ self.right
        v = points @ self.up
        depth = points @ self.view
        x = self.center_x + (u - self.center_u) * self.scale
        y = self.center_y - (v - self.center_v) * self.scale
        pixels = np.stack((x, y), axis=-1) * self.supersample
        return pixels, depth

    def project_output(self, points: np.ndarray) -> np.ndarray:
        pixels, _ = self.project(points)
        return pixels / self.supersample


def _accessor(gltf: dict, binary: bytes, index: int) -> np.ndarray:
    accessor = gltf["accessors"][index]
    if "sparse" in accessor:
        raise ValueError("Sparse glTF accessors are not supported")
    view = gltf["bufferViews"][accessor["bufferView"]]
    if view.get("buffer", 0) != 0:
        raise ValueError("The GLB contains an unsupported external buffer")
    component_type = accessor["componentType"]
    dtypes = {
        5120: np.dtype("<i1"),
        5121: np.dtype("<u1"),
        5122: np.dtype("<i2"),
        5123: np.dtype("<u2"),
        5125: np.dtype("<u4"),
        5126: np.dtype("<f4"),
    }
    if component_type not in dtypes:
        raise ValueError(f"Unsupported glTF component type: {component_type}")
    dtype = dtypes[component_type]
    components = {
        "SCALAR": 1,
        "VEC2": 2,
        "VEC3": 3,
        "VEC4": 4,
        "MAT4": 16,
    }[accessor["type"]]
    offset = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    count = accessor["count"]
    stride = view.get("byteStride", dtype.itemsize * components)
    shape = (count,) if components == 1 else (count, components)
    strides = (stride,) if components == 1 else (stride, dtype.itemsize)
    return np.ndarray(
        shape=shape,
        dtype=dtype,
        buffer=binary,
        offset=offset,
        strides=strides,
    )


def _srgb_to_linear(colors: np.ndarray) -> np.ndarray:
    return np.where(
        colors <= 0.04045,
        colors / 12.92,
        np.power((colors + 0.055) / 1.055, 2.4),
    )


def _load_texture(gltf: dict, binary: bytes, index: int) -> Texture:
    texture = gltf.get("textures", [])[index]
    image = gltf.get("images", [])[texture["source"]]
    if "bufferView" not in image:
        raise ValueError("Base color textures must be embedded in the GLB")
    view = gltf["bufferViews"][image["bufferView"]]
    if view.get("buffer", 0) != 0:
        raise ValueError("The GLB contains an unsupported external buffer")
    start = view.get("byteOffset", 0)
    encoded = binary[start : start + view["byteLength"]]
    with Image.open(io.BytesIO(encoded)) as source:
        srgb = np.asarray(source.convert("RGB"), dtype=np.float32) / 255.0
    sampler = gltf.get("samplers", [])[texture["sampler"]] if "sampler" in texture else {}
    wrap_s = sampler.get("wrapS", 10497)
    wrap_t = sampler.get("wrapT", 10497)
    if wrap_s not in (33071, 33648, 10497) or wrap_t not in (33071, 33648, 10497):
        raise ValueError("Unsupported base color texture wrapping mode")
    return Texture(
        pixels=_srgb_to_linear(srgb).astype(np.float32, copy=False),
        wrap_s=wrap_s,
        wrap_t=wrap_t,
    )


def _node_matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.asarray(node["matrix"], dtype=np.float64).reshape(4, 4).T
    translation = np.asarray(node.get("translation", (0, 0, 0)), dtype=np.float64)
    scale = np.asarray(node.get("scale", (1, 1, 1)), dtype=np.float64)
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    rotation = np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ],
        dtype=np.float64,
    )
    matrix = np.eye(4, dtype=np.float64)
    matrix[:3, :3] = rotation * scale[None, :]
    matrix[:3, 3] = translation
    return matrix


def load_glb(path: Path) -> Model:
    data = path.read_bytes()
    if len(data) < 20:
        raise ValueError("Not a valid GLB file")
    magic, version, declared_length = struct.unpack_from("<4sII", data)
    if magic != b"glTF" or version != 2 or declared_length != len(data):
        raise ValueError("Expected a complete glTF 2.0 binary file")
    gltf = None
    binary = None
    offset = 12
    while offset < len(data):
        chunk_length, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        chunk = data[offset : offset + chunk_length]
        offset += chunk_length
        if chunk_type == 0x4E4F534A:
            gltf = json.loads(chunk.decode("utf-8").rstrip(" \t\r\n\0"))
        elif chunk_type == 0x004E4942:
            binary = chunk
    if gltf is None or binary is None:
        raise ValueError("GLB must contain JSON and binary chunks")

    scene_index = gltf.get("scene", 0)
    scenes = gltf.get("scenes", [])
    scene = scenes[scene_index] if scenes else {"nodes": list(range(len(gltf.get("nodes", []))))}
    triangle_chunks: list[np.ndarray] = []
    color_chunks: list[np.ndarray] = []
    uv_chunks: list[np.ndarray | None] = []
    texture_id_chunks: list[int] = []
    textures: list[Texture] = []
    texture_cache: dict[int, int] = {}
    nodes = gltf.get("nodes", [])
    meshes = gltf.get("meshes", [])
    materials = gltf.get("materials", [])
    stack = [(index, np.eye(4)) for index in scene.get("nodes", [])]

    while stack:
        node_index, parent_matrix = stack.pop()
        node = nodes[node_index]
        world_matrix = parent_matrix @ _node_matrix(node)
        for child in node.get("children", []):
            stack.append((child, world_matrix))
        if "mesh" not in node:
            continue
        mesh = meshes[node["mesh"]]
        linear = world_matrix[:3, :3].astype(np.float32)
        translation = world_matrix[:3, 3].astype(np.float32)
        for primitive in mesh.get("primitives", []):
            if primitive.get("mode", 4) != 4:
                raise ValueError("Only triangle primitives can be rendered")
            positions = _accessor(gltf, binary, primitive["attributes"]["POSITION"])
            if "indices" in primitive:
                indices = _accessor(gltf, binary, primitive["indices"]).astype(np.int64, copy=False)
            else:
                indices = np.arange(len(positions), dtype=np.int64)
            if len(indices) % 3:
                raise ValueError("A triangle index count is not divisible by three")
            indices = indices.reshape(-1, 3)
            transformed = positions @ linear.T + translation
            triangles = np.asarray(transformed[indices], dtype=np.float32)
            material_index = primitive.get("material")
            if material_index is None:
                pbr = {}
                base_color = (0.8, 0.8, 0.8)
            else:
                material = materials[material_index]
                pbr = material.get("pbrMetallicRoughness", {})
                base_color = pbr.get("baseColorFactor", (1.0, 1.0, 1.0, 1.0))[:3]
            texture_info = pbr.get("baseColorTexture")
            texture_id = -1
            primitive_uvs = None
            if texture_info is not None:
                source_index = texture_info["index"]
                if source_index not in texture_cache:
                    texture_cache[source_index] = len(textures)
                    textures.append(_load_texture(gltf, binary, source_index))
                texture_id = texture_cache[source_index]
                transform = texture_info.get("extensions", {}).get("KHR_texture_transform", {})
                texcoord_set = transform.get("texCoord", texture_info.get("texCoord", 0))
                attribute = f"TEXCOORD_{texcoord_set}"
                if attribute not in primitive["attributes"]:
                    raise ValueError(f"Textured primitive is missing {attribute}")
                accessor_index = primitive["attributes"][attribute]
                accessor = gltf["accessors"][accessor_index]
                raw_uvs = _accessor(gltf, binary, accessor_index)
                if raw_uvs.dtype.kind in "uib":
                    if not accessor.get("normalized", False):
                        raise ValueError("Integer texture coordinates must be normalized")
                    uvs = raw_uvs.astype(np.float32) / float(np.iinfo(raw_uvs.dtype).max)
                    if raw_uvs.dtype.kind == "i":
                        np.maximum(uvs, -1.0, out=uvs)
                else:
                    uvs = np.asarray(raw_uvs, dtype=np.float32)
                if transform:
                    offset = np.asarray(transform.get("offset", (0.0, 0.0)), dtype=np.float32)
                    scale = np.asarray(transform.get("scale", (1.0, 1.0)), dtype=np.float32)
                    angle = float(transform.get("rotation", 0.0))
                    cosine, sine = math.cos(angle), math.sin(angle)
                    scaled = uvs * scale
                    uvs = np.stack(
                        (
                            cosine * scaled[:, 0] - sine * scaled[:, 1] + offset[0],
                            sine * scaled[:, 0] + cosine * scaled[:, 1] + offset[1],
                        ),
                        axis=-1,
                    )
                primitive_uvs = np.asarray(uvs[indices], dtype=np.float32)
            triangle_chunks.append(triangles)
            color_chunks.append(
                np.repeat(np.asarray(base_color, dtype=np.float32)[None, :], len(triangles), axis=0)
            )
            uv_chunks.append(primitive_uvs)
            texture_id_chunks.append(texture_id)

    if not triangle_chunks:
        raise ValueError("The GLB scene contains no triangle geometry")
    triangles = np.concatenate(triangle_chunks, axis=0)
    colors = np.concatenate(color_chunks, axis=0)
    uvs = None
    texture_indices = None
    if textures:
        uvs = np.zeros((len(triangles), 3, 2), dtype=np.float32)
        texture_indices = np.full(len(triangles), -1, dtype=np.int32)
        start = 0
        for triangle_chunk, uv_chunk, texture_id in zip(triangle_chunks, uv_chunks, texture_id_chunks):
            end = start + len(triangle_chunk)
            if uv_chunk is not None:
                uvs[start:end] = uv_chunk
                texture_indices[start:end] = texture_id
            start = end
    edge1 = triangles[:, 1] - triangles[:, 0]
    edge2 = triangles[:, 2] - triangles[:, 0]
    lengths = np.linalg.norm(np.cross(edge1, edge2), axis=1)
    keep = lengths > 1e-7
    triangles = triangles[keep]
    colors = colors[keep]
    if uvs is not None:
        uvs = uvs[keep]
        texture_indices = texture_indices[keep]

    extras = scene.get("extras", {})
    if isinstance(extras.get("info"), dict):
        info = extras["info"]
    elif "landmarks" in extras:
        info = extras
    else:
        root_extras = gltf.get("extras", {})
        info = root_extras.get("info", root_extras)
    return Model(
        triangles=triangles,
        colors=np.clip(colors, 0, 1),
        info=info,
        uvs=uvs,
        texture_indices=texture_indices,
        textures=tuple(textures),
    )


def _basis(view: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    view = np.asarray(view, dtype=np.float64)
    view /= np.linalg.norm(view)
    world_up = np.array((0.0, 1.0, 0.0))
    right = np.cross(world_up, view)
    right /= np.linalg.norm(right)
    up = np.cross(view, right)
    up /= np.linalg.norm(up)
    return right, up, view


def fit_projection(triangles: np.ndarray, width: int, height: int) -> Projection:
    right, up, view = _basis((1.1, 1.15, 1.35))
    vertices = triangles.reshape(-1, 3)
    u = vertices @ right
    v = vertices @ up
    min_u, max_u = float(u.min()), float(u.max())
    min_v, max_v = float(v.min()), float(v.max())
    left, right_edge = width * 0.095, width * 0.905
    top, bottom = height * 0.150, height * 0.880
    scale = min(
        (right_edge - left) / max(max_u - min_u, 1e-6),
        (bottom - top) / max(max_v - min_v, 1e-6),
    )
    return Projection(
        right=right,
        up=up,
        view=view,
        scale=scale,
        center_u=(min_u + max_u) * 0.5,
        center_v=(min_v + max_v) * 0.5,
        center_x=(left + right_edge) * 0.5,
        center_y=(top + bottom) * 0.5,
        supersample=SUPERSAMPLE,
    )


def _triangle_barycentric(
    points: np.ndarray, xs: np.ndarray, ys: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    x0, y0 = points[0]
    x1, y1 = points[1]
    x2, y2 = points[2]
    denominator = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
    if abs(denominator) < 1e-9:
        empty = np.zeros((len(ys), len(xs)), dtype=bool)
        zero = np.zeros((len(ys), len(xs)), dtype=np.float32)
        return zero, zero, zero, empty
    x = xs[None, :]
    y = ys[:, None]
    w0 = ((y1 - y2) * (x - x2) + (x2 - x1) * (y - y2)) / denominator
    w1 = ((y2 - y0) * (x - x2) + (x0 - x2) * (y - y2)) / denominator
    w2 = 1.0 - w0 - w1
    inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
    return w0, w1, w2, inside


def build_shadow_map(triangles: np.ndarray, resolution: int = 1536):
    right, up, light = _basis(SUN_DIRECTION.copy())
    caster = np.max(triangles[:, :, 1], axis=1) > 0.20
    if not np.any(caster):
        return None
    all_u = triangles @ right
    all_v = triangles @ up
    min_u, max_u = float(all_u.min()), float(all_u.max())
    min_v, max_v = float(all_v.min()), float(all_v.max())
    scale = min(
        (resolution - 10) / max(max_u - min_u, 1e-6),
        (resolution - 10) / max(max_v - min_v, 1e-6),
    )
    center_u, center_v = (min_u + max_u) * 0.5, (min_v + max_v) * 0.5

    def light_project(points: np.ndarray):
        u = points @ right
        v = points @ up
        depth = points @ light
        x = resolution * 0.5 + (u - center_u) * scale
        y = resolution * 0.5 - (v - center_v) * scale
        return np.stack((x, y), axis=-1).astype(np.float32), depth.astype(np.float32)

    pixels, depths = light_project(triangles[caster])
    caster_triangles = triangles[caster]
    shadow_map = np.full((resolution, resolution), -np.inf, dtype=np.float32)
    for index in range(len(caster_triangles)):
        points = pixels[index]
        xmin = max(0, int(math.floor(float(points[:, 0].min()))))
        xmax = min(resolution, int(math.ceil(float(points[:, 0].max()))))
        ymin = max(0, int(math.floor(float(points[:, 1].min()))))
        ymax = min(resolution, int(math.ceil(float(points[:, 1].max()))))
        if xmin >= xmax or ymin >= ymax:
            continue
        xs = np.arange(xmin, xmax, dtype=np.float32) + 0.5
        ys = np.arange(ymin, ymax, dtype=np.float32) + 0.5
        w0, w1, w2, inside = _triangle_barycentric(points, xs, ys)
        if not np.any(inside):
            continue
        depth = w0 * depths[index, 0] + w1 * depths[index, 1] + w2 * depths[index, 2]
        target = shadow_map[ymin:ymax, xmin:xmax]
        update = inside & (depth > target)
        target[update] = depth[update]

    receiver_pixels, receiver_depths = light_project(triangles)
    return shadow_map, receiver_pixels, receiver_depths, 0.30 + 1.25 / scale


def _wrap_texels(coordinates: np.ndarray, size: int, mode: int) -> np.ndarray:
    if mode == 10497:  # REPEAT
        return np.mod(coordinates, size)
    if mode == 33648:  # MIRRORED_REPEAT
        period = 2 * size
        wrapped = np.mod(coordinates, period)
        return np.where(wrapped >= size, period - 1 - wrapped, wrapped)
    return np.clip(coordinates, 0, size - 1)  # CLAMP_TO_EDGE


def _sample_texture(texture: Texture, uvs: np.ndarray) -> np.ndarray:
    height, width = texture.pixels.shape[:2]
    x = uvs[:, 0] * width - 0.5
    y = uvs[:, 1] * height - 0.5
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    fraction_x = (x - x0)[:, None]
    fraction_y = (y - y0)[:, None]
    x1 = _wrap_texels(x0 + 1, width, texture.wrap_s)
    y1 = _wrap_texels(y0 + 1, height, texture.wrap_t)
    x0 = _wrap_texels(x0, width, texture.wrap_s)
    y0 = _wrap_texels(y0, height, texture.wrap_t)
    top_left = texture.pixels[y0, x0]
    top = top_left + (texture.pixels[y0, x1] - top_left) * fraction_x
    bottom_left = texture.pixels[y1, x0]
    bottom = bottom_left + (texture.pixels[y1, x1] - bottom_left) * fraction_x
    return top + (bottom - top) * fraction_y


def render_geometry(model: Model, projection: Projection, width: int, height: int):
    triangles = model.triangles
    pixels, depths = projection.project(triangles)
    pixels = pixels.astype(np.float32)
    depths = depths.astype(np.float32)
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    light = SUN_DIRECTION.astype(np.float32)
    diffuse = np.maximum(normals @ light, 0.0)
    ambient = 0.48 + 0.08 * np.maximum(normals[:, 1], 0.0)
    direct = 0.55 * diffuse
    shadow = build_shadow_map(triangles)
    shadow_map = shadow[0] if shadow is not None else None

    depth_buffer = np.full((height, width), -np.inf, dtype=np.float32)
    color_buffer = np.zeros((height, width, 3), dtype=np.float32)
    area = (
        (pixels[:, 1, 0] - pixels[:, 0, 0]) * (pixels[:, 2, 1] - pixels[:, 0, 1])
        - (pixels[:, 1, 1] - pixels[:, 0, 1]) * (pixels[:, 2, 0] - pixels[:, 0, 0])
    )
    pcf_offsets = ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1))

    for index in range(len(triangles)):
        if area[index] >= -1e-7:  # CCW fronts become clockwise in pixel coordinates
            continue
        points = pixels[index]
        xmin = max(0, int(math.floor(float(points[:, 0].min()))))
        xmax = min(width, int(math.ceil(float(points[:, 0].max()))))
        ymin = max(0, int(math.floor(float(points[:, 1].min()))))
        ymax = min(height, int(math.ceil(float(points[:, 1].max()))))
        if xmin >= xmax or ymin >= ymax:
            continue
        xs = np.arange(xmin, xmax, dtype=np.float32) + 0.5
        ys = np.arange(ymin, ymax, dtype=np.float32) + 0.5
        w0, w1, w2, inside = _triangle_barycentric(points, xs, ys)
        if not np.any(inside):
            continue
        depth = w0 * depths[index, 0] + w1 * depths[index, 1] + w2 * depths[index, 2]
        depth_target = depth_buffer[ymin:ymax, xmin:xmax]
        update = inside & (depth > depth_target)
        if not np.any(update):
            continue

        base_color = model.colors[index]
        if model.texture_indices is not None and model.texture_indices[index] >= 0:
            texture_id = model.texture_indices[index]
            uv = (
                w0[update, None] * model.uvs[index, 0]
                + w1[update, None] * model.uvs[index, 1]
                + w2[update, None] * model.uvs[index, 2]
            )
            base_color = base_color * _sample_texture(model.textures[texture_id], uv)

        if shadow_map is not None and direct[index] > 0.0:
            _, light_pixels, light_depths, bias = shadow
            light_x = (
                w0[update] * light_pixels[index, 0, 0]
                + w1[update] * light_pixels[index, 1, 0]
                + w2[update] * light_pixels[index, 2, 0]
            )
            light_y = (
                w0[update] * light_pixels[index, 0, 1]
                + w1[update] * light_pixels[index, 1, 1]
                + w2[update] * light_pixels[index, 2, 1]
            )
            receiver_depth = (
                w0[update] * light_depths[index, 0]
                + w1[update] * light_depths[index, 1]
                + w2[update] * light_depths[index, 2]
            )
            base_x = np.floor(light_x).astype(np.int32)
            base_y = np.floor(light_y).astype(np.int32)
            occluded = np.zeros(len(receiver_depth), dtype=np.float32)
            map_height, map_width = shadow_map.shape
            for dx, dy in pcf_offsets:
                sample_x = base_x + dx
                sample_y = base_y + dy
                valid = (sample_x >= 0) & (sample_x < map_width) & (sample_y >= 0) & (sample_y < map_height)
                if np.any(valid):
                    vx = sample_x[valid]
                    vy = sample_y[valid]
                    hits = shadow_map[vy, vx] > receiver_depth[valid] + bias
                    occluded[valid] += hits.astype(np.float32)
            visibility_per_pixel = 1.0 - 0.72 * (occluded / len(pcf_offsets))
            illumination = (
                ambient[index] * SKY_COLOR
                + direct[index] * visibility_per_pixel[:, None] * SUN_COLOR
            )
        else:
            illumination = ambient[index] * SKY_COLOR + direct[index] * SUN_COLOR
        shades = base_color * illumination

        color_target = color_buffer[ymin:ymax, xmin:xmax]
        depth_target[update] = depth[update]
        color_target[update] = shades

    return color_buffer, depth_buffer


def apply_contact_occlusion(colors: np.ndarray, depths: np.ndarray) -> None:
    valid = np.isfinite(depths)
    safe_depth = np.where(valid, depths, 0.0)
    occlusion = np.zeros(depths.shape, dtype=np.float32)
    directions = ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1))
    for radius, weight in ((3, 0.65), (8, 0.35)):
        for dx, dy in directions:
            shifted_depth = np.roll(safe_depth, (dy * radius, dx * radius), axis=(0, 1))
            shifted_valid = np.roll(valid, (dy * radius, dx * radius), axis=(0, 1))
            both_valid = valid & shifted_valid
            difference = np.where(both_valid, shifted_depth - safe_depth, 0.0)
            occlusion += (weight / len(directions)) * np.clip((difference - 0.12) / 20.0, 0.0, 1.0)
    colors *= (1.0 - 0.30 * np.clip(occlusion, 0.0, 1.0))[..., None]


def linear_to_srgb(colors: np.ndarray) -> np.ndarray:
    colors = np.clip(colors, 0.0, 1.0)
    return np.where(
        colors <= 0.0031308,
        colors * 12.92,
        1.055 * np.power(colors, 1.0 / 2.4) - 0.055,
    )


def composite_studio(colors: np.ndarray, depths: np.ndarray, width: int, height: int) -> tuple[Image.Image, np.ndarray]:
    alpha = np.isfinite(depths).astype(np.float32)
    small_alpha = np.clip(cv2.resize(alpha, (width, height), interpolation=cv2.INTER_AREA), 0.0, 1.0)
    small_colors = cv2.resize(colors * alpha[..., None], (width, height), interpolation=cv2.INTER_AREA)
    small_colors /= np.maximum(small_alpha[..., None], 1e-6)
    model_rgb = linear_to_srgb(small_colors)

    x = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    tone = np.clip(0.10 + 0.62 * y + 0.075 * (x * x + (y - 0.40) ** 2), 0.0, 1.0)
    top = np.array((238, 243, 247), dtype=np.float32) / 255.0
    bottom = np.array((199, 210, 220), dtype=np.float32) / 255.0
    background = top[None, None, :] * (1.0 - tone[..., None]) + bottom[None, None, :] * tone[..., None]

    shadow = cv2.GaussianBlur(small_alpha, (0, 0), sigmaX=width / 130.0, sigmaY=width / 130.0)
    offset_x, offset_y = int(width * 0.006), int(height * 0.012)
    shifted = np.zeros_like(shadow)
    shifted[offset_y:, offset_x:] = shadow[:-offset_y, :-offset_x]
    shadow_strength = 0.17 * shifted * (1.0 - small_alpha)
    background *= 1.0 - shadow_strength[..., None]
    result = model_rgb * small_alpha[..., None] + background * (1.0 - small_alpha[..., None])
    image = Image.fromarray(np.clip(result * 255.0 + 0.5, 0, 255).astype(np.uint8), "RGB")
    return image, small_alpha


def cjk_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    font_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = []
    if bold:
        candidates.extend(("msyhbd.ttc", "simhei.ttf", "Dengb.ttf"))
    candidates.extend(("msyh.ttc", "simhei.ttf", "simsun.ttc", "Deng.ttf", "msjh.ttc"))
    for name in candidates:
        path = font_dir / name
        if path.is_file():
            return ImageFont.truetype(str(path), size=size)
    for pattern in ("*NotoSansCJK*", "*SourceHanSans*", "*msyh*"):
        matches = sorted(font_dir.glob(pattern))
        if matches:
            return ImageFont.truetype(str(matches[0]), size=size)
    raise RuntimeError(f"No local CJK font found in {font_dir}")


def _intersection_area(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> int:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _box_anchor(box: tuple[int, int, int, int], target: np.ndarray) -> tuple[tuple[float, float], tuple[float, float]]:
    x, y, w, h = box
    tx, ty = float(target[0]), float(target[1])
    if tx < x:
        start = (x, min(max(ty, y + 12), y + h - 12))
        elbow = (start[0] - 24, start[1])
    elif tx > x + w:
        start = (x + w, min(max(ty, y + 12), y + h - 12))
        elbow = (start[0] + 24, start[1])
    elif ty < y:
        start = (min(max(tx, x + 12), x + w - 12), y)
        elbow = (start[0], start[1] - 24)
    else:
        start = (min(max(tx, x + 12), x + w - 12), y + h)
        elbow = (start[0], start[1] + 24)
    return start, elbow


def annotate(image: Image.Image, alpha: np.ndarray, model: Model, projection: Projection) -> Image.Image:
    width, height = image.size
    draw = ImageDraw.Draw(image)
    title_font = cjk_font(52, bold=True)
    subtitle_font = cjk_font(20)
    label_font = cjk_font(28, bold=True)
    attribution_font = cjk_font(18)

    draw.rounded_rectangle((88, 60, 94, 121), radius=3, fill=(86, 123, 145))
    draw.text((116, 53), "华中科技大学 · 主校区", font=title_font, fill=(39, 52, 65), anchor="lt")
    draw.text(
        (118, 122),
        "Life in Hust  /  活在华科大 · 主校区地形",
        font=subtitle_font,
        fill=(100, 114, 126),
        anchor="lt",
    )
    draw.text(
        (width - 92, height - 38),
        "© OpenStreetMap contributors  /  Copernicus GLO-30",
        font=attribution_font,
        fill=(100, 111, 120),
        anchor="rb",
    )

    landmarks = model.info.get("landmarks", {})
    pending = []
    for landmark in landmarks.values():
        center = np.asarray(landmark["center"], dtype=np.float64)
        target = projection.project_output(center[None, :])[0]
        text = landmark["name"]
        bounds = draw.textbbox((0, 0), text, font=label_font)
        text_width, text_height = bounds[2] - bounds[0], bounds[3] - bounds[1]
        pending.append(
            {
                "target": target,
                "text": text,
                "text_bounds": bounds,
                "width": text_width + 34,
                "height": text_height + 24,
            }
        )
    pending.sort(key=lambda item: (float(item["target"][1]), float(item["target"][0])))

    placed = []
    used_boxes: list[tuple[int, int, int, int]] = []
    for item in pending:
        target = item["target"]
        tx, ty = float(target[0]), float(target[1])
        w, h = item["width"], item["height"]
        raw_candidates = [
            (tx + 38, ty - h - 28),
            (tx - w - 38, ty - h - 28),
            (tx + 38, ty + 30),
            (tx - w - 38, ty + 30),
            (tx - w / 2, ty - h - 55),
            (tx - w / 2, ty + 48),
            (tx - w / 2, 190),
            (tx - w / 2, height - h - 92),
        ]
        for dy in (-130, 0, 130):
            raw_candidates.append((58, ty - h / 2 + dy))
            raw_candidates.append((width - w - 58, ty - h / 2 + dy))

        best = None
        seen = set()
        for raw_x, raw_y in raw_candidates:
            x, y = int(round(raw_x)), int(round(raw_y))
            if (x, y) in seen:
                continue
            seen.add((x, y))
            if x < 42 or y < 184 or x + w > width - 42 or y + h > height - 82:
                continue
            crop = alpha[y : y + h, x : x + w]
            overlap = float(np.mean(crop > 0.12)) if crop.size else 1.0
            rectangle = (x, y, x + w, y + h)
            collision = sum(_intersection_area(rectangle, other) for other in used_boxes) / float(w * h)
            start, _ = _box_anchor((x, y, w, h), target)
            leader_length = math.hypot(start[0] - tx, start[1] - ty)
            score = overlap * 16000.0 + collision * 30000.0 + leader_length * 0.30
            if best is None or score < best[0]:
                best = (score, (x, y, w, h))
        if best is None:
            box = (58, min(max(int(ty - h / 2), 184), height - h - 82), w, h)
        else:
            box = best[1]
        item["box"] = box
        placed.append(item)
        used_boxes.append((box[0], box[1], box[0] + box[2], box[1] + box[3]))

    for item in placed:
        box = item["box"]
        target = item["target"]
        start, elbow = _box_anchor(box, target)
        draw.line((start, elbow, (float(target[0]), float(target[1]))), fill=(105, 123, 136), width=2)
        x, y = float(target[0]), float(target[1])
        draw.ellipse((x - 6, y - 6, x + 6, y + 6), fill=(232, 239, 243), outline=(79, 104, 121), width=2)
        draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=(76, 120, 146))

    for item in placed:
        x, y, w, h = item["box"]
        draw.rounded_rectangle((x, y, x + w, y + h), radius=9, fill=(241, 244, 247), outline=(178, 192, 203), width=1)
        draw.rounded_rectangle((x, y + 11, x + 4, y + h - 11), radius=2, fill=(93, 127, 148))
        bounds = item["text_bounds"]
        draw.text(
            (x + 17 - bounds[0], y + 12 - bounds[1]),
            item["text"],
            font=label_font,
            fill=(47, 61, 73),
        )
    return image


def render(input_path: Path, output_path: Path) -> None:
    model = load_glb(input_path)
    projection = fit_projection(model.triangles, OUTPUT_WIDTH, OUTPUT_HEIGHT)
    render_width = int(round(OUTPUT_WIDTH * SUPERSAMPLE))
    render_height = int(round(OUTPUT_HEIGHT * SUPERSAMPLE))
    colors, depths = render_geometry(model, projection, render_width, render_height)
    apply_contact_occlusion(colors, depths)
    image, alpha = composite_studio(colors, depths, OUTPUT_WIDTH, OUTPUT_HEIGHT)
    image = annotate(image, alpha, model, projection)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path, format="PNG", optimize=True, dpi=(180, 180))
    print(f"Rendered {len(model.triangles):,} triangles to {output_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="input campus GLB")
    parser.add_argument("output", type=Path, help="output preview PNG")
    args = parser.parse_args()
    try:
        render(args.input, args.output)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        parser.exit(1, f"render_east_campus: {error}\n")


if __name__ == "__main__":
    main()
