import type { CampusPost } from './social'
import type { Place } from './types'

// The server supplies today's top five and candidates in reverse posting order.
// Keep the chosen ID through background polls and camera/position changes.
export function createFeedPicker(random = Math.random) {
  let featured = ''
  return (top: CampusPost[], nearby: CampusPost[], sites: Map<string,Place>, point: Place['anchor'] | null, approximate = false) => {
    const popular = top.find(post=>post.id===featured) ?? top[Math.floor(random()*Math.min(top.length,5))]
    featured = popular?.id ?? ''
    const feed:CampusPost[] = popular ? [{...popular,recommendation:'popular'}] : []
    if (!point) {
      const limit = feed.length + 3
      for (const post of nearby) {
        if (post.id !== featured) feed.push({...post,recommendation:'recent'})
        if (feed.length === limit) break
      }
      return feed
    }
    const closest:{post:CampusPost; squared:number}[] = []
    for (const post of nearby) {
      if (post.id===featured) continue
      const anchor = sites.get(post.placeId)?.anchor
      let x:number, z:number
      if (anchor) [x,,z] = anchor
      else {
        const match = /^point:(-?\d+):(-?\d+)$/.exec(post.placeId)
        if (!match) continue
        x = Number(match[1]); z = Number(match[2])
      }
      const squared = (x-point[0])**2+(z-point[2])**2
      let at = closest.length
      while (at && squared<closest[at-1].squared) at--
      if (at>=3) continue
      closest.splice(at,0,{post,squared})
      if (closest.length>3) closest.pop()
    }
    for (const {post,squared} of closest) feed.push({...post,recommendation:'nearby',distance:approximate ? undefined : Math.round(Math.sqrt(squared))})
    return feed
  }
}
