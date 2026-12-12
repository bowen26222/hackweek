<script setup lang="ts">
import type { CampusPost } from '../atlas/social'

defineProps<{
  entry:CampusPost
  username:string|null
  busy:boolean
  available:boolean
}>()
const emit=defineEmits<{like:[entry:CampusPost];login:[]}>()
</script>

<template>
  <span v-if="entry.own || (entry.archived && !entry.liked)" class="vote-count">{{entry.likes}} 赞</span>
  <component v-else :is="'button'" type="button" class="social-btn vote" :data-like-post="entry.id"
    :aria-pressed="entry.liked" :aria-haspopup="!username ? 'dialog' : undefined" :disabled="!available || busy"
    :title="!username ? '登录后点赞' : entry.liked ? '取消点赞' : '点赞'"
    @click.stop="username ? emit('like',entry) : emit('login')">
    {{ !username ? '登录点赞' : entry.liked ? '已赞' : '点赞' }} <b>{{entry.likes}}</b>
  </component>
</template>

<style scoped>
.vote-count{font-weight:700;color:#425b7c;font-size:12px;white-space:nowrap}
.social-btn.vote{display:inline-flex;align-items:center;justify-content:center;gap:6px;min-width:74px;padding:6px 10px;color:#174985;position:relative}
.vote b{font:700 13px Consolas,monospace;border-left:1px solid #8da6c6;padding-left:6px}
.social-btn.vote[aria-pressed=true]{background:linear-gradient(#f4d5e3,#fff0f6);color:#94194b;border-color:#965073 #fff #fff #965073;box-shadow:inset 1px 1px 2px #9e52734d,0 0 0 1px #c38da6}
.vote[aria-pressed=true] b{border-color:#cd93ac}
</style>
