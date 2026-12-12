import type { Place } from './types'
import type { CampusPost } from './social'
import { guidesByPlace, type DiningGuide } from './dining-guides.ts'

export function venueKind(place: Place): '食堂' | '饭店' {
  return !place.id.startsWith('dining-') || /食堂$|^(友谊餐厅|震旦园教工餐厅|胡馨园餐厅|百盛园|同味堂|同福堂|同畅堂)$/.test(place.name) ? '食堂' : '饭店'
}

export interface DiningRecommendation {
  meal: string
  place: Place
  entry: CampusPost | DiningGuide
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
  const guides = new Map<string, DiningGuide[][]>()
  return (date: string, time: string, places: Place[], posts: CampusPost[] = []): DiningRecommendation | null => {
    const window = mealAt(time)
    if (!window) return null
    if (places !== catalog) {
      catalog = places
      recommendations.clear()
      venues.clear()
      for (const place of places) if (place.diningHall && !place.unavailable) venues.set(place.id, place)
      guides.clear()
      for (const { meal } of MEAL_WINDOWS) {
        const photos: DiningGuide[][] = [], text: DiningGuide[][] = []
        for (const [id, menu] of guidesByPlace) {
          if (!venues.has(id)) continue
          const eligible = menu.filter(g => g.meals.includes(meal))
          if (!eligible.length) continue
          const illustrated = eligible.filter(g => g.imageUrl)
          if (illustrated.length) photos.push(illustrated)
          else text.push(eligible)
        }
        guides.set(meal, photos.length ? photos : text)
      }
    }
    const { meal } = window
    const key = `${date}:${meal}`
    const cached = recommendations.get(key)
    const candidates = new Map<string, CampusPost>()
    // Feed order is likes, then freshness. Don't let a busy venue crowd out the rest.
    for (const post of posts) {
      const id = post.diningPlaceId
      if (!id || post.category !== 'dining' || post.sentiment==='negative' || post.own || !venues.has(id) || candidates.has(id)) continue
      if (/避雷|难吃|难喝|不好吃|不好喝|别去|不推荐|不建议|踩雷|停业|闭店|吃坏|拉肚子/.test(post.content)) continue
      if (!window.mention.test(post.content) && MEAL_WINDOWS.some(w => w.mention.test(post.content))) continue
      candidates.set(id, post)
    }
    let entry: CampusPost | DiningGuide
    if (candidates.size) {
      const current = cached && candidates.get(cached.place.id)
      if (cached && current === cached.entry) return cached
      entry = current ?? Array.from(candidates.values())[Math.floor(random() * candidates.size)]!
    } else {
      if (cached && 'source' in cached.entry) return cached
      const choices = guides.get(meal)!
      if (!choices.length) return null
      // Equal probability per venue, then per dish within that venue.
      const draw = random() * choices.length
      const dishes = choices[Math.floor(draw)]!
      entry = dishes[Math.floor((draw % 1) * dishes.length)]!
    }
    const place = venues.get('source' in entry ? entry.placeId : entry.diningPlaceId!)!
    const result = { meal, place, entry }
    recommendations.set(key, result)
    return result
  }
}
