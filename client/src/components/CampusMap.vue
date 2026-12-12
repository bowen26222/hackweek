<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { placeLabel, type LabelBox } from '../atlas/pin-layout'
import type { CampusPost } from '../atlas/social'
import type { DiningRecommendation } from '../atlas/dining'
import SocialWindow from './SocialWindow.vue'
import type { CampusGPS } from '../atlas/location'
import type { Bubble, Place, Row } from '../atlas/types'
import { asset } from '../atlas/sources'

type LandmarkView = { label: string; center: [number, number, number]; orbit: string }
const landmarks = ref<Record<string, LandmarkView>>({})
type Viewer = HTMLElement & {
  cameraOrbit: string; cameraTarget: string; loaded: boolean
  originalGltfJson: {scene: number; scenes: {extras: {atlasTours: Record<string, LandmarkView>}}[]}
  getCameraOrbit(): { theta: number; phi: number; radius: number }
  positionAndNormalFromPoint(x:number,y:number): { position: {x:number;y:number;z:number} } | null
  queryHotspot(slot: string): { canvasPosition: { x: number; y: number } } | null
  updateHotspot(hotspot: { name: string; position: string }): void
}
const props = defineProps<{ bubbles: Bubble[]; date: string; rows: Row[]; coursePlaceIds: Set<string>; places: Place[]; posts: CampusPost[]; dining: DiningRecommendation|null; gps: CampusGPS; liveAvailable: boolean; planPlace:(anchor:Place['anchor'])=>Place }>()
const emit = defineEmits<{ open: [ids: string[]]; post: [post: CampusPost] }>()
function pinTitle(post:CampusPost) {
  return post.title || post.content || '图片留言'
}
function pinType(post:CampusPost) {
  if (post.bookmarked) return '我的收藏'
  if (post.own) return '我的留言'
  if (post.recommendation==='popular') return '今日热门'
  if (post.recommendation==='nearby') return '附近留言'
  return '校园留言'
}
const groups = computed(()=>{
  const sites = new Map(props.places.map(p=>[p.id,p]))
  const pins = new Map<string,{place:Place;posts:CampusPost[];first:CampusPost;saved:boolean}>()
  for (const post of props.posts) {
    const place=sites.get(post.placeId)
    if (!place) continue
    const group=pins.get(place.id)
    if (group) {
      group.posts.push(post)
      group.saved ||= post.bookmarked
    } else pins.set(place.id,{place,posts:[post],first:post,saved:post.bookmarked})
  }
  return pins
})
const opened=ref('')
const groupWindow=computed(()=>groups.value.get(opened.value))
watch(groupWindow,group=>{if (!group) opened.value=''})
function openGroup(id:string) {
  const group=groups.value.get(id)
  if (!group) return
  if (group.posts.length===1) emit('post',group.first)
  else opened.value=id
}
const homeTarget = 'auto auto auto', homeOrbit = '18deg 48deg 103%'
const viewer = ref<Viewer | null>(null)
const state = ref<'loading' | 'ready' | 'error'>('loading')
const {status:gpsStatus, point, active:tracking, message:gpsMessage} = props.gps
// #ifndef CAMPUS_RELEASE
const {picking} = props.gps
// #endif
const positionLabel = computed(() => {
  // #ifndef CAMPUS_RELEASE
  if (gpsStatus.value==='virtual') return '虚拟位置'
  // #endif
  return props.gps.lastKnown.value ? '上次位置' : gpsStatus.value==='coarse' ? '我的大致位置' : '我的实时位置'
})
const focusedPoint = ref<Place>()
const metres = (xyz: [number, number, number]) => `${xyz[0]}m ${xyz[1]}m ${xyz[2]}m`
const selfPosition = computed(() => {
  const location = point.value ?? props.gps.approximate.value ?? props.gps.lastKnown.value
  return location && metres(location)
})
const choosing = ref(false)
const planned = ref<Place>()
const selecting = computed(()=>{
  // #ifndef CAMPUS_RELEASE
  if (picking.value) return true
  // #endif
  return choosing.value
})
let complete: ((place:Place|undefined)=>void) | undefined
function escapeSelection(event:KeyboardEvent) {
  if (event.key!=='Escape') return
  // The native Escape action would otherwise close the just-resumed draft.
  event.preventDefault()
  event.stopPropagation()
  cancelPlan()
}
function pickPlan() {
  // #ifndef CAMPUS_RELEASE
  picking.value=false
  // #endif
  choosing.value=true
  window.addEventListener('keydown',escapeSelection,true)
  return new Promise<Place|undefined>(resolve=>{complete=resolve})
}
function finishPlan(place?:Place) {
  if (!complete) return
  window.removeEventListener('keydown',escapeSelection,true)
  choosing.value=false
  planned.value=undefined
  complete(place)
  complete=undefined
}
function cancelPlan() { finishPlan() }
function confirmPlan() { finishPlan(planned.value) }
onBeforeUnmount(cancelPlan)
let pointer: {x:number;y:number}|undefined
watch(selecting, value => {
  pointer=undefined
  if (value) viewer.value?.scrollIntoView({block:'nearest'})
  else scheduleLabels()
},{flush:'post'})
function beginPick(e:PointerEvent) {
  pointer = selecting.value && e.button===0 && e.isPrimary ? {x:e.clientX,y:e.clientY} : undefined
}
function movePick(e:PointerEvent) {
  if (pointer && Math.hypot(e.clientX-pointer.x,e.clientY-pointer.y)>5) pointer=undefined
}
function pickPosition(e:MouseEvent) {
  if (!selecting.value) return
  e.stopImmediatePropagation()
  const p=pointer
  pointer=undefined
  if (!p || !viewer.value?.loaded || Math.hypot(e.clientX-p.x,e.clientY-p.y)>5) return
  const hit=viewer.value.positionAndNormalFromPoint(e.clientX,e.clientY)
  if (!hit) return
  const {x,y,z}=hit.position
  if (choosing.value) planned.value=props.planPlace([x,y,z])
  // #ifndef CAMPUS_RELEASE
  else props.gps.simulate(x,z)
  // #endif
}
const src = ref<string>(), preview = asset('hust-campus-preview.png'), daylight = asset('campus-daylight.hdr')
let targetRadius: number | undefined
let centeredOnSelf = false
watch(tracking, enabled => { if (!enabled && centeredOnSelf) reset() })
let frame = 0
let resize: ResizeObserver | undefined
let atlas: { dispose():void; setCoursePlaces(ids:Set<string>):void } | undefined
// The semester's set of highlighted buildings can be unchanged across days.
watch([()=>props.coursePlaceIds, ()=>props.date], ([ids])=>atlas?.setCoursePlaces(ids))
function scheduleLabels() {
  if (frame || !viewer.value?.loaded) return
  frame = requestAnimationFrame(() => {
    frame = 0
    const v = viewer.value
    if (!v) return
    const used: LabelBox[] = []
    const vw = v.clientWidth, vh = v.clientHeight
    // Both toolbars float above the scene, including the tabs injected by the atlas.
    const origin=v.getBoundingClientRect()
    for (const control of v.parentElement!.querySelectorAll('.camera-tools,.atlas-tabs,.atlas-reopen,.map-caption')) {
      const box=control.getBoundingClientRect()
      if (box.width && box.height) used.push({left:box.left-origin.left,top:box.top-origin.top,
        right:box.right-origin.left,bottom:box.bottom-origin.top})
    }
    const self = selfPosition.value && v.queryHotspot('hotspot-self')?.canvasPosition
    if (self) used.push({left:self.x-12, right:self.x+12, top:self.y-12, bottom:self.y+12})
    const pins=[]
    for (const pin of v.querySelectorAll<HTMLButtonElement>('.map-pin')) {
      const point = v.queryHotspot(pin.slot)?.canvasPosition
      if (!point) continue
      const {x,y}=point
      pins.push({pin,x,y,width:pin.offsetWidth,height:pin.offsetHeight})
      if (x>=0 && x<=vw && y>=0 && y<=vh) used.push({left:x-4,right:x+4,top:y-4,bottom:y+4})
    }
    for (const {pin,x,y,width,height} of pins) {
      const {dx,dy} = placeLabel(x,y,width,height,vw,vh,used)
      const style = pin.style
      style.setProperty('--label-dx', `${dx}px`)
      style.setProperty('--label-dy', `${dy}px`)
      const below = dy >= height + 9
      const gap = 9 - dy + (below ? height : 0)
      style.setProperty('--leader-origin', below ? '0%' : '100%')
      style.setProperty('--leader-length', `${Math.hypot(dx, gap)}px`)
      style.setProperty('--leader-angle', `${Math.atan2(dx, gap)}rad`)
    }
  })
}
watch([() => props.bubbles, () => props.posts, () => props.dining], scheduleLabels, {flush:'post'})
watch([selfPosition, state], ([position]) => {
  // model-viewer reads the DOM attribute only when registering a new hotspot.
  if (position && viewer.value?.loaded) viewer.value.updateHotspot({name:'hotspot-self', position})
  scheduleLabels()
}, {flush:'post'})
onBeforeUnmount(() => { atlas?.dispose(); resize?.disconnect(); cancelAnimationFrame(frame) })
const position = (place: Place) => metres(place.anchor)
function centerSelf() {
  const v = viewer.value
  if (!v?.loaded || !selfPosition.value) return
  const {theta, phi} = v.getCameraOrbit()
  centeredOnSelf = true
  focusedPoint.value = undefined
  targetRadius = point.value ? 260 : Math.max(350, (props.gps.accuracy.value ?? 150) * 5)
  v.cameraTarget = selfPosition.value
  v.cameraOrbit = `${theta}rad ${phi}rad ${targetRadius}m`
}
let pendingFocus: string | undefined
function loaded() {
  const data = viewer.value!.originalGltfJson
  landmarks.value = data.scenes[data.scene].extras.atlasTours
  state.value = 'ready'
  if (pendingFocus) focus(pendingFocus)
  scheduleLabels()
}
function visit(event: Event) {
  const select = event.target as HTMLSelectElement
  const view = landmarks.value[select.value]
  if (!view || !viewer.value) return
  centeredOnSelf = false
  targetRadius = undefined
  focusedPoint.value = undefined
  viewer.value.cameraTarget = metres(view.center)
  viewer.value.cameraOrbit = view.orbit
  select.value = ''
}
function focus(id: string) {
  opened.value=''
  const v = viewer.value, p = props.places.find(place => place.id === id)
  if (!p) return
  if (!v?.loaded) { pendingFocus = id; return }
  pendingFocus = undefined
  centeredOnSelf = false
  focusedPoint.value = id.startsWith('point:') || id.startsWith('pin:') ? p : undefined
  targetRadius = p.focusDistance
  v.cameraTarget = position(p)
  v.cameraOrbit = `${id === 'lakebridge' ? '148deg 72deg' : '38deg 50deg'} ${targetRadius}m`
}
defineExpose({ focus, centerSelf, pickPlan, cancelPlan })
function scale(factor: number) {
  const v = viewer.value
  if (!v?.loaded) return
  const { theta, phi, radius } = v.getCameraOrbit()
  targetRadius = Math.min(16000, Math.max(48, (targetRadius ?? radius) * factor))
  v.cameraOrbit = `${theta}rad ${phi}rad ${targetRadius}m`
}
function reset() {
  if (!viewer.value) return
  centeredOnSelf = false
  targetRadius = undefined
  focusedPoint.value = undefined
  viewer.value.cameraTarget = homeTarget
  viewer.value.cameraOrbit = homeOrbit
}
function cameraChanged(e: Event) {
  if ((e as CustomEvent).detail?.source === 'user-interaction') targetRadius = undefined
  scheduleLabels()
}
onMounted(async () => {
  try {
    resize = new ResizeObserver(scheduleLabels)
    if (viewer.value) resize.observe(viewer.value)
    const url = asset('vendor/model-viewer.min.js')
    const [, inspector] = await Promise.all([import(/* @vite-ignore */ url), import(/* @vite-ignore */ asset('atlas-inspector.js?v=district'))])
    const v = viewer.value
    if (!v) return
    const mounted = inspector.mountInspector(v, (f: {center:[number,number,number]; focusDistance:number; category:string; viewYaw?:number}) => {
      centeredOnSelf = false; targetRadius = f.focusDistance
      focusedPoint.value = undefined
      v.cameraTarget = metres(f.center)
      v.cameraOrbit = `${f.viewYaw ?? 25}deg ${f.category === 'gate' ? 74 : 48}deg ${targetRadius}m`
    }, () => props.liveAvailable, () => props.rows)
    mounted.setCoursePlaces(props.coursePlaceIds)
    atlas = mounted
    src.value = asset('hust-campus.glb?v=district')
  } catch { state.value = 'error' }
})
</script>

<template>
  <div class="map-surface" :class="{choosing}" :data-map-state="state">
    <div class="map-viewport">
    <model-viewer ref="viewer" :src="src" :poster="preview" alt="华中科技大学主校区东西区地形与建筑，可旋转和缩放"
      camera-controls disable-tap touch-action="pan-y" zoom-sensitivity="0.45" interaction-prompt="none" loading="eager"
      :camera-orbit="homeOrbit" :camera-target="homeTarget" field-of-view="32deg" min-field-of-view="32deg" max-field-of-view="32deg"
      min-camera-orbit="auto 3deg 48m" max-camera-orbit="auto 85deg 16000m" :environment-image="daylight"
      tone-mapping="neutral" exposure="1" shadow-intensity="0.42" shadow-softness="0.65"
      @pointerdown.capture="beginPick" @pointermove.capture="movePick" @pointercancel.capture="pointer=undefined" @click.capture="pickPosition"
      @load="loaded" @error="state = 'error'" @camera-change="cameraChanged">
      <component :is="'button'" v-for="bubble in bubbles" :key="bubble.place.id" type="button"
        :slot="`hotspot-${bubble.place.id}`" :data-position="position(bubble.place)" :data-place="bubble.place.id"
        class="map-pin" :style="{ '--pin-color': bubble.rows[0].color }" :aria-label="`${bubble.place.name}，${bubble.rows.length} 项行程，查看详情`"
        @click.stop="emit('open', bubble.rows.map(row => row.id))">
        <span class="pin-meta">{{ bubble.place.name }}<b v-if="bubble.rows.length > 1">{{ bubble.rows.length }} 项</b></span>
        <strong>{{ bubble.rows[0].title }}</strong>
        <small v-if="bubble.rows[0].status === 'later'">{{ bubble.rows[0].start }} 开始</small>
        <small v-else>{{ bubble.rows[0].status === 'soon' ? `${bubble.rows[0].remaining} 分钟后开始` : bubble.rows[0].statusLabel }}</small>
      </component>
      <component :is="'button'" v-if="dining" :key="`dining-${dining.place.id}`" type="button"
        :slot="`hotspot-dining-${dining.place.id}`" :data-position="position(dining.place)"
        :data-dining-place="dining.place.id" class="map-pin dining-pin"
        :aria-label="`${dining.meal}推荐：${pinTitle(dining.entry)}，${dining.place.name}`" @click.stop="emit('post', dining.entry)">
        <span class="pin-meta">{{ dining.meal }}推荐 <span class="meal-place">{{ dining.place.name }}</span></span>
        <strong>{{ pinTitle(dining.entry) }}</strong>
      </component>
      <span v-if="selfPosition" slot="hotspot-self" :data-position="selfPosition"
        class="self-pin" :class="[gpsStatus,{previous:!!gps.lastKnown.value}]" role="img" :aria-label="positionLabel"></span>
      <span v-if="planned" :key="planned.id" :slot="`hotspot-plan-${planned.id}`" :data-position="position(planned)" class="post-dot plan-dot" role="img" aria-label="日程选点"></span>
      <span v-else-if="focusedPoint && !choosing" :key="focusedPoint.id" :slot="`hotspot-focus-${focusedPoint.id}`"
        :data-position="position(focusedPoint)" class="post-dot" role="img" aria-label="地图选点"></span>
      <component :is="'button'" v-for="[id,group] in groups" :key="id" type="button"
        :slot="`hotspot-social-${id}`" :data-position="position(group.place)" :data-post-place="id"
        class="map-pin social-pin" :class="{saved:group.saved}" :style="{ '--pin-color': group.saved?'#ab7508':'#c24fa0' }"
        :aria-label="`${pinType(group.first)}：${pinTitle(group.first)}，${group.place.name}，${group.posts.length} 条留言`" @click.stop="openGroup(id)">
        <span class="pin-meta">{{ pinType(group.first) }}<b v-if="group.posts.length>1">{{ group.posts.length }} 条</b><b v-else-if="group.first.likes">{{ group.first.likes }} 赞</b></span>
        <strong>{{ pinTitle(group.first) }}</strong>
      </component>
    </model-viewer>
    <SocialWindow v-if="groupWindow" auto-open :title="groupWindow.place.name" code="POSTS" class="place-posts" @close="opened=''">
      <component v-for="post in groupWindow.posts" :key="post.id" :is="'button'" type="button" class="place-post" :data-place-post="post.id" @click="emit('post',post)">
        <strong>{{pinTitle(post)}}</strong>
        <span>{{post.own?'我的留言 · ':post.bookmarked?'已收藏 · ':''}}{{post.likes}} 赞 ›</span>
      </component>
    </SocialWindow>
    <div v-if="choosing" class="pick-tip plan-tip">
      <strong>{{planned?.name ?? (state==='ready'?'点击地图选点':'日程选点')}}</strong>
      <component :is="'button'" id="pick-confirm" class="service-button" type="button" :disabled="!planned" @click="confirmPlan">确定</component>
      <component :is="'button'" id="pick-cancel" class="service-button" type="button" @click="cancelPlan">取消</component>
    </div>
    <!-- #ifndef CAMPUS_RELEASE -->
    <div v-else-if="picking && state==='ready'" class="pick-tip">
      点击地图设置虚拟位置
      <component :is="'button'" class="service-button" type="button" @click="picking=false">取消</component>
    </div>
    <!-- #endif -->
    <div v-if="state !== 'ready'" class="map-message" role="status">
      <template v-if="state === 'error'">当前设备无法打开三维场景。<a :href="preview" target="_blank" rel="noopener">查看鸟瞰图</a>；行程仍可从时间线查看。</template>
      <template v-else>正在加载主校区地形与建筑…</template>
    </div>
    <nav aria-label="地图视角" class="camera-tools">
      <component :is="'button'" type="button" aria-label="放大" :disabled="state !== 'ready'" @click="scale(0.75)">＋</component>
      <component :is="'button'" type="button" aria-label="缩小" :disabled="state !== 'ready'" @click="scale(1 / 0.75)">−</component>
      <component :is="'button'" type="button" :disabled="state !== 'ready'" @click="reset">全景复位</component>
    </nav>
    <div class="map-caption">拖动旋转 · 双指缩放</div>
    </div>
    <div class="map-services">
      <select class="service-button landmark-views" aria-label="地标近景" :disabled="state !== 'ready'" @change="visit">
        <option value="" disabled selected>地标近景</option>
        <option v-for="(view, id) in landmarks" :key="id" :value="id">{{ view.label }}</option>
      </select>
      <component :is="'button'" v-if="dining" type="button" class="service-button dining-action"
        aria-haspopup="dialog" @click="emit('post', dining.entry)">
        <b>{{ dining.meal }}推荐</b><span>{{ dining.place.name }}</span><small>查看分享</small>
      </component>
      <span v-if="tracking" :data-location-state="gpsStatus" role="status">{{ gpsMessage }}</span>
    </div>
  </div>
</template>

<style scoped>
.map-surface{position:relative;isolation:isolate;overflow:hidden;color:#102646;background:linear-gradient(90deg,#174db714 1px,transparent 1px) 0 0/32px 32px,linear-gradient(0deg,#174db714 1px,transparent 1px) 0 0/32px 32px,radial-gradient(ellipse at 50% 42%,#eef7fd 0%,#d6e7f4 62%,#bfd5e8 100%);box-shadow:inset 1px 1px 0 #7a93b4,inset -1px -1px 0 #f4f9fd}
.map-surface{display:grid;grid-template-rows:minmax(0,1fr) auto}
.map-viewport{position:relative;overflow:hidden;min-height:0;min-width:0}
.map-services,.service-button{display:flex;align-items:center}
.map-services{flex-wrap:wrap;gap:4px 12px;padding:4px 6px;border-top:1px solid #788fa8;background:linear-gradient(#ebf3fb,#cbdbe8);box-shadow:inset 0 1px #fff;font-size:11px}
.service-button{gap:6px;min-height:32px;padding:3px 7px;cursor:pointer;background:linear-gradient(#f6faff,#d7e3ef);border:1px solid;border-color:#fff #6a819b #657d95 #fff;box-shadow:0 0 0 1px #9baec2;color:#173456;font-family:inherit;font-size:12px;font-weight:700;line-height:1.2}
.service-button:disabled{cursor:default;color:#596d7e}.service-button:focus-visible{outline:2px solid #174db7;outline-offset:1px}
.dining-action b{color:#75420a;background:#ffedbc;padding:2px 4px;border:1px solid #ccb47a}.dining-action small{color:#4d6176;font-weight:400}
.dining-action{max-width:100%}.dining-action span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.dining-action small,.dining-action b{flex:none}
.self-pin{display:block;width:15px;height:15px;border-radius:50%;background:#2888ef;border:2px solid #fff;box-shadow:0 0 0 1px #123e6c,0 0 0 6px #2788ed55;pointer-events:none}
.self-pin.coarse{width:32px;height:32px;background:#2888ef44;border:2px dashed #0753a6;box-shadow:0 0 0 2px #ffffffbf}
.self-pin.previous{background:#60718433;border-color:#475669}
/* #ifndef CAMPUS_RELEASE */
.self-pin.virtual{background:#e77d11;box-shadow:0 0 0 1px #6f3203,0 0 0 6px #ffae3066}
/* #endif */
.post-dot{display:block;width:24px;height:24px;border-radius:50%;border:3px solid #be298e;box-shadow:0 0 0 2px white,inset 0 0 0 1px white;pointer-events:none}
.pick-tip{position:absolute;bottom:34px;left:50%;transform:translateX(-50%);padding:3px 4px 3px 10px;display:flex;align-items:center;gap:10px;white-space:nowrap;font-size:13px;color:#542e00;background:#fff4cf;border:1px solid #9f6116;box-shadow:2px 3px 3px #11244155}
.map-pin.dining-pin{--pin-color:#bd7910;background:#fff2d2}.dining-pin .pin-meta{color:#795116}
model-viewer{display:block;position:absolute;inset:0;width:100%;height:100%;--progress-bar-color:#174db7;--progress-bar-height:3px;--poster-color:transparent}
.map-pin{--label-dx:0px;--label-dy:0px;position:relative;display:grid;gap:1px;transform:translate(var(--label-dx),calc(-50% - 9px + var(--label-dy)));padding:5px 8px 6px;text-align:left;line-height:1.28;font-family:inherit;color:#102646;background:linear-gradient(180deg,#f7fbff 0%,#e5edf7 58%,#d6deea 100%);border:1px solid #526b8e;border-left:4px solid var(--pin-color);border-radius:2px;box-shadow:inset 0 1px 0 #fff,inset -1px -1px 0 #b3c2d8,0 3px 8px #10264642;cursor:pointer;max-width:144px;pointer-events:auto}
.map-pin::after{content:'';pointer-events:none;position:absolute;width:2px;height:var(--leader-length,9px);top:var(--leader-origin,100%);left:calc(50% - 2px);transform-origin:50% 0;transform:rotate(var(--leader-angle,0rad));background:#17467d}
.map-pin::before{content:'';pointer-events:none;position:absolute;width:6px;height:6px;border-radius:50%;top:calc(100% + 7px - var(--label-dy));left:calc(50% - 4.5px - var(--label-dx));background:#b8f55a;box-shadow:0 0 0 1px #102646}
.map-pin:hover{background:linear-gradient(180deg,#fff 0%,#ecf3fc 56%,#dbe5f3 100%);border-color:#174db7;border-left-color:var(--pin-color);box-shadow:inset 0 1px 0 #fff,0 0 0 1px #174db7,0 4px 10px #10264652}
.map-pin:active{background:linear-gradient(180deg,#d6deea 0%,#e8eff8 100%)}
.map-pin strong{font-size:12.5px;font-weight:700;color:#102646;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pin-meta,.map-pin small{font-size:10px}
.pin-meta{display:flex;align-items:center;justify-content:space-between;gap:5px;color:#174db7;font-weight:700;border-bottom:1px solid #bccbe0;padding-bottom:1px;margin-bottom:1px}
.pin-meta b{flex-shrink:0;color:#b8f55a;background:#102646;border:1px solid #174db7;border-radius:2px;padding:0 4px;font:700 9px/1.35 Consolas,'Courier New',monospace}
.map-pin small{color:#233f68;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.camera-tools{position:absolute;top:10px;right:10px;display:flex;gap:3px;padding:3px;background:linear-gradient(180deg,#edf3fa 0%,#d6deea 100%);border:1px solid #4e678a;border-left:4px solid #174db7;border-radius:2px;box-shadow:inset 1px 1px 0 #fff,inset -1px -1px 0 #9db0ca,0 2px 6px #10264638}
.camera-tools [type=button]{cursor:pointer;min-width:34px;min-height:34px;padding:4px 9px;font:700 12.5px/1.2 Tahoma,'Microsoft YaHei',sans-serif;color:#102646;background:linear-gradient(180deg,#f8fbff 0%,#dfe7f2 52%,#ced8e7 100%);border:1px solid;border-color:#fff #5c7394 #5c7394 #fff;border-radius:2px}
.camera-tools [type=button]:hover:not(:disabled){background:linear-gradient(180deg,#fff 0%,#e4eefc 52%,#d1e1f6 100%);border-color:#174db7;color:#174db7}
.camera-tools [type=button]:active:not(:disabled){background:#c6d3e4;border-color:#5c7394 #fff #fff #5c7394}
.camera-tools [type=button]:disabled{opacity:.48;cursor:not-allowed}
.map-message{position:absolute;left:50%;top:55%;transform:translate(-50%,-50%);max-width:min(320px,calc(100% - 24px));padding:10px 14px;text-align:center;font:600 12.5px/1.5 system-ui,sans-serif;color:#102646;background:linear-gradient(180deg,#eef4fb 0%,#d6deea 100%);border:1px solid #4e678a;border-top:5px solid #174db7;border-radius:2px;box-shadow:inset 1px 1px 0 #fff,0 4px 12px #1026463d}
[data-map-state="error"] .map-message{color:#5a140e;background:linear-gradient(180deg,#fff6df 0%,#f7deda 100%);border-color:#9e2a1f;border-top-color:#c42b1c}
.map-message a{color:#174db7;font-weight:700;text-underline-offset:2px}
.map-caption{position:absolute;bottom:6px;left:8px;pointer-events:none;font:10px/1.35 system-ui,sans-serif;color:#102646;background:#d6deeaeb;border:1px solid;border-color:#7c91b0 #f6faff #f6faff #7c91b0;border-radius:2px;padding:2px 6px;box-shadow:0 1px 2px #10264624}
.map-pin:focus-visible,.camera-tools [type=button]:focus-visible,.map-message a:focus-visible{outline:2px solid #174db7;outline-offset:2px;box-shadow:0 0 0 4px #b8f55a}
@media(max-width:650px){.map-pin{max-width:110px;padding:4px 6px}.map-pin strong{font-size:11.5px}.map-caption{left:6px;bottom:5px}}
@media(max-width:760px),(pointer:coarse){
  .camera-tools{right:6px;top:8px;gap:2px;padding:2px}
  .camera-tools [type=button]{min-width:32px;min-height:32px;padding:4px 7px;font-size:12px;white-space:nowrap}
}
.social-pin,.dining-pin{grid-template-columns:minmax(0,1fr);min-width:92px;max-width:clamp(128px,13vw,184px)}
.social-pin .pin-meta,.dining-pin .pin-meta{white-space:nowrap;margin-bottom:2px;padding-bottom:2px}
.meal-place{min-width:0;text-overflow:ellipsis;overflow:hidden;font-weight:500}
.social-pin strong,.dining-pin strong{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;white-space:normal;overflow-wrap:anywhere;line-height:1.35}
.place-post{cursor:pointer;display:flex;align-items:center;gap:8px;margin-top:6px;padding:12px 10px;width:100%;border:1px solid #a9b8d0;background:#fff;font:13px/1.5 Tahoma,sans-serif;text-align:left;color:#143f7c}.place-post strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.place-post span{margin-left:auto;flex:none}.place-post:hover{background:#e4efff}
.map-pin.saved{background:linear-gradient(#fffdf0,#fff0b9)}.saved .pin-meta{color:#784f07}
.choosing .map-pin,.choosing :deep(.atlas-inspector){display:none}.choosing model-viewer{cursor:crosshair}
.plan-tip{max-width:94%;z-index:5;background:#edf6ff;color:#173c74;border-color:#315f94;box-shadow:0 3px 12px #16325160}.plan-tip strong{overflow:hidden;text-overflow:ellipsis}.plan-tip .service-button{flex:none}
.plan-dot{background:#dcf6ff88;border-color:#005ddb;box-shadow:0 0 0 2px white,0 0 0 5px #24519966}
</style>