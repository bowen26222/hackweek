<script setup lang="ts">
import { computed } from 'vue'
import type { Place } from '../atlas/types'
import type { CampusPost } from '../atlas/social'
import type { Guide } from '../atlas/dining-guides'
import SocialPhoto from './SocialPhoto.vue'
import SocialWindow from './SocialWindow.vue'

const props = defineProps<{
  entry: CampusPost | Guide
  places: Place[]
  own: boolean
  username: string | null
  busy: boolean
  available: boolean
  error: string
}>()
const emit = defineEmits<{ close: []; like: [post: CampusPost]; bookmark:[post:CampusPost]; locate: [id: string]; retry: []; login: [] }>()
const post = computed(() => 'source' in props.entry ? null : props.entry)
const guide = computed(() => 'source' in props.entry ? props.entry : null)
const isDining = computed(() => guide.value ? !!guide.value.meals : post.value?.category === 'dining')
const venue = computed(() => post.value?.diningPlaceId ?? props.entry.placeId)
const name = computed(() => props.places.find(p => p.id === venue.value)?.name)
const stamp = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', dateStyle:'medium', timeStyle:'short'})
</script>

<template>
  <SocialWindow auto-open class="post-window" :data-entry="entry.id" :class="{restaurant:isDining}"
    :title="post ? '留言详情' : isDining ? '餐饮攻略' : '校园分享'" :code="isDining ? 'CAMPUS DINING' : 'CAMPUS POST'" @close="emit('close')">
    <article class="post-paper">
      <div class="post-meta">
        <span class="tag">{{ post ? isDining ? '餐饮分享' : '日常分享' : isDining ? '攻略摘编' : '校园摘编' }}</span>
        <span v-if="own">我发布的</span>
        <span v-if="post?.sentiment" class="tag">{{post.sentiment==='positive'?'好评':'差评'}}</span>
        <span v-if="post?.archived">已归档</span>
        <span v-if="post?.virtual && !own">模拟位置</span>
        <time v-if="post">{{ stamp.format(new Date(post.createdAt)) }}</time>
        <span v-if="guide?.meals">{{ guide.meals.join(' / ') }}</span>
        <time v-if="guide?.source.date" :datetime="guide.source.date">{{guide.source.edited?'更新于 ':''}}{{guide.source.date}}</time>
      </div>
      <h2>{{ guide?.title ?? name ?? '校园留言' }}</h2>
      <div v-if="guide" class="byline">
        <strong>{{name}}</strong>
        <a :href="guide.source.url" target="_blank" rel="noopener noreferrer">{{ guide.source.label }} ↗</a>
        <span v-if="guide.source.slide">原帖图 {{guide.source.slide}}</span>
      </div>
      <p v-if="venue !== entry.placeId">发布地点：{{ places.find(p=>p.id===entry.placeId)?.name }}</p>
      <p v-if="entry.content" class="post-content">{{ entry.content }}</p>
      <SocialPhoto v-if="entry.imageUrl" :src="entry.imageUrl" :alt="guide?.title ?? `${name}的留言图片`" />
      <div v-if="guide && isDining" class="credit">菜品和窗口可能有变化，以现场为准。</div>
    </article>
    <p v-if="post && error" class="social-error" role="status">{{ error }}</p>
    <footer class="post-bar">
      <template v-if="post">
        <template v-if="!username">
          <span>{{ post.likes }} 赞</span>
          <component :is="'button'" type="button" class="social-btn" aria-haspopup="dialog" :disabled="!available || busy"
            @click="emit('login')">登录</component>
        </template>
        <span v-else-if="own || (post.archived && !post.liked)">{{ post.likes }} 人觉得有用</span>
        <component v-else :is="'button'" type="button" class="social-btn like" :data-like-post="post.id" :aria-pressed="post.liked"
          :disabled="!available || busy" @click="emit('like', post)">{{ post.liked ? '已赞' : '点赞' }} {{ post.likes }}</component>
        <component v-if="username" :is="'button'" type="button" class="social-btn bookmark" :data-bookmark-post="post.id" :aria-pressed="post.bookmarked"
          :disabled="!available || busy" @click="emit('bookmark',post)">{{post.bookmarked?'取消收藏':'收藏'}}</component>
        <component v-if="!available" :is="'button'" type="button" class="social-btn" @click="emit('retry')">重连</component>
      </template>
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
.byline{display:flex;align-items:baseline;gap:4px 10px;flex-wrap:wrap;margin-bottom:10px;font-size:12px;color:#55687d}.byline strong{font-size:14px;color:#233d5d}.byline a{color:#174da9;text-decoration:underline}
.post-paper :deep(.post-photo){margin:14px auto 0;max-width:100%}.post-paper :deep(.post-photo img){max-width:100%;max-height:35dvh;object-fit:contain}
.credit{font-size:12px;line-height:1.8;border-top:1px dashed #a4b4cc;margin-top:16px;padding-top:10px;color:#55687d}
.post-bar{padding:10px 5px 4px;flex-wrap:wrap}.post-bar .like[aria-pressed=true]{color:var(--tag-text);background:var(--tag-bg);border-color:var(--stripe)}
@media(max-width:480px){.post-paper{padding:14px}.post-meta{font-size:11px}.post-paper h2{font-size:18px}}
.post-bar .bookmark[aria-pressed=true]{background:#fff1ba;color:#724508;border-color:#c59743}
</style>
