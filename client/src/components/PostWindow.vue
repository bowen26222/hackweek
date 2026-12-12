<script setup lang="ts">
import { computed } from 'vue'
import type { Place } from '../atlas/types'
import type { CampusPost } from '../atlas/social'
import SocialPhoto from './SocialPhoto.vue'
import EntryLike from './EntryLike.vue'
import SocialWindow from './SocialWindow.vue'

const props = defineProps<{
  entry: CampusPost
  places: Place[]
  username: string | null
  busy: boolean
  available: boolean
  error: string
}>()
const emit = defineEmits<{ close: []; like: [post: CampusPost]; bookmark:[post:CampusPost]; locate: [id: string]; retry: []; login: [] }>()
const isDining = computed(() => props.entry.category === 'dining')
const venue = computed(() => props.entry.diningPlaceId ?? props.entry.placeId)
const name = computed(() => props.places.find(p => p.id === venue.value)?.name)
const stamp = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', dateStyle:'medium', timeStyle:'short'})
</script>

<template>
  <SocialWindow auto-open class="post-window" :data-entry="entry.id" :class="{restaurant:isDining}"
    title="留言详情" :code="isDining ? 'CAMPUS DINING' : 'CAMPUS POST'" @close="emit('close')">
    <article class="post-paper">
      <div class="post-meta">
        <span class="tag">{{ isDining ? '餐饮分享' : '日常分享' }}</span>
        <span v-if="entry.own">我发布的</span>
        <span v-if="entry.sentiment" class="tag">{{entry.sentiment==='positive'?'好评':'差评'}}</span>
        <span v-if="entry.archived">已归档</span>
        <span v-if="entry.virtual && !entry.own">模拟位置</span>
        <span v-if="entry.meals">{{ entry.meals.join(' / ') }}</span>
        <time>{{ stamp.format(new Date(entry.createdAt)) }}</time>
      </div>
      <h2>{{ entry.title || name || '校园留言' }}</h2>
      <div v-if="entry.title || entry.credit" class="byline">
        <strong v-if="entry.title">{{name}}</strong><span v-if="entry.credit">{{entry.credit}}</span>
      </div>
      <p v-if="venue !== entry.placeId">发布地点：{{ places.find(p=>p.id===entry.placeId)?.name }}</p>
      <p v-if="entry.content" class="post-content">{{ entry.content }}</p>
      <SocialPhoto v-if="entry.imageUrl" :src="entry.imageUrl" :alt="entry.title || `${name}的留言图片`" />
    </article>
    <p v-if="error" class="social-error" role="status">{{ error }}</p>
    <footer class="post-bar">
      <EntryLike :entry="entry" :username="username" :available="available" :busy="busy"
        @like="emit('like',$event)" @login="emit('login')" />
      <component v-if="username" :is="'button'" type="button" class="social-btn bookmark" :data-bookmark-post="entry.id" :aria-pressed="entry.bookmarked"
        :disabled="!available || busy" @click="emit('bookmark',entry)">{{entry.bookmarked?'取消收藏':'收藏'}}</component>
      <component v-if="!available" :is="'button'" type="button" class="social-btn" @click="emit('retry')">重连</component>
      <component v-if="venue !== entry.placeId" :is="'button'" type="button" class="social-btn" @click="emit('locate',entry.placeId)">发布地</component>
      <component v-if="name" :is="'button'" type="button" class="social-btn primary" :data-locate-social="venue" @click="emit('locate', venue)">地图定位</component>
    </footer>
  </SocialWindow>
</template>

<style scoped>
.post-window{--stripe:#a73488;--tag-bg:#f8e8f4;--tag-text:#7e2761}.restaurant{--stripe:#d78213;--tag-bg:#fff1cb;--tag-text:#89460a}
.post-paper{padding:18px 20px 20px;max-height:60dvh;overflow:auto;border:1px solid #95abc2;border-top:3px solid var(--stripe);margin:6px 1px 0;background:linear-gradient(150deg,#fff 55%,#f1f6fd);overflow-wrap:anywhere;user-select:text}
.post-meta,.post-bar{display:flex;align-items:center;gap:9px;font-size:12px;color:#4c6683}.post-meta{flex-wrap:wrap;gap:6px}.post-meta time,.post-bar .primary{margin-left:auto}.tag{padding:2px 7px;color:var(--tag-text);font-weight:bold;background:var(--tag-bg);border:1px solid var(--stripe)}
.post-paper h2{margin:10px 0;font-size:21px;line-height:1.38;color:#163869}.post-content{font-size:15px;line-height:1.85;white-space:pre-wrap;margin:0}
.byline{display:flex;align-items:baseline;gap:4px 10px;flex-wrap:wrap;margin-bottom:10px;font-size:12px;color:#55687d}.byline strong{font-size:14px;color:#233d5d}
.post-paper :deep(.post-photo){margin:14px auto 0;max-width:100%}.post-paper :deep(.post-photo img){max-width:100%;max-height:35dvh;object-fit:contain}
.post-bar{padding:10px 5px 4px;flex-wrap:wrap}
@media(max-width:480px){.post-paper{padding:14px}.post-meta{font-size:11px}.post-paper h2{font-size:18px}}
.post-bar .bookmark[aria-pressed=true]{background:#fff1ba;color:#724508;border-color:#c59743}
</style>
