<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { prepareSocialImage } from '../atlas/social-image'
import SocialPhoto from './SocialPhoto.vue'
import SocialWindow from './SocialWindow.vue'
import EntryLike from './EntryLike.vue'
import type { CampusPost, ReviewCounts } from '../atlas/social'
import { venueKind } from '../atlas/dining'
import type { Place } from '../atlas/types'
import type { CampusGPS } from '../atlas/location'

const props = defineProps<{
  places: Place[]
  username: string | null
  viewer: string | null
  feed: CampusPost[]
  menus: CampusPost[]
  recent: CampusPost[]
  mine: CampusPost[]
  available: boolean
  busy: boolean
  error: string
  dining: CampusPost[]
  reviewCounts: ReviewCounts
  loadingReviews: boolean
  gps: CampusGPS
  address?: Place
  mapError: string
  publish: (content: string, image?: File) => Promise<boolean>
}>()

const emit = defineEmits<{
  post: [post: CampusPost]
  like: [entry: CampusPost]
  retry: []
  login: []
  profile: []
  venue: [id:string]
  reroll: []
}>()

const MAX = 180
const draft = ref('')
const image = shallowRef<File>()
const preview = ref('')
const preparing = ref(false)
const imageError = ref('')
watch(image, (file, _, cleanup) => {
  const url = file ? URL.createObjectURL(file) : ''
  preview.value = url
  if (url) cleanup(() => URL.revokeObjectURL(url))
})

async function pickImage(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  const owner = props.viewer
  if (!file || !owner) return
  preparing.value = true
  publishNotice.value = imageError.value = ''
  try {
    const prepared = await prepareSocialImage(file)
    if (owner === props.viewer) image.value = prepared
  } catch (cause) {
    if (owner === props.viewer) imageError.value = cause instanceof Error ? cause.message : '无法处理图片，请重新选择。'
  } finally {
    preparing.value = false
  }
}

function removeImage() {
  image.value = undefined
  imageError.value = ''
}
const {status:gpsStatus,message:gpsMessage} = props.gps
const publishNotice = ref('')
const inbox = ref<InstanceType<typeof SocialWindow>>()
const composer = ref<InstanceType<typeof SocialWindow>>()
const publicTabs = { feed: '为你推荐', recent: '最新', dining: '餐饮点评' }
const search = ref('')
const kinds = ['全部','食堂','饭店'] as const
const kind = ref<typeof kinds[number]>('全部')
const sentiment = ref<'all'|'positive'|'negative'>('all')
const chosen = ref('')
const selected = computed(()=>props.places.find(p=>p.id===chosen.value))
const counts = (id:string) => props.reviewCounts[id] ?? {positive:0,negative:0}
const total = (id:string) => counts(id).positive + counts(id).negative
const sortOrder=ref<'time'|'likes'>('time')
const term = computed(()=>search.value.trim().toLowerCase())
const dishMatches = computed(()=>{
  const found = new Map<string,CampusPost>()
  for (const dish of props.menus) {
    const id=dish.diningPlaceId
    if (!id || (term.value && !`${dish.title ?? ''} ${dish.content}`.toLowerCase().includes(term.value))) continue
    if (!found.has(id) || (!found.get(id)?.imageUrl && dish.imageUrl)) found.set(id,dish)
  }
  return found
})
const cover = (id:string) => dishMatches.value.get(id)?.imageUrl
const venues = computed(()=>{
  return props.places.filter(p=>p.diningHall && (kind.value==='全部'||venueKind(p)===kind.value)
    && (!term.value || [p.name,...p.aliases].some(name=>name.toLowerCase().includes(term.value)) || dishMatches.value.has(p.id)))
    .sort((a,b)=>total(b.id)-total(a.id)||Number(!!cover(b.id))-Number(!!cover(a.id)))
})
function selectVenue(id:string) {
  if (chosen.value===id) return
  chosen.value=id
  sentiment.value='all'
  emit('venue',id)
}
function leaveVenue() {selectVenue('')}
onBeforeUnmount(leaveVenue)
const tabs = computed(() => props.username ? { ...publicTabs, mine: '我的留言' } : publicTabs)
const tab = ref<keyof typeof publicTabs|'mine'>('feed')
watch(tab,leaveVenue)
watch(() => props.viewer, () => {
  composer.value?.close()
  draft.value = publishNotice.value = ''
  removeImage()
  if (tab.value === 'mine') tab.value = 'feed'
})
const items = computed(() => {
  if (tab.value !== 'dining') return props[tab.value]
  const reviews=props.dining.filter(post=>post.diningPlaceId===chosen.value && (sentiment.value==='all'||post.sentiment===sentiment.value))
  // The server already orders by timestamp, so a stable sort keeps the newest tie first.
  return sortOrder.value==='likes' ? reviews.sort((a,b)=>b.likes-a.likes) : reviews
})
const stamp = new Intl.DateTimeFormat('zh-CN', { timeZone:'Asia/Shanghai', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit' })
const placeName = (id: string) => props.places.find(place => place.id === id)?.name ?? id
const trimmed = computed(() => draft.value.trim())
const charCount = computed(() => [...trimmed.value].length)
const isTooLong = computed(() => charCount.value > MAX)

const validationReason = computed(() => {
  if (isTooLong.value) return `已超出 ${charCount.value - MAX} 字，请精简后再发布。`
  if (!charCount.value && !image.value) return '请输入文字或添加一张图片。'
  return ''
})
const canPublish = computed(() => !!props.username && !!props.address && props.available && !props.busy && !preparing.value && !validationReason.value)

function open() {
  tab.value = 'feed'
  emit('reroll')
  publishNotice.value = ''
  inbox.value?.open()
}
function close() { inbox.value?.close() }

function compose() {
  if (!props.username) return
  props.gps.refresh()
  publishNotice.value = ''
  composer.value?.open()
}

function onDraftInput(event: Event) {
  draft.value = (event.target as HTMLTextAreaElement).value
  publishNotice.value = ''
}

async function submit() {
  if (!canPublish.value || !props.address) return
  const name = props.address.name
  const content = trimmed.value
  publishNotice.value = ''
  if (await props.publish(content, image.value)) {
    draft.value = ''
    removeImage()
    composer.value?.close()
    tab.value = 'mine'
    publishNotice.value = `已发布 · ${name}`
  }
}

defineExpose({ open, close })
</script>

<template>
  <SocialWindow ref="inbox" class="social-drawer" title="校园留言" code="CAMPUS POSTS" @close="leaveVenue">
    <div class="inbox-tools">
      <template v-if="username">
        <strong class="account-name" :title="username">{{ username }}</strong>
        <component :is="'button'" type="button" class="profile-link" :disabled="busy" @click="emit('profile')">个人中心</component>
        <component :is="'button'" type="button" class="social-btn primary" id="social-compose" aria-haspopup="dialog"
          :disabled="busy" @click="compose">{{ draft || image ? '继续编辑' : '写留言' }}</component>
      </template>
      <template v-else>
        <span class="social-note">{{tab==='dining'?'校园餐饮':'校园留言'}}</span>
        <component :is="'button'" type="button" class="social-btn primary" id="social-login" aria-haspopup="dialog"
          :disabled="!available || busy" @click="emit('login')">登录</component>
      </template>
    </div>
    <nav class="post-tabs" aria-label="留言列表">
      <component v-for="(name, key) in tabs" :key="key" :is="'button'" type="button" class="post-tab" :data-tab="key"
        :aria-pressed="tab === key" @click="tab = key; publishNotice = ''">{{ name }}</component>
    </nav>
    <div v-if="!available" class="social-offline" role="status">
      <span class="social-offline-text">{{ error || '正在连接留言服务…' }}</span>
      <component :is="'button'" type="button" class="social-btn" :disabled="busy" @click="emit('retry')">重新连接</component>
    </div>
    <p v-else-if="error" class="social-error" role="alert">{{ error }}</p>
    <p v-if="publishNotice" class="social-success" role="status">{{ publishNotice }}</p>
    <div v-if="tab==='dining'" class="dining-filter">
      <template v-if="!selected">
        <component :is="'input'" id="venue-search" type="search" :value="search" @input="search=$event.target.value" placeholder="搜索食堂、饭店或菜名" aria-label="搜索食堂、饭店或菜名" />
        <div class="segments">
          <component :is="'button'" v-for="filter in kinds" :key="filter" type="button" :aria-pressed="kind===filter" @click="kind=filter">{{filter}}</component>
        </div>
      </template>
      <template v-else>
        <div class="venue-title">
          <component :is="'button'" id="venue-back" type="button" class="social-btn" @click="leaveVenue">‹ 返回</component>
          <strong>{{selected.name}}</strong>
          <select id="review-order" v-model="sortOrder" aria-label="点评排序">
            <option value="time">按时间</option><option value="likes">按点赞</option>
          </select>
        </div>
        <div class="segments">
          <component :is="'button'" type="button" :aria-pressed="sentiment==='all'" @click="sentiment='all'">全部</component>
          <component :is="'button'" type="button" data-rating="positive" :aria-pressed="sentiment==='positive'" @click="sentiment='positive'">好评 {{counts(chosen).positive}}</component>
          <component :is="'button'" type="button" data-rating="negative" :aria-pressed="sentiment==='negative'" @click="sentiment='negative'">差评 {{counts(chosen).negative}}</component>
        </div>
      </template>
    </div>
    <div v-if="tab==='dining' && !selected" class="post-list venue-list">
      <p v-if="!venues.length" class="social-empty">没有找到相符的地点</p>
      <component v-for="place in venues" :key="place.id" :is="'button'" type="button" class="venue-row" :data-venue="place.id" @click="selectVenue(place.id)">
        <span>
          <component v-if="cover(place.id)" :is="'img'" class="venue-thumb" :src="cover(place.id)" loading="lazy" alt="" />
          <small>{{venueKind(place)}}</small><strong>{{place.name}}</strong><small v-if="place.unavailable">暂停营业</small>
        </span>
        <span class="totals"><template v-if="total(place.id)">好评 {{counts(place.id).positive}} · 差评 {{counts(place.id).negative}}</template>
          <template v-else>暂无评论</template> ›</span>
      </component>
    </div>
    <div v-else :key="tab+chosen+sentiment" class="post-list">
      <div v-if="!items.length" class="social-empty">
        <strong v-if="tab==='dining'">{{loadingReviews?'正在读取评论…':sentiment==='positive'?'暂无好评':sentiment==='negative'?'暂无差评':'暂无评论'}}</strong>
        <strong v-else>{{ tab === 'mine' ? '还没有留言' : '暂时没有新的日常分享' }}</strong>
      </div>
      <article v-for="entry in items" :key="entry.id" class="post-card" :class="{food:entry.category === 'dining'}">
        <component :is="'button'" type="button" class="post-open" :data-post-id="entry.id"
          :data-my-post-id="tab==='mine' ? entry.id : undefined" aria-haspopup="dialog" @click="emit('post',entry)">
          <span class="post-line">
            <strong>{{ entry.title || placeName(entry.diningPlaceId ?? entry.placeId) }}</strong>
            <time>{{ stamp.format(new Date(entry.createdAt)) }}</time>
          </span>
          <span class="post-excerpt">{{ entry.content || '查看图片留言' }}</span>
          <component v-if="entry.imageUrl" :is="'img'" loading="lazy" class="post-thumb" :src="entry.imageUrl" alt="" />
          <span v-else class="arrow" aria-hidden="true">›</span>
        </component>
        <span class="post-foot">
          <b v-if="entry.recommendation==='nearby'">附近<template v-if="entry.distance !== undefined"> · 约 {{entry.distance}} 米</template></b>
          <b v-else-if="entry.recommendation==='recent'">最新分享</b>
          <b v-else-if="entry.recommendation==='popular'">今日热门</b>
          <b v-else-if="entry.sentiment" :class="entry.sentiment">{{entry.sentiment==='positive'?'好评':'差评'}}</b>
          <template v-else>日常分享</template>{{ entry.title ? ' · '+placeName(entry.diningPlaceId ?? entry.placeId) : '' }}{{entry.bookmarked?' · 已收藏':''}}
        </span>
        <EntryLike :entry="entry" :username="username" :available="available" :busy="busy"
          @like="emit('like',$event)" @login="emit('login')" />
      </article>
    </div>
  </SocialWindow>

  <SocialWindow ref="composer" title="写留言" code="NEW POST" class="composer-window">
      <component :is="'fieldset'" class="social-card composer">
        <div v-if="!available || error" class="social-offline" role="status">
          <span class="social-offline-text">{{ error || '正在连接留言服务…' }}{{ draft || image ? ' 草稿已保留。' : '' }}</span>
          <component v-if="!available" :is="'button'" type="button" class="social-btn" :disabled="busy" @click="emit('retry')">重新连接</component>
        </div>
        <component :is="'label'" class="social-label" :class="{ over: isTooLong }" for="social-text">
          内容（{{ charCount }}/{{ MAX }}）
        </component>
        <component :is="'textarea'" id="social-text" :value="draft" @input="onDraftInput"
          class="social-text" rows="3" :aria-invalid="isTooLong"
          :disabled="busy" placeholder="分享一件校园小事，或推荐一道你爱吃的菜…" />
        <div id="social-address" class="post-location" role="status">
          <i aria-hidden="true"></i>
          <span>{{ mapError || address?.name || (gpsStatus==='idle' ? '请在个人中心开启定位' : gpsMessage) }}</span>
          <component v-if="mapError" :is="'button'" class="social-btn" type="button" @click="emit('retry')">重试</component>
        </div>
        <div class="photo-row">
          <SocialPhoto v-if="preview" :src="preview" alt="待发布的图片" />
          <component :is="'label'" class="social-btn pick-photo" :class="{ disabled: busy || preparing }">
            {{ preparing ? '处理中…' : image ? '更换图片' : '添加图片' }}
            <component :is="'input'" id="social-image" type="file" accept="image/jpeg,image/png,image/webp"
              :disabled="busy || preparing" @change="pickImage" />
          </component>
          <component v-if="image" :is="'button'" type="button" class="social-btn remove-photo"
            :disabled="busy || preparing" @click="removeImage">移除</component>
          <span v-else class="social-note">限 1 张 · JPG / PNG / WebP · 12 MB 内</span>
        </div>
        <p v-if="imageError" class="social-hint warn" role="alert">{{ imageError }}</p>
        <p v-if="validationReason" class="social-hint" :class="{ warn: isTooLong }" role="status">
          {{ validationReason }}
        </p>
        <div class="composer-row">
          <component :is="'button'" type="button" class="social-btn primary" :disabled="!canPublish" @click="submit">
            {{ busy ? '提交中…' : '发布留言' }}
          </component>
          <span class="social-note">日常分享公开 7 天 · 餐饮点评长期公开</span>
        </div>
      </component>

  </SocialWindow>
</template>

<style scoped>
.inbox-tools{display:flex;align-items:center;gap:8px;padding:10px 6px}
.account-name{white-space:nowrap;min-width:0;overflow:hidden;text-overflow:ellipsis;color:#143f7c}
.profile-link{border:none;background:none;color:#355a82;cursor:pointer;text-decoration:underline;font:12px Tahoma,sans-serif;flex:none;padding:7px 3px}
.post-tabs{display:flex;gap:3px;padding:0 3px}
@media(max-width:380px){.post-tabs .post-tab{flex:auto;font-size:12px;white-space:nowrap}}
.post-tab{flex:1;padding:8px 0;cursor:pointer;border:1px solid #8da5c0;border-radius:3px 3px 0 0;background:linear-gradient(#edf6ff,#d0deed);font-weight:bold;font-size:13px;color:#405473}
.post-tab[aria-pressed=true]{border-top:3px solid #225ab6;background:#fff;border-bottom-color:white;color:#17438f}.post-tab[data-tab=dining][aria-pressed=true]{border-top-color:#d58a26;color:#854406}
.social-offline{margin-top:8px;padding:6px 9px;border:1px solid #c9968c;border-left:4px solid #b34a40;border-radius:2px;background:#fdf3f1;color:#5a140e;display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;flex-shrink:0}
.social-offline-text{font-size:12px;font-weight:600;flex:1 1 180px;min-width:0}
.social-card{min-width:0;margin:6px 0 0;padding:15px;border:1px solid #8ba2bd;background:#fbfdff;display:flex;flex-direction:column;gap:8px}
.social-label{margin:0;font-size:12px;font-weight:700;color:#2e4b6b}
.social-label.over{color:#a3281d}
.post-location{display:flex;align-items:center;gap:7px;font-size:12px;color:#385780}
.post-location i{flex:none;width:10px;height:10px;box-sizing:border-box;margin:0 2px 3px;border:3px solid #285696;border-radius:50% 50% 50% 0;transform:rotate(-45deg)}
.post-location .social-btn{margin-left:auto}
.social-text{width:100%;border:1px solid #7f97b2;border-radius:2px;background:#fff;color:#102646;padding:6px 8px;font:13px/1.4 Tahoma,'Microsoft YaHei',sans-serif;box-shadow:inset 1px 1px #c4d0de}
.social-text{resize:vertical;min-height:64px}
.social-text[aria-invalid="true"]{border-color:#b34a40;box-shadow:inset 1px 1px #f2cbc6}
.social-text:focus-visible{outline:2px solid #174db7;outline-offset:1px}
.composer-row{display:flex;align-items:center;gap:8px 10px;flex-wrap:wrap;margin-top:2px}
.photo-row{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
.photo-row :deep(.post-photo){margin:0}
.photo-row :deep(.post-photo img){max-width:76px;max-height:52px}
.pick-photo{position:relative;display:inline-flex;align-items:center;overflow:hidden}
#social-image{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer}
.pick-photo:focus-within{outline:2px solid #174db7}
.pick-photo.disabled{opacity:.55}
.social-note{font-size:11px;color:#4d657f;min-width:0}
.inbox-tools .primary{margin-left:auto}
.social-hint{margin:0;font-size:11.5px;color:#365272;line-height:1.4}
.social-hint.warn{color:#a3281d;font-weight:600}
.social-success{margin:0;padding:5px 8px;border:1px solid #7fa05a;border-left:4px solid #3f7a2f;border-radius:2px;background:#eef9df;color:#1f4722;font-size:12px;font-weight:600}
.post-list{padding:6px;max-height:52dvh;overflow:auto;overscroll-behavior:contain;background:#f8fbff;border:1px inset #adc0d3;scrollbar-color:#92a7c4 #edf4fc}
.post-card{display:grid;position:relative;align-items:center;grid-template-columns:minmax(0,1fr) auto;gap:6px 10px;background:white;border:1px solid #b2c6dc;border-left:4px solid #b14d99;box-shadow:0 1px 2px #122c5014;padding:9px 10px;color:#233d5d;font:13px/1.45 Tahoma,'Microsoft YaHei',sans-serif}
.post-card.food{border-left-color:#d98b21}.post-card+.post-card{margin-top:6px}.post-card:hover,.post-card:focus-within{background:#edf5ff;border-color:#407bc3}
.post-open{grid-column:1/-1;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 9px;text-align:left;font:inherit;color:inherit;cursor:pointer;background:none;border:0;padding:0;align-items:center}
.post-open::after{content:'';position:absolute;inset:0}
.post-line{display:flex;align-items:center;gap:6px}.post-line strong,.post-excerpt,.post-foot{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.post-line strong{color:#143f7c;font-size:14px}.post-line time{margin-left:auto;color:#516783;flex:none;font-size:11px}
.post-foot{font-size:11px;color:#566d87}.post-thumb,.arrow{grid-column:2;grid-row:1 / 3;align-self:center}.post-thumb{width:48px;height:48px;object-fit:cover;border:1px solid #8ca2bc}.arrow{font:24px Tahoma;color:#55769f}
.social-empty{text-align:center;padding:34px 18px;color:#5c748e;font-size:12px}.social-empty strong{color:#244776;font-size:15px}.social-empty p{margin:7px 0 0}
.dining-filter{padding:10px;display:grid;gap:8px;border:1px solid #a0b8d0;border-bottom:none;background:#fffaf0}
#venue-search{border:1px inset #93a7bd;padding:7px 9px;font:14px Tahoma,sans-serif;color:#152d48;background:#fff;min-width:0;width:100%;box-sizing:border-box}
.segments,.venue-row,.venue-title,.venue-row>span{display:flex;align-items:center;gap:7px}
.segments [type=button]{flex:1;min-height:31px;border:1px solid #849ab1;background:var(--metal);color:#355578;font:bold 12px Tahoma,sans-serif;cursor:pointer}
.segments [aria-pressed=true]{background:linear-gradient(#fff3cc,#ffe3a0);color:#713e00;border:1px inset #c28c4c}
.venue-title{font-size:15px;color:#603909}.venue-list{gap:0;padding:3px 7px}.venue-row{justify-content:space-between;padding:11px 6px;border:0;border-bottom:1px solid #cedcec;color:#1b4272;background:white;text-align:left;font:13px Tahoma,sans-serif}
.venue-row{width:100%;cursor:pointer}.venue-row:hover{background:#fef6d8}.venue-row small{flex:none;border:1px solid #efd496;background:#fff4db;font-size:11px;padding:2px 4px;color:#774409}
.venue-thumb{width:38px;height:38px;object-fit:cover;border:1px solid #a8b7c6;flex:none}.venue-row>span:first-child{min-width:0}.venue-row strong{overflow-wrap:anywhere}
#review-order{margin-left:auto;flex:none;min-height:34px;padding:3px 6px;border:1px solid #849ab1;background:#fff;color:#3a5270;font:700 13px Tahoma,sans-serif}.venue-title strong{min-width:0;overflow-wrap:anywhere}
.totals{flex:none;font-size:11px;color:#516884}.post-foot b{color:#365880}.post-foot .negative{color:#a23532}.post-foot .positive{color:#32753b}
@media(max-width:760px),(max-height:540px),(pointer:coarse){
  .social-card{padding:10px;gap:7px}
  .social-text,#venue-search{font-size:16px;box-sizing:border-box}
  .social-text{resize:none;min-height:60px;height:clamp(60px,calc(var(--visible-height,100dvh) * .2),116px)}
  .photo-row .social-note,.composer-row .social-note{flex:1 1 120px;overflow-wrap:anywhere}
  .post-location span,.venue-title strong{overflow-wrap:anywhere;min-width:0}
  .inbox-tools{gap:6px}.inbox-tools .primary{flex-shrink:0}
  .post-list{max-height:min(53dvh,440px)}.post-card{gap:6px;padding:8px}
  .venue-row{flex-wrap:wrap}.totals{margin-left:auto}
  .segments [type=button]{min-height:36px;padding-inline:4px}
}
</style>
