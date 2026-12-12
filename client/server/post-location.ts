// Shared by the browser preview and the write API. Coordinates are local GLB metres, never latitude/longitude.
export interface PostSite {
  id: string
  name: string
  anchor: [number, number, number]
  focusDistance: number
  aliases: string[]
  walls?: number[]
}
type Boundary = [number,number][][]
export interface PostMap {
  bounds: [number, number, number, number]
  boundary?: Boundary
  sites: PostSite[]
}
export interface PostFix { x: number; z: number; virtual: boolean; radius?: number }
export const BUILDING_RADIUS = 40
export const AREA_RADIUS = 200
const NEAR = 15

// Even-odd rings include campus exclusions. For area posts the uncertainty
// circle must not intersect any edge, including a corner of an inner ring.
export function withinCampus(rings:Boundary, x:number, z:number, radius=0) {
  let inside=false
  for (const ring of rings) {
    let [ax,az]=ring[ring.length-1]!
    for (const [bx,bz] of ring) {
      if ((az>z)!==(bz>z) && x < ax+(z-az)*(bx-ax)/(bz-az)) inside=!inside
      if (radius) {
        const dx=bx-ax, dz=bz-az
        const t=Math.max(0,Math.min(1,((x-ax)*dx+(z-az)*dz)/(dx*dx+dz*dz || 1)))
        if ((ax+t*dx-x)**2+(az+t*dz-z)**2 <= radius**2) return false
      }
      ax=bx; az=bz
    }
  }
  return inside
}

// Check the measurement locally, then also check the coarser centre that
// the server will receive. Neither the unrounded point nor a building is sent.
export function areaCentre(rings:Boundary, x:number, z:number, radius:number) {
  if (!Number.isFinite(radius) || radius<=BUILDING_RADIUS || radius>AREA_RADIUS) return null
  const x50=Math.round(x/50)*50, z50=Math.round(z/50)*50
  if (!withinCampus(rings,x50,z50,radius)) return null
  if ((x!==x50 || z!==z50) && !withinCampus(rings,x,z,radius)) return null
  return {x:x50,z:z50}
}

export function publicFix(map: PostMap, x: number, z: number, virtual: boolean, radius?:number): PostFix | null {
  const [west, north, east, south] = map.bounds
  if (!Number.isFinite(x) || !Number.isFinite(z) || typeof virtual !== 'boolean' ||
      x < west || x > east || z < north || z > south) return null
  if (radius!==undefined) {
    if (virtual || !map.boundary) return null
    const centre=areaCentre(map.boundary,x,z,radius)
    return centre && {...centre,virtual,radius}
  }
  const grid = (n:number, lo:number, hi:number) => 5 * Math.max(Math.ceil(lo/5), Math.min(Math.floor(hi/5), Math.round(n/5)))
  const fix={x:grid(x,west,east), z:grid(z,north,south), virtual}
  if (map.boundary && (!withinCampus(map.boundary,x,z) || !withinCampus(map.boundary,fix.x,fix.z))) return null
  return fix
}

// Even-odd containment also handles courtyards and buildings with separate wings.
function distanceSquared(walls:number[], x:number, z:number) {
  let nearest = Infinity, inside = false
  let left = Infinity, right = -Infinity
  for (let i=0; i<walls.length; i+=4) {
    const ax=walls[i], az=walls[i+1], bx=walls[i+2], bz=walls[i+3]
    const dx=bx-ax, dz=bz-az
    left=Math.min(left,ax,bx); right=Math.max(right,ax,bx)
    if ((az>z)!==(bz>z) && x < ax+(z-az)*dx/dz) inside=!inside
    const u=Math.max(0,Math.min(1,((x-ax)*dx+(z-az)*dz)/(dx*dx+dz*dz)))
    nearest=Math.min(nearest,(ax+u*dx-x)**2+(az+u*dz-z)**2)
  }
  return inside && x>=left && x<=right ? 0 : nearest
}

export function postPlaceId(map:PostMap, {x,z,radius}:PostFix) {
  if (radius!==undefined) return `point:${x}:${z}`
  let best = NEAR**2, tie = Infinity, id = ''
  for (const site of map.sites) {
    const centre = (site.anchor[0]-x)**2 + (site.anchor[2]-z)**2
    const distance = site.walls ? distanceSquared(site.walls,x,z) : centre
    if (distance<best || (distance===best && centre<tie)) {
      best=distance; tie=centre; id=site.id
    }
  }
  return id || `point:${x}:${z}`
}
