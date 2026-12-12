import { writeFile } from 'node:fs/promises'
import { projectWGS84 } from '../src/atlas/campus-geo.ts'
import { campusRings } from '../src/atlas/campus-boundary.ts'

// The atlas tags ranges of POSITION vertices, not ranges of triangle indices.
async function wallEdges(file, glb, binaryOffset) {
  const result = new Map()
  async function buffer(index) {
    const accessor = glb.accessors[index], view = glb.bufferViews[accessor.bufferView]
    const Type = {5121:Uint8Array,5123:Uint16Array,5125:Uint32Array,5126:Float32Array}[accessor.componentType]
    const size = accessor.type === 'VEC3' ? 3 : 1
    if (view.byteStride && view.byteStride !== size*Type.BYTES_PER_ELEMENT) throw Error('Unexpected interleaved campus geometry')
    const data = new Type(accessor.count * size)
    await file.read(data, 0, data.byteLength, binaryOffset+(view.byteOffset??0)+(accessor.byteOffset??0))
    return data
  }
  for (const mesh of glb.meshes) for (const primitive of mesh.primitives) {
    const runs = primitive.extras?.atlasRuns
    if (!runs || !['wall','djwall','diningwall','glass'].includes(glb.materials[primitive.material].name)) continue
    const xyz = await buffer(primitive.attributes.POSITION)
    const vertices = primitive.indices === undefined ? null : await buffer(primitive.indices)
    const ids = new Array(xyz.length/3)
    let start = 0
    for (const [end,id] of runs) { ids.fill(id,start,end); start=end }
    for (let i=0; i<(vertices?.length ?? ids.length); i+=3) {
      const a=vertices?.[i]??i, b=vertices?.[i+1]??i+1, c=vertices?.[i+2]??i+2
      const id=ids[a]
      if (!id || ids[b]!==id || ids[c]!==id) continue
      // Only one of the two wall triangles has an upper edge.
      const [p,q,r]=[a*3,b*3,c*3].sort((u,v)=>xyz[v+1]-xyz[u+1])
      if (xyz[r+1] >= xyz[q+1] - 0.001) continue
      const edge=[xyz[p],xyz[p+2],xyz[q],xyz[q+2]].map(n=>Math.round(n*100)/100)
      if (edge[0]===edge[2] && edge[1]===edge[3]) continue
      if (!result.has(id)) result.set(id,[])
      result.get(id).push(...edge)
    }
  }
  return result
}

export async function writePostMap(file, glb, binaryOffset, catalog, out) {
  const scene=glb.scenes[glb.scene].extras
  const [west,south,east,north]=scene.sourceBoundsWGS84
  const bounds=[...projectWGS84(west,north), ...projectWGS84(east,south)]
  const landmarks=new Map(Object.entries(scene.landmarks).map(([id,l])=>[`${l.osm_type}/${l.osm_id}`,id]))
  const existing=new Map(catalog.places.map(p=>[p.id,p]))
  const edges=await wallEdges(file,glb,binaryOffset)
  const sites=[]
  for (const f of Object.values(scene.atlasFeatures)) {
    if (!f.name || /^未命名/.test(f.name)) continue
    const suffix=f.id.replace('/','-')
    const original=existing.get(landmarks.get(f.id)) ?? existing.get(`building-${suffix}`) ?? existing.get(`dining-${suffix}`)
    const site=original ?? {id:`atlas-${suffix}`,name:f.name,anchor:f.center,focusDistance:f.focusDistance,aliases:[]}
    sites.push({...site, walls:edges.get(f.id)})
  }
  await writeFile(out,JSON.stringify({bounds,boundary:campusRings,sites}))
}
