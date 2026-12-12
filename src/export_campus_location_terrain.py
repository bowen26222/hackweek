"""Export the exact refined, shoreline-constrained land grid used by the GLB."""
import json
from pathlib import Path

from campus_site import BBOX, ORIGIN_LAT, ORIGIN_LON


def _values(values, digits):
    return json.dumps([round(float(v), digits) for v in values], separators=(',', ':'))


def export(terrain, target: Path):
    if tuple(terrain.arrays['bbox_wgs84']) != BBOX or tuple(terrain.arrays['origin_wgs84']) != (ORIGIN_LON, ORIGIN_LAT):
        raise ValueError('Terrain coordinates do not match the Web map')
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('w', encoding='utf-8', newline='\n') as out:
        out.write('// Generated with the GLB. Model-space grid in metres, same diagonal as the land mesh.\n')
        out.write('export const campusTerrain: { x: number[]; z: number[]; y: number[][] } = {\n')
        out.write(f'  x: {_values(terrain.grid_x, 6)},\n  z: {_values(terrain.grid_z, 6)},\n  y: [\n')
        for row in terrain.grid:
            out.write(f'    {_values(row, 3)},\n')
        out.write('  ],\n}\n')
