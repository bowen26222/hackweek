import type {
  AgendaEvent,
  Bubble,
  Catalog,
  DayRecord,
  Fixtures,
  Kind,
  Place,
  Projection,
  Row,
  Scope,
} from './types.ts'

import { pinAnchor } from '../../server/personal-event.ts'

const REMINDER_MINUTES = 20

type UnknownRecord = Record<string, unknown>

interface CatalogIndex {
  places: Map<string, Place>
  kinds: Map<string, Kind>
  aliases: Array<{ key: string; place: Place }>
  outsideAliases: string[]
}

const catalogIndexes = new WeakMap<Catalog, CatalogIndex>()

function fail(path: string, reason: string): never {
  throw new TypeError(`${path}: ${reason}`)
}

function objectAt(value: unknown, path: string): UnknownRecord {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    return fail(path, '必须是对象')
  }
  return value as UnknownRecord
}

function arrayAt(value: unknown, path: string): unknown[] {
  if (!Array.isArray(value)) return fail(path, '必须是数组')
  return value
}

function textAt(value: unknown, path: string, allowEmpty = false): string {
  if (typeof value !== 'string') return fail(path, '必须是字符串')
  if (!allowEmpty && value.trim().length === 0) return fail(path, '不能为空')
  return value
}

function idAt(value: unknown, path: string): string {
  const id = textAt(value, path)
  if (id !== id.trim()) return fail(path, '首尾不能包含空白字符')
  return id
}

function numberAt(value: unknown, path: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) return fail(path, '必须是有限数值')
  return value
}

function booleanAt(value: unknown, path: string): boolean {
  if (typeof value !== 'boolean') return fail(path, '必须是布尔值')
  return value
}

function claimId(ids: Set<string>, id: string, path: string): void {
  if (ids.has(id)) fail(path, `ID “${id}” 重复`)
  ids.add(id)
}

function validDate(value: unknown, path: string): string {
  const date = textAt(value, path)
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date)
  if (!match) return fail(path, '必须使用 YYYY-MM-DD 格式')

  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  if (year < 1 || month < 1 || month > 12) return fail(path, '不是有效日期')

  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0)
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
  if (day < 1 || day > days[month - 1]!) return fail(path, '不是有效日期')
  return date
}

function timeMinutes(value: unknown, path: string): number {
  const time = textAt(value, path)
  const match = /^(\d{2}):(\d{2})$/.exec(time)
  if (!match) return fail(path, '必须使用 HH:mm 格式')
  const hour = Number(match[1])
  const minute = Number(match[2])
  if (hour > 23 || minute > 59) return fail(path, '必须是 00:00–23:59 之间的有效时间')
  return hour * 60 + minute
}

function normalizeLocation(value: string): string {
  return value.normalize('NFKC').replace(/\s+/g, '').toLowerCase()
}

function buildIndex(catalog: Catalog): CatalogIndex {
  const aliases = catalog.places.flatMap((place) =>
    [place.name, ...place.aliases].map((alias) => ({ key: normalizeLocation(alias), place })),
  )
  aliases.sort((left, right) => right.key.length - left.key.length || compareText(left.key, right.key))
  return {
    places: new Map(catalog.places.map((place) => [place.id, place])),
    kinds: new Map(catalog.kinds.map((kind) => [kind.id, kind])),
    aliases,
    outsideAliases: catalog.outsideAliases.map(normalizeLocation).sort((a, b) => b.length - a.length),
  }
}

function indexFor(catalog: Catalog): CatalogIndex {
  let index = catalogIndexes.get(catalog)
  if (!index) {
    index = buildIndex(catalog)
    catalogIndexes.set(catalog, index)
  }
  return index
}

export function validateCatalog(input: unknown): Catalog {
  const raw = objectAt(input, 'catalog')
  const placeIds = new Set<string>()
  const kindIds = new Set<string>()

  const places = arrayAt(raw.places, 'catalog.places').map((value, index): Place => {
    const path = `catalog.places[${index}]`
    const place = objectAt(value, path)
    const id = idAt(place.id, `${path}.id`)
    claimId(placeIds, id, `${path}.id`)

    const anchorInput = arrayAt(place.anchor, `${path}.anchor`)
    if (anchorInput.length !== 3) fail(`${path}.anchor`, '必须包含 X、Y、Z 三个坐标')
    const anchor: [number, number, number] = [
      numberAt(anchorInput[0], `${path}.anchor[0]`),
      numberAt(anchorInput[1], `${path}.anchor[1]`),
      numberAt(anchorInput[2], `${path}.anchor[2]`),
    ]
    const focusDistance = numberAt(place.focusDistance, `${path}.focusDistance`)
    if (focusDistance <= 0) fail(`${path}.focusDistance`, '必须大于 0')

    return {
      id,
      name: textAt(place.name, `${path}.name`),
      ...(place.diningHall === undefined ? {} : {diningHall: booleanAt(place.diningHall, `${path}.diningHall`)}),
      ...(place.unavailable === undefined ? {} : {unavailable: booleanAt(place.unavailable, `${path}.unavailable`)}),
      anchor,
      focusDistance,
      aliases: arrayAt(place.aliases, `${path}.aliases`).map((alias, aliasIndex) =>
        textAt(alias, `${path}.aliases[${aliasIndex}]`),
      ),
    }
  })

  const kinds = arrayAt(raw.kinds, 'catalog.kinds').map((value, index): Kind => {
    const path = `catalog.kinds[${index}]`
    const kind = objectAt(value, path)
    const id = idAt(kind.id, `${path}.id`)
    claimId(kindIds, id, `${path}.id`)
    return {
      id,
      label: textAt(kind.label, `${path}.label`),
      activeLabel: textAt(kind.activeLabel, `${path}.activeLabel`),
      color: textAt(kind.color, `${path}.color`),
    }
  })

  const outsideAliases = arrayAt(raw.outsideAliases, 'catalog.outsideAliases').map((alias, index) =>
    textAt(alias, `catalog.outsideAliases[${index}]`),
  )

  const aliasOwners = new Map<string, string>()
  for (const place of places) {
    for (const alias of [place.name, ...place.aliases]) {
      const key = normalizeLocation(alias)
      const owner = aliasOwners.get(key)
      if (owner) fail('catalog.places', `地点别名 “${alias}” 同时指向 ${owner} 和 ${place.id}`)
      aliasOwners.set(key, place.id)
    }
  }
  const outsideKeys = new Set<string>()
  for (const alias of outsideAliases) {
    const key = normalizeLocation(alias)
    if (outsideKeys.has(key)) fail('catalog.outsideAliases', `范围外别名 “${alias}” 重复`)
    if (aliasOwners.has(key)) fail('catalog.outsideAliases', `别名 “${alias}” 不能同时属于已定位地点`)
    outsideKeys.add(key)
  }

  const catalog: Catalog = { places, kinds, outsideAliases }
  catalogIndexes.set(catalog, buildIndex(catalog))
  return catalog
}

export function validateDay(input: unknown, catalog: Catalog): DayRecord {
  const raw = objectAt(input, 'day')
  const index = indexFor(catalog)
  const date = validDate(raw.date, 'day.date')
  const inTerm = booleanAt(raw.inTerm, 'day.inTerm')
  const eventIds = new Set<string>()

  const events = arrayAt(raw.events, 'day.events').map((value, eventIndex): AgendaEvent => {
    const path = `day.events[${eventIndex}]`
    const event = objectAt(value, path)
    const id = idAt(event.id, `${path}.id`)
    claimId(eventIds, id, `${path}.id`)

    const kind = idAt(event.kind, `${path}.kind`)
    if (!index.kinds.has(kind)) fail(`${path}.kind`, `未知事项类型 “${kind}”`)

    const start = textAt(event.start, `${path}.start`)
    const end = textAt(event.end, `${path}.end`)
    const startMinutes = timeMinutes(start, `${path}.start`)
    const endMinutes = timeMinutes(end, `${path}.end`)
    if (endMinutes <= startMinutes) fail(path, '结束时间必须晚于开始时间，且事项必须位于同一天')

    const source = textAt(event.source, `${path}.source`)
    if (source !== 'fixture' && source !== 'bingyan') fail(`${path}.source`, '必须是 fixture 或 bingyan')

    let placeId: string | undefined
    if (event.placeId !== undefined) {
      placeId = idAt(event.placeId, `${path}.placeId`)
      if (!index.places.has(placeId)) fail(`${path}.placeId`, `未知地图地点 “${placeId}”`)
    }

    return {
      id,
      kind,
      title: textAt(event.title, `${path}.title`),
      start,
      end,
      locationRaw: textAt(event.locationRaw, `${path}.locationRaw`, true),
      source,
      ...(placeId === undefined ? {} : { placeId }),
    }
  })

  return { date, inTerm, events }
}

export function validateFixtures(input: unknown, catalog: Catalog): Fixtures {
  const raw = objectAt(input, 'fixtures')
  const date = validDate(raw.date, 'fixtures.date')
  const accountInput = arrayAt(raw.accounts, 'fixtures.accounts')
  if (!accountInput.length) fail('fixtures.accounts', '至少需要一个演示账号')

  const accountIds = new Set<string>()

  const accounts = accountInput.map((accountValue, accountIndex) => {
    const accountPath = `fixtures.accounts[${accountIndex}]`
    const account = objectAt(accountValue, accountPath)
    const id = idAt(account.id, `${accountPath}.id`)
    claimId(accountIds, id, `${accountPath}.id`)
    const scenarioInput = arrayAt(account.scenarios, `${accountPath}.scenarios`)
    if (scenarioInput.length === 0) fail(`${accountPath}.scenarios`, '至少需要一个场景')

    const scenarioIds = new Set<string>()
    const scenarios = scenarioInput.map((scenarioValue, scenarioIndex) => {
      const scenarioPath = `${accountPath}.scenarios[${scenarioIndex}]`
      const scenario = objectAt(scenarioValue, scenarioPath)
      const scenarioId = idAt(scenario.id, `${scenarioPath}.id`)
      claimId(scenarioIds, scenarioId, `${scenarioPath}.id`)
      const dayInput = arrayAt(scenario.days, `${scenarioPath}.days`)
      if (dayInput.length === 0) fail(`${scenarioPath}.days`, '至少需要一天数据')

      const dayDates = new Set<string>()
      const days = dayInput.map((dayValue, dayIndex) => {
        const day = validateDay(dayValue, catalog)
        if (dayDates.has(day.date)) fail(`${scenarioPath}.days[${dayIndex}].date`, `日期 “${day.date}” 重复`)
        dayDates.add(day.date)
        return day
      })

      const initialTime = textAt(scenario.initialTime, `${scenarioPath}.initialTime`)
      timeMinutes(initialTime, `${scenarioPath}.initialTime`)
      return {
        id: scenarioId,
        label: textAt(scenario.label, `${scenarioPath}.label`),
        hint: textAt(scenario.hint, `${scenarioPath}.hint`),
        initialTime,
        days,
      }
    })

    return {
      id,
      nickname: textAt(account.nickname, `${accountPath}.nickname`),
      scenarios,
    }
  })

  return { date, accounts }
}

function matchesLocation(location: string, alias: string): boolean {
  if (location === alias) return true
  if (!location.startsWith(alias)) return false
  const suffix = location.slice(alias.length)
  if (/(?:球场|体育馆|球馆|游泳馆|球类馆)$/.test(alias) && /^\(?第?[一二三四五六七八九十\d]{1,3}号?(?:场地?|球场|号|楼|层)\)?$/.test(suffix)) return true
  // Only an explicit room suffix extends a building name; similar names never fuzzy-match.
  return /^[#\-—–_:：]*[（(]?(?:教室)?[a-z]{0,4}[-—–_]?\d{1,4}[a-z]?(?:[-—–_/、和][a-z]{0,4}\d{1,4}[a-z]?)*(?:教室|室|楼)?[）)]?$/.test(suffix)
}

function locate(event: AgendaEvent, index: CatalogIndex): { place: Place | null; scope: Scope } {
  if (event.placeId !== undefined) {
    if (event.source==='personal') {
      const anchor = pinAnchor(event.placeId)
      if (anchor) return {scope:'mapped', place:{id:event.placeId, name:event.locationRaw || '日程地点',anchor,aliases:[],focusDistance:125}}
    }
    const place = index.places.get(event.placeId) ?? null
    return { place, scope: place ? 'mapped' : 'unknown' }
  }

  const raw = normalizeLocation(event.locationRaw)
  const location = raw.replace(/^(?:华中科技大学[-·]?)?(?:\(?主校区\)?[-·]?)?/, '')
  if (!location) return { place: null, scope: 'unknown' }
  if (/同济|网安基地|网络空间安全基地|军山校区/.test(raw) || index.outsideAliases.some((alias) => matchesLocation(location, alias))) {
    return { place: null, scope: 'outside' }
  }
  const match = index.aliases.find(({key}) => matchesLocation(location, key) || (raw !== location && matchesLocation(raw, key)))
  return match ? { place: match.place, scope: 'mapped' } : { place: null, scope: 'unknown' }
}

// Use the entire import, independent of the selected day and reminder window.
export function coursePlaceIds(days: Iterable<DayRecord>, catalog: Catalog): Set<string> {
  const index = indexFor(catalog)
  const ids = new Set<string>()
  for (const day of days) {
    for (const event of day.events) {
      if (event.kind !== 'course') continue
      const { place } = locate(event, index)
      if (place) ids.add(place.id)
    }
  }
  return ids
}

function compareText(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0
}

function compareChronologically(left: Row, right: Row): number {
  return compareText(left.start, right.start) || compareText(left.end, right.end) || compareText(left.id, right.id)
}

function compareBubbleRows(left: Row, right: Row): number {
  const rank = (row: Row) => row.status === 'active' ? 0 : 1
  return rank(left) - rank(right) || compareChronologically(left, right)
}

export function projectDay(day: DayRecord, time: string, catalog: Catalog): Projection {
  // HH:mm fields are Beijing civil time; arithmetic must not depend on the host timezone.
  const now = timeMinutes(time, 'time')
  const index = indexFor(catalog)

  const rows = day.events.map((event): Row => {
    const start = timeMinutes(event.start, `day.events.${event.id}.start`)
    const end = timeMinutes(event.end, `day.events.${event.id}.end`)
    const status: Row['status'] = now >= end
      ? 'ended'
      : now >= start
        ? 'active'
        : now >= start - REMINDER_MINUTES
          ? 'soon'
          : 'later'
    const kind = index.kinds.get(event.kind)
    if (!kind) fail(`day.events.${event.id}.kind`, `未知事项类型 “${event.kind}”`)
    const { place, scope } = locate(event, index)
    const statusLabel = status === 'active'
      ? kind.activeLabel
      : status === 'soon'
        ? '即将开始'
        : status === 'ended'
          ? '已结束'
          : '未开始'

    return {
      ...event,
      status,
      statusLabel,
      remaining: status === 'later' || status === 'soon' ? start - now : 0,
      place,
      scope,
      kindLabel: kind.label,
      color: kind.color,
    }
  })

  rows.sort(compareChronologically)
  const groups = new Map<string, Bubble>()
  for (const row of rows) {
    if (!row.place || row.status === 'ended' || (row.status === 'later' && row.kind !== 'course')) continue
    let bubble = groups.get(row.place.id)
    if (!bubble) {
      bubble = { id: row.place.id, place: row.place, rows: [] }
      groups.set(row.place.id, bubble)
    }
    bubble.rows.push(row)
  }

  const bubbles = [...groups.values()]
  for (const bubble of bubbles) bubble.rows.sort(compareBubbleRows)
  bubbles.sort((left, right) => {
    const leftRank = left.rows.some((row) => row.status === 'active') ? 0 : 1
    const rightRank = right.rows.some((row) => row.status === 'active') ? 0 : 1
    return leftRank - rightRank
      || compareChronologically(left.rows[0]!, right.rows[0]!)
      || compareText(left.place.id, right.place.id)
  })

  return { rows, bubbles }
}
