import test from 'node:test'
import assert from 'node:assert/strict'
import { createFeedPicker, generalPosts } from '../src/atlas/recommendations.ts'
import type { CampusPost } from '../src/atlas/social.ts'
import type { Place } from '../src/atlas/types.ts'

function post(id: string, placeId = id): CampusPost {
  return {
    id,
    placeId,
    category: 'general',
    content: id,
    createdAt: '2026-12-12T03:00:00Z',
    likes: 0,
    liked: false,
    own: false,
    bookmarked: false,
  }
}

function sites(anchors: Record<string, readonly [number, number, number]>): Map<string, Place> {
  return new Map(Object.entries(anchors).map(([id, anchor]) => [id, { anchor } as Place]))
}

test('daily layers keep notices at restaurants but exclude every review, including saved and owned ones',()=>{
  const notice={...post('notice','canteen'),content:'餐厅门口捡到校园卡'}
  const managed={...post('campus'),managed:true}
  const meal={...post('lunch','east9'),category:'dining' as const,diningPlaceId:'canteen',managed:true}
  const saved={...post('saved'),archived:true,bookmarked:true}
  const mine={...post('mine'),own:true,archived:true}
  const feed=generalPosts([notice],[managed,meal])
  assert.deepEqual(feed.map(p=>p.id),['notice','campus'])
  const pins=generalPosts([mine,{...meal,id:'own-review',own:true,managed:false}],
    [saved,{...meal,bookmarked:true},{...managed,bookmarked:true}],feed)
  assert.deepEqual(pins.map(p=>p.id),['mine','saved','campus','notice'])
  assert.equal(pins[2]!.bookmarked,true)
})

test('the first three actual top posts stay ordered and recent fallback fills three distinct posts', () => {
  let calls = 0
  const random = () => {
    calls += 1
    return 0.5
  }
  const top = ['top-1', 'top-2', 'top-3', 'top-4'].map(id => post(id))
  const nearby = [post('top-2'), post('recent-1'), post('recent-1'), post('recent-2'), post('recent-3'), post('recent-4')]
  const feed = createFeedPicker(random)(top, nearby, new Map(), null)
  assert.deepEqual(feed.map(entry => entry.id), ['top-1', 'top-2', 'top-3', 'recent-1', 'recent-2', 'recent-3'])
  assert.deepEqual(feed.map(entry => entry.recommendation), ['popular', 'popular', 'popular', 'recent', 'recent', 'recent'])
  assert.ok(feed.every(entry => entry.distance === undefined))
  assert.equal(calls, 0)

  const latest = createFeedPicker(random)([], [post('newest', 'unmapped'), post('second'), post('third'), post('fourth')], new Map(), null)
  assert.deepEqual(latest.map(entry => entry.id), ['newest', 'second', 'third'])
  assert.ok(latest.every(entry => entry.recommendation === 'recent'))
  assert.deepEqual(createFeedPicker(random)([], [], new Map(), null), [])
  assert.equal(calls, 0)
})

test('weighted sampling keeps stable random keys across polling and resets with a new picker', () => {
  const anchors = { near: [0, 0, 0], middle: [10, 0, 0], far: [20, 0, 0], farthest: [30, 0, 0] } as const
  const nearby = [post('near'), post('middle'), post('far'), post('farthest')]
  const values = [0.01, 0.999999, 0.4, 0.6]
  let calls = 0
  const random = () => {
    const value = values[calls]
    calls += 1
    assert.notEqual(value, undefined)
    return value!
  }
  const pick = createFeedPicker(random)
  const first = pick([], nearby, sites(anchors), [0, 0, 0])
  assert.deepEqual(first.map(entry => entry.id), ['middle', 'near', 'farthest'])
  assert.equal(new Set(first.map(entry => entry.id)).size, 3)
  assert.equal(calls, 4)

  const reordered = [nearby[2]!, nearby[0]!, nearby[3]!, nearby[1]!].map(entry => ({ ...entry, likes: entry.likes + 1 }))
  const polled = pick([], reordered, sites(anchors), [0, 0, 0])
  assert.deepEqual(polled.map(entry => entry.id), first.map(entry => entry.id))
  assert.equal(calls, 4)

  const rerolled = createFeedPicker(() => 0.5)([], nearby, sites(anchors), [0, 0, 0])
  assert.deepEqual(rerolled.map(entry => entry.id), ['near', 'middle', 'far'])
})

test('a stronger random key can beat a closer post while equal keys favor the closer post', () => {
  const anchors = { near: [1, 0, 0], far: [2, 0, 0] } as const
  const nearby = [post('near'), post('far')]
  const values = [0.01, 0.999]
  const weighted = createFeedPicker(() => values.shift()!)([], nearby, sites(anchors), [0, 0, 0])
  assert.deepEqual(weighted.map(entry => entry.id), ['far', 'near'])

  const equal = createFeedPicker(() => 0.5)([], nearby, sites(anchors), [0, 0, 0])
  assert.deepEqual(equal.map(entry => entry.id), ['near', 'far'])
})

test('point coordinates and mapped anchors supply distances, and approximate fixes hide them', () => {
  const nearby = [post('point', 'point:10:-20'), post('mapped'), post('unknown', 'missing')]
  const anchors = sites({ mapped: [20, 0, -20] })
  const pick = createFeedPicker(() => 0.5)
  const exact = pick([], nearby, anchors, [10, 0, -20])
  assert.deepEqual(exact.map(entry => entry.id), ['point', 'mapped'])
  assert.deepEqual(exact.map(entry => entry.distance), [0, 10])
  assert.ok(exact.every(entry => entry.recommendation === 'nearby'))

  const approximate = pick([], nearby, anchors, [10, 0, -20], true)
  assert.deepEqual(approximate.map(entry => entry.id), exact.map(entry => entry.id))
  assert.ok(approximate.every(entry => entry.distance === undefined))
})
