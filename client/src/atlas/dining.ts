import type { Place } from './types'
import type { CampusPost } from './social'

export function venueKind(place: Place): '食堂' | '饭店' {
  return !place.id.startsWith('dining-') || /食堂$|^(友谊餐厅|震旦园教工餐厅|胡馨园餐厅|百盛园|同味堂|同福堂|同畅堂)$/.test(place.name) ? '食堂' : '饭店'
}

export interface DiningRecommendation {
  meal: string
  place: Place
  entry: CampusPost
}

const MEAL_WINDOWS = [
  { meal: '早餐', start: 6 * 60 + 30, end: 9 * 60, mention: /早餐|早饭|过早|早点[铺店摊]/ },
  { meal: '午餐', start: 11 * 60, end: 13 * 60 + 30, mention: /午餐|午饭|中饭|中午/ },
  { meal: '晚餐', start: 17 * 60, end: 19 * 60 + 30, mention: /晚餐|晚饭|晚上|夜宵|宵夜/ },
]

function mealAt(time: string) {
  const match = /^(\d{2}):(\d{2})$/.exec(time)
  if (!match) return null
  const hour = Number(match[1])
  const minute = Number(match[2])
  if (hour > 23 || minute > 59) return null
  const value = hour * 60 + minute
  return MEAL_WINDOWS.find(window => value >= window.start && value < window.end)
}

export function createDiningPicker(random: () => number = Math.random) {
  const recommendations = new Map<string, DiningRecommendation>()
  let catalog: Place[] | undefined
  const venues = new Map<string, Place>()
  return (date: string, time: string, places: Place[], posts: CampusPost[] = []): DiningRecommendation | null => {
    const window = mealAt(time)
    if (!window) return null
    if (places !== catalog) {
      catalog = places
      recommendations.clear()
      venues.clear()
      for (const place of places) if (place.diningHall && !place.unavailable) venues.set(place.id, place)
    }
    const { meal } = window
    const key = `${date}:${meal}`
    const cached = recommendations.get(key)
    const choicesFor = (managed:boolean) => {
      const byVenue = new Map<string,CampusPost[]>()
      for (const post of posts) {
        const id = post.diningPlaceId
        if (!id || post.category!=='dining' || Boolean(post.managed)!==managed || post.archived ||
            post.sentiment==='negative' || (!managed && post.own) || !venues.has(id)) continue
        const text = `${post.title ?? ''}\n${post.content}`
        if (/避雷|难吃|难喝|不好吃|不好喝|别去|不推荐|不建议|踩雷|停业|闭店|吃坏|拉肚子/.test(text)) continue
        if (post.meals?.length ? !post.meals.includes(meal) :
            !window.mention.test(text) && MEAL_WINDOWS.some(w=>w.mention.test(text))) continue
        const entries = byVenue.get(id)
        if (entries) entries.push(post)
        else byVenue.set(id,[post])
      }
      const photos:CampusPost[][] = [], text:CampusPost[][] = []
      for (const entries of byVenue.values()) {
        const illustrated = entries.filter(post=>post.imageUrl)
        if (illustrated.length) photos.push(illustrated)
        else text.push(entries)
      }
      return photos.length ? photos : text
    }
    let choices = choicesFor(false)
    if (!choices.length) choices = choicesFor(true)
    if (!choices.length) {
      recommendations.delete(key)
      return null
    }
    let entry:CampusPost | undefined
    if (cached) {
      const entries = choices.find(group=>group[0]!.diningPlaceId===cached.place.id)
      entry = entries?.find(post=>post.id===cached.entry.id)
      if (entry===cached.entry) return cached
    }
    if (!entry) {
      // Equal probability per venue, then per post within that venue.
      const draw = random()*choices.length
      const entries = choices[Math.floor(draw)]!
      entry = entries[Math.floor((draw%1)*entries.length)]!
    }
    const result = {meal,place:venues.get(entry.diningPlaceId!)!,entry}
    recommendations.set(key,result)
    return result
  }
}
