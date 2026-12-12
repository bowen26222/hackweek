import type { CampusPost } from './social'
import type { Place } from './types'

// Permanent storage (including bookmarks) does not make a review an all-day map pin.
// Classify by the post, not its location: a lost campus card at a canteen is still a notice.
export function generalPosts(...sources: CampusPost[][]) {
  const result=new Map<string,CampusPost>()
  for (const list of sources) for (const post of list) {
    if (post.category==='general' && !result.has(post.id)) result.set(post.id,post)
  }
  return [...result.values()]
}

// A post's uniform key stays fixed until reroll; only its distance weight changes.
export function createFeedPicker(random = Math.random) {
  const randomKeys = new Map<string,number>()
  return (top: CampusPost[], nearby: CampusPost[], sites: Map<string,Place>, point: Place['anchor'] | null, approximate = false) => {
    const feed:CampusPost[] = []
    const selected = new Set<string>()
    for (const post of top) {
      if (selected.has(post.id)) continue
      selected.add(post.id)
      feed.push({...post,recommendation:'popular'})
      if (feed.length===3) break
    }
    if (!point) {
      let recent = 0
      for (const post of nearby) {
        if (selected.has(post.id)) continue
        selected.add(post.id)
        feed.push({...post,recommendation:'recent'})
        if (++recent===3) break
      }
      return feed
    }
    const closest:{post:CampusPost; distance:number; score:number}[] = []
    for (const post of nearby) {
      if (selected.has(post.id)) continue
      selected.add(post.id)
      const anchor = sites.get(post.placeId)?.anchor
      let x:number, z:number
      if (anchor) [x,,z] = anchor
      else {
        const match = /^point:(-?\d+):(-?\d+)$/.exec(post.placeId)
        if (!match) continue
        x = Number(match[1]); z = Number(match[2])
      }
      const distance = Math.hypot(x-point[0],z-point[2])
      let key = randomKeys.get(post.id)
      if (key===undefined) {
        key = random()
        randomKeys.set(post.id,key)
      }
      // Exponential race keys give weighted sampling without replacement.
      // The weight is 1 / (1 + distance), so closer posts rank higher on average.
      const score = key**(1+distance)
      let at = closest.length
      while (at) {
        const previous = closest[at-1]!
        if (previous.score>score || (previous.score===score && previous.distance<=distance)) break
        at--
      }
      if (at>=3) continue
      closest.splice(at,0,{post,distance,score})
      if (closest.length>3) closest.pop()
    }
    for (const {post,distance} of closest) feed.push({...post,recommendation:'nearby',distance:approximate ? undefined : Math.round(distance)})
    return feed
  }
}
