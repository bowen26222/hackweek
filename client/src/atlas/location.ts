import { computed, onScopeDispose, ref, type ComputedRef, type Ref } from 'vue'
import { campusPoint, pointOnCampus } from './campus-geo.ts'
import { campusRings } from './campus-boundary.ts'
import { areaCentre, AREA_RADIUS, BUILDING_RADIUS } from '../../server/post-location.ts'

export type CampusLocationStatus = 'idle' | 'locating' | 'inside' | 'outside' | 'virtual'
  | 'denied' | 'unavailable' | 'timeout' | 'insecure' | 'unsupported' | 'coarse'

export interface CampusGPS {
  status: Ref<CampusLocationStatus>
  point: Ref<[number,number,number] | null>
  /** Fresh fixes for local ranking. An area post needs a separate campus clearance check. */
  approximate: Ref<[number,number,number] | null>
  /** Display only, never a source for nearby ranking or a publishable address. */
  lastKnown: Ref<[number,number,number] | null>
  accuracy: Ref<number | null>
  active: Ref<boolean>
  message: ComputedRef<string>
  picking: Ref<boolean>
  start: () => void
  stop: () => void
  refresh: () => void
  simulate: (x:number,z:number) => void
}
const LOCATION_KEY='life.location.enabled'

const FRESH_MS = 10_000
const RETAIN_MS = 120_000
const ACQUIRE_MS = 20_000
const messages = {
  idle:'尚未开启定位', locating:'正在获取设备位置…', inside:'校内', outside:'校外',
  denied:'未获定位权限，请检查浏览器和系统权限', unavailable:'设备未返回位置，请检查系统定位服务', timeout:'定位超时，请检查系统定位服务',
  insecure:'请使用 HTTPS 或本机地址定位', unsupported:'浏览器不支持定位',
  // #ifndef CAMPUS_RELEASE
  virtual:'模拟中',
  // #endif
}

export function useCampusLocation(): CampusGPS {
  const status = ref<CampusLocationStatus>('idle')
  const point = ref<[number, number, number] | null>(null)
  const approximate = ref<[number, number, number] | null>(null)
  const lastKnown = ref<[number, number, number] | null>(null)
  const accuracy = ref<number | null>(null)
  const active = ref(false)
  // #ifndef CAMPUS_RELEASE
  const picking = ref(false)
  // #endif
  const message = computed(() => {
    if (status.value === 'inside' && accuracy.value !== null)
      return `校内 · 精度约 ${Math.max(1,Math.round(accuracy.value))} 米`
    if (status.value === 'coarse') {
      if (accuracy.value === null) return '定位精度未知，正在重试…'
      const metres = Math.max(1,Math.round(accuracy.value))
      if (approximate.value) {
        const [x,,z]=approximate.value
        if (!areaCentre(campusRings,x,z,accuracy.value))
          return `靠近校界，暂时无法确认在校内 · 精度约 ${metres} 米`
        return `校内附近 · 精度约 ${metres} 米`
      }
      if (accuracy.value > AREA_RADIUS) return `定位精度约 ${metres} 米，正在重试`
      if (lastKnown.value) return `上次位置 · 精度约 ${metres} 米`
      return '设备暂无新位置'
    }
    return messages[status.value]
  })
  const native=(globalThis as typeof globalThis & {CampusLocationAccess?:{granted():boolean}}).CampusLocationAccess
  let enabled=false
  try { enabled=globalThis.localStorage?.getItem(LOCATION_KEY)==='1' }
  catch { /* Site storage may be disabled. Keep the switch in this tab only. */ }
  function remember(value:boolean) {
    enabled=value
    try {
      if (value) globalThis.localStorage?.setItem(LOCATION_KEY,'1')
      else globalThis.localStorage?.removeItem(LOCATION_KEY)
    } catch { /* No durable storage in this browser. */ }
  }
  let permission:PermissionStatus|undefined
  let generation = 0
  let watch: { api: Geolocation; id: number } | null = null
  let deadline: ReturnType<typeof setTimeout> | undefined
  let freshness: ReturnType<typeof setTimeout> | undefined
  let refresh: ReturnType<typeof setTimeout> | undefined
  let requestFix: (()=>void) | undefined

  function clearDeadline() {
    clearTimeout(deadline)
    deadline = undefined
  }
  function clearFreshness() {
    clearTimeout(freshness)
    freshness = undefined
  }
  function clearApproximate() {
    clearFreshness()
    approximate.value = null
    lastKnown.value = null
  }
  function releaseWatch() {
    requestFix=undefined
    clearTimeout(refresh)
    refresh = undefined
    if (watch) watch.api.clearWatch(watch.id)
    watch = null
    active.value = false
  }

  function release() {
    // #ifndef CAMPUS_RELEASE
    picking.value = false
    // #endif
    permission?.removeEventListener('change',onPermissionChange)
    permission=undefined
    generation += 1
    clearDeadline()
    clearApproximate()
    releaseWatch()
    status.value = 'idle'
    point.value = null
    accuracy.value = null
  }

  function stop() {
    remember(false)
    release()
  }
  function onPermissionChange() {
    if (!permission) return
    if (permission.state==='granted') {
      requestFix?.()
      return
    }
    const denied=permission.state==='denied'
    stop()
    if (denied) status.value='denied'
  }
  function granted() {
    return native ? native.granted() : permission?.state==='granted'
  }
  async function observePermission(ticket:number) {
    if (native || !navigator.permissions?.query) return
    try {
      const result=await navigator.permissions.query({name:'geolocation'})
      if (ticket!==generation) return
      permission=result
      permission.addEventListener('change',onPermissionChange)
    } catch { /* Without a silent grant check the user has to enable location manually. */ }
  }
  // Only the profile switch can initiate a permission prompt. A remembered
  // switch alone is not permission: a one-time grant may already have expired.
  function start() {
    release()
    remember(true)
    void observePermission(generation)
    track()
  }
  async function restore() {
    if (!enabled || active.value || globalThis.document?.hidden || !globalThis.isSecureContext) return
    const ticket=generation
    await observePermission(ticket)
    if (ticket!==generation || globalThis.document?.hidden) return
    if (granted()) track()
    else stop()
  }
  function track() {
    status.value = 'locating'
    if (!globalThis.isSecureContext) {
      status.value = 'insecure'
      return
    }
    const api = navigator.geolocation
    if (!api) {
      status.value = 'unsupported'
      return
    }
    const current = generation
    let lastTime = -Infinity
    let preciseTime = 0
    let requesting = false
    let retryDelay = 2_000
    // A stationary browser may deliver only one watch callback. Every completed
    // one-shot must leave a next attempt, even if the provider repeated a stale fix.
    function scheduleRefresh(at: number, highAccuracy: boolean) {
      clearTimeout(refresh)
      refresh = setTimeout(() => {
        refresh=undefined
        measure(highAccuracy)
      }, Math.max(0, at - Date.now()))
    }
    function measure(highAccuracy:boolean) {
      if (current!==generation || requesting || globalThis.document?.hidden || !granted()) return
      clearTimeout(refresh)
      refresh=undefined
      requesting=true
      function retry() {
        if (current!==generation || refresh!==undefined) return
        scheduleRefresh(Date.now()+retryDelay,!highAccuracy)
        retryDelay=Math.min(15_000,retryDelay*2)
      }
      api.getCurrentPosition(position=>{
        requesting=false
        if (current!==generation) return
        if (position.timestamp!==lastTime || (accuracy.value!==null && position.coords.accuracy<accuracy.value))
          succeeded(position)
        retry()
      }, error=>{
        requesting=false
        if (current!==generation) return
        if (error.code===1) failed(error)
        else retry()
      },{enableHighAccuracy:highAccuracy, maximumAge:0, timeout:5_000})
    }
    function armDeadline() {
      // This is an initial acquisition deadline, not a movement deadline.
      // Stationary browsers may return the original timestamp on every read.
      if (lastTime !== -Infinity || deadline !== undefined) return
      const timer = setTimeout(() => {
        if (current !== generation || deadline !== timer) return
        deadline = undefined
        // An acquisition timeout isn't a permission denial. Keep the watch
        // alive for a late fix when permission is still confirmed.
        if (!granted() && permission?.state!=='prompt') {
          generation += 1
          releaseWatch()
        }
        clearApproximate()
        point.value = null
        accuracy.value = null
        status.value = 'timeout'
      }, ACQUIRE_MS)
      deadline = timer
    }
    function setApproximate(next: [number,number,number], time: number) {
      clearFreshness()
      lastKnown.value = null
      approximate.value = next
      // Expire from the measurement time, but bound future device timestamps.
      const delay = Math.min(FRESH_MS, Math.max(0, time+FRESH_MS-Date.now()))
      const timer = setTimeout(() => {
        if (current !== generation || freshness !== timer) return
        lastKnown.value = point.value ?? approximate.value
        approximate.value = null
        point.value = null
        status.value = 'coarse'
        freshness = setTimeout(() => {
          if (current !== generation || lastTime !== time) return
          lastKnown.value = null
          freshness = undefined
        }, Math.max(0, time + RETAIN_MS - Date.now()))
      }, delay)
      freshness = timer
    }
    function unusable(metres?: number) {
      // A broken or old callback must not erase a still-fresh usable position.
      if (lastTime !== -Infinity) return
      armDeadline()
      point.value = null
      accuracy.value = typeof metres === 'number' && Number.isFinite(metres) && metres >= 0 ? metres : null
      status.value = 'coarse'
    }
    const succeeded: PositionCallback = position => {
      if (current !== generation) return
      const { longitude, latitude, accuracy: metres } = position.coords
      const now = Date.now()
      const time = Math.min(position.timestamp ?? now, now)
      if (time < lastTime) return
      const validAccuracy = Number.isFinite(metres) && metres >= 0
      const fresh = Number.isFinite(time) && now-time < FRESH_MS
      if (!fresh || !Number.isFinite(longitude) || !Number.isFinite(latitude)) {
        unusable(validAccuracy ? metres : undefined)
        return
      }
      const next = campusPoint(longitude, latitude)
      const previous = point.value
      const radius = accuracy.value
      // Check the unsmoothed position first: never interpolate through a gate or a hole.
      if (!next) {
        lastTime = time
        clearTimeout(refresh)
        clearDeadline()
        clearApproximate()
        point.value = null
        accuracy.value = validAccuracy ? metres : null
        status.value = 'outside'
        return
      }
      if (!validAccuracy) {
        unusable()
        return
      }
      // Don't replace a still-fresh GPS reading with a less accurate network
      // result. Keep its original expiry, even if the provider repeats it.
      if (previous && radius!==null && metres>BUILDING_RADIUS && Math.hypot(next[0]-previous[0],next[2]-previous[2])<=metres) return
      lastTime = time
      retryDelay=2_000
      clearDeadline()
      scheduleRefresh(Math.max(now + 2_000, time + 5_000), true)
      if (metres > AREA_RADIUS) {
        accuracy.value = metres
        clearApproximate()
        point.value = null
        status.value = 'coarse'
        return
      }
      setApproximate(next,time)
      if (metres > BUILDING_RADIUS) {
        accuracy.value = metres
        point.value = null
        status.value = 'coarse'
        return
      }
      if (previous && radius !== null && time-preciseTime < 5000) {
        const drift = Math.hypot(next[0]-previous[0], next[2]-previous[2])
        if (metres > radius*2 && drift < metres) return
        // Dampen stationary jitter; follow real displacement and more precise fixes immediately.
        if (metres >= radius && drift < Math.min(radius, 6) && !position.coords.speed) {
          const weight = Math.max(.2, radius**2/(radius**2+metres**2 || 1))
          point.value = pointOnCampus(previous[0]+weight*(next[0]-previous[0]),
            previous[2]+weight*(next[2]-previous[2])) ?? next
        } else point.value = next
      } else point.value = next
      preciseTime = time
      accuracy.value = metres
      status.value = 'inside'
    }
    const failed: PositionErrorCallback = error => {
      if (current !== generation) return
      if (error.code === 1) {
        stop()
        status.value = 'denied'
        return
      }
      // Timeouts from a single provider do not invalidate a recent fix.
      if (lastTime !== -Infinity) return
      armDeadline()
      if (status.value === 'coarse') return
      point.value = null
      accuracy.value = null
      status.value = error.code === 3 ? 'timeout' : 'unavailable'
    }
    try {
      armDeadline()
      requestFix=()=>measure(true)
      scheduleRefresh(Date.now() + 2_000, false)
      const id = api.watchPosition(succeeded, failed, {
        enableHighAccuracy: true,
        maximumAge: 0,
        timeout: 15_000,
      })
      watch = { api, id }
      active.value = true
    } catch {
      if (current === generation) {
        stop()
        status.value = 'unavailable'
      }
    }
  }

  // #ifndef CAMPUS_RELEASE
  function simulate(x:number,z:number) {
    release()
    point.value = pointOnCampus(x,z)
    status.value = point.value ? 'virtual' : 'outside'
    active.value = !!point.value
  }
  // #endif

  function visibilityChanged() {
    // #ifndef CAMPUS_RELEASE
    if (status.value==='virtual') return
    // #endif
    if (document.hidden) release()
    else void restore()
  }
  globalThis.document?.addEventListener('visibilitychange',visibilityChanged)
  void restore()
  onScopeDispose(()=>{
    globalThis.document?.removeEventListener('visibilitychange',visibilityChanged)
    release()
  })
  return {
    status, point, approximate, lastKnown, accuracy, active, message, start, stop,
    refresh:()=>requestFix?.(),
    // #ifndef CAMPUS_RELEASE
    picking, simulate,
    // #endif
  }
}
