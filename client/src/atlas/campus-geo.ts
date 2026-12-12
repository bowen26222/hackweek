import { campusTerrain } from './campus-terrain.ts'
import { campusRings } from './campus-boundary.ts'

// Keep these WGS84 values aligned with src/campus_site.py.
export const CAMPUS_BOUNDS = {
  west: 114.3945,
  south: 30.5065,
  east: 114.4320,
  north: 30.5305,
} as const
export const CAMPUS_ORIGIN = { lon: 114.4254, lat: 30.51705 } as const
const METRES_PER_LAT = 111_320
const METRES_PER_LON = METRES_PER_LAT * Math.cos(CAMPUS_ORIGIN.lat * Math.PI / 180)

/** Project WGS84 to model X/Z metres: +X east and -Z north. */
export function projectWGS84(lon: number, lat: number): [number, number] {
  return [
    (lon - CAMPUS_ORIGIN.lon) * METRES_PER_LON,
    (CAMPUS_ORIGIN.lat - lat) * METRES_PER_LAT,
  ]
}

// Model extent includes neighbouring streets. The campus itself has inner exclusions.
export function campusContainsXZ(x: number, z: number) {
  let inside = false
  for (const ring of campusRings) {
    let [ax,az] = ring[ring.length-1]
    for (const [bx,bz] of ring) {
      if ((az > z) !== (bz > z) && x < ax + (z-az)*(bx-ax)/(bz-az)) inside = !inside
      ax = bx
      az = bz
    }
  }
  return inside
}

export function isInsideCampus(lon: number, lat: number): boolean {
  return campusContainsXZ(...projectWGS84(lon,lat))
}

function gridIndex(values: readonly number[], value: number): number {
  let low = 0, high = values.length
  while (low < high) {
    const middle = (low + high) >>> 1
    if (values[middle] <= value) low = middle + 1
    else high = middle
  }
  return Math.max(0, Math.min(values.length - 2, low - 1))
}

/** The exact two-triangle interpolation used by campus_terrain.Terrain. */
export function terrainHeight(x: number, z: number): number {
  const { x: xs, z: zs, y } = campusTerrain
  const ix = gridIndex(xs, x), iz = gridIndex(zs, z)
  const u = Math.max(0, Math.min(1, (x - xs[ix]) / (xs[ix + 1] - xs[ix])))
  const v = Math.max(0, Math.min(1, (z - zs[iz]) / (zs[iz + 1] - zs[iz])))
  const h00 = y[iz][ix], h10 = y[iz][ix + 1]
  const h01 = y[iz + 1][ix], h11 = y[iz + 1][ix + 1]
  const lower = h00 + (h10 - h00) * u + (h11 - h10) * v
  const upper = h00 + (h11 - h01) * u + (h01 - h00) * v
  return v <= u ? lower : upper
}

export function pointOnCampus(x: number, z: number): [number, number, number] | null {
  return campusContainsXZ(x,z) ? [x, terrainHeight(x,z), z] : null
}

/** Browser coordinates and the model's OSM source are both WGS84. */
export function campusPoint(lon: number, lat: number) {
  return pointOnCampus(...projectWGS84(lon, lat))
}
