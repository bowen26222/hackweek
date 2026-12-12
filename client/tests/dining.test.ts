import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createDiningPicker, venueKind } from '../src/atlas/dining.ts'
import { validateCatalog } from '../src/atlas/domain.ts'
import type { Place } from '../src/atlas/types.ts'
import type { CampusPost } from '../src/atlas/social.ts'
import { dishNotes } from '../src/atlas/featured-notes.ts'

const catalog = validateCatalog(
  JSON.parse(readFileSync(new URL('../src/static/data/catalog.json', import.meta.url), 'utf8')),
)
const diningPlaces = catalog.places.filter(place => place.diningHall)

function place(id: string): Place {
  const result = catalog.places.find(item => item.id === id)
  assert.ok(result, `missing catalog place ${id}`)
  return result
}

test('catalog offers distinctive named dining halls', () => {
  assert.ok(diningPlaces.length >= 3)
  for (const name of ['韵苑食堂', '西二食堂', '百景园餐厅', '集贤楼']) {
    assert.ok(diningPlaces.some(place => place.name === name), `missing dining hall ${name}`)
  }
})

test('Beijing meal windows include their starts and exclude their ends', () => {
  const pick = createDiningPicker(() => 0)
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
    assert.equal(pick('2026-12-12', time, catalog.places)?.meal ?? null, meal, time)
  }
  for (const time of ['24:00', '08:60', '8:00', '08:00:00']) {
    assert.equal(pick('2026-12-12', time, catalog.places), null, time)
  }
})

test('a date and meal keep one recommendation while time scrubs away and back', () => {
  const randomValues = [0, 0.999, 0.4]
  let calls = 0
  const pick = createDiningPicker(() => randomValues[calls++] ?? 0)

  const breakfast = pick('2026-12-12', '07:00', catalog.places)!
  assert.ok(breakfast.entry.imageUrl && 'source' in breakfast.entry && breakfast.entry.meals.includes('早餐'))
  const lunch = pick('2026-12-12', '12:00', catalog.places)!
  assert.ok(lunch.entry.imageUrl && 'source' in lunch.entry && lunch.entry.meals.includes('午餐'))
  assert.equal(calls, 2)

  assert.equal(pick('2026-12-12', '10:00', catalog.places), null)
  assert.strictEqual(pick('2026-12-12', '08:59', catalog.places), breakfast)
  assert.strictEqual(pick('2026-12-12', '13:29', catalog.places), lunch)
  assert.equal(calls, 2)

  const nextBreakfast = pick('2026-12-13', '07:00', catalog.places)!
  assert.ok(diningPlaces.includes(nextBreakfast.place))
  assert.notEqual(nextBreakfast.place.id, breakfast.place.id)
  assert.strictEqual(pick('2026-12-13', '08:30', catalog.places), nextBreakfast)
  assert.equal(calls, 3)
  assert.strictEqual(pick('2026-12-12', '07:30', catalog.places), breakfast)
})

test('different dishes at one restaurant have independent pictures and text and are all selectable', () => {
  const venue = place('baijingyuan')
  const menu = dishNotes.filter(g=>g.placeId===venue.id && g.meals.includes('晚餐'))
  const selected = menu.map((_,i)=>createDiningPicker(()=>(i+.5)/menu.length)('2026-12-12', '18:00', [venue])!.entry)
  assert.deepEqual(selected, menu)
  assert.ok(menu.length>1)
  assert.equal(new Set(selected.map(d=>d.imageUrl)).size, menu.length)
  assert.equal(new Set(selected.map(d=>d.content)).size, menu.length)
})

test('eligible peer posts displace the guide, match the correct location and meal, and expire back to a sourced guide', () => {
  const pick = createDiningPicker(() => 0)
  const review: CampusPost = {id:'peer', category:'dining',placeId:'east9',diningPlaceId:'baijingyuan',
    content:'百景园推荐午餐鸡丝米线',createdAt:'2026-12-12T03:00:00Z',likes:0,liked:false,own:false,bookmarked:false}
  const at = (time:string, posts:CampusPost[]) => pick('2026-12-12',time,catalog.places,posts)!
  assert.equal(pick('2026-12-12','12:00',[{...place('baijingyuan'),unavailable:true}],[review]),null)
  const first = at('11:02',[])
  assert.ok('source' in first.entry && first.entry.source.url.startsWith('https://'))
  assert.equal(at('08:00',[review]).entry.id.startsWith('guide-'),true)
  assert.equal(at('12:00',[review]).place.id,'baijingyuan')
  assert.equal(at('12:00',[review]).entry.id,review.id)
  const latest = {...review,likes:3,liked:true}
  assert.equal(at('12:01',[latest]).entry,latest)
  assert.ok('source' in at('12:05',[]).entry)
  assert.ok('source' in at('12:10',[{...review,content:'避雷，这家不好吃'}]).entry)
  assert.ok('source' in at('12:10',[{...review,sentiment:'negative'}]).entry)
  assert.equal(venueKind(place('baijingyuan')),'食堂')
  assert.equal(venueKind({...place('baijingyuan'),id:'dining-node-5',name:'大米先生'}),'饭店')
  assert.ok('source' in at('12:10',[{...review,diningPlaceId:'east9'}]).entry)
  assert.equal(at('13:30',[review]),null)
})

test('a venue with no photo still has its existing sourced recommendation', () => {
  const choice = createDiningPicker()('2026-12-12', '08:00', [place('west2')])
  assert.ok(choice && 'source' in choice.entry && choice.entry.source.url.startsWith('https:'))
  assert.equal(choice.place.id,'west2')
})

test('non-dining landmarks and an empty catalog never become recommendations', () => {
  let calls = 0
  const pick = createDiningPicker(() => {
    calls += 1
    return 0
  })
  const nonDining = [place('east9'), place('track'), place('west12')]
  assert.equal(pick('2026-12-12', '07:00', nonDining), null)
  assert.equal(pick('2026-12-12', '12:00', []), null)
  assert.equal(calls, 0)
})
