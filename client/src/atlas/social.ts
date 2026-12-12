import { computed, onMounted, onUnmounted, reactive, readonly, ref, shallowRef, watch } from 'vue'
import { createFeedPicker, generalPosts } from './recommendations.ts'
import { postPlaceId, publicFix, type PostMap } from '../../server/post-location.ts'
import { terrainHeight } from './campus-geo.ts'
import { asset, jsonFrom } from './sources.ts'
import type { CampusGPS } from './location'
import type { BingyanConnection, Place } from './types'

export interface CampusPost {
  id: string
  placeId: string
  virtual?: boolean
  managed?: boolean
  title?: string
  credit?: string
  meals?: string[]
  category: 'general' | 'dining'
  diningPlaceId?: string
  content: string
  imageUrl?: string
  createdAt: string
  likes: number
  liked: boolean
  likedAt?: string
  bookmarked: boolean
  own: boolean
  archived?: boolean
  sentiment?: 'positive' | 'negative'
  recommendation?: 'popular' | 'nearby' | 'recent'
  distance?: number
}

const MAX_CONTENT = 180
const POLL_INTERVAL = 10_000
const REQUEST_TIMEOUT = 8_000

const STATIC_SITE_ERROR = '此页面没有留言接口。请在解压目录运行 node serve.mjs，打开服务显示的网址。'

class ServiceUnavailable extends Error {}
class LoginRequired extends Error {}

function isPost(value: unknown): value is CampusPost {
  if (!value || typeof value !== 'object') return false
  const post = value as Partial<CampusPost>
  return typeof post.id === 'string' && !!post.id && typeof post.placeId === 'string'
    && typeof post.content === 'string' && typeof post.createdAt === 'string'
    && (post.category === 'general' || (post.category === 'dining' && typeof post.diningPlaceId === 'string'))
    && (post.imageUrl === undefined || post.imageUrl === `/api/social/posts/${encodeURIComponent(post.id)}/image`)
    && typeof post.likes === 'number' && Number.isInteger(post.likes) && post.likes >= 0
    && typeof post.liked === 'boolean' && typeof post.bookmarked === 'boolean' && typeof post.own === 'boolean'
}

export type LoginChallenge = Extract<BingyanConnection,{status:'pending'}> & {retryAfter:number}
export type ReviewCounts = Record<string,{positive:number;negative:number}>
type Preferences = Record<'courses'|'dining'|'posts',boolean>
type Reply = {
  username?: unknown; viewer?: unknown; scheduleAccess?: boolean; posts?: unknown; dining?: unknown
  preferences?: Partial<Preferences>
  managed?: unknown
  mine?: unknown; liked?:unknown; post?: unknown; error?: { message?: string }; nearby?: unknown
  bookmarks?:unknown; reviews?:unknown; reviewCounts?:ReviewCounts; venue?:string
} & Partial<LoginChallenge>

async function requestJson(controller: AbortController, path: string, method: 'GET' | 'POST' | 'PUT', body?: object, viewer?: string) {
  const timer = window.setTimeout(() => controller.abort(), path === 'bingyan/check' ? 22000 : REQUEST_TIMEOUT)
  try {
    const response = await fetch(`/api/social/${path}`, {
      method, credentials: 'same-origin', mode: 'same-origin', cache: 'no-store',
      keepalive: path === 'preferences',
      signal: controller.signal,
      headers: {
        ...(body && !(body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}),
        ...(viewer ? { 'X-Campus-Viewer': viewer } : {}),
      },
      body: body instanceof FormData ? body : body && JSON.stringify(body),
    })
    if (!response.headers.get('content-type')?.includes('application/json')) {
      throw new ServiceUnavailable(STATIC_SITE_ERROR)
    }
    const data: Reply | null = await response.json()
    if (response.status === 404 && method !== 'PUT') throw new ServiceUnavailable(STATIC_SITE_ERROR)
    if (!response.ok) {
      const message = data?.error?.message || `留言请求失败（${response.status}）。`
      if (response.status === 401 && viewer) throw new LoginRequired(message)
      throw response.status >= 500 ? new ServiceUnavailable(message) : new Error(message)
    }
    if (!data || response.status !== (path === 'posts' ? 201 : 200)) {
      throw new ServiceUnavailable('留言服务未返回有效回执。')
    }
    return data
  } catch (cause) {
    if (controller.signal.aborted) {
      throw new ServiceUnavailable(path === 'posts' ? '未收到发布回执，请重连后先查看「我的留言」。' : '连接超时，请重试。')
    }
    if (cause instanceof TypeError) throw new ServiceUnavailable('无法连接留言服务，请检查网络或服务是否启动。')
    if (cause instanceof SyntaxError) throw new ServiceUnavailable('留言服务返回的数据格式异常。')
    throw cause
  } finally {
    window.clearTimeout(timer)
  }
}

function pointPlace(id: string, landmarks: Iterable<Place>): Place | undefined {
  const match = /^point:(-?\d+):(-?\d+)$/.exec(id)
  if (!match) return
  const x=Number(match[1]), z=Number(match[2])
  let nearest: Place | undefined, distance=Infinity
  for (const place of landmarks) {
    const d=(place.anchor[0]-x)**2+(place.anchor[2]-z)**2
    if (d<distance) { nearest=place; distance=d }
  }
  if (!nearest) return
  // A landmark describes the point, but never moves it to the building.
  const name=distance<=100**2 ? `${nearest.name}附近` : `距${nearest.name}约${Math.round(Math.sqrt(distance)/10)*10}米`
  return { id, name, anchor:[x,terrainHeight(x,z)+1,z], aliases:[], focusDistance:125 }
}

export function useSocial(places: () => Place[], gps: CampusGPS) {
  const postMap = shallowRef<PostMap>()
  const mapError = ref('')
  let mapRequest: AbortController | undefined
  // Browsing a post must not wait for the much larger address index. Only
  // resolving a new public address requires this file.
  async function loadAddresses() {
    if (postMap.value || mapRequest) return
    const request = mapRequest = new AbortController()
    const timeout = window.setTimeout(() => request.abort(), REQUEST_TIMEOUT)
    try {
      const map = await jsonFrom(asset('data/post-places.json'),request.signal) as PostMap
      if (mapRequest === request) {
        postMap.value = map
        mapError.value = ''
      }
    } catch {
      if (mapRequest === request) mapError.value = '地点数据加载失败'
    } finally {
      window.clearTimeout(timeout)
      mapRequest = undefined
    }
  }
  const posts = ref<CampusPost[]>([])
  const reviews = ref<CampusPost[]>([])
  const own = ref<CampusPost[]>([])
  const likes = ref<CampusPost[]>([])
  const managed = ref<CampusPost[]>([])
  const saved = ref<CampusPost[]>([])
  const nearby = ref<CampusPost[]>([])
  const venueReviews = ref<CampusPost[]>([])
  const venue = ref('')
  const reviewCounts = shallowRef<ReviewCounts>({})
  const loadingReviews = ref(false)
  const pick = shallowRef(createFeedPicker())
  const reroll = () => { pick.value = createFeedPicker() }
  const scheduleAccess = ref(false)
  const known = computed(() => {
    const index = new Map(places().map(place => [place.id,place]))
    for (const site of postMap.value?.sites ?? []) index.set(site.id,site)
    return index
  })
  const socialPlaces = computed(() => {
    const all = new Map(known.value)
    for (const list of [recent.value, posts.value, managed.value, reviews.value, own.value, likes.value, saved.value, venueReviews.value]) for (const {placeId} of list) {
      if (all.has(placeId)) continue
      const place = pointPlace(placeId,known.value.values())
      if (place) all.set(placeId,place)
    }
    return [...all.values()]
  })
  function planPlace([x,y,z]:Place['anchor']): Place {
    const map=postMap.value
    const id=`pin:${Math.round(x*10)}:${Math.round(y*10)}:${Math.round(z*10)}`
    const site=map && known.value.get(postPlaceId(map,{x,z,virtual:false}))
    const name=site?.name ?? pointPlace(`point:${Math.round(x)}:${Math.round(z)}`,known.value.values())?.name ?? '日程地点'
    return {id,name,anchor:[x,y,z],aliases:[],focusDistance:125}
  }
  const address = computed(() => {
    const map=postMap.value, point=gps.point.value ?? gps.approximate.value
    if (!map || !point) return
    const radius=gps.point.value ? undefined : gps.accuracy.value
    if (radius===null) return
    const fix=publicFix(map,point[0],point[2],gps.status.value==='virtual',radius)
    if (!fix) return
    const id=postPlaceId(map,fix)
    const place=known.value.get(id) ?? pointPlace(id,known.value.values())
    if (place) return {fix,place}
  })
  const mapped = (post: CampusPost) => known.value.has(post.placeId) || /^point:-?\d+:-?\d+$/.test(post.placeId)
  const recent = computed(() => nearby.value.filter(mapped))
  const feed = computed(() => {
    const picks=pick.value(posts.value.filter(mapped), recent.value, known.value,
      gps.point.value ?? gps.approximate.value, !gps.point.value)
    return generalPosts(picks,managed.value)
  })
  const diningPosts = computed(() => reviews.value.concat(managed.value.filter(p=>p.category==='dining'))
    .filter(post => post.diningPlaceId && known.value.has(post.diningPlaceId)))
  // An older post still belongs in the account history if the map no longer contains its building.
  const defaults:Preferences={courses:true,dining:true,posts:true}
  const settings = reactive({...defaults})
  const saving = new Set<keyof Preferences>()
  function loadPreferences(preferences?:Partial<Preferences>) {
    saving.clear()
    Object.assign(settings,defaults,preferences)
  }
  async function toggle(name:keyof Preferences) {
    const owner = viewer.value
    if (saving.has(name)) return
    const value = !settings[name]
    settings[name] = value
    if (!owner) return
    saving.add(name)
    try {
      await requestJson(new AbortController(),'preferences','POST',{name,value},owner)
    } catch {
      if (owner !== viewer.value) return
      settings[name] = !value
      error.value = '显示设置保存失败，请重试。'
      reloadFeed()
    } finally {
      if (owner === viewer.value) saving.delete(name)
    }
  }
  const username = ref<string|null>(null)
  const viewer = ref<string|null>(null)
  const available = ref(false)
  const busy = ref(false)
  const error = ref('')
  let timer: number
  let active: AbortController | undefined
  let queued = false
  function browse(id:string) {
    venueReviews.value=[]
    venue.value=id
    loadingReviews.value=!!id
  }
  function reloadFeed() {
    if (active) queued=true
    else void refresh()
  }
  watch(venue,reloadFeed)
  function finish(request:AbortController) {
    if (active!==request) return
    active=undefined
    busy.value=false
    if (queued) { queued=false;void refresh() }
  }

  function receive(data: Reply) {
    if (!(data.username === null && data.viewer === null || typeof data.username === 'string' && typeof data.viewer === 'string') ||
        !Array.isArray(data.posts) || !Array.isArray(data.dining) || !Array.isArray(data.mine)) {
      throw new Error('留言列表格式异常。')
    }
    if (viewer.value !== data.viewer || !available.value) error.value = ''
    if (viewer.value !== data.viewer) {
      loadPreferences(data.preferences)
      reroll()
      venueReviews.value=[]
      queued=true
    }
    viewer.value = data.viewer
    username.value = data.username
    posts.value = data.posts.filter(isPost)
    reviews.value = data.dining.filter(isPost)
    own.value = data.username ? data.mine.filter(isPost) : []
    likes.value = data.username && Array.isArray(data.liked) ? data.liked.filter(isPost) : []
    managed.value = Array.isArray(data.managed) ? data.managed.filter(isPost) : []
    saved.value = data.username && Array.isArray(data.bookmarks) ? data.bookmarks.filter(isPost) : []
    nearby.value = Array.isArray(data.nearby) ? data.nearby.filter(isPost) : []
    reviewCounts.value = data.reviewCounts ?? {}
    if (data.venue===venue.value) {
      venueReviews.value = Array.isArray(data.reviews) ? data.reviews.filter(isPost) : []
      loadingReviews.value=false
    } else if (venue.value) queued=true
    scheduleAccess.value = data.scheduleAccess === true
    available.value = true
  }

  async function authenticate(operation:'bingyan/start'|'bingyan/check'|'bingyan/schedule'|'logout', userCode?:string): Promise<LoginChallenge | undefined> {
    if (busy.value) throw new Error('请稍后再试。')
    active?.abort()
    const request = active = new AbortController()
    busy.value = true
    error.value = ''
    try {
      const data = await requestJson(request,operation,'POST',userCode ? {userCode} : undefined,viewer.value ?? undefined)
      if (active !== request) return
      if (data.status === 'pending') {
        const { verificationUri, userCode, expiresAt, retryAfter } = data
        if (typeof verificationUri !== 'string' || new URL(verificationUri).origin !== 'https://account.hust.online' ||
            !userCode || !expiresAt || !Number.isFinite(Date.parse(expiresAt)) || !retryAfter || retryAfter < 1) {
          throw new Error('授权信息无效，请重试。')
        }
        return {status:'pending', verificationUri, userCode, expiresAt, retryAfter}
      }
      receive(data)
    } finally {
      finish(request)
    }
  }

  async function logout() {
    try { await authenticate('logout') }
    catch (cause) { error.value = cause instanceof Error ? cause.message : '退出失败，请重试。' }
  }

  async function refresh() {
    if (active) return
    const request = active = new AbortController()
    try {
      void loadAddresses()
      // The server never receives the viewer's coordinates. Re-rank locally.
      const params = new URLSearchParams({nearby:'1'})
      if (venue.value) params.set('venue',venue.value)
      const data = await requestJson(request, `feed?${params}`, 'GET')
      if (active === request) receive(data)
    } catch (cause) {
      if (active !== request) return
      available.value = loadingReviews.value = false
      error.value = cause instanceof Error ? cause.message : '暂时无法获取留言。'
    } finally {
      finish(request)
    }
  }

  async function write(path:string, method:'POST'|'PUT', body:object, apply:(reply:Reply)=>boolean) {
    if (!viewer.value || !available.value || busy.value) return false
    // A GET started before a write must not replace its newer receipt.
    active?.abort()
    const request = active = new AbortController()
    busy.value = true
    error.value = ''
    try {
      const reply = await requestJson(request, path, method, body, viewer.value)
      if (active !== request) return false
      if (!apply(reply)) throw new Error('未收到匹配的回执，请先核对留言列表。')
      return true
    } catch (cause) {
      if (active !== request) return false
      if (cause instanceof ServiceUnavailable) available.value = false
      if (cause instanceof LoginRequired) {
        username.value = viewer.value = null
        loadPreferences()
        scheduleAccess.value = false
        saved.value = []
        nearby.value = []
        likes.value = []
        managed.value = []
        venueReviews.value = []
        own.value = []
        posts.value = []
        reviews.value = []
        active = undefined
        void refresh()
      }
      error.value = cause instanceof Error ? cause.message : '提交失败，请稍后再试。'
      return false
    } finally {
      finish(request)
    }
  }

  function submit(path: string, method: 'POST' | 'PUT', body: object, accept: (post: CampusPost) => boolean) {
    return write(path,method,body,({post})=>{
      if (!isPost(post) || !accept(post)) return false
      if (method === 'POST') {
        own.value.unshift(post)
        if (post.category==='dining') queued=true
      } else {
        for (const list of [posts,nearby,managed,reviews,own,likes,saved,venueReviews]) {
          const index = list.value.findIndex(item=>item.id===post.id)
          const belongs = list===saved ? post.bookmarked : list===likes ? post.liked : undefined
          if (index>=0) {
            if (belongs===false) list.value.splice(index,1)
            else list.value[index]=post
          } else if (belongs && (list===saved || path.endsWith('/like'))) list.value.unshift(post)
        }
      }
      return true
    })
  }

  async function publish(content: string, image?: File) {
    const text = content.trim()
    if (!address.value) { error.value = '暂时无法确定发布地点，请在个人中心检查定位。'; return false }
    const {fix:location,place} = address.value
    if ((!text && !image) || [...text].length > MAX_CONTENT) { error.value = `请添加文字或图片，最多 ${MAX_CONTENT} 字。`; return false }
    let form: FormData | undefined
    if (image) {
      form = new FormData()
      form.set('location', JSON.stringify(location))
      form.set('content', text)
      form.set('image', image)
    }
    return submit('posts', 'POST', form ?? { location, content: text },
      post => post.placeId === place.id && post.virtual === location.virtual && post.content === text && Boolean(post.imageUrl) === Boolean(image))
  }

  function like(entry:CampusPost) {
    const liked = !entry.liked
    const path = `posts/${encodeURIComponent(entry.id)}/like`
    return submit(path,'PUT',{liked},receipt => receipt.id===entry.id && receipt.liked===liked)
  }

  function bookmark(post:CampusPost) {
    const bookmarked = !post.bookmarked
    return submit(`posts/${encodeURIComponent(post.id)}/bookmark`,'PUT',{bookmarked},
      receipt=>receipt.id===post.id && receipt.bookmarked===bookmarked)
  }

  const poll = () => { if (!document.hidden) void refresh() }
  onMounted(() => {
    void refresh()
    timer = window.setInterval(poll, POLL_INTERVAL)
    document.addEventListener('visibilitychange', poll)
    window.addEventListener('online', poll)
  })
  onUnmounted(() => {
    active?.abort()
    mapRequest?.abort()
    mapRequest = undefined
    active = undefined
    window.clearInterval(timer)
    document.removeEventListener('visibilitychange', poll)
    window.removeEventListener('online', poll)
  })

  return { feed, recent, diningPosts, mine:own, likedPosts:likes, bookmarks:saved, bookmark, reroll, browse, venueReviews, reviewCounts, loadingReviews, planPlace, settings, toggle,
    scheduleAccess, socialPlaces, address, mapError, username:readonly(username), viewer:readonly(viewer), authenticate, logout,
    available: readonly(available), busy: readonly(busy), error, publish, like, refresh }
}
