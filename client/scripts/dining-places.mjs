import { open, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { writePostMap } from './post-places.mjs'

// Reuse the orange POIs from this exact model; no second coordinate database.
export async function includeDiningPlaces(modelFile, catalogFile) {
  const file = await open(modelFile, 'r')
  try {
    const header = Buffer.alloc(20)
    await file.read(header)
    const json = Buffer.alloc(header.readUInt32LE(12))
    await file.read(json)
    const glb = JSON.parse(json.toString('utf8'))
    const catalog = JSON.parse(await readFile(catalogFile, 'utf8'))
    addVenues(glb.scenes[glb.scene].extras, catalog)
    await writePostMap(file, glb, 28 + json.length, catalog, path.join(path.dirname(catalogFile), 'post-places.json'))
    await writeFile(catalogFile, JSON.stringify(catalog))
  } finally {
    await file.close()
  }
}

export function addVenues(scene, catalog) {
  const existing = new Set(Object.values(scene.landmarks).map(p => `${p.osm_type}/${p.osm_id}`))
  const names = new Set(catalog.places.flatMap(p => [p.name, ...p.aliases]))
  const venues = Object.values(scene.atlasFeatures).filter(p => p.category === 'dining' && !existing.has(p.id) &&
    !names.has(p.name) && p.name && !/^(未命名.*|学生食堂|食堂|餐厅)$/.test(p.name))
  const branches = new Map()
  for (const p of venues) branches.set(p.name, (branches.get(p.name) ?? 0) + 1)
  const reference = catalog.places.slice()
  for (const p of venues) {
    const [x, , z] = p.center
    let name = p.name
    if (branches.get(name) > 1) {
      const distance = place => Math.hypot(x - place.anchor[0], z - place.anchor[2])
      const nearest = reference.reduce((a,b) => distance(a) < distance(b) ? a : b)
      name += `（距${nearest.name}约${Math.round(distance(nearest))}米）`
    }
    catalog.places.push({id: `dining-${p.id.replace('/', '-')}`, name, anchor:p.center,
      focusDistance:p.focusDistance, aliases:[], diningHall:true, ...(p.unavailable ? {unavailable:true} : {})})
  }
}
