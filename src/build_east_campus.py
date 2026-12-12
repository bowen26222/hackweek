"""Bake a local OSM API XML extract (.osm or .osm.gz) into one self-contained GLB."""
import argparse
import gzip
import json
from pathlib import Path
import struct
from contextlib import nullcontext
from itertools import groupby
from collections import Counter
import unicodedata

import numpy as np

from east_campus_geometry import build
from campus_daylight import ground_lightmap, roof_lightmap, RECEIVER_MATERIALS, ROOFS
from campus_materials import material as procedural_material, metric_uv


from campus_terrain import Terrain, SURFACE_MATERIALS
from export_campus_location_terrain import export as export_location_grid
from campus_site import BBOX, attach_views
CREDIT = ('© OpenStreetMap contributors · ODbL · https://www.openstreetmap.org/copyright; '
          'Overture Maps Foundation (buildings, ODbL); Qian Shi et al., East Asian Buildings '
          '(CC BY 4.0) · https://doi.org/10.5281/zenodo.8174931; '
          'Mapzen · global GMTED2010 and SRTM terrain data courtesy of the U.S. Geological Survey; '
          'Contains modified Copernicus Sentinel data 2026; street and POI checks: 百度地图')
GROUND_UP_NORMAL = 0.55


# sRGB cartographic ink, independent of solar exposure and roof textures.
ATLAS_COLORS = {'teaching': '#146aff', 'dining': '#ff851b', 'shop': '#00a94f',
                'dorm': '#ffffff', 'named': '#000000', 'gate': '#858b93'}


def export(batches, info, terrain, target, features):
    nodes, meshes, mats, views, accessors = [], [], [], [], []
    images, textures = [], []
    binary = bytearray()
    material_ids, node_ids, texture_ids = {}, {}, {}
    material_templates = {}
    samplers = [
        {'name': 'seamless-metre-repeat', 'magFilter': 9729, 'minFilter': 9987,
         'wrapS': 10497, 'wrapT': 10497},
        {'name': 'ground-lightmap-clamp', 'magFilter': 9729, 'minFilter': 9987,
         'wrapS': 33071, 'wrapT': 33071},
    ]

    # The baker must see every original triangle, including non-receivers and
    # elevated casters.  Only the exported receiver assignment is split below.
    lightmap_png, lightmap_bounds = ground_lightmap(batches, terrain)
    xmin, zmin, xmax, zmax = map(float, lightmap_bounds)
    if xmax <= xmin or zmax <= zmin:
        raise ValueError('Ground lightmap bounds must have positive area')
    roof_png, roof_heights = roof_lightmap(batches, lightmap_bounds)

    def add_texture(png, label, clamp=False):
        cache_key = (label, clamp)
        if cache_key in texture_ids:
            return texture_ids[cache_key]
        binary.extend(b'\0' * (-len(binary) % 4))
        views.append({'buffer': 0, 'byteOffset': len(binary), 'byteLength': len(png)})
        binary.extend(png)
        images.append({'name': label, 'mimeType': 'image/png', 'bufferView': len(views) - 1})
        textures.append({'name': label, 'sampler': int(clamp), 'source': len(images) - 1})
        texture_ids[cache_key] = len(textures) - 1
        return texture_ids[cache_key]

    def accessor(data, component_type, shape, target_type, with_bounds=False):
        binary.extend(b'\0' * (-len(binary) % 4))
        data = np.ascontiguousarray(data)
        view = {'buffer': 0, 'byteOffset': len(binary), 'byteLength': data.nbytes,
                'target': target_type}
        binary.extend(memoryview(data).cast('B'))
        entry = {'bufferView': len(views), 'componentType': component_type,
                 'count': len(data), 'type': shape}
        if with_bounds:
            entry.update(min=data.min(axis=0).tolist(), max=data.max(axis=0).tolist())
        views.append(view)
        accessors.append(entry)
        return len(accessors) - 1

    def material_id(key, ground_occlusion):
        cache_key = (key, ground_occlusion)
        if cache_key in material_ids:
            return material_ids[cache_key]
        if key not in material_templates:
            if key.startswith('outline-'):
                color = ATLAS_COLORS[key.removeprefix('outline-')]
                srgb = np.array([int(color[i:i+2], 16) / 255 for i in (1, 3, 5)])
                linear = np.where(srgb <= .04045, srgb / 12.92, ((srgb + .055) / 1.055) ** 2.4)
                material_templates[key] = {
                    'name': key, 'extensions': {'KHR_materials_unlit': {}},
                    'pbrMetallicRoughness': {'baseColorFactor': [*linear.tolist(), 1.0], 'metallicFactor': 0.0},
                    'extras': {'sourceMaterial': key, 'previewSRGB': color}}
            else:
                material_templates[key] = procedural_material(key, add_texture)
        entry = dict(material_templates[key])
        if ground_occlusion:
            lightmap_texture = (add_texture(roof_png, 'campus/roof-lightmap', clamp=True) if key in ROOFS
                                else add_texture(lightmap_png, 'campus/ground-lightmap', clamp=True))
            entry['name'] = key
            entry['occlusionTexture'] = {'index': lightmap_texture, 'texCoord': 1, 'strength': 1.0}
            entry['extras'] = dict(entry['extras'], lightReceiver='roof' if key in ROOFS else 'ground')
            if (key, False) in material_ids:
                mats[material_ids[(key, False)]]['name'] = f'{key}/unshadowed'
        elif (key, True) in material_ids:
            entry['name'] = f'{key}/unshadowed'
        material_ids[cache_key] = len(mats)
        mats.append(entry)
        return material_ids[cache_key]

    # Merge the general campus by material while retaining independently
    # addressable landmark meshes and all of their scene/node metadata.
    source_to_landmark = {}
    for landmark, metadata in info.get('landmarks', {}).items():
        osm_id = metadata.get('osm_id')
        if osm_id is not None:
            source_to_landmark[f"{metadata.get('osm_type', 'way')}/{osm_id}"] = landmark
        if metadata.get('mesh_owner'):
            source_to_landmark[metadata['mesh_owner']] = landmark

    def node_id(landmark):
        cache_key = landmark or ''
        if cache_key in node_ids:
            return node_ids[cache_key]
        name = f'landmark/{landmark}' if landmark else 'campus/merged-by-material'
        extras = dict(info['landmarks'][landmark], landmark=landmark) if landmark else {'mergePolicy': 'material'}
        node_ids[cache_key] = len(nodes)
        nodes.append({'name': name, 'mesh': len(meshes), 'extras': extras})
        meshes.append({'name': name, 'primitives': []})
        return node_ids[cache_key]

    # Values are lists of (positions, unit normals).  The boolean separates
    # eligible upward ground faces from vertical/downward/elevated surfaces,
    # because glTF occlusionTexture is a material-level setting.
    groups = {}
    feature_bounds, directory = {}, {}
    for (name, key), faces in batches.items():
        xyz = np.asarray(faces, dtype='<f4').reshape(-1, 3, 3)
        if not len(xyz):
            continue
        if not np.isfinite(xyz).all():
            raise ValueError(f'Nonfinite vertex in {name}/{key}')
        n = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
        size = np.linalg.norm(n, axis=1)
        keep = size > 1e-6
        if not keep.all():
            xyz, n, size = xyz[keep], n[keep], size[keep]
        if not len(xyz):
            continue
        n /= size[:, None]
        feature = features.get(name)
        feature_id = feature['id'] if feature else ''
        if feature:
            directory.setdefault(feature_id, dict(feature))
            vertices = xyz.reshape(-1, 3)
            low, high = vertices.min(axis=0), vertices.max(axis=0)
            if feature_id in feature_bounds:
                prior_lo, prior_hi = feature_bounds[feature_id]
                low, high = np.minimum(low, prior_lo), np.maximum(high, prior_hi)
            feature_bounds[feature_id] = low, high
        source_name = name.split(' ', 1)[0]
        if name.startswith('bridge/'):
            source_name = '/'.join(name.split('/', 2)[:2])
        landmark = source_to_landmark.get(source_name)
        y = xyz[:, :, 1].mean(axis=1)
        roof_level = roof_heights.get((name, key))
        if roof_level is not None:
            receives = np.abs(y - roof_level) <= .55
        elif key in RECEIVER_MATERIALS and not name.startswith('bridge/'):
            receives = np.abs(y - terrain.height(xyz[:, :, 0].mean(axis=1), xyz[:, :, 2].mean(axis=1))) < .55
        else:
            receives = np.zeros(len(y), dtype=bool)
        receives &= n[:, 1] >= GROUND_UP_NORMAL
        for ground_occlusion, mask in ((False, ~receives), (True, receives)):
            if not np.any(mask):
                continue
            group_key = (landmark, key, ground_occlusion)
            groups.setdefault(group_key, []).append((feature_id, xyz[mask], n[mask]))

    # A single material remains sufficient for all black outlines. The Web
    # viewer can address one swatch per building when a personal class is added.
    outline_ids = sorted(fid for fid, f in directory.items() if f['category'] == 'named')
    swatches = {fid: (i + .5) / len(outline_ids) for i, fid in enumerate(outline_ids)}
    info['atlasOutlineIds'] = outline_ids
    triangles = 0
    for (landmark, key, ground_occlusion), chunks in groups.items():
        # Vertices are shared within an object, never across pick boundaries. The
        # resulting compact ranges retain true triangle picking without a draw call per POI.
        textured = not key.startswith('outline-')
        components = 10 if ground_occlusion else (8 if textured else 6)
        vertices_by_id, index_arrays, runs = [], [], []
        vertex_count = 0
        for fid, items in groupby(sorted(chunks, key=lambda c: c[0]), key=lambda c: c[0]):
            parts = list(items)
            xyz = np.concatenate([p[1] for p in parts]) if len(parts) > 1 else parts[0][1]
            n = np.concatenate([p[2] for p in parts]) if len(parts) > 1 else parts[0][2]
            points = np.empty((len(xyz), 3, components), dtype='<f4')
            points[:, :, :3] = xyz
            if ground_occlusion and key in SURFACE_MATERIALS:
                points[:, :, 3:6] = terrain.normals(xyz[:, :, 0], xyz[:, :, 2])
            else:
                points[:, :, 3:6] = n[:, None, :]
            if textured:
                points[:, :, 6:8] = metric_uv(xyz, n, key)
            if ground_occlusion:
                points[:, :, 8] = (xyz[:, :, 0] - xmin) / (xmax - xmin)
                points[:, :, 9] = (xyz[:, :, 2] - zmin) / (zmax - zmin)
            unique, inv = np.unique(points.reshape(-1, components), axis=0, return_inverse=True)
            index_arrays.append(inv.reshape(-1) + vertex_count)
            vertices_by_id.append(unique)
            vertex_count += len(unique)
            runs.append([vertex_count, fid or None])
        unique = np.concatenate(vertices_by_id) if len(vertices_by_id) > 1 else vertices_by_id[0]
        use16 = vertex_count < 65536
        indices = (np.concatenate(index_arrays) if len(index_arrays) > 1 else index_arrays[0]).astype('<u2' if use16 else '<u4')
        # Normals and positions stay FLOAT (spec requires FLOAT normals, and
        # integer positions would need per-node decode transforms).
        attributes = {
            'POSITION': accessor(unique[:, :3], 5126, 'VEC3', 34962, True),
            'NORMAL': accessor(unique[:, 3:6], 5126, 'VEC3', 34962),
        }
        if textured:
            attributes['TEXCOORD_0'] = accessor(unique[:, 6:8], 5126, 'VEC2', 34962)
        elif key == 'outline-named':
            uv = np.empty((vertex_count, 2), dtype='<u2')
            start = 0
            for end, fid in runs:
                uv[start:end] = (round(swatches[fid] * 65535), 32768)
                start = end
            attributes['TEXCOORD_0'] = accessor(uv, 5123, 'VEC2', 34962)
            accessors[attributes['TEXCOORD_0']]['normalized'] = True
        if ground_occlusion:
            attributes['TEXCOORD_1'] = accessor(
                np.clip(np.rint(np.clip(unique[:, 8:10], 0, 1) * 65535), 0, 65535).astype('<u2'),
                5123, 'VEC2', 34962)
        if 'TEXCOORD_1' in attributes:
            accessors[attributes['TEXCOORD_1']]['normalized'] = True
        idx = accessor(indices, 5123 if use16 else 5125, 'SCALAR', 34963)
        owner = node_id(landmark)
        extras = {'sourceMaterial': key, 'groundOcclusion': ground_occlusion and key not in ROOFS}
        if runs[-1][1] is not None:
            extras['atlasRuns'] = runs
        meshes[owner]['primitives'].append({
            'attributes': attributes, 'indices': idx, 'material': material_id(key, ground_occlusion),
            'mode': 4, 'extras': extras})
        triangles += len(indices) // 3

    for fid, (lo, hi) in feature_bounds.items():
        center = (lo + hi) / 2
        if court := directory[fid].pop('courtXZ', None):
            x, z = court
            center = [x, terrain.height(x, z) + .65, z]
            directory[fid]['courseAnchor'] = [round(float(v), 2) for v in center]
        directory[fid].setdefault('center', [round(float(v), 2) for v in center])
        directory[fid]['focusDistance'] = round(max(60, min(650, np.linalg.norm(hi - lo) * 2.2)))
    info.update(atlasFeatures=directory, atlasColors=ATLAS_COLORS)
    # Both the timetable and the standalone viewer use these same GLB cameras.
    tours = {}
    def view(key, label, target, yaw, pitch, radius):
        tours[key] = dict(label=label, center=target, orbit=f'{yaw}deg {pitch}deg {radius}m')
    view('southWater', '醉晚路水岸', [-1355, round(terrain.height(-1340., 749.)+3., 2), 747], -7, 58, 325)
    for feature in directory.values():
        if feature['name'] == '韵苑网球场':
            view('yunyuanTennis', feature['name'], feature['center'], -9, 34, feature['focusDistance'])
    for key, label, x, z, height, yaw, pitch, distance in (
        ('baisheng', '东区百盛园', 61, 449, 5, -15, 44, 112),
        ('song', '喻见菘邻里', -2294, 50, 7, 18, 54, 152),
        ('southDistrict', '珞喻路沿线', -1530, 827, 14, -24, 59, 1080),
        ('plaza', '世界城广场', -2464, 951, 12, 155, 48, 475),
        ('reservoir', '喻家湖', -115, -880, 10, 46, 55, 1680),
        ('northSlope', '喻家山北麓', -1310, -930, 13, 173, 59, 1680),
    ):
        view(key, label, [x, round(terrain.height(x, z) + height, 2), z], yaw, pitch, distance)
    for key, fid, label, yaw, pitch, distance in (
        ('pool', 'way/1007360991', '游泳馆', 62, 66, 176),
        ('arena', 'way/1023153563', '光谷体育馆', -64, 63, 225),
        ('gate4', 'node/1179089188', '南四门', -6, 74, 55),
        ('southGate', 'gate/south-main', '南大门', -5, 77, 55),
        ('eastGate', 'node/4721466155', '东大门', -8, 78, 48),
        ('lakeGate', 'node/9333584349', '湖溪门', -14, 75, 48),
    ):
        feature = directory[fid]
        if key == 'southGate':
            x, z = feature['entryXZ']
            feature['center'] = [round(x, 2), round(terrain.height(x, z) + 1.8, 2), round(z + 2., 2)]
        if feature['category'] == 'gate':
            feature['focusDistance'] = distance
        view(key, label, feature['center'], yaw, pitch, distance)
    info['atlasTours'] = tours
    info['stats']['atlas_counts'] = dict(Counter(row['category'] for row in directory.values()))

    info.update({'attribution': CREDIT, 'sourceBoundsWGS84': BBOX,
                 'sourceUrl': 'https://api.openstreetmap.org/api/0.6/map?bbox=' + ','.join(map(str, BBOX)),
                 'lengthUnit': 'metre', 'axes': '+X east, +Y up, -Z north',
                 'sourceSnapshot': 'hust-campus-source.osm.gz'})
    info['stats'].update(triangles=triangles, draw_calls=sum(len(mesh['primitives']) for mesh in meshes),
                         material_variants=len(mats), embedded_images=len(images), shadowed_roof_planes=len(roof_heights))
    doc = {'asset': {'version': '2.0', 'generator': 'HUST Campus · OSM + elevation terrain',
                     'copyright': CREDIT + ' · ' + info['terrain']['attribution']},
           'scene': 0, 'scenes': [{'name': '华中科技大学 · 主校区东西区', 'nodes': list(range(len(nodes))), 'extras': info}],
           'extensionsUsed': ['KHR_materials_unlit'],
           'nodes': nodes, 'meshes': meshes, 'materials': mats, 'buffers': [{'byteLength': len(binary)}],
           'bufferViews': views, 'accessors': accessors, 'samplers': samplers,
           'textures': textures, 'images': images}
    js = json.dumps(doc, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    js += b' ' * (-len(js) % 4)
    binary.extend(b'\0' * (-len(binary) % 4))
    with target.open('wb') as f:
        f.write(struct.pack('<4sII', b'glTF', 2, 28 + len(js) + len(binary)))
        f.write(struct.pack('<I4s', len(js), b'JSON'))
        f.write(js)
        f.write(struct.pack('<I4s', len(binary), b'BIN\0'))
        f.write(binary)
    return info['stats']


def append_teaching_places(places, info):
    """Use the same official building and alias IDs for schedule matching and picking."""
    timetable = json.loads((Path(__file__).resolve().parents[1] / 'product/hust-course-venues.json').read_text(encoding='utf-8'))
    venues = {v['featureId']: v for v in timetable['venues'].values()}
    features = info['atlasFeatures']
    missing = [fid for fid in venues if fid not in features or features[fid]['category'] != 'teaching']
    if missing:
        raise ValueError(f"Official teaching venues missing from rendered campus: {missing}")
    by_place = {p['id']: p for p in places}
    canonical = lambda s: ''.join(unicodedata.normalize('NFKC', s).lower().split())
    # If two structures share a label, keep both clickable but never place a
    # reminder on an arbitrary one from a bare name.
    sites = {fid: f for fid, f in features.items() if f['category'] in ('named', 'teaching')}
    used = Counter(canonical(f['name']) for f in sites.values())
    for fid, f in sites.items():
        if used[canonical(f['name'])] > 1:
            continue
        venue = venues.get(fid)
        place_id = venue['placeId'] if venue else 'building-' + fid.replace('/', '-')
        if place_id not in by_place:
            p = {'id': place_id, 'name': f['name'], 'anchor': f['center'],
                 'focusDistance': f['focusDistance'], 'aliases': []}
            places.append(p)
            by_place[place_id] = p
        p = by_place[place_id]
        if 'courseAnchor' in f:
            p['anchor'] = f['courseAnchor']
        aliases = list(f.get('aliases', ()))
        if venue:
            aliases.extend([venue['name'], *venue['aliases']])
        seen = {canonical(s) for s in [p['name'], *p['aliases']]}
        for alias in aliases:
            key = canonical(alias)
            if key not in seen and not used[key]:
                p['aliases'].append(alias)
                seen.add(key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--dem', type=Path, help='offline elevation crop (default: next to OSM source)')
    parser.add_argument('--catalog', type=Path, help='write placed landmarks into the web event catalog')
    parser.add_argument('--location-grid', type=Path, help='write the fitted land mesh grid for live positions')
    args = parser.parse_args()
    terrain = Terrain.load(args.dem or args.source.with_name('hust-campus-dem.npz'))
    with gzip.open(args.source, 'rb') if args.source.suffix == '.gz' else nullcontext(args.source) as xml:
        batches, info, features = build(xml, terrain)
    places = attach_views(info['landmarks'])
    stats = export(batches, info, terrain, args.output, features)
    if args.catalog:
        append_teaching_places(places, info)
        catalog = json.loads(args.catalog.read_text(encoding='utf-8'))
        catalog['places'] = places
        args.catalog.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if args.location_grid:
        export_location_grid(terrain, args.location_grid)
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == '__main__':
    main()
