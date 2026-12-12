import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createDiningPicker, venueKind } from '../src/atlas/dining.ts'
import { validateCatalog } from '../src/atlas/domain.ts'
import type { Place } from '../src/atlas/types.ts'
import type { CampusPost } from '../src/atlas/social.ts'

const catalog = validateCatalog(
  JSON.parse(readFileSync(new URL('../src/static/data/catalog.json', import.meta.url), 'utf8')),
)
const diningPlaces = catalog.places.filter(place => place.diningHall)

function place(id: string): Place {
  const result = catalog.places.find(item => item.id === id)
  assert.ok(result, `missing catalog place ${id}`)
  return result
}

let nextId = 0
function diningPost(venue: string, overrides: Partial<CampusPost> = {}): CampusPost {
  return {
    id: `post-${++nextId}`,
    category: 'dining',
    placeId: venue,
    diningPlaceId: venue,
    content: '推荐这道菜',
    createdAt: '2026-12-12T03:00:00Z',
    likes: 0,
    liked: false,
    own: false,
    bookmarked: false,
    sentiment: 'positive',
    ...overrides,
  }
}

function managedPost(venue: string, overrides: Partial<CampusPost> = {}): CampusPost {
  return diningPost(venue, {
    managed: true,
    title: '食堂推荐',
    meals: ['早餐', '午餐', '晚餐'],
    ...overrides,
  })
}

test('catalog offers distinctive named dining halls', () => {
  assert.ok(diningPlaces.length >= 3)
  for (const name of ['韵苑食堂', '西二食堂', '百景园餐厅', '集贤楼']) {
    assert.ok(diningPlaces.some(place => place.name === name), `missing dining hall ${name}`)
  }
})

test('Beijing meal windows include their starts and exclude their ends', () => {
  const pick = createDiningPicker(() => 0)
  const posts = [managedPost('canteen')]
  const cases = [
    ['06:29', null],
    ['06:30', '早餐'],
    ['08:59', '早餐'],
    ['09:00', null],
    ['10:59', null],
    ['11:00', '午餐'],
    ['13:29', '午餐'],
    ['13:30', null],
    ['16:59', null],
    ['17:00', '晚餐'],
    ['19:29', '晚餐'],
    ['19:30', null],
  ] as const

  for (const [time, meal] of cases) {
    assert.equal(pick('2026-12-12', time, catalog.places, posts)?.meal ?? null, meal, time)
  }
  for (const time of ['24:00', '08:60', '8:00', '08:00:00']) {
    assert.equal(pick('2026-12-12', time, catalog.places, posts), null, time)
  }
})

test('a date and meal keep one post recommendation while time scrubs away and back', () => {
  const randomValues = [0, 0.999, 0.4]
  let calls = 0
  const pick = createDiningPicker(() => randomValues[calls++] ?? 0)
  const posts = [managedPost('canteen'), managedPost('west2'), managedPost('baijingyuan')]

  const breakfast = pick('2026-12-12', '07:00', catalog.places, posts)!
  const lunch = pick('2026-12-12', '12:00', catalog.places, posts)!
  assert.strictEqual(breakfast.entry, posts[0])
  assert.strictEqual(lunch.entry, posts[2])
  assert.equal(calls, 2)

  assert.equal(pick('2026-12-12', '10:00', catalog.places, posts), null)
  assert.strictEqual(pick('2026-12-12', '08:59', catalog.places, posts), breakfast)
  assert.strictEqual(pick('2026-12-12', '13:29', catalog.places, posts), lunch)
  assert.equal(calls, 2)

  const nextBreakfast = pick('2026-12-13', '07:00', catalog.places, posts)!
  assert.ok(diningPlaces.includes(nextBreakfast.place))
  assert.strictEqual(nextBreakfast.entry, posts[1])
  assert.notEqual(nextBreakfast.place.id, breakfast.place.id)
  assert.strictEqual(pick('2026-12-13', '08:30', catalog.places, posts), nextBreakfast)
  assert.equal(calls, 3)
  assert.strictEqual(pick('2026-12-12', '07:30', catalog.places, posts), breakfast)
})

test('each venue has an equal draw and every post within the selected venue is selectable', () => {
  const entries = [
    managedPost('canteen', { id: 'a1', meals: ['晚餐'] }),
    managedPost('canteen', { id: 'a2', meals: ['晚餐'] }),
    managedPost('west2', { id: 'b1', meals: ['晚餐'] }),
    managedPost('west2', { id: 'b2', meals: ['晚餐'] }),
  ]
  const selected = [0.125, 0.375, 0.625, 0.875].map(value =>
    createDiningPicker(() => value)('2026-12-12', '18:00', catalog.places, entries)!.entry)
  assert.deepEqual(selected.map(entry => entry.id), ['a1', 'a2', 'b1', 'b2'])
  assert.ok(selected.every((entry, index) => entry === entries[index]))
})

test('photos are preferred within the current meal and text posts cover missing photos or meal metadata', () => {
  const photo = managedPost('west2', { id: 'photo', meals: ['早餐'], imageUrl: '/photo.webp' })
  const otherText = managedPost('west2', { id: 'other-text', meals: ['早餐'] })
  const text = managedPost('canteen', { id: 'text', meals: undefined, title: undefined, content: '招牌菜' })
  const pick = createDiningPicker(() => 0.999)

  const breakfast = pick('2026-12-12', '08:00', catalog.places, [text, otherText, photo])!
  assert.strictEqual(breakfast.entry, photo)
  const lunch = pick('2026-12-12', '12:00', catalog.places, [text, otherText, photo])!
  assert.strictEqual(lunch.entry, text)
  assert.equal(pick('2026-12-12', '18:00', catalog.places,
    [managedPost('canteen', { meals: undefined, title: '用餐提示', content: '午餐见' })]), null)
})

test('peer recommendations take priority and managed dining posts are the only fallback', () => {
  const fallback = managedPost('baijingyuan', { id: 'managed', meals: ['午餐'] })
  const review = diningPost('canteen', { id: 'peer', meals: ['午餐'] })
  const pick = createDiningPicker(() => 0)
  const at = (posts: CampusPost[]) => pick('2026-12-12', '12:00', catalog.places, posts)

  assert.strictEqual(at([fallback, review])!.entry, review)
  for (const ineligible of [
    { ...review, archived: true },
    { ...review, sentiment: 'negative' as const },
    { ...review, content: '避雷，这家不好吃' },
    { ...review, meals: ['早餐'] },
    { ...review, own: true },
    { ...review, category: 'general' as const },
  ]) {
    assert.strictEqual(at([fallback, ineligible])!.entry, fallback)
  }
  assert.strictEqual(at([fallback, review])!.entry, review)
  assert.equal(at([{ ...fallback, archived: true }]), null)
  assert.equal(at([]), null)
})

test('a cached selection follows post updates but never survives delisting', () => {
  let calls = 0
  const pick = createDiningPicker(() => {
    calls += 1
    return 0
  })
  const first = diningPost('canteen', { id: 'first', meals: ['午餐'] })
  const second = diningPost('west2', { id: 'second', meals: ['午餐'] })
  const at = (posts: CampusPost[], places = catalog.places) => pick('2026-12-12', '12:00', places, posts)

  const initial = at([first, second])!
  assert.strictEqual(initial.entry, first)
  assert.equal(calls, 1)
  const updated = { ...first, likes: 3, liked: true }
  assert.strictEqual(at([updated, second])!.entry, updated)
  assert.equal(calls, 1)
  assert.strictEqual(at([second])!.entry, second)
  assert.equal(calls, 2)
  assert.strictEqual(at([first, second])!.entry, second)
  assert.equal(calls, 2)
  assert.equal(at([{ ...second, archived: true }]), null)
  assert.equal(at([second], [{ ...place('west2'), unavailable: true }]), null)
})

test('no suitable post means no recommendation, including non-dining and empty catalogs', () => {
  let calls = 0
  const pick = createDiningPicker(() => {
    calls += 1
    return 0
  })
  const nonDining = [place('east9'), place('track'), place('west12')]
  const managed = managedPost('canteen')
  assert.equal(pick('2026-12-12', '07:00', nonDining, [managed]), null)
  assert.equal(pick('2026-12-12', '12:00', [], [managed]), null)
  assert.equal(pick('2026-12-12', '12:00', [place('canteen')]), null)
  assert.equal(calls, 0)
  assert.equal(venueKind(place('baijingyuan')), '食堂')
  assert.equal(venueKind({ ...place('baijingyuan'), id: 'dining-node-5', name: '大米先生' }), '饭店')
})
