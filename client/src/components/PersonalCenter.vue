<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import SocialWindow from './SocialWindow.vue'
import SocialAccount from './SocialAccount.vue'
import BingyanImport from './BingyanImport.vue'
import ProfileHome from './ProfileHome.vue'
import PersonalEventForm from './PersonalEventForm.vue'
import type { PersonalEvent } from '../../server/personal-event'
import type { Commands, ScreenModel, Place } from '../atlas/types'
import type { CampusGPS } from '../atlas/location'
import type { CampusPost, LoginChallenge } from '../atlas/social'

const props = defineProps<{
  model:ScreenModel; actions:Commands; gps:CampusGPS; username:string|null; viewer:string|null; scheduleAccess:boolean
  available:boolean; busy:boolean; error:string; mine:CampusPost[]; liked:CampusPost[]; places:Place[]
  bookmarks:CampusPost[]; pickPlace:()=>Promise<Place|undefined>
  authenticate:(operation:'bingyan/start'|'bingyan/schedule'|'bingyan/check',code?:string)=>Promise<LoginChallenge|undefined>
  settings:{courses:boolean;dining:boolean;posts:boolean}; initial:'home'|'login'|'import'|'add'
}>()
const emit = defineEmits<{close:[];logout:[];retry:[];timeline:[];center:[];post:[post:CampusPost];toggle:[name:'courses'|'dining'|'posts']}>()
const dialog=ref<InstanceType<typeof SocialWindow>>()
async function pickPlace() {
  dialog.value?.suspend()
  try {return await props.pickPlace()}
  finally {dialog.value?.open()}
}
const pages = { home:'个人中心', login:'登录', grant:'授权课表', schedule:'导入课表', local:'本机导入', mine:'我的留言', liked:'我的点赞', bookmarks:'我的收藏', events:'我的日程', edit:'编辑日程', add:'添加日程' }
type Page = keyof typeof pages
const importPage = () => props.viewer && props.scheduleAccess ? 'schedule' : 'grant'
const page = ref<Page>(props.initial==='import' ? importPage() : props.initial)
const editing = ref<PersonalEvent>()
const removing = ref('')
const posting = ref(false)
const notice = ref('')
const entries = computed(()=>page.value==='mine'?props.mine:page.value==='bookmarks'?props.bookmarks:props.liked)
const stamp = new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',dateStyle:'short',timeStyle:'short'})
function entryDate(post:CampusPost) {
  const date=page.value==='liked' && post.likedAt ? post.likedAt : post.createdAt
  return stamp.format(new Date(date))
}
const names = computed(()=>new Map(props.places.map(p=>[p.id,p.name])))
function go(to:Page) {
  removing.value=notice.value=''
  page.value=to
}
function done() {
  if (page.value==='grant') go('schedule')
  else if (props.initial==='login') emit('close')
  else go('home')
}
function back() { go(page.value==='edit'?'events':'home') }
function edit(event:PersonalEvent) { editing.value=event;go('edit') }
async function remove(event:PersonalEvent) {
  if (removing.value!==event.id) {removing.value=event.id;return}
  posting.value=true
  try { if(await props.actions.removeEvent(event)) removing.value='' }
  finally {posting.value=false}
}
function saved() {
  go('events')
  notice.value='日程已保存'
}
watch(()=>props.viewer,(_,previous)=>{
  editing.value=undefined
  if (previous || !['login','grant','schedule'].includes(page.value)) go('home')
})
</script>

<template>
  <SocialWindow ref="dialog" auto-open class="personal-center" title="个人中心" code="MY CAMPUS" @close="emit('close')">
    <div v-if="page!=='home'" class="profile-path">
      <component :is="'button'" id="profile-back" type="button" @click="back">‹ 返回</component>
      <strong>{{ pages[page] }}</strong>
    </div>
    <ProfileHome v-if="page==='home'" :key="viewer ?? 'guest'" :model="model" :actions="actions" :gps="gps" :username="username" :busy="busy"
      :available="available" :error="error" :posts-count="mine.length" :liked-count="liked.length"
      :bookmark-count="bookmarks.length" @bookmarks="go('bookmarks')"
      :show-courses="settings.courses" :show-dining="settings.dining" :show-posts="settings.posts"
      @login="go('login')" @logout="emit('logout')" @retry="emit('retry')" @import="go(importPage())" @local="go('local')"
      @refresh="model.schedule && viewer && !scheduleAccess ? go('grant') : actions.refresh()"
      @mine="go('mine')" @liked="go('liked')" @center="emit('center')" @timeline="emit('timeline')" @add="go('add')" @events="go('events')"
      @toggle-courses="emit('toggle','courses')" @toggle-dining="emit('toggle','dining')" @toggle-posts="emit('toggle','posts')" />
    <SocialAccount v-else-if="page==='login'||page==='grant'" :key="page" :authenticate="authenticate" :schedule="page==='grant'" @done="done" />
    <BingyanImport v-else-if="page==='local'||(page==='schedule' && viewer)" :key="page" :model="model" :actions="actions"
      :viewer="page==='schedule' && viewer || undefined" @reauthorize="go('grant')" @done="go('home')" />
    <PersonalEventForm v-else-if="page==='add'||page==='edit'" :model="model" :actions="actions" :event="page==='edit'?editing:undefined" :guest="!username" :pick-place="pickPlace" @saved="saved" />
    <section v-else-if="page==='events'" class="personal-list">
      <div class="event-tools">
        <span role="status">{{ notice || (username?'仅自己可见':'保存在此浏览器') }}</span>
        <component :is="'button'" type="button" class="social-btn primary" @click="go('add')">添加日程</component>
      </div>
      <div v-if="model.eventError" class="social-error" role="alert">{{model.eventError}} <component :is="'button'" type="button" @click="actions.reloadEvents()">重试</component></div>
      <p v-else-if="!model.personalEvents.length">还没有自建日程</p>
      <article v-for="event in model.personalEvents" :key="event.id" class="plan-row">
        <component :is="'button'" class="entry" type="button" @click="actions.eventDate(event.date);emit('timeline')">
          <small>{{ event.date }} · {{ event.start }}–{{ event.end }}</small>
          <strong>{{ event.title }}</strong><span v-if="event.locationRaw">{{ event.locationRaw }}</span>
        </component>
        <div class="plan-tools">
          <component :is="'button'" type="button" :disabled="posting" @click="removing===event.id?removing='':edit(event)">{{ removing===event.id?'取消':'编辑' }}</component>
          <component :is="'button'" type="button" :disabled="posting" @click="remove(event)">{{ removing===event.id?'确认删除':'删除' }}</component>
        </div>
      </article>
    </section>
    <section v-else class="personal-list">
      <p v-if="!entries.length">{{page==='mine'?'还没有留言':page==='bookmarks'?'还没有收藏的留言':'暂时没有点赞记录'}}</p>
      <component v-for="post in entries" :key="post.id" :is="'button'" type="button" class="entry post-entry" @click="emit('post',post)">
        <small>{{ entryDate(post) }} · {{post.likes}} 赞</small>
        <strong>{{ post.title || names.get(post.diningPlaceId ?? post.placeId) || '校园留言' }}</strong><span>{{post.content||'图片留言'}}</span>
      </component>
    </section>
  </SocialWindow>
</template>

<style scoped>
.personal-center{width:min(490px,calc(100vw - 20px))}.profile-path,.event-tools,.plan-row,.plan-tools{display:flex;gap:8px;align-items:center}
.profile-path{padding:7px 4px;background:var(--metal);border-bottom:1px solid #8da6c0;font-weight:bold}
.profile-path [type=button],.plan-tools [type=button]{background:var(--metal);border:1px outset #bcd0e3;color:#164578;padding:5px 9px;font-size:12px;min-height:32px;cursor:pointer}
.personal-list{padding:10px;background:#f1f6fc;border:1px inset #b3c5dc;max-height:65dvh;overflow-y:auto}
.personal-list p{text-align:center;margin:24px 4px;color:#516884}.event-tools{justify-content:space-between;font-size:12px;color:#345a7e;padding-bottom:5px}
.plan-row,.post-entry{border:1px solid #abc3d9;border-left:3px solid #478573;background:white;margin-top:6px}.plan-tools{gap:4px;white-space:nowrap;padding-right:6px}.plan-tools [type=button]:last-child{color:#892a31}
.entry{display:grid;text-align:left;gap:2px;flex:1;min-width:0;width:100%;padding:9px 10px;font-size:13px;color:#254267;overflow-wrap:anywhere;cursor:pointer}.entry:not(.post-entry){border:0;background:none}
.entry:hover{background:#eef6ff}.entry small{color:#536b88}.entry strong{font-size:15px;color:#134385}.post-entry{border-left-color:#ab4f8b}
@media(max-width:390px){.plan-row{flex-wrap:wrap;gap:0}.plan-tools{margin-left:auto;padding:5px}.plan-row .entry{flex-basis:100%}}
</style>
