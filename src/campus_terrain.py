"""DEM-backed local terrain and post-processing for campus triangle batches.

Model coordinates are metres: +X east, +Y up and -Z north.  The stored DSM
samples remain absolute EGM2008 elevations; rendered Y is relative to the
explicit base stored beside them in the offline NPZ.
"""
from __future__ import annotations

import json
from pathlib import Path
import re

import cv2
import numpy as np
import shapely
from shapely.geometry import LineString, MultiPoint, Point, Polygon
from shapely.ops import polygonize, unary_union

from campus_site import BBOX

SURFACE_MATERIALS = frozenset({
    "ground", "greenspace", "forest", "path", "road", "court", "track",
    "lane", "field", "asphaltmark", "outline-teaching",
})
WALL_MATERIALS = frozenset({"wall", "djwall", "diningwall", "glass"})
TREE_MATERIALS = frozenset({"trunk", "tree", "treelight"})
WATER_EDGE_OFFSET = 0.026
WATER_BED_CLEARANCE = 0.35
# Three model intervals per native sample. This is interpolation, not surveyed 10 m terrain.
SUBDIVISIONS = 3
SHORE_TRANSITION = 85.0


def _polygons(geometry):
    if geometry is None or geometry.is_empty:
        return
    if isinstance(geometry, Polygon):
        if geometry.area > 1e-8:
            yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from _polygons(part)


def _cross2(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _refine(values):
    # Odd scale keeps each original sample at the centre of a refined pixel.
    n = SUBDIVISIONS
    pad = n // 2
    expanded = cv2.resize(values, None, fx=n, fy=n, interpolation=cv2.INTER_CUBIC)
    return expanded[pad:-pad, pad:-pad].copy()


def _ground_surface(dsm, radar, vegetation):
    """Separate the broad wooded ridge from isolated urban roof returns."""
    # Align the two height references statistically, not as interchangeable
    # absolute datums. Neither product resolves individual curbs or stairways.
    radar = radar + np.median(dsm - radar)
    lower = np.minimum(dsm, radar)
    small = cv2.morphologyEx(lower, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    broad = cv2.morphologyEx(lower, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)))
    urban = cv2.GaussianBlur(.38 * small + .62 * broad, (0, 0), 1.55)
    # Keep wooded slopes even well outside the university boundary. Dense
    # streets and shopping districts use the conservative ground envelope.
    canopy = cv2.GaussianBlur(vegetation[::SUBDIVISIONS, ::SUBDIVISIONS], (0, 0), 1.4)
    hill = np.clip((canopy - .25) / .32, 0., 1.) * np.clip((small - 13.) / 22., 0., 1.)
    weight = cv2.GaussianBlur(hill, (0, 0), 1.1)
    ridge = cv2.GaussianBlur(.54 * dsm + .46 * radar, (0, 0), .76)
    return _refine(urban + weight * (ridge - urban))


class Terrain:
    """A source-aligned two-triangle TIN with hydrologically flattened water."""

    def __init__(self, elevation, lon, lat, x, z, base, metadata, arrays, survey):
        self.elevation = np.asarray(elevation, dtype=np.float32)
        self.lon = np.asarray(lon, dtype=np.float64)
        self.lat = np.asarray(lat, dtype=np.float64)
        self.x = np.asarray(x, dtype=np.float64)
        self.z = np.asarray(z, dtype=np.float64)
        self.base = float(base)
        self.metadata = dict(metadata)
        self.arrays = dict(arrays)
        if self.elevation.ndim != 2 or self.elevation.shape != (len(self.z), len(self.x)):
            raise ValueError("DEM elevation shape does not match its coordinates")
        if min(len(self.x), len(self.z)) < 2 or not np.isfinite(self.elevation).all():
            raise ValueError("DEM must be a finite grid with at least two samples per axis")
        if not (np.all(np.diff(self.x) > 0) and np.all(np.diff(self.z) > 0)):
            raise ValueError("Local DEM coordinates must be strictly increasing")
        self.raw_relative = self.elevation.astype(np.float64) - self.base
        self.grid_x = np.linspace(self.x[0], self.x[-1], (len(self.x) - 1) * SUBDIVISIONS + 1)
        self.grid_z = np.linspace(self.z[0], self.z[-1], (len(self.z) - 1) * SUBDIVISIONS + 1)
        self.dx, self.dz = self.grid_x[1] - self.grid_x[0], self.grid_z[1] - self.grid_z[0]
        self.shelf = np.hypot(self.dx, self.dz) + 1.0
        if not (np.array_equal(survey["lon"], self.lon) and np.array_equal(survey["lat"], self.lat)):
            raise ValueError("Survey and DEM are not co-registered")
        self.ndvi = survey["ndvi"].astype(np.float32) / 10000.
        self.ndvi[survey["landcover"] == 6] = 0.
        if self.ndvi.shape != (len(self.grid_z), len(self.grid_x)):
            raise ValueError("Sentinel registration does not match the model grid")
        self._ground = _ground_surface(self.raw_relative, survey["terrain_m"] - self.base, self.ndvi)
        self._roofs = _refine(self.raw_relative)
        self._tree = None
        self.set_water(None)

    @classmethod
    def load(cls, path):
        """Load the co-registered DSM, independent relief and land-cover crops."""
        path = Path(path)
        with np.load(path, allow_pickle=False) as data, np.load(path.with_name("hust-campus-survey.npz")) as survey:
            metadata = json.loads(str(data["metadata_json"])) if "metadata_json" in data else {}
            arrays = {key: data[key].copy() for key in data.files}
            base = float(data["base_elevation_m"])
            terrain = cls(data["elevation_m"], data["lon"], data["lat"], data["x"], data["z"],
                          base, metadata, arrays, survey)
        terrain.source_path = path
        return terrain

    def fit_district(self, roads, peaks):
        """Fair the roadbed before lake shelves, stadium pads and bridge approaches."""
        corridor = np.zeros(self._ground.shape, np.uint8)
        for road in roads:
            if road.tags.get("highway") not in {"trunk", "primary", "secondary", "tertiary", "unclassified"}:
                continue
            if road.tags.get("bridge") or road.tags.get("tunnel"):
                continue
            xy = (np.asarray(road.line.coords) - (self.grid_x[0], self.grid_z[0])) / (self.dx, self.dz)
            cv2.polylines(corridor, [np.rint(xy).astype(np.int32)], False, 1, max(1, round(road.width / self.dx)))
        distance = cv2.distanceTransform(1 - corridor, cv2.DIST_L2, 5)
        shoulder = np.exp(-.5 * (distance / 2.8)**2)
        road_mask = cv2.dilate(corridor, np.ones((3, 3), np.uint8))
        weights = cv2.GaussianBlur(road_mask.astype(np.float64), (0, 0), 4.8)
        profile = cv2.GaussianBlur(self._ground * road_mask, (0, 0), 4.8) / np.maximum(weights, 1e-8)
        self._ground += (profile - self._ground) * shoulder
        for x, z, elevation in peaks:
            # Tie the local ridge to a mapped elevation without shifting the
            # lake or the rest of the district to the summit datum.
            self.grid = self._ground
            correction = elevation - self.base - self._surface(x, z)
            d2 = (self.grid_x - x)**2 + (self.grid_z[:, None] - z)**2
            self._ground += correction * np.exp(-d2 / (2 * 115.**2))
        self.set_water(None)

    def estimated_levels(self, footprint, pitch):
        """Sample low-vegetation roof returns only inside the actual building."""
        x0, z0, x1, z1 = footprint.bounds
        cs = slice(*self.grid_x.searchsorted([x0, x1]))
        rs = slice(*self.grid_z.searchsorted([z0, z1]))
        cover = self.ndvi[rs, cs] < .42
        if not cover.any():
            return None
        cover &= shapely.contains_xy(footprint, self.grid_x[None, cs], self.grid_z[rs, None])
        if not cover.any():
            return None
        height = np.percentile((self._roofs[rs, cs] - self.grid[rs, cs])[cover], 75)
        return max(2, min(16, round(height / pitch))) if height > 0 else None

    def planted_land(self):
        """Polygonize Sentinel vegetation, keeping paved courtyards as holes."""
        green = cv2.GaussianBlur(self.ndvi, (0, 0), .72)
        mask = (green > .34).astype(np.uint8)
        rings, links = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        def coordinates(i):
            xy = rings[i][:, 0]
            return np.column_stack((self.grid_x[xy[:, 0]], self.grid_z[xy[:, 1]]))
        patches = []
        for i, (_, _, child, parent) in enumerate(links[0]):
            if parent != -1 or cv2.contourArea(rings[i]) < 2:
                continue
            holes = []
            while child != -1:
                if cv2.contourArea(rings[child]) >= 2:
                    holes.append(coordinates(child))
                child = links[0, child, 0]
            patches.append(Polygon(coordinates(i), holes).buffer(0).simplify(3.))
        return unary_union(patches)

    def _build_tin(self):
        nx, nz = len(self.grid_x), len(self.grid_z)
        ix = np.repeat(np.arange(nx - 1), nz - 1)
        iz = np.tile(np.arange(nz - 1), nx - 1)
        x0, x1 = self.grid_x[ix], self.grid_x[ix + 1]
        z0, z1 = self.grid_z[iz], self.grid_z[iz + 1]
        p00 = np.column_stack((x0, z0))
        p10 = np.column_stack((x1, z0))
        p01 = np.column_stack((x0, z1))
        p11 = np.column_stack((x1, z1))
        # Both triangles have +Y winding in world X/Y/Z.
        self._tin = np.stack((
            np.stack((p00, p11, p10), axis=1),
            np.stack((p00, p01, p11), axis=1),
        ), axis=1)
        self._tin = self._tin.reshape(-1, 3, 2)
        self._tree = shapely.STRtree(shapely.polygons(self._tin))

    def _grid_position(self, x, z):
        fx = np.clip((x - self.grid_x[0]) / self.dx, 0., len(self.grid_x) - 1)
        fz = np.clip((z - self.grid_z[0]) / self.dz, 0., len(self.grid_z) - 1)
        ix = np.minimum(fx.astype(np.int32), len(self.grid_x) - 2)
        iz = np.minimum(fz.astype(np.int32), len(self.grid_z) - 2)
        return ix, iz, fx - ix, fz - iz

    def _surface(self, x, z):
        ix, iz, u, v = self._grid_position(x, z)
        y = self.grid
        # One shared diagonal, even for a road/markings clipped independently.
        return ((1. - np.maximum(u, v)) * y[iz, ix] + np.minimum(u, v) * y[iz+1, ix+1]
                + np.maximum(u-v, 0.) * y[iz, ix+1] + np.maximum(v-u, 0.) * y[iz+1, ix])

    def normals(self, x, z):
        """Interpolate the same gradient across all pavement, lawn and shore seams."""
        ix, iz, u, v = self._grid_position(x, z)
        u, v = u[..., None], v[..., None]
        n = self._gradients
        vectors = ((1-v) * ((1-u)*n[iz, ix] + u*n[iz, ix+1])
                   + v * ((1-u)*n[iz+1, ix] + u*n[iz+1, ix+1]))
        return vectors / np.linalg.norm(vectors, axis=-1, keepdims=True)

    def height(self, x, z):
        """World Y for objects. Only the submerged bed differs from the continuous land TIN."""
        x, z = np.broadcast_arrays(np.asarray(x, dtype=np.float64), np.asarray(z, dtype=np.float64))
        y = self._surface(x, z)
        if self._bed is not None:
            y = y - shapely.contains_xy(self._bed, x, z) * WATER_BED_CLEARANCE
        return float(y) if x.ndim == 0 else y

    def set_water(self, water_union):
        """Constrain the grid itself, not individual vertices of clipped cover triangles."""
        self.grid = self._ground.copy()
        self._waters = []
        self._bed = self._water_union = None
        self._shore_distance = None
        if water_union is not None and not water_union.is_empty:
            self._water_union = water_union
            shapely.prepare(water_union)
            self._bed = water_union.buffer(-.005)
            shapely.prepare(self._bed)
            xx, zz = np.meshgrid(self.grid_x, self.grid_z)
            # Nearby pieces of one pond separated by causeways must share a datum.
            ponds = list(_polygons(water_union))
            groups = unary_union([p.buffer(self.shelf + 5., quad_segs=3) for p in ponds])
            nearest = np.full_like(self.grid, np.inf)
            influence = self.grid.copy()
            for group in _polygons(groups):
                parts = [p for p in ponds if group.covers(p.representative_point())]
                if not parts:
                    continue
                water = unary_union(parts)
                mask = shapely.contains_xy(water, xx, zz)
                samples = self._ground[mask]
                if not len(samples):
                    point = water.representative_point()
                    samples = np.array([self._surface(point.x, point.y)])
                level = float(np.percentile(samples, 35))
                for p in parts:
                    self._waters.append({"geometry": p, "level": level, "area": float(p.area),
                                         "sample_count": int(shapely.contains_xy(p, xx[::SUBDIVISIONS, ::SUBDIVISIONS],
                                                                                zz[::SUBDIVISIONS, ::SUBDIVISIONS]).sum())})
                x0, z0, x1, z1 = water.bounds
                radius = SHORE_TRANSITION
                near = ((xx >= x0-radius) & (xx <= x1+radius) & (zz >= z0-radius) & (zz <= z1+radius))
                distance = shapely.distance(shapely.points(xx[near], zz[near]), water)
                closer = distance < nearest[near]
                nearest[near] = np.minimum(nearest[near], distance)
                influence[near] = np.where(closer, level, influence[near])
            self._shore_distance = nearest
            self._water_index = shapely.STRtree([w["geometry"] for w in self._waters])
            self._water_levels = np.array([w["level"] for w in self._waters])
            # One cell diagonal of level shelf: every vertex of every shoreline
            # triangle is level. Beyond that shelf blend back over a broad bank.
            t = np.clip((nearest - self.shelf) / (SHORE_TRANSITION - self.shelf), 0., 1.)
            self.grid = influence + (self.grid - influence) * t*t*(3.-2.*t)
            # Smooth ridges between nearby basins without changing the level shelf.
            softened = cv2.GaussianBlur(self.grid, (0, 0), 1.3)
            self.grid += (softened - self.grid) * np.minimum(1., 6. * t * (1.-t))
        self._update_gradients()

    def platform_level(self, footprint):
        """Do not carry an uphill DSM return across an entire riverside hall."""
        level = self.height(*footprint.centroid.coords[0])
        if self._waters:
            water = self._waters[self._water_index.nearest(footprint)]
            # Keep a low landing at the water; allow ~4.5% rise along the dry
            # part of the approach. This is a grade estimate, not a surveyed slab.
            run = max(0., footprint.distance(water["geometry"]) - self.shelf)
            level = min(level, water["level"] + max(.65, .045 * run))
        return level

    def grade_sites(self, platforms):
        """Seat broad halls and gate forecourts on level pads, with graded approaches.

        Blend overlapping shoulders by distance. The hydrological shelf always
        wins: no platform may vertically displace the edge of a water triangle.
        """
        weighted = np.zeros_like(self.grid)
        amount = np.zeros_like(self.grid)
        strength = np.zeros_like(self.grid)
        for site, level in platforms:
            x0, z0, x1, z1 = site.bounds
            apron, blend = self.shelf + 5., 45.
            radius = apron + blend
            cols = slice(*self.grid_x.searchsorted([x0-radius, x1+radius]))
            rows = slice(*self.grid_z.searchsorted([z0-radius, z1+radius]))
            xx, zz = np.meshgrid(self.grid_x[cols], self.grid_z[rows])
            distance = shapely.distance(shapely.points(xx, zz), site)
            t = np.clip((radius - distance) / blend, 0., 1.)
            weight = t*t*(3.-2.*t)
            # The closest terrace dominates a neighbouring shoulder.
            accum = weight**6
            weighted[rows, cols] += accum * level
            amount[rows, cols] += accum
            strength[rows, cols] = np.maximum(strength[rows, cols], weight)
        if self._shore_distance is not None:
            dry = np.clip((self._shore_distance - self.shelf) / 22., 0., 1.)
            strength *= dry*dry*(3.-2.*dry)
        mask = amount > 0
        self.grid[mask] += strength[mask] * (weighted[mask] / amount[mask] - self.grid[mask])
        self._update_gradients()

    def _update_gradients(self):
        dz, dx = np.gradient(self.grid, self.dz, self.dx)
        self._gradients = np.stack((-dx, np.ones_like(dx), -dz), axis=-1)

    def _water_face_levels(self, faces):
        centres = faces[:, :, (0, 2)].mean(axis=1)
        points = shapely.points(centres[:, 0], centres[:, 1])
        return self._water_levels[self._water_index.nearest(points)]

    def _clip_horizontal(self, faces, subtract_water=False):
        """Clip covers to the exact source TIN before evaluating their heights."""
        if self._tree is None:
            self._build_tin()
        source = shapely.polygons(np.asarray(faces, dtype=np.float64)[:, :, (0, 2)])
        src, cell = self._tree.query(source, predicate="intersects")
        terrain = self._tree.geometries[cell]
        cover = source[src]
        # Keep whole triangles intact; GEOS is needed only at footprint edges.
        whole = shapely.covers(cover, terrain)
        pieces = terrain.copy()
        pieces[~whole] = shapely.intersection(terrain[~whole], cover[~whole])
        if subtract_water and self._water_union is not None:
            wet = shapely.intersects(self._water_union, pieces)
            pieces[wet] = shapely.difference(pieces[wet], self._water_union)
            whole[wet] = False
        intact = self._tin[cell[whole]]
        partial = ~whole & (shapely.area(pieces) > 1e-8)
        # Intersection may have holes (island) or disconnected pieces (canal).
        fragments, owners = shapely.get_parts(shapely.constrained_delaunay_triangles(pieces[partial]),
                                              return_index=True)
        split = shapely.get_coordinates(fragments).reshape(-1, 4, 2)[:, :3]
        down = _cross2(split[:, 1] - split[:, 0], split[:, 2] - split[:, 0]) > 0
        split[down] = split[down, ::-1]
        count = len(intact)
        output = np.empty((count + len(split), 3, 3), dtype=np.float64)
        output[:count, :, ::2] = intact
        output[count:, :, ::2] = split
        output[:count, :, 1] = faces[src[whole], 0, 1, None]
        output[count:, :, 1] = faces[src[partial][owners], 0, 1, None]
        return output

    def _drape(self, faces):
        faces = np.asarray(faces, dtype=np.float64).copy()
        if len(faces):
            faces[:, :, 1] += self._surface(faces[:, :, 0], faces[:, :, 2])
        return faces.astype(np.float32)

    def _building_data(self, batches):
        result = {}
        owners = {owner for owner, material in batches if material in WALL_MATERIALS and
                  not owner.startswith("bridge/") and "lakebridge" not in owner.lower()}
        for owner in owners:
            wall = np.concatenate([np.asarray(batches[owner, material], dtype=np.float64)
                                   for material in WALL_MATERIALS if (owner, material) in batches])
            base = float(wall[:, :, 1].min())
            low = np.isclose(wall[:, :, 1], base, atol=1e-4)
            edges, vertices = [], []
            for triangle, mask in zip(wall, low):
                points = triangle[mask]
                if len(points) == 2:
                    edges.append(LineString(points[:, (0, 2)]))
                    vertices.extend(points[:, (0, 2)])
            if edges:
                polygons = list(polygonize(unary_union(edges)))
                footprint = unary_union(polygons) if polygons else MultiPoint(vertices).convex_hull
            else:
                footprint = MultiPoint(wall.reshape(-1, 3)[:, (0, 2)]).convex_hull
            vertices = np.asarray(vertices)
            samples = list(self.height(vertices[:, 0], vertices[:, 1])) if len(vertices) else []
            minx, minz, maxx, maxz = footprint.bounds
            xi = self.grid_x[(self.grid_x >= minx) & (self.grid_x <= maxx)]
            zi = self.grid_z[(self.grid_z >= minz) & (self.grid_z <= maxz)]
            if len(xi) and len(zi):
                xx, zz = np.meshgrid(xi, zi)
                inside = shapely.contains_xy(footprint, xx, zz)
                samples.extend(self._surface(xx[inside], zz[inside]))
            shift = float(max(samples)) if samples else float(self.height(footprint.centroid.x, footprint.centroid.y))
            result[owner] = {"base": base, "shift": shift, "edges": edges,
                             "footprint": footprint, "sloped": bool(samples and np.ptp(samples) > 0.05)}
        return result

    def _foundation(self, data):
        triangles = []
        top = data["base"] + data["shift"]
        for edge in data["edges"]:
            xy = np.asarray(shapely.segmentize(edge, 6.).coords)
            low = self._surface(xy[:, 0], xy[:, 1]) - 0.25
            for a, b, ya, yb in zip(xy, xy[1:], low, low[1:]):
                low0 = (a[0], ya, a[1]); low1 = (b[0], yb, b[1])
                high0 = (a[0], top, a[1]); high1 = (b[0], top, b[1])
                triangles.extend(((low0, high0, high1), (low0, high1, low1)))
        return np.asarray(triangles, dtype=np.float32).reshape(-1, 3, 3)

    def _trees(self, owner, batches):
        trunk = np.asarray(batches[owner, "trunk"], dtype=np.float64)
        bounds = np.concatenate((trunk[:, :, (0, 2)].min(axis=1), trunk[:, :, (0, 2)].max(axis=1)), axis=1)
        _, inverse = np.unique(np.round(bounds, decimals=5), axis=0, return_inverse=True)
        inverse = np.asarray(inverse).reshape(-1)
        count = int(inverse.max()) + 1
        centres = np.zeros((count, 2))
        for index in range(count):
            selected = bounds[inverse == index]
            centres[index] = (selected[:, :2].min(axis=0) + selected[:, 2:].max(axis=0)) * 0.5
        shifts = self.height(centres[:, 0], centres[:, 1])
        transformed = {}
        moved = np.asarray(trunk, dtype=np.float64).copy()
        moved[:, :, 1] += shifts[inverse, None]
        transformed[owner, "trunk"] = moved.astype(np.float32)

        # Connected crown components, rather than per-face nearest centres, keep
        # overlapping canopies rigid.  The highest vertex is the modelled apex,
        # whose X/Z is exactly the owning trunk's individual planting position.
        crown_parts = [(material, np.asarray(batches[owner, material], dtype=np.float64))
                       for material in ("tree", "treelight") if (owner, material) in batches]
        if not crown_parts:
            return transformed, count
        crowns = np.concatenate([part[1] for part in crown_parts])
        parent = np.arange(len(crowns), dtype=np.int64)

        def root(index):
            while parent[index] != index:
                parent[index] = parent[parent[index]]
                index = int(parent[index])
            return index

        vertex_owner = {}
        for index, face in enumerate(crowns):
            for vertex in face:
                key = tuple(vertex)
                other = vertex_owner.get(key)
                if other is None:
                    vertex_owner[key] = index
                else:
                    first, second = root(index), root(other)
                    if first != second:
                        parent[first] = second
        groups = {}
        for index in range(len(crowns)):
            groups.setdefault(root(index), []).append(index)
        for indices in groups.values():
            vertices = crowns[indices].reshape(-1, 3)
            apex = vertices[int(vertices[:, 1].argmax())]
            nearest = int(((centres - apex[[0, 2]]) ** 2).sum(axis=1).argmin())
            crowns[indices, :, 1] += shifts[nearest]
        start = 0
        for material, part in crown_parts:
            transformed[owner, material] = crowns[start:start + len(part)].astype(np.float32)
            start += len(part)
        return transformed, count

    def apply(self, batches, info):
        """Return terrain-transformed batches and QA/provenance-enriched info."""
        buildings = self._building_data(batches)
        updated = dict(info)
        updated["landmarks"] = {key: dict(value) for key, value in info.get("landmarks", {}).items()}
        updated["stats"] = dict(info.get("stats", {}))
        result = {}
        tree_count = foundation_count = 0
        tree_owners = {owner for owner, material in batches if material == "trunk"}
        for (owner, material), source in batches.items():
            faces = np.asarray(source, dtype=np.float32)
            lower_owner = owner.lower()
            if owner.startswith("bridge/") or "lakebridge" in lower_owner:
                result[owner, material] = faces.copy()  # These vertices are already world-Y.
                continue
            if (owner, material) == ("site/earth-slab", "earth"):
                continue
            if (owner, material) == ("site/ground", "ground"):
                result[owner, material] = self._drape(self._clip_horizontal(faces, subtract_water=True))
                continue
            if owner in buildings:
                moved = faces.astype(np.float64).copy()
                moved[:, :, 1] += buildings[owner]["shift"]
                result[owner, material] = moved.astype(np.float32)
                continue
            if owner in tree_owners:
                continue
            if owner == "site/earth-slab":
                moved = faces.astype(np.float64).copy()
                high = moved[:, :, 1] >= -0.041
                if high.any():
                    heights = self.height(moved[:, :, 0], moved[:, :, 2])
                    moved[:, :, 1] = np.where(high, moved[:, :, 1] + heights, moved[:, :, 1])
                result[owner, material] = moved.astype(np.float32)
                continue
            if owner == "site/model-plinth-detail":
                moved = faces.astype(np.float64).copy()
                if np.all(moved[:, :, 1] > -0.6):
                    moved[:, :, 1] += self.height(moved[:, :, 0], moved[:, :, 2])
                result[owner, material] = moved.astype(np.float32)
                continue
            if material in ("water", "wateredge") and self._waters:
                moved = faces.astype(np.float64).copy()
                levels = self._water_face_levels(moved)
                moved[:, :, 1] = levels[:, None] + (WATER_EDGE_OFFSET if material == "wateredge" else 0.0)
                result[owner, material] = moved.astype(np.float32)
                continue
            if material in SURFACE_MATERIALS:
                flat = np.ptp(faces[:, :, 1], axis=1) < 1e-4
                normal_y = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])[:, 1]
                horizontal = flat & (normal_y > 1e-8)
                chunks = []
                if horizontal.any():
                    chunks.append(self._drape(self._clip_horizontal(faces[horizontal], subtract_water=True)))
                if (~horizontal).any():
                    chunks.append(self._drape(faces[~horizontal]))
                result[owner, material] = chunks[0] if len(chunks) == 1 else np.concatenate(chunks)
                continue
            result[owner, material] = self._drape(faces)
        for owner in tree_owners:
            if owner.startswith("bridge/") or "lakebridge" in owner.lower():
                for material in TREE_MATERIALS:
                    if (owner, material) in batches:
                        result[owner, material] = np.asarray(batches[owner, material]).copy()
                continue
            trees, count = self._trees(owner, batches)
            result.update(trees)
            tree_count += count
        for owner, data in buildings.items():
            if data["sloped"] or data["base"] > 0.05:
                foundation = self._foundation(data)
                if len(foundation):
                    key = (owner, "detail")
                    result[key] = np.concatenate((result[key], foundation)) if key in result else foundation
                    foundation_count += 1
        owner_ids = {}
        for owner, data in buildings.items():
            match = re.match(r"(way|relation)/(\d+)(?:\s|$)", owner)
            if match:
                owner_ids[match.group(1), int(match.group(2))] = data
        for key, landmark in updated["landmarks"].items():
            if key == "lakebridge":
                continue
            center = np.asarray(landmark.get("center", [0.0, 0.0, 0.0]), dtype=np.float64)
            osm_type = landmark.get("osm_type")
            data = owner_ids.get((osm_type, int(landmark.get("osm_id", -1))))
            if data is None:
                candidates = [item for item in buildings.values() if item["footprint"].covers(Point(center[0], center[2]))]
                data = candidates[0] if candidates else None
            center[1] += data["shift"] if data is not None else float(self.height(center[0], center[2]))
            landmark["center"] = center.tolist()
        source_min = float(self.elevation.min()); source_max = float(self.elevation.max())
        grid_heights = self.grid
        mesh_min = min(float(f[:, :, 1].min()) for f in result.values() if len(f))
        mesh_max = max(float(f[:, :, 1].max()) for f in result.values() if len(f))
        attribution = str(self.arrays.get("attribution", self.metadata.get("attribution", "")))
        updated["terrain"] = {
            "dataset": self.metadata.get("dataset", "Copernicus DEM GLO-30 Public"),
            "kind": self.metadata.get("elevation_type", "DSM"),
            "tile": self.metadata.get("tile"),
            "source_url": self.metadata.get("tile_source"),
            "source_sha256": self.metadata.get("source_sha256"),
            "horizontal_crs": "WGS84 (EPSG:4326)",
            "vertical_datum": "EGM2008 (EPSG:3855)",
            "base_elevation_m_egm2008": self.base,
            "source_bounds_wgs84": [float(self.lon[0]), float(self.lat[-1]), float(self.lon[-1]), float(self.lat[0])],
            "requested_bounds_wgs84": list(BBOX),
            "source_grid_shape": list(self.elevation.shape),
            "source_height_range_m_egm2008": [source_min, source_max],
            "source_height_range_m_relative": [source_min - self.base, source_max - self.base],
            "modelled_terrain_height_range_m": [float(grid_heights.min()), float(grid_heights.max())],
            "mesh_height_range_m": [mesh_min, mesh_max],
            "interpolation": "Vegetation-weighted GLO-30 / Mapzen relief, road grades, peak and shoreline constrained TIN",
            "survey": "hust-campus-survey-source.json",
            "comparison": "hust-campus-context.json",
            "model_grid_shape": list(self.grid.shape),
            "grid_interval_m": [self.dx, self.dz],
            "shore_transition_m": SHORE_TRANSITION,
            "level_shore_shelf_m": self.shelf,
            "water_bed_clearance_m": WATER_BED_CLEARANCE,
            "water_bodies": [{"level_m_relative": w["level"], "level_m_egm2008": self.base + w["level"],
                              "area_m2": w["area"], "source_sample_count": w["sample_count"],
                              "bounds": list(w["geometry"].bounds)} for w in self._waters],
            "grounded_tree_count": tree_count,
            "building_foundation_count": foundation_count,
            "attribution": attribution,
            "license_url": self.metadata.get("license_url"),
        }
        updated["stats"]["terrain_ground_triangle_count"] = int(len(result.get(("site/ground", "ground"), ())))
        updated["stats"]["terrain_tin_cell_count"] = int((len(self.grid_x) - 1) * (len(self.grid_z) - 1))
        return result, updated
