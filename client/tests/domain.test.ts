import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { convertSchedule } from '../src/atlas/sources.ts'
import {
  coursePlaceIds,
  projectDay,
  validateCatalog,
  validateDay,
  validateFixtures,
} from '../src/atlas/domain.ts'
import type {
  AgendaEvent,
  Catalog,
  DayRecord,
  Fixtures,
  Kind,
} from '../src/atlas/types.ts'

const catalog: Catalog = validateCatalog(
  JSON.parse(readFileSync(new URL('../src/static/data/catalog.json', import.meta.url), 'utf8')),
)
const fixtures: Fixtures = validateFixtures(
  JSON.parse(readFileSync(new URL('../src/static/data/fixtures.json', import.meta.url), 'utf8')),
  catalog,
)
const sampleDay = validateDay(
  JSON.parse(readFileSync(new URL('../src/static/data/sample-day.json', import.meta.url), 'utf8')),
  catalog,
)

function scenario(accountIndex: number, scenarioId: string) {
  const result = fixtures.accounts[accountIndex]!.scenarios.find((item) => item.id === scenarioId)
  assert.ok(result, `missing scenario ${scenarioId}`)
  return result
}

function importedEvent(id = 'imported-course'): AgendaEvent {
  return {
    id,
    kind: 'course',
    title: '导入课程',
    start: '08:00',
    end: '09:35',
    locationRaw: '东九楼 D101',
    source: 'bingyan',
  }
}

function importedDay(): DayRecord {
  return { date: '2026-12-11', inTerm: true, events: [importedEvent()] }
}

test('import keeps no-term and free days separate, reports missing times and maps a real room', () => {
  const noTerm = {date:'2026-12-10',in_term:false,events:[],lessons:[]}
  const free = {...noTerm,date:'2026-12-11',in_term:true}
  const lesson = {course:'力学',location:'东九楼D101',start_time:'08:00',end_time:'09:35'}
  const day = { date:'2026-12-12',in_term:true,lessons:[lesson,lesson,{course:'无作息钟点'}],
    events:[{name:'活动',start_time:'13:00',end_time:'13:30'}] }
  const { records, summary } = convertSchedule([day,free,noTerm],noTerm.date,day.date,catalog)
  assert.deepEqual(summary,{from:noTerm.date,to:day.date,lessons:2,activities:1,skipped:1,dates:[day.date]})
  assert.equal(records.get(noTerm.date)?.inTerm,false)
  assert.equal(records.get(free.date)?.inTerm,true)
  assert.deepEqual(records.get(free.date)?.events,[])
  const view=projectDay(records.get(day.date)!, '07:40',catalog)
  assert.equal(view.bubbles[0]?.place.id,'east9')
  assert.equal(view.bubbles[0]?.rows.length,2)
  assert.equal(view.rows[2]?.scope,'unknown')
  assert.throws(()=>convertSchedule([day],free.date,day.date,catalog),/日期不完整/)
  assert.throws(()=>convertSchedule([day,day],free.date,day.date,catalog),/重复/)
})

test('course locations span the whole import, ignoring activities, unknown classrooms and other campuses', () => {
  const tomorrow = {date:'2026-12-12',inTerm:true,events:[
    {...importedEvent('lab'),locationRaw:'化学楼 301'},
    {...importedEvent('club'),kind:'activity',locationRaw:'西一楼 208'},
    {...importedEvent('offsite'),locationRaw:'同济校区教学楼 101'},
    {...importedEvent('unknown'),locationRaw:'待通知'},
  ]}
  assert.deepEqual(coursePlaceIds([importedDay(),tomorrow],catalog),new Set(['east9','building-way-103495740']))
})

test('a private map selection takes precedence over its nearest landmark name, including after reload',()=>{
  const event:AgendaEvent={id:'pin-test',source:'personal',title:'碰面',kind:'activity',start:'08:00',end:'08:25',locationRaw:'东九教学楼',placeId:'pin:-3802:213:1459'}
  const day={date:'2026-12-11',inTerm:true,events:[event]}
  assert.deepEqual(projectDay(day,'07:39',catalog).bubbles,[])
  const result=projectDay(JSON.parse(JSON.stringify(day)),'07:40',catalog)
  assert.deepEqual(result.bubbles[0].place.anchor,[-380.2,21.3,145.9])
  assert.deepEqual(result.rows[0].place,result.bubbles[0].place)
  assert.deepEqual(projectDay(day,'08:25',catalog).bubbles,[])
})

test('the west-campus fixture pins the upcoming class to the west of East 9', () => {
  const { bubbles } = projectDay(scenario(1, 'second-daily').days[0]!, '09:45', catalog)
  const west = bubbles.find(b => b.place.id === 'west12')!
  assert.equal(west.rows[0]!.title, '大学物理')
  assert.ok(west.place.anchor[0] < catalog.places.find(p => p.id === 'east9')!.anchor[0])
})

test('fixtures contain isolated accounts and next days', () => {
  assert.ok(fixtures.accounts.length >= 2)
  assert.equal(fixtures.accounts[0]!.scenarios[0]!.initialTime, '07:40')
  assert.equal(scenario(0, 'overlap').initialTime, '09:00')
  for (const id of ['daily', 'overlap', 'unmapped', 'second-daily']) {
    const accountIndex = id === 'second-daily' ? 1 : 0
    assert.ok(scenario(accountIndex, id).days.some((day) => day.date === '2026-12-12'))
  }

  const math = scenario(0, 'daily').days[0]!.events.find((event) => event.title === '高等数学')
  assert.ok(math)
  assert.equal(math.locationRaw, '东九楼 D101')
  assert.equal(math.start, '08:00')
  assert.equal(math.end, '09:35')
  assert.notDeepEqual(
    scenario(0, 'daily').days[0]!.events.map((event) => event.title),
    scenario(1, 'second-daily').days[0]!.events.map((event) => event.title),
  )
})

test('course pin remains from midnight through countdown and class, but not after the end', () => {
  const day = scenario(0, 'daily').days[0]!
  const cases = [
    { time: '00:00', status: 'later', statusLabel: '未开始', remaining: 480, bubbles: 1 },
    { time: '07:39', status: 'later', statusLabel: '未开始', remaining: 21, bubbles: 1 },
    { time: '07:40', status: 'soon', statusLabel: '即将开始', remaining: 20, bubbles: 1 },
    { time: '07:59', status: 'soon', statusLabel: '即将开始', remaining: 1, bubbles: 1 },
    { time: '08:00', status: 'active', statusLabel: '上课中', remaining: 0, bubbles: 1 },
    { time: '09:34', status: 'active', statusLabel: '上课中', remaining: 0, bubbles: 1 },
    { time: '09:35', status: 'ended', statusLabel: '已结束', remaining: 0, bubbles: 0 },
  ] as const

  for (const expected of cases) {
    const projection = projectDay(day, expected.time, catalog)
    const math = projection.rows.find((row) => row.id === 'a-daily-math')!
    assert.equal(math.status, expected.status, expected.time)
    assert.equal(math.statusLabel, expected.statusLabel, expected.time)
    assert.equal(math.remaining, expected.remaining, expected.time)
    assert.equal(math.place?.id, 'east9')
    assert.equal(math.scope, 'mapped')
    assert.equal(projection.bubbles.length, expected.bubbles, expected.time)
  }
})

test('timeline is chronological and all kind labels come from the registry', () => {
  const day = scenario(0, 'daily').days[0]!
  const projection = projectDay(day, '07:40', catalog)
  assert.deepEqual(projection.rows.map((row) => row.id), [
    'a-daily-math',
    'a-daily-study',
    'a-daily-run',
  ])
  assert.deepEqual(projection.rows.map((row) => row.status), ['soon', 'later', 'later'])
  assert.deepEqual(projection.rows.map((row) => row.kindLabel), ['课程', '活动', '活动'])
})

test('the bundled sample imports as ordinary course and activity records', () => {
  const projection = projectDay(sampleDay, '08:10', catalog)
  assert.deepEqual(projection.rows.map((row) => row.kind), ['course', 'activity'])
  assert.equal(projection.rows[0]!.place?.id, 'east9')
  assert.equal(projection.rows[1]!.place?.id, 'east9')
})

test('overlap keeps conflicts, groups one building, and orders active bubbles before soon-only bubbles', () => {
  const projection = projectDay(scenario(0, 'overlap').days[0]!, '09:00', catalog)
  assert.equal(projection.rows.length, 4)
  assert.deepEqual(projection.bubbles.map((bubble) => bubble.place.id), ['east9', 'track', 'canteen'])

  const east9 = projection.bubbles[0]!
  assert.deepEqual(east9.rows.map((row) => row.status), ['active', 'soon'])
  assert.deepEqual(east9.rows.map((row) => row.id), ['a-overlap-math', 'a-overlap-physics'])
  assert.equal(projection.bubbles[1]!.rows[0]!.id, 'a-overlap-run')
  assert.equal(projection.bubbles[2]!.rows[0]!.status, 'soon')
  assert.equal(projection.bubbles[2]!.rows[0]!.id, 'a-overlap-club-prep')
  assert.equal(projection.bubbles[2]!.rows[0]!.kind, 'activity')
})

test('unknown and outside locations stay on the timeline without invented bubbles', () => {
  const projection = projectDay(scenario(0, 'unmapped').days[0]!, '07:50', catalog)
  const unknown = projection.rows.find((row) => row.id === 'a-unmapped-unknown')!
  const outside = projection.rows.find((row) => row.id === 'a-unmapped-outside')!
  assert.equal(unknown.scope, 'unknown')
  assert.equal(unknown.place, null)
  assert.equal(outside.scope, 'outside')
  assert.equal(outside.place, null)
  assert.equal(unknown.status, 'soon')
  assert.equal(outside.status, 'soon')
  assert.deepEqual(projection.bubbles, [])
})

test('matching permits exact aliases and room suffixes but rejects lookalike building names', () => {
  const day: DayRecord = {
    date: '2026-12-11',
    inTerm: true,
    events: [
      { ...importedEvent('mapped-room'), locationRaw: '东九楼 D101' },
      { ...importedEvent('mapped-alias'), locationRaw: '东九' },
      { ...importedEvent('lookalike'), locationRaw: '东九公寓 101' },
      { ...importedEvent('outside'), locationRaw: '同济校区教学楼 101' },
      { ...importedEvent('blank'), locationRaw: '' },
    ],
  }
  const projection = projectDay(validateDay(day, catalog), '08:00', catalog)
  const byId = new Map(projection.rows.map((row) => [row.id, row]))
  assert.equal(byId.get('mapped-room')!.scope, 'mapped')
  assert.equal(byId.get('mapped-alias')!.place?.id, 'east9')
  assert.equal(byId.get('lookalike')!.scope, 'unknown')
  assert.equal(byId.get('outside')!.scope, 'outside')
  assert.equal(byId.get('blank')!.scope, 'unknown')
  assert.equal(projection.bubbles.length, 1)
  assert.equal(projection.bubbles[0]!.rows.length, 2)
})

test('physical lab and sports events pin the venue, not a course or a similarly named annex', () => {
  const events = ['科技楼 N203','逸夫科技大楼 N203','中心操场','科技楼宿舍','以学院为准',
    '科技楼北楼303、313和315','科技楼东300','精密重力测量（一期）N320-N323'].map((locationRaw,i) => ({
    ...importedEvent(`lab-${i}`), locationRaw, title:'大学物理实验',
  }))
  const projection = projectDay({...importedDay(), events}, '08:05', catalog)
  assert.deepEqual(projection.rows.map(r=>r.place?.id),
    ['building-way-98868572','building-way-98868572','centerfield',undefined,undefined,
     'building-way-98868572','building-way-98868572','building-way-1015415257'])
  assert.equal(projection.bubbles.length,3)
})

test('tennis uses the day’s explicit court and retains its address after the pin expires', () => {
  const date = '2026-12-12'
  const tennis = {course:'网球 三',location:'韵苑网球场',start_time:'14:00',end_time:'15:35'}
  const lessons = [tennis, {...tennis,location:'主校区 韵苑网球场（第３号场）',start_time:'16:00',end_time:'17:00'},
    {...tennis,location:'西网球场'}, {...tennis,location:'网球场'}, {...tennis,location:'韵苑网球场旁'},
    {...tennis,location:'同济韵苑网球场'}]
  const day=convertSchedule([{date,in_term:true,lessons,events:[]}],date,date,catalog).records.get(date)!
  const start=projectDay(day,'00:00',catalog)
  assert.equal(start.bubbles.length,2)
  const east=start.bubbles.find(b=>b.place.name==='韵苑网球场')!
  assert.deepEqual(east.rows.map(row=>row.start),['14:00','16:00'])
  assert.ok(start.bubbles.some(b=>b.place.anchor[0]<east.place.anchor[0]))
  assert.equal(start.rows.find(r=>r.locationRaw==='同济韵苑网球场')?.scope,'outside')
  for (const alias of ['华中科技大学东校区-网球场','东区网球场','东网球场']) {
    const byAlias=projectDay({...day,events:[{...importedEvent(),locationRaw:alias}]},'00:00',catalog)
    assert.equal(byAlias.rows[0]?.place?.id,east.place.id)
  }
  for (const [at,status] of [['13:39','later'],['13:40','soon'],['14:00','active'],['15:35','ended']]) {
    const row=projectDay(day,at!,catalog).rows.find(r=>r.locationRaw===tennis.location)!
    assert.equal(row.place?.id,east.place.id)
    assert.equal(row.status,status)
  }
  assert.deepEqual(projectDay(day,'15:35',catalog).bubbles[0]?.rows.map(row=>row.start),['16:00'])
  assert.deepEqual(projectDay(day,'17:00',catalog).bubbles,[])
})

test('the elective demo moves from a classroom to the lab, workshop, sports field and west campus', () => {
  const day = scenario(0, 'electives').days[0]!
  assert.deepEqual(projectDay(day,'00:00',catalog).bubbles.map(b=>b.place.id),
    ['east9','building-way-98868572','building-way-98865824','centerfield','west12'])
  for (const [time, place] of [['08:00','east9'], ['09:45','building-way-98868572'],
    ['14:00','building-way-98865824'], ['16:00','centerfield'], ['19:00','west12']] as const) {
    assert.equal(projectDay(day,time,catalog).bubbles[0]?.place.id,place)
  }
})

test('empty in-term and no-term fixtures both project to empty data for the controller to distinguish', () => {
  const inTerm = scenario(0, 'in-term-empty').days[0]!
  const noTerm = scenario(0, 'no-term').days[0]!
  assert.equal(inTerm.inTerm, true)
  assert.equal(noTerm.inTerm, false)
  assert.deepEqual(projectDay(inTerm, '12:00', catalog), { rows: [], bubbles: [] })
  assert.deepEqual(projectDay(noTerm, '12:00', catalog), { rows: [], bubbles: [] })
})

test('strict validation rejects semantic dates, times, invalid intervals, duplicate and unknown IDs', () => {
  for (const date of ['2026-02-29', '2026-13-01', '2026-01-32', '2026-1-01']) {
    const day = importedDay()
    day.date = date
    assert.throws(() => validateDay(day, catalog), /date/)
  }
  assert.doesNotThrow(() => validateDay({ ...importedDay(), date: '2024-02-29' }, catalog))

  for (const time of ['24:00', '08:60', '8:00', '08:00:00']) {
    const day = importedDay()
    day.events[0]!.start = time
    assert.throws(() => validateDay(day, catalog), /start/)
  }
  assert.throws(() => projectDay(importedDay(), '24:00', catalog), /time/)

  for (const [start, end] of [['08:00', '08:00'], ['09:35', '08:00']]) {
    const day = importedDay()
    day.events[0]!.start = start!
    day.events[0]!.end = end!
    assert.throws(() => validateDay(day, catalog), /结束时间/)
  }

  const duplicateEvents = importedDay()
  duplicateEvents.events.push({ ...importedEvent(), title: '重复 ID' })
  assert.throws(() => validateDay(duplicateEvents, catalog), /重复/)

  const unknownKind = importedDay()
  unknownKind.events[0]!.kind = 'not-registered'
  assert.throws(() => validateDay(unknownKind, catalog), /未知事项类型/)

  const legacyMeal = importedDay()
  legacyMeal.events[0]!.kind = 'meal'
  legacyMeal.events[0]!.title = '早餐'
  assert.throws(() => validateDay(legacyMeal, catalog), /未知事项类型 “meal”/)

  const unknownPlace = importedDay()
  unknownPlace.events[0]!.placeId = 'invented-place'
  assert.throws(() => validateDay(unknownPlace, catalog), /未知地图地点/)

  const duplicatePlaces = structuredClone(catalog)
  duplicatePlaces.places.push({ ...duplicatePlaces.places[0]!, aliases: [] })
  assert.throws(() => validateCatalog(duplicatePlaces), /重复/)

  const duplicateAccounts = structuredClone(fixtures)
  duplicateAccounts.accounts[1]!.id = duplicateAccounts.accounts[0]!.id
  assert.throws(() => validateFixtures(duplicateAccounts, catalog), /重复/)
  const reused = structuredClone(fixtures)
  reused.accounts[1]!.scenarios = structuredClone(reused.accounts[0]!.scenarios)
  assert.deepEqual(validateFixtures(reused, catalog).accounts[1]!.scenarios, reused.accounts[1]!.scenarios)
})

test('a future imported kind works through catalog data without domain special cases', () => {
  const extended = structuredClone(catalog)
  const futureKind: Kind = {
    id: 'volunteer',
    label: '志愿服务',
    activeLabel: '服务中',
    color: '#123456',
  }
  extended.kinds.push(futureKind)
  const validatedCatalog = validateCatalog(extended)
  const day = importedDay()
  day.events[0]!.kind = futureKind.id
  const validatedDay = validateDay(day, validatedCatalog)
  const row = projectDay(validatedDay, '08:00', validatedCatalog).rows[0]!
  assert.equal(row.kindLabel, '志愿服务')
  assert.equal(row.statusLabel, '服务中')
  assert.equal(row.color, '#123456')
})
