<script setup lang="ts">
import { ref } from 'vue'
import type { Commands, ScreenModel } from '../atlas/types'
import type { CampusGPS } from '../atlas/location'
const props = defineProps<{
  model:ScreenModel; actions:Commands; gps:CampusGPS; username:string|null; busy:boolean; available:boolean; error:string
  postsCount:number; likedCount:number; bookmarkCount:number; showCourses:boolean; showDining:boolean; showPosts:boolean
}>()
const emit = defineEmits<{
  login:[]; logout:[]; import:[]; local:[]; mine:[]; liked:[]; timeline:[]; center:[]; retry:[]; refresh:[]
  toggleCourses:[]; toggleDining:[]; togglePosts:[]; add:[]; events:[]; bookmarks:[]
}>()
const {active,point,approximate,lastKnown,message} = props.gps
const confirmClear = ref(false)
function clear() {
  if (!confirmClear.value) { confirmClear.value=true;return }
  props.actions.clearSchedule()
  confirmClear.value=false
}
</script>

<template>
  <div class="profile-home">
    <header class="identity">
      <div class="portrait" aria-hidden="true"><i></i></div>
      <div class="identity-text"><small>CAMPUS ID</small><strong :title="username || ''">{{ username || '访客' }}</strong></div>
      <component v-if="username" :is="'button'" type="button" id="profile-logout" :disabled="busy" @click="emit('logout')">退出登录</component>
      <component v-else-if="available" :is="'button'" type="button" id="profile-login" :disabled="busy" @click="emit('login')">登录</component>
      <component v-else :is="'button'" type="button" @click="emit('retry')">重新连接</component>
    </header>
    <p v-if="error" class="social-error" role="alert">{{ error }}</p>
    <div v-if="username" class="shortcuts">
      <component :is="'button'" type="button" @click="emit('mine')">我的留言 <b>{{postsCount}}</b></component>
      <component :is="'button'" type="button" @click="emit('liked')">我的点赞 <b>{{likedCount}}</b></component>
      <component :is="'button'" type="button" id="profile-bookmarks" @click="emit('bookmarks')">我的收藏 <b>{{bookmarkCount}}</b></component>
    </div>
    <section>
      <div class="row">
        <div class="text"><strong>我的日程</strong><small>{{model.date}} · {{model.rows.length}} 项行程</small></div>
        <component :is="'button'" id="profile-add-event" type="button" class="primary" @click="emit('add')">＋ 添加日程</component>
      </div>
      <div class="links">
        <component :is="'button'" type="button" @click="emit('timeline')">查看时间线</component>
        <component :is="'button'" type="button" id="profile-events" @click="emit('events')">自建日程 ({{model.personalEvents.length}})</component>
      </div>
    </section>
    <section>
      <div class="row">
        <div class="text"><strong>我的课表</strong>
          <small v-if="model.schedule">{{model.schedule.from}} 至 {{model.schedule.to}}</small>
          <!-- #ifndef CAMPUS_RELEASE -->
          <small v-else-if="model.source==='demo'">演示课表</small>
          <!-- #endif -->
          <small v-else>{{ model.account }}</small>
        </div>
        <component :is="'button'" type="button" id="btn-bingyan" :disabled="busy || !available || model.dataState==='loading'" @click="emit('import')">{{model.schedule?'管理课表':'导入课表'}}</component>
      </div>
      <div v-if="model.source==='live' && model.fetchedAt" class="sync-info">{{model.account}} · {{model.fetchedAt}} 更新</div>
      <div v-if="model.source==='live' && model.message" class="sync-info" role="status">{{model.message}}</div>
      <div class="links">
        <component v-if="!username && model.localBridge" :is="'button'" type="button" id="local-import" @click="emit('local')">本机导入</component>
        <!-- #ifndef CAMPUS_RELEASE -->
        <component v-if="model.source==='demo' && ['disconnected','expired'].includes(model.dataState)" :is="'button'" type="button" @click="actions.reconnect()">重新连接</component>
        <!-- #endif -->
        <component v-if="model.source==='live' && ['disconnected','expired'].includes(model.dataState)" :is="'button'" type="button" @click="emit('import')">重新连接</component>
        <component v-else-if="model.schedule || model.fetchedAt || model.dataState==='error'" :is="'button'" type="button" id="btn-refresh" :disabled="model.dataState==='loading'" @click="emit('refresh')">{{model.dataState==='loading'?'刷新中…':'刷新课表'}}</component>
        <component v-if="model.source==='live' && (model.schedule || model.fetchedAt)" :is="'button'" type="button" id="btn-disconnect" :disabled="model.dataState==='loading'" @click="clear">{{confirmClear?'确认清除':'清除课表'}}</component>
        <component v-if="confirmClear" :is="'button'" type="button" @click="confirmClear=false">取消</component>
      </div>
    </section>
    <section>
      <div class="row">
        <div class="text"><strong>我的位置</strong><small role="status">{{message}}</small></div>
        <component v-if="point || approximate || lastKnown" :is="'button'" type="button" @click="emit('center')">{{lastKnown?'查看上次位置':'定位到我'}}</component>
        <component :is="'button'" type="button" id="profile-location" :aria-pressed="active" @click="active?gps.stop():gps.start()">{{active?'关闭定位':'开启定位'}}</component>
      </div>
      <div class="switches" role="group" aria-label="地图显示">
        <component :is="'button'" type="button" :aria-pressed="showCourses" @click="emit('toggleCourses')">行程提醒</component>
        <component :is="'button'" type="button" :aria-pressed="showDining" @click="emit('toggleDining')">用餐推荐</component>
        <component :is="'button'" type="button" :aria-pressed="showPosts" @click="emit('togglePosts')">留言气泡</component>
      </div>
    </section>
    <footer v-if="username"><component :is="'a'" target="_blank" rel="noopener noreferrer" href="https://open.bingyan.net/connections">管理授权</component></footer>
  </div>
</template>

<style scoped>
.profile-home{display:grid;gap:7px;margin:6px 1px 0;grid-template-columns:minmax(0,1fr);color:#1a365b}
.identity,.row,.shortcuts,.switches,.links{display:flex;align-items:center;gap:9px}
.identity{background:url('../static/orbit-grid.svg') right center / auto 145% no-repeat,linear-gradient(110deg,#132f63,#235797 80%);color:white;padding:12px 14px;border:1px inset #8096b2;box-shadow:inset 0 1px #a4c9ed}
.identity-text,.text{display:grid;flex:1;min-width:0;gap:2px}.identity-text small{font:10px var(--mono);color:#c4ff7f;letter-spacing:.16em}.identity-text strong{font-size:18px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.portrait{width:48px;height:48px;flex:none;position:relative;border:2px ridge #eaf6ff;background:linear-gradient(#7eb8ef 0 55%,#e4f6ff 55% 68%,#a8d762 68% 82%,#629c46 82%);box-shadow:0 0 0 1px #0b2043}
.portrait i{position:absolute;inset:0;margin:auto;width:4px;height:4px;top:-18px;left:-4px;color:#132f60;background:#132f60;box-shadow:-4px 0,4px 0,8px 0,-8px 4px,-4px 4px,0 4px,4px 4px,8px 4px,12px 4px,-8px 8px,12px 8px,-8px 12px,12px 12px,-4px 8px #ffe4b5,0 8px #ffe4b5,4px 8px #ffe4b5,8px 8px #ffe4b5,-4px 12px,0 12px #ffe4b5,4px 12px #ffe4b5,8px 12px,-4px 16px #facd98,0 16px #facd98,4px 16px #facd98,8px 16px #facd98,-8px 20px #305ac7,-4px 20px #305ac7,0 20px white,4px 20px white,8px 20px #305ac7,12px 20px #305ac7,-12px 24px #305ac7,-8px 24px #305ac7,-4px 24px #305ac7,0 24px #305ac7,4px 24px #305ac7,8px 24px #305ac7,12px 24px #305ac7,16px 24px #305ac7}
.profile-home [type=button]{border:1px solid;border-color:white #6080a0 #547492 white;border-radius:2px;background:var(--metal);box-shadow:0 0 0 1px #8aa3be;padding:6px 11px;color:#193b64;font:bold 13px/1.35 Tahoma,'Microsoft YaHei',sans-serif;min-height:33px;white-space:nowrap;cursor:pointer}
.identity [type=button],.row [type=button]:last-child{min-width:95px}.row .primary[type=button]{background:linear-gradient(#377dd3,#15488e);color:white;border-color:#9cc8f0 #103670 #103670 #9cc8f0;box-shadow:0 0 0 1px #24539d}
.profile-home [type=button]:disabled{opacity:.6;cursor:default}.profile-home [type=button]:not(:disabled):hover{filter:brightness(1.06);outline:1px solid #1b4d9e}.profile-home [type=button]:active:not(:disabled){transform:translateY(1px)}
.profile-home section{background:linear-gradient(110deg,#fff,#eef5fe);padding:11px 13px;border:1px solid #91a9c3;box-shadow:inset 0 1px #fff,0 1px #fff8}.text strong{font-size:15px;color:#163d74}.text small,.sync-info{color:#536c89;font-size:12px}.sync-info{margin-top:4px;overflow-wrap:anywhere}
.shortcuts [type=button]{flex:1}.shortcuts b{font:700 12px var(--mono);color:#204d98;margin-left:6px}.links{margin-top:5px;gap:5px 14px;flex-wrap:wrap}
.links [type=button],footer [href]{font:12px Tahoma,'Microsoft YaHei',sans-serif;color:#18529b;background:none;box-shadow:none;border:none;text-decoration:underline;padding:3px 0;min-height:24px}footer{text-align:right;padding:0 6px}
.switches{border-top:1px solid #bccde0;padding-top:9px;margin-top:10px;gap:5px;flex-wrap:wrap}.switches [type=button]{display:flex;gap:6px;align-items:center;justify-content:center;flex:1;min-height:32px;padding:4px;font-size:12px}
.switches [aria-pressed]::before{content:'';display:inline-grid;place-content:center;width:11px;height:11px;background:white;border:1px inset #7795b4;color:#193e72;font-weight:bold}.switches [aria-pressed=true]::before{content:'✓';background:#d6f7ac}
@media(max-width:420px){.profile-home section{padding:10px}.identity{padding:10px}.identity [type=button],.row [type=button]:last-child{min-width:82px}.row [type=button]{padding:6px 8px}.row{gap:6px}.switches [type=button]{font-size:11px;gap:4px}.text small{font-size:11px}}
.shortcuts [type=button]{padding:7px 3px;font-size:12px}.shortcuts{gap:6px;flex-wrap:wrap}
</style>
