import test from 'node:test'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { open, readFile } from 'node:fs/promises'
import { addVenues } from '../scripts/dining-places.mjs'
import { diningGuides } from '../src/atlas/dining-guides.ts'
import { campusNotes } from '../src/atlas/featured-notes.ts'

const entries = [...campusNotes, ...diningGuides]

test('campus and restaurant guides link to the right kind of mapped venue, without synthetic engagement', async () => {
  const catalog = JSON.parse(await readFile(new URL('../src/static/data/catalog.json', import.meta.url)))
  // Restaurant anchors are derived from the model during packaging. Read only its JSON chunk.
  const file = await open(new URL('../../product/hust-campus.glb', import.meta.url))
  try {
    const header = Buffer.alloc(20)
    await file.read(header)
    const json = Buffer.alloc(header.readUInt32LE(12))
    await file.read(json)
    const glb = JSON.parse(json)
    addVenues(glb.scenes[glb.scene].extras, catalog)
  } finally {
    await file.close()
  }
  const places = new Map(catalog.places.map(p => [p.id, p]))
  const ids = new Set()
  for (const entry of entries) {
    assert.match(entry.id,/^guide-[a-zA-Z0-9-]{1,58}$/)
    assert.ok(!ids.has(entry.id),`Duplicate like target: ${entry.id}`)
    ids.add(entry.id)
    const place = places.get(entry.placeId)
    assert.ok(place, entry.title)
    assert.equal(Boolean(place.diningHall), Boolean(entry.meals), entry.title)
    assert.equal(new URL(entry.source.url).protocol, 'https:')
    assert.ok(entry.source.label && entry.title && entry.content)
    assert.ok(!('likes' in entry))
  }
})

test('two excerpts cannot reuse a source frame or the same photo under a different filename', async () => {
  const frames = new Set(), photos = new Set()
  for (const entry of entries) {
    const { hostname, pathname } = new URL(entry.source.url)
    if (hostname !== 'www.xiaohongshu.com') continue
    const { slide } = entry.source
    assert.ok(Number.isInteger(slide) && slide > 0, entry.title)
    const frame = `${pathname.split('/').at(-1)}-${slide}`
    assert.ok(!frames.has(frame), entry.title)
    frames.add(frame)
    assert.equal(entry.imageUrl, `static/notes/${frame}.webp`)
    const bytes = await readFile(new URL('../src/' + entry.imageUrl, import.meta.url))
    assert.equal(bytes.toString('ascii', 8, 12), 'WEBP')
    const hash = createHash('sha256').update(bytes).digest('hex')
    assert.ok(!photos.has(hash), entry.title)
    photos.add(hash)
  }
  assert.ok(photos.size > 1)
})
