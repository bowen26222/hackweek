import test from 'node:test'
import assert from 'node:assert/strict'
import {
  CAMPUS_BOUNDS,
  CAMPUS_ORIGIN,
  campusPoint,
  isInsideCampus,
  projectWGS84,
  terrainHeight,
  campusContainsXZ,
} from '../src/atlas/campus-geo.ts'

function close(actual: number, expected: number, tolerance = 1e-9) {
  assert.ok(Math.abs(actual - expected) <= tolerance, `${actual} != ${expected}`)
}

test('WGS84 projection matches the campus model origin, axes and bounds', () => {
  assert.deepEqual(projectWGS84(CAMPUS_ORIGIN.lon, CAMPUS_ORIGIN.lat), [0, 0])
  const northwest = projectWGS84(CAMPUS_BOUNDS.west, CAMPUS_BOUNDS.north)
  close(northwest[0], -2963.301995279623)
  close(northwest[1], -1497.2539999998721)
  const southeast = projectWGS84(CAMPUS_BOUNDS.east, CAMPUS_BOUNDS.south)
  close(southeast[0], 632.9382902544161)
  close(southeast[1], 1174.4260000002291)
})

test('campus rings exclude surrounding streets and both internal non-campus parcels', () => {
  const { west, south, east, north } = CAMPUS_BOUNDS
  assert.equal(isInsideCampus(west, north),false)
  assert.equal(isInsideCampus(east, south),false)
  assert.equal(campusPoint(114.409,30.507),null)
  assert.equal(campusContainsXZ(-167,-308),false)
  assert.equal(campusContainsXZ(-1626,-82),false)
  assert.equal(campusPoint(west - 1e-8, north), null)
  assert.equal(campusPoint(east + 1e-8, south), null)
  assert.equal(campusPoint(west, north + 1e-8), null)
  assert.equal(campusPoint(east, south - 1e-8), null)
})

test('east and west GPS fixes align with GLB teaching anchors to within a metre',()=>{
  for(const [lon,lat,x,z] of [[114.4212972,30.5157594,-393.46,143.67],[114.402116,30.5112006,-2232.93,651.16]]) {
    const point=campusPoint(lon,lat)
    assert.ok(point)
    assert.ok(Math.hypot(point[0]-x,point[2]-z)<1)
  }
})

test('location Y interpolates real model-relative terrain instead of a fixed plane', () => {
  const origin = campusPoint(CAMPUS_ORIGIN.lon, CAMPUS_ORIGIN.lat)
  assert.ok(origin)
  const summit = terrainHeight(...projectWGS84(114.41258, 30.52281))
  const pool = campusPoint(114.40993, 30.51052)
  assert.ok(pool)
  assert.ok(summit - pool[1] > 85)
  assert.ok(Number.isFinite(origin[1]))
  const near = campusPoint(114.40994, 30.51052)
  assert.ok(near && Math.abs(pool[1] - near[1]) < .2)
})
