<script setup lang="ts">
import { computed, nextTick, reactive, ref, shallowRef, watch } from 'vue'
import type {
  Commands,
  Place,
  DataState,
  Row,
  Scope,
  ScreenModel,
} from '../atlas/types'
import CampusMap from './CampusMap.vue'
// #ifndef CAMPUS_RELEASE
import DebugPanel from './DebugPanel.vue'
// #endif
import campusIcon from '../static/campus-os.svg'
import SocialDesk from './SocialDesk.vue'
import SocialWindow from './SocialWindow.vue'
import { asset } from '../atlas/sources'
import PersonalCenter from './PersonalCenter.vue'
import PostWindow from './PostWindow.vue'
import ScheduleBar from './ScheduleBar.vue'
import { useCampusLocation } from '../atlas/location'
import { useSocial } from '../atlas/social'
import { createDiningPicker } from '../atlas/dining'
import type { Guide } from '../atlas/dining-guides'
import { campusNotes } from '../atlas/featured-notes'
import type { CampusPost } from '../atlas/social'

interface CampusMapHandle {
  focus: (placeId: string) => void
  centerSelf: () => void
  pickPlan: () => Promise<Place|undefined>
  cancelPlan: () => void
}

const props = defineProps<{
  model: ScreenModel
  actions: Commands
}>()

const campusMapRef = ref<CampusMapHandle | null>(null)
const showMapSources = ref(false)
// #ifndef CAMPUS_RELEASE
const debugOpen = ref(false)
// #endif
const profile = ref<'home'|'login'|'import'|'add'>()
const settings = reactive({courses:true,dining:true,posts:true})
const timeline = ref<HTMLElement>()
function showTimeline() {
  profile.value = undefined
  socialRef.value?.close()
  nextTick(()=>timeline.value?.scrollIntoView({block:'start'}))
}
function centerSelf() {
  profile.value = undefined
  socialRef.value?.close()
  campusMapRef.value?.centerSelf()
  document.getElementById('map-stage')?.scrollIntoView({block:'nearest'})
}
const selectedPost = shallowRef<CampusPost | Guide>()
const socialRef = ref<InstanceType<typeof SocialDesk> | null>(null)
const gps = useCampusLocation()
const { feed, recent, diningPosts, mine, likedPosts, bookmarks, bookmark, reroll, browse, venueReviews, reviewCounts, loadingReviews, planPlace,
  scheduleAccess, socialPlaces, address, mapError, available: socialAvailable, busy: socialBusy,
  error: socialError, username, viewer, authenticate, logout, publish, like, refresh: refreshSocial } = useSocial(() => props.model.places, gps)
const pickingPlan=ref(false)
async function pickPlace() {
  socialRef.value?.close()
  props.actions.close()
  pickingPlan.value=true
  try {return await campusMapRef.value?.pickPlan()}
  finally {pickingPlan.value=false}
}
const mapPlaces=computed(()=>{
  const pins=props.model.rows.flatMap(row=>row.place?.id.startsWith('pin:')?[row.place]:[])
  return pins.length ? socialPlaces.value.concat(pins) : socialPlaces.value
})
// Keep sourced cards distinct from student posts and out of the popularity draw.
const digest = computed(()=>campusNotes.filter(note=>props.model.places.some(place=>place.id===note.placeId)))
const displayedFeed = computed<(CampusPost | Guide)[]>(()=>[...feed.value,...digest.value])
const mapPosts=computed(()=>{
  if (!settings.posts) return []
  const visible:(CampusPost | Guide)[] = [...feed.value]
  const taken = new Set([...feed.value,...bookmarks.value].map(p=>p.placeId))
  if (settings.courses) for (const bubble of props.model.bubbles) taken.add(bubble.place.id)
  for (const note of digest.value) {
    if (visible.length >= 4) break
    if (!taken.has(note.placeId)) visible.push(note)
  }
  return visible.concat(bookmarks.value.filter(saved=>!feed.value.some(post=>post.id===saved.id)))
})
watch(viewer, (current, previous) => {
  campusMapRef.value?.cancelPlan()
  props.actions.setViewer(current)
  if (previous) {
    gps.stop()
    selectedPost.value=undefined
    settings.courses=settings.posts=settings.dining=true
  }
})
// #ifndef CAMPUS_RELEASE
watch(debugOpen, open => { if (!open) gps.picking.value = false })
// #endif
const isDemo = computed(() => props.model.source === 'demo')
const noSchedule = computed(() => !isDemo.value && !props.model.schedule && !props.model.fetchedAt)
const showDay = computed(() => props.model.schedule || props.model.previewing || (!isDemo.value && props.model.browsingDate))
const clockLabel = computed(() => {
  // #ifndef CAMPUS_RELEASE
  if (props.model.previewing) return '预览时间'
  // #endif
  return '北京时间'
})
const syncLabel = computed(() => {
  // #ifndef CAMPUS_RELEASE
  if (isDemo.value) return '演示课表'
  // #endif
  return noSchedule.value ? '我的课表' : '上次同步'
})
const postDetail = computed(() => {
  const post = selectedPost.value
  if (!post || 'source' in post) return post
  return bookmarks.value.find(p=>p.id===post.id) ?? venueReviews.value.find(p=>p.id===post.id) ?? mine.value.find(p => p.id === post.id) ??
    (post.category === 'dining' ? diningPosts.value : recent.value).find(p => p.id === post.id) ??
    likedPosts.value.find(p=>p.id===post.id)
})
watch(postDetail, value => {
  if (!value) selectedPost.value = undefined
})
function locatePost(placeId: string) {
  selectedPost.value = undefined
  profile.value = undefined
  socialRef.value?.close()
  focusPlace(placeId)
}

function reconnect() {
  // #ifndef CAMPUS_RELEASE
  if (isDemo.value || (!viewer.value && props.model.liveAvailable)) {
    props.actions.reconnect()
    return
  }
  // #endif
  profile.value = 'import'
}

const isConnected = computed(() => props.model.dataState !== 'disconnected')
const mapSession = computed(() => `${props.model.source}:${props.model.accountId}:${isConnected.value}`)
watch(mapSession, gps.stop)
const pickDining = createDiningPicker()
const dining = computed(() => settings.dining && props.model.remindersEnabled
  ? pickDining(props.model.date, props.model.time, props.model.places, diningPosts.value)
  : null)

const visibleRows = computed<Row[]>(() =>
  props.model.dataState === 'disconnected' ? [] : props.model.rows
)

const selectedIds = computed(() => new Set(props.model.selection.map((row) => row.id)))

const timelineSummary = computed(() => {
  let activeCount = 0
  let soonCount = 0
  let mappedCount = 0
  for (const row of visibleRows.value) {
    if (row.status === 'active') activeCount += 1
    if (row.status === 'soon') soonCount += 1
    if (row.scope === 'mapped') mappedCount += 1
  }
  return {
    total: visibleRows.value.length,
    activeCount,
    soonCount,
    mappedCount,
  }
})

const dataStateMeta = computed<{
  badge: string
  tone: 'ready' | 'loading' | 'cached' | 'warn' | 'error' | 'muted'
}>(() => {
  const map: Record<
    DataState,
    { badge: string; tone: 'ready' | 'loading' | 'cached' | 'warn' | 'error' | 'muted' }
  > = {
    ready: noSchedule.value ? { badge: '未导入课表', tone: 'muted' } : { badge: '已同步', tone: 'ready' },
    loading: { badge: '同步中', tone: 'loading' },
    cached: { badge: '离线缓存', tone: 'cached' },
    error: { badge: '获取失败', tone: 'error' },
    expired: { badge: '授权失效', tone: 'warn' },
    disconnected: { badge: '未连接', tone: 'muted' },
    'no-term': { badge: '无学期覆盖', tone: 'warn' },
  }
  return map[props.model.dataState]
})

const showTimelineBanner = computed(() => {
  const state = props.model.dataState
  if (state === 'cached') return true
  if (visibleRows.value.length > 0 && (state === 'loading' || state === 'error' || state === 'expired')) {
    return true
  }
  if (state === 'ready' && visibleRows.value.length > 0 && Boolean(props.model.message)) {
    return true
  }
  return false
})

const showEmptyStateCard = computed(() => {
  const state = props.model.dataState
  if (state === 'disconnected' || state === 'no-term') return true
  return visibleRows.value.length === 0
})

const selectionHeaderTitle = computed(() => {
  const items = props.model.selection
  if (items.length === 0) return ''
  if (items.length === 1) {
    return items[0].place?.name ? `${items[0].place.name} · 行程详情` : '行程详情'
  }
  const firstPlaceId = items[0].place?.id
  const samePlace =
    Boolean(firstPlaceId) && items.every((item) => item.place?.id === firstPlaceId)
  if (samePlace && items[0].place) {
    return `${items[0].place.name} · 共 ${items.length} 项行程`
  }
  return `已选行程 · 共 ${items.length} 项`
})

function handleMapOpen(ids: string[]) {
  props.actions.open(ids)
}

function openRow(rowId: string) {
  props.actions.open([rowId])
}

function focusPlace(placeId: string) {
  campusMapRef.value?.focus(placeId)
}

function formatStatusText(row: Row): string {
  const base = row.statusLabel || ''
  if (row.status === 'soon' && row.remaining > 0 && !base.includes('分钟')) {
    return `${base} · 还有 ${row.remaining} 分钟`
  }
  return base
}

function sourceLabel(source: Row['source']): string {
  if (source === 'bingyan') return '云端同步'
  // #ifndef CAMPUS_RELEASE
  if (source === 'fixture') return '演示样例'
  // #endif
  return '自建日程'
}

function scopeMeta(row: Row): { label: string; detail: string; tone: Scope } {
  if (row.scope === 'mapped') {
    const placeName = row.place?.name || '校园地点'
    return {
      label: placeName,
      detail: row.placeId?.startsWith('pin:') ? placeName : `${placeName}（楼宇级定位）`,
      tone: 'mapped',
    }
  }
  if (row.scope === 'outside') {
    return {
      label: '当前地图未覆盖',
      detail: '当前地图未覆盖（不在主校区取景范围内）',
      tone: 'outside',
    }
  }
  return {
    label: '暂未定位',
    detail: '暂未定位（未匹配到已标记地点）',
    tone: 'unknown',
  }
}

</script>

<template>
  <div
    id="atlas-dashboard"
    class="atlas-shell"
    :data-source="model.source"
    :data-state="model.dataState"
  >
    <div class="desktop-strip">
      <span><i aria-hidden="true" /> LIFE IN HUST <b>/</b> DESKTOP</span>
      <span>MILLENNIUM EDITION</span>
    </div>
    <header class="atlas-header" aria-label="校园行程顶部状态栏" :inert="pickingPlan || undefined">
      <div class="header-primary">
        <div class="brand-group">
          <img class="brand-mark" :src="campusIcon" width="48" height="48" alt="" />
          <div class="brand-copy">
            <div class="brand-title-row">
              <h1 class="brand-title" lang="en">Life in <em>Hust</em></h1>
              <!-- #ifndef CAMPUS_RELEASE -->
              <span
                id="atlas-mode-badge"
                class="mode-badge"
                :class="isDemo ? 'mode-demo' : 'mode-live'"
              >
                {{ isDemo ? '演示模式' : model.previewing ? '课表预览' : '实况模式' }}
              </span>
              <!-- #endif -->
            </div>
            <p class="brand-subtitle">活在华科大 <span>/</span> 主校区</p>
          </div>
        </div>

        <div class="status-strip" aria-label="当前时间与账号信息">
          <div id="atlas-beijing-datetime" class="meta-block meta-clock">
            <span class="meta-label">{{ clockLabel }} <small>UTC+8</small></span>
            <strong class="lcd-time mono-num">{{ model.time || '—' }}</strong>
          </div>

          <!-- #ifndef CAMPUS_RELEASE -->
          <div
            v-if="isDemo || model.previewing"
            id="atlas-demo-clock"
            class="demo-clock-chip"
            :class="{preview:model.previewing}"
          >
            <span class="demo-clock-dot" :class="{ running: model.playing }" aria-hidden="true" />
            <span class="demo-clock-title">{{ model.previewing ? model.date : '演示时钟' }}</span>
            <span class="demo-clock-state">{{ model.playing ? `${model.speed}×` : '已暂停' }}</span>
            <component v-if="model.previewing" :is="'button'" type="button" id="atlas-realtime-btn" @click="actions.realTime()">恢复实时</component>
          </div>
          <!-- #endif -->

          <div class="meta-block">
            <span class="meta-label">当前账号</span>
            <span id="atlas-account-name" class="meta-value">
              {{ username || '访客' }}
            </span>
          </div>

          <div class="meta-block">
            <span class="meta-label">{{ syncLabel }}</span>
            <span id="atlas-fetched-at" class="meta-value mono-num">
              {{ isDemo ? model.account : model.fetchedAt || '未导入' }}
            </span>
          </div>
        </div>
      </div>

      <div class="header-actions">
        <component :is="'button'" id="profile-toggle-btn" class="btn btn-primary" type="button" aria-haspopup="dialog"
          @click="profile='home'">个人中心</component>

        <component :is="'button'"
          id="social-toggle-btn"
          type="button"
          class="btn btn-social"
          aria-haspopup="dialog"
          @click="socialRef?.open()"
        >
          校园留言
        </component>


        <!-- #ifndef CAMPUS_RELEASE -->
        <component :is="'button'"
          id="debug-toggle-btn"
          type="button"
          class="btn btn-debug"
          :class="{ active: debugOpen }"
          :aria-expanded="debugOpen"
          aria-controls="debug-panel"
          @click="debugOpen = !debugOpen"
        >
          {{ debugOpen ? '收起调试' : '调试' }}
        </component>
        <!-- #endif -->
      </div>
    </header>

    <!-- #ifndef CAMPUS_RELEASE -->
    <DebugPanel v-if="debugOpen" :key="mapSession" :model="model" :actions="actions" :gps="gps" :address="address?.place" />
    <!-- #endif -->

    <SocialDesk :key="mapSession" ref="socialRef" :places="socialPlaces" :feed="displayedFeed" :recent="recent" :dining="venueReviews" :mine="mine"
      :review-counts="reviewCounts" :loading-reviews="loadingReviews" @venue="browse" @reroll="reroll(); refreshSocial()"
      :gps="gps" :address="address?.place" :map-error="mapError"
      :available="socialAvailable" :busy="socialBusy" :error="socialError"
      :username="username" :viewer="viewer" @login="profile='login'" @profile="profile='home'"
      :publish="publish" @post="selectedPost = $event" @retry="refreshSocial" />
    <PostWindow v-if="postDetail" :entry="postDetail" :places="socialPlaces" :own="'own' in postDetail && postDetail.own" @bookmark="bookmark"
      :available="socialAvailable" :busy="socialBusy" :error="socialError"
      :username="username" @login="profile='login'"
      @close="selectedPost = undefined" @locate="locatePost" @like="like" @retry="refreshSocial" />
    <PersonalCenter v-if="profile" :initial="profile" :model="model" :actions="actions" :gps="gps"
      :bookmarks="bookmarks" :pick-place="pickPlace"
      :username="username" :viewer="viewer" :authenticate="authenticate" :schedule-access="scheduleAccess"
      :available="socialAvailable" :busy="socialBusy" :error="socialError" :mine="mine" :liked="likedPosts"
      :places="socialPlaces" :settings="settings" @logout="logout" @retry="refreshSocial" @close="profile=undefined"
      @toggle="settings[$event]=!settings[$event]" @center="centerSelf" @timeline="showTimeline" @post="selectedPost=$event" />

    <main class="atlas-main">
      <aside ref="timeline" id="timeline-panel" class="timeline-pane" aria-label="今日行程时间线" :inert="pickingPlan || undefined">
        <div class="timeline-head">
          <div class="timeline-head-top">
            <h2 class="pane-title"><span class="pane-index">01</span> {{ showDay ? '我的行程' : '今日行程' }}</h2>
            <span class="state-chip" :class="`tone-${dataStateMeta.tone}`">
              {{ dataStateMeta.badge }}
            </span>
            <component :is="'button'" type="button" class="mini-btn" aria-label="添加日程" aria-haspopup="dialog" @click="profile='add'">＋ 日程</component>
          </div>
          <div class="timeline-stats">
            <span class="stat-item mono-num">{{ model.date || '—' }}</span>
            <component v-if="noSchedule && model.browsingDate" :is="'button'" type="button" class="mini-btn" @click="actions.date(model.today)">回到今天</component>
            <span class="stat-sep" aria-hidden="true">·</span>
            <span class="stat-item">共 {{ timelineSummary.total }} 项</span>
            <template v-if="timelineSummary.activeCount > 0">
              <span class="stat-sep" aria-hidden="true">·</span>
              <span class="stat-item stat-active">
                进行中 {{ timelineSummary.activeCount }}
              </span>
            </template>
            <template v-if="timelineSummary.soonCount > 0">
              <span class="stat-sep" aria-hidden="true">·</span>
              <span class="stat-item stat-soon">
                即将开始 {{ timelineSummary.soonCount }}
              </span>
            </template>
          </div>
        </div>

        <ScheduleBar v-if="model.schedule" :schedule="model.schedule" :date="model.date" :select="actions.date" />
        <div class="timeline-body">
          <div
            v-if="showTimelineBanner"
            id="timeline-state-banner"
            class="state-banner"
            :class="`banner-${model.dataState}`"
            role="status"
          >
            <div class="banner-copy">
              <strong v-if="model.dataState === 'cached'" class="banner-title">
                正在展示离线缓存课表（上次获取：{{ model.fetchedAt || '未知时间' }}）
              </strong>
              <strong v-else-if="model.dataState === 'loading'" class="banner-title">
                正在同步最新课表…
              </strong>
              <strong v-else-if="model.dataState === 'error'" class="banner-title">
                刷新失败，未能获取最新数据
              </strong>
              <strong v-else-if="model.dataState === 'expired'" class="banner-title">
                账号授权已失效，请重新连接
              </strong>
              <p v-if="model.message" class="banner-message">
                {{ model.message }}
              </p>
            </div>
            <div class="banner-actions">
              <component :is="'button'"
                v-if="model.dataState === 'cached' || model.dataState === 'error'"
                type="button"
                class="mini-btn"
                @click="actions.refresh()"
              >
                重试刷新
              </component>
              <component :is="'button'"
                v-if="model.dataState === 'expired'"
                type="button"
                class="mini-btn mini-primary"
                @click="reconnect"
              >
                重新连接
              </component>
            </div>
          </div>

          <div
            v-if="showEmptyStateCard"
            id="timeline-empty-state"
            class="empty-card"
            :class="`empty-${model.dataState}`"
            role="status"
          >
            <template v-if="model.dataState === 'disconnected'">
              <p class="empty-kicker">账号状态</p>
              <h3 class="empty-title">尚未连接账号</h3>
              <p class="empty-desc">
                {{ model.message || '请连接账号以读取今日课表；退出连接后已清空本地展示数据。' }}
              </p>
              <div class="empty-actions">
                <component :is="'button'"
                  type="button"
                  class="btn btn-primary"
                  @click="reconnect"
                >
                  重新连接
                </component>
                <!-- #ifndef CAMPUS_RELEASE -->
                <component :is="'button'"
                  v-if="!isDemo && !model.liveAvailable"
                  type="button"
                  class="btn btn-secondary"
                  @click="actions.source('demo')"
                >
                  切至演示模式
                </component>
                <!-- #endif -->
              </div>
            </template>

            <template v-else-if="model.dataState === 'expired'">
              <p class="empty-kicker">授权异常</p>
              <h3 class="empty-title">账号授权已失效</h3>
              <p class="empty-desc">
                {{ model.message || '当前凭证已过期，暂时无法读取课表（并非今日无课），请重新连接。' }}
              </p>
              <div class="empty-actions">
                <component :is="'button'"
                  type="button"
                  class="btn btn-primary"
                  @click="reconnect"
                >
                  重新连接
                </component>
                <!-- #ifndef CAMPUS_RELEASE -->
                <component :is="'button'" type="button" class="btn btn-ghost" @click="actions.disconnect()">退出连接</component>
                <!-- #endif -->
              </div>
            </template>

            <template v-else-if="model.dataState === 'loading'">
              <p class="empty-kicker">同步中</p>
              <h3 class="empty-title">正在获取今日行程…</h3>
              <p class="empty-desc">
                {{ model.message || '正在加载当日课表与校园地点，请稍候。' }}
              </p>
            </template>

            <template v-else-if="model.dataState === 'error'">
              <p class="empty-kicker">获取失败 · 无可用缓存</p>
              <h3 class="empty-title">暂时无法获取今日课表</h3>
              <p class="empty-desc">
                {{ model.message || '当前网络异常或服务不可用，且本地无可用缓存。这并不表示今日无课。' }}
              </p>
              <div class="empty-actions">
                <component :is="'button'"
                  type="button"
                  class="btn btn-primary"
                  @click="actions.refresh()"
                >
                  重试刷新
                </component>
              </div>
            </template>

            <template v-else-if="model.dataState === 'no-term'">
              <p class="empty-kicker">学期范围</p>
              <h3 class="empty-title">当前日期无已同步学期覆盖</h3>
              <p class="empty-desc">
                {{ model.message || '当前日期不在已同步的学期范围内，请检查 Hustoday 课表同步状态。' }}
              </p>
              <div class="empty-actions">
                <component :is="'button'"
                  type="button"
                  class="btn btn-secondary"
                  @click="actions.refresh()"
                >
                  重新同步
                </component>
              </div>
            </template>

            <template v-else-if="model.dataState === 'cached'">
              <p class="empty-kicker">离线缓存记录</p>
              <h3 class="empty-title">当前仅可查看上次获取的记录</h3>
              <p class="empty-desc">
                {{ model.message || `上次获取时间：${model.fetchedAt || '未知'}。联网后可重新刷新确认最新课表。` }}
              </p>
              <div class="empty-actions">
                <component :is="'button'"
                  type="button"
                  class="btn btn-secondary"
                  @click="actions.refresh()"
                >
                  重试刷新
                </component>
              </div>
            </template>

            <template v-else-if="noSchedule">
              <h3 class="empty-title">{{ model.browsingDate ? '这一天暂无日程' : '今天暂无日程' }}</h3>
              <div class="empty-actions">
                <component :is="'button'" type="button" class="btn btn-primary" @click="profile='import'">导入课表</component>
                <component :is="'button'" type="button" class="btn" @click="profile='add'">添加日程</component>
              </div>
            </template>
            <template v-else>
              <p class="empty-kicker">已同步学期</p>
              <h3 class="empty-title">{{ showDay ? '所选日期无课' : '今日无课' }}</h3>
              <p v-if="model.message" class="empty-desc">{{ model.message }}</p>
            </template>
          </div>

          <ul
            v-if="visibleRows.length > 0"
            id="timeline-list"
            class="timeline-list"
          >
            <li
              v-for="row in visibleRows"
              :key="row.id"
              class="timeline-item"
              :class="[
                `status-${row.status}`,
                { selected: selectedIds.has(row.id) },
              ]"
              :style="{ '--kind-color': row.color || '#1F5442' }"
              :data-row-id="row.id"
              :data-status="row.status"
              :data-scope="row.scope"
            >
              <component :is="'button'"
                type="button"
                class="row-main-btn"
                :aria-pressed="selectedIds.has(row.id)"
                @click="openRow(row.id)"
              >
                <div class="row-top-line">
                  <span class="row-time mono-num">{{ row.start }} – {{ row.end }}</span>
                  <span class="row-status-badge" :class="`badge-${row.status}`">
                    {{ formatStatusText(row) }}
                  </span>
                </div>

                <div class="row-title-line">
                  <span class="row-title">{{ row.title }}</span>
                </div>

                <div class="row-meta-tags">
                  <span class="kind-chip">
                    <span class="kind-dot" aria-hidden="true" />
                    {{ row.kindLabel || row.kind }}
                  </span>
                  <span v-if="row.scope !== 'mapped'" class="scope-chip" :class="`scope-${row.scope}`">
                    {{ scopeMeta(row).label }}
                  </span>
                </div>

                <div class="row-location-line">
                  <span class="location-label">地点</span>
                  <span class="location-raw">{{ row.locationRaw || '未填写地点' }}</span>
                </div>
              </component>

              <div v-if="row.scope === 'mapped' && row.place" class="row-action-bar">
                <component :is="'button'"
                  type="button"
                  class="locate-btn"
                  :data-locate-place="row.place.id"
                  :aria-label="`定位到${row.place.name}`"
                  @click="focusPlace(row.place.id)"
                >
                  定位
                </component>
              </div>
            </li>
          </ul>
        </div>
      </aside>

      <section id="map-stage" class="map-stage" aria-label="华科主校区东西区交互式校园地图">
        <CampusMap
          ref="campusMapRef"
          class="campus-map-canvas"
          :bubbles="settings.courses ? model.bubbles : []"
          :course-place-ids="model.coursePlaceIds"
          :date="model.date"
          :rows="model.rows"
          :places="mapPlaces" :plan-place="planPlace"
          :posts="mapPosts"
          :dining="dining"
          :gps="gps"
          :live-available="model.liveAvailable"
          @open="handleMapOpen"
          @post="selectedPost = $event"
        />

        <div class="map-hud-overlay" aria-hidden="false">
          <h2 class="pane-title"><span class="pane-index">02</span> 主校区三维地图</h2>
          <span class="map-window-code">MAIN CAMPUS / 3D</span>
          <span class="cartouche-count"><i aria-hidden="true" /> {{ settings.courses ? `${model.bubbles.length} 个行程提醒` : '提醒已关' }}</span>
        </div>

        <section
          v-if="model.selection.length > 0"
          id="detail-panel"
          class="detail-sheet"
          aria-label="行程详情"
        >
          <div class="detail-head">
            <div class="detail-head-copy">
              <p class="detail-kicker">EVENT INSPECTOR</p>
              <h3 class="detail-title">{{ selectionHeaderTitle }}</h3>
            </div>
            <component :is="'button'"
              id="detail-close-btn"
              type="button"
              class="detail-close-btn"
              aria-label="关闭详情"
              @click="actions.close()"
            >
              关闭
            </component>
          </div>

          <div class="detail-list">
            <article
              v-for="item in model.selection"
              :key="item.id"
              class="detail-item"
              :style="{ '--kind-color': item.color || '#1F5442' }"
              :data-detail-row-id="item.id"
            >
              <div class="detail-item-top">
                <h4 class="detail-item-title">{{ item.title }}</h4>
                <span class="row-status-badge" :class="`badge-${item.status}`">
                  {{ formatStatusText(item) }}
                </span>
              </div>

              <div class="detail-tags">
                <span class="kind-chip">
                  <span class="kind-dot" aria-hidden="true" />
                  {{ item.kindLabel || item.kind }}
                </span>
                <span class="source-chip">
                  {{ sourceLabel(item.source) }}
                </span>
              </div>

              <dl class="detail-facts">
                <div class="fact-row">
                  <dt>时间</dt>
                  <dd class="mono-num">{{ item.start }} – {{ item.end }}（北京时间）</dd>
                </div>
                <div class="fact-row">
                  <dt>原始地点</dt>
                  <dd>{{ item.locationRaw || '未填写地点' }}</dd>
                </div>
                <div class="fact-row">
                  <dt>定位状态</dt>
                  <dd>
                    <span class="scope-chip" :class="`scope-${scopeMeta(item).tone}`">
                      {{ scopeMeta(item).detail }}
                    </span>
                  </dd>
                </div>
              </dl>

              <div v-if="item.scope === 'mapped' && item.place" class="detail-item-footer">
                <component :is="'button'"
                  type="button"
                  class="locate-btn locate-btn-strong"
                  :data-detail-locate-place="item.place.id"
                  :aria-label="`定位到${item.place.name}`"
                  @click="focusPlace(item.place.id)"
                >
                  定位 · {{ item.place.name }}
                </component>
              </div>
            </article>
          </div>
        </section>
      </section>
    </main>
    <footer class="taskbar">
      <span class="tray-name"><img :src="campusIcon" width="19" height="19" alt="" /> 活在华科大</span>
      <span class="tray-path">华中科技大学 <b>/</b> 主校区 · 东区与西区</span>
      <component :is="'button'" type="button" class="tray-sources" aria-haspopup="dialog" @click="showMapSources=true">地图来源</component>
      <span class="tray-state">{{ dataStateMeta.badge }} · 已定位 {{ timelineSummary.mappedCount }}/{{ timelineSummary.total }} 项</span>
    </footer>
    <SocialWindow v-if="showMapSources" title="地图来源" code="MAP DATA" auto-open @close="showMapSources=false">
      <div class="map-sources">
        <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">© OpenStreetMap contributors · ODbL</a>
        <a :href="asset('hust-campus-building-geometry-source.json')" target="_blank" rel="noopener">建筑轮廓 · Overture Maps / 东亚建筑</a>
        <a :href="asset('hust-campus-dem-source.json')" target="_blank" rel="noopener">地形高程 · Copernicus GLO-30</a>
        <a :href="asset('hust-campus-survey-source.json')" target="_blank" rel="noopener">地表数据 · Sentinel-2 / Mapzen / USGS</a>
      </div>
    </SocialWindow>
  </div>
</template>

<style scoped src="./dashboard-y2k.css"></style>
