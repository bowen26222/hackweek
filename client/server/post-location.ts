// Shared by the browser preview and the write API. Coordinates are local GLB metres, never latitude/longitude.
export interface PostSite {
  id: string
  name: string
  anchor: [number, number, number]
  focusDistance: number
  aliases: string[]
  walls?: number[]
}
export interface PostMap {
  bounds: [number, number, number, number]
  sites: PostSite[]
}
export interface PostFix { x: number; z: number; virtual: boolean }
const GRID = 5
const NEAR = 15

export function publicFix(map: PostMap, x: number, z: number, virtual: boolean): PostFix | null {
  const [west, north, east, south] = map.bounds
  if (!Number.isFinite(x) || !Number.isFinite(z) || typeof virtual !== 'boolean' ||
      x < west || x > east || z < north || z > south) return null
  const grid = (n:number, lo:number, hi:number) => GRID * Math.max(Math.ceil(lo/GRID), Math.min(Math.floor(hi/GRID), Math.round(n/GRID)))
  return {x:grid(x,west,east), z:grid(z,north,south), virtual}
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

export function postPlaceId(map:PostMap, {x,z}:PostFix) {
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
