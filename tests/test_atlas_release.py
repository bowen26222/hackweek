"""Acceptance checks on the shipped GLB, including shared-wall/edge picking."""
import json
from pathlib import Path
import struct
import unittest

import numpy as np


class CampusMapPicking(unittest.TestCase):
    def test_course_anchors_and_unknown_buildings_in_released_model(self):
        root = Path(__file__).resolve().parents[1]
        with (root / 'product/hust-campus.glb').open('rb') as stream:
            stream.seek(12)
            size, _ = struct.unpack('<II', stream.read(8))
            doc = json.loads(stream.read(size))
        features = doc['scenes'][doc['scene']]['extras']['atlasFeatures']
        data = json.loads((root / 'product/hust-course-venues.json').read_text(encoding='utf-8'))
        catalog = json.loads((root / 'client/src/static/data/catalog.json').read_text(encoding='utf-8'))
        places = {p['id']: p for p in catalog['places']}
        courses = {venue['featureId'] for venue in data['venues'].values()}
        courses.update(row['featureId'] for row in data['offerings'] if row.get('featureId'))
        public = json.loads((root / 'release/hust-bingyan-courses.json').read_text(encoding='utf-8'))
        courses.update(m['venueId'] for c in public['courses'] for section in c['classes']
                       for m in section['meetings'] if m.get('venueId'))
        for fid in courses:
            self.assertEqual(features[fid]['category'], 'teaching', features[fid]['name'])
        for venue in data['venues'].values():
            building = features[venue['featureId']]
            self.assertEqual(building['category'], 'teaching')
            self.assertEqual(building['courseAnchor'], places[venue['placeId']]['anchor'])
            self.assertTrue(any('hust.edu.cn/' in s['url'] for s in building['sources']))
        self.assertEqual(features['way/104635265']['name'], '校史馆')
        self.assertEqual(features['way/104635265']['category'], 'named')
        self.assertEqual(doc['scenes'][doc['scene']]['extras']['atlasColors']['named'], '#000000')
        for filename in ('hust-east-academics.json', 'hust-west-academics.json'):
            registry = json.loads((root / 'product' / filename).read_text(encoding='utf-8'))
            for fid, (name, _, _, _) in registry['buildings'].items():
                with self.subTest(name=name):
                    self.assertIn(fid, features)
                    if fid not in courses:
                        self.assertEqual(features[fid]['category'], 'named')
                    self.assertTrue(any('hust.edu.cn/' in s['url'] for s in features[fid]['sources']))
        scene = doc['scenes'][doc['scene']]['extras']
        sites = set(features) | {f"{p.get('osm_type')}/{p.get('osm_id')}" for p in scene['landmarks'].values()}
        self.assertTrue(set(data['sportsVenues']) <= sites)
        for course in data['offerings']:
            if course.get('featureId'):
                self.assertIn(course['featureId'], sites, course['title'])
        for unknown in ['way/1338987944', 'way/110403138', 'way/282652897', 'way/690884959']:
            self.assertNotIn(unknown, features)  # neighbour's museum, generic A block and foreign teaching halls

    def test_district_shoreline_and_tenants_in_the_shipped_mesh(self):
        root = Path(__file__).resolve().parents[1]
        with (root / 'product/hust-campus.glb').open('rb') as stream:
            stream.seek(12)
            size, _ = struct.unpack('<II', stream.read(8))
            doc = json.loads(stream.read(size))
        info = doc['scenes'][doc['scene']]['extras']
        # The northern closure lies outside the model. Missing it used to
        # remove the entire Yujia lake, not just the portion over the edge.
        lake = next(w for w in info['terrain']['water_bodies']
                    if w['bounds'][0] < 0 < w['bounds'][2] and w['bounds'][1] < -1490)
        self.assertGreater(lake['area_m2'], 430_000)
        self.assertLess(lake['area_m2'], 530_000)
        self.assertLess(lake['level_m_egm2008'], 35)
        sites = info['atlasFeatures']
        for key, host, level in [
            ('tenant/song-coffee', 'way/105246714', 2),
            ('tenant/song-chagee', 'way/105246714', 1),
            ('tenant/song-beef', 'way/105246714', 4),
            ('tenant/zisong-today', 'way/110401145', 1),
            ('tenant/yuyuan-coffee', 'way/104126970', 1),
            ('tenant/baisheng-coffee', 'way/1228820964', 1),
            ('tenant/plaza-longge', 'way/674170501', -1),
            ('node/7554097977', 'way/674170501', 5),
        ]:
            with self.subTest(key=key):
                self.assertEqual((sites[key]['hostId'], sites[key]['floor']), (host, level))
        self.assertGreater(sites['tenant/song-beef']['center'][1] - sites['tenant/song-chagee']['center'][1], 8)
        self.assertNotIn('node/11395851429', sites)
        self.assertNotIn('way/104126970', sites)  # the shop is public; the home is not

    def test_visible_strokes_and_picked_objects_agree_for_every_triangle(self):
        path = Path(__file__).resolve().parents[1] / 'product/hust-campus.glb'
        with path.open('rb') as stream:
            self.assertEqual(stream.read(4), b'glTF')
            stream.seek(12)
            size, kind = struct.unpack('<II', stream.read(8))
            self.assertEqual(kind, 0x4e4f534a)
            doc = json.loads(stream.read(size))
            stream.seek(8, 1)
            binary_start = stream.tell()
            info = doc['scenes'][doc['scene']]['extras']
            directory = info['atlasFeatures']
            painted = set()
            swatches = info['atlasOutlineIds']
            self.assertEqual(set(swatches), {fid for fid, f in directory.items() if f['category'] == 'named'})
            for mesh in doc['meshes']:
                for prim in mesh['primitives']:
                    extras = prim['extras']; mat = doc['materials'][prim['material']]['name']
                    runs = extras.get('atlasRuns')
                    if not runs:
                        self.assertFalse(mat.startswith('outline-'), mat)
                        continue
                    ends = np.array([r[0] for r in runs])
                    self.assertTrue(np.all(np.diff(ends, prepend=0) > 0))
                    self.assertEqual(ends[-1], doc['accessors'][prim['attributes']['POSITION']]['count'])
                    ix = doc['accessors'][prim['indices']]; view = doc['bufferViews'][ix['bufferView']]
                    stream.seek(binary_start + view.get('byteOffset', 0) + ix.get('byteOffset', 0))
                    indices = np.fromfile(stream, dtype={5123:'<u2', 5125:'<u4'}[ix['componentType']], count=ix['count']).reshape(-1,3)
                    group = np.searchsorted(ends, indices, side='right')
                    self.assertTrue((group == group[:, :1]).all(), f'A triangle straddles objects in {mat}')
                    self.assertLess(group.max(), len(runs))
                    if mat == 'outline-named':
                        uv = doc['accessors'][prim['attributes']['TEXCOORD_0']]
                        self.assertTrue(uv['normalized'])
                        view = doc['bufferViews'][uv['bufferView']]
                        stream.seek(binary_start + view.get('byteOffset', 0) + uv.get('byteOffset', 0))
                        coords = np.fromfile(stream, dtype='<u2', count=uv['count'] * 2).reshape(-1, 2)
                        slots = np.floor(coords[:, 0] / 65535 * len(swatches)).astype(int)
                        for start, (end, fid) in zip(np.r_[0, ends[:-1]], runs):
                            self.assertTrue((slots[start:end] == swatches.index(fid)).all(), fid)
                    for _, fid in runs:
                        if fid is not None:
                            self.assertIn(fid, directory)
                        if mat.startswith('outline-'):
                            color = mat.removeprefix('outline-')
                            self.assertEqual(directory[fid]['category'], color, directory[fid]['name'])
                            painted.add(fid)
            self.assertSetEqual(set(directory), painted, 'Some selectable objects have no outline on the model')
            self.assertEqual(info['atlasColors']['teaching'], '#146aff')
            self.assertFalse(any('secondaryCategory' in f for f in directory.values()))
            self.assertEqual({f['category'] for f in directory.values()}, {'teaching','dining','shop','dorm','named','gate'})
