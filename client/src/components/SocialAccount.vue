<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import type { LoginChallenge } from '../atlas/social'

const props = defineProps<{
  schedule: boolean
  authenticate: (operation: 'bingyan/start'|'bingyan/check'|'bingyan/schedule', code?: string) => Promise<LoginChallenge | undefined>
}>()
const emit = defineEmits<{ done: [] }>()
const secure = window.isSecureContext
const challenge = ref<LoginChallenge>()
const error = ref('')
let timer: number | undefined
let closed = false
let busy = false
let nextCheck = 0

async function connect() {
  if (busy || closed || !secure) return
  busy = true
  error.value = ''
  try {
    const code = challenge.value?.userCode
    const result = await props.authenticate(code ? 'bingyan/check' : props.schedule ? 'bingyan/schedule' : 'bingyan/start', code)
    if (closed) return
    if (!result) { emit('done'); return }
    challenge.value = result
    nextCheck = Date.now() + result.retryAfter * 1000
    schedule()
  } catch (cause) {
    challenge.value = undefined
    error.value = cause instanceof Error ? cause.message : '连接失败，请重试。'
  } finally {
    busy = false
  }
}
function schedule() {
  window.clearTimeout(timer)
  if (challenge.value && !document.hidden) timer = window.setTimeout(connect, Math.max(0, nextCheck - Date.now()))
}
onMounted(() => {
  document.addEventListener('visibilitychange', schedule)
  void connect()
})
onUnmounted(() => {
  closed = true
  window.clearTimeout(timer)
  document.removeEventListener('visibilitychange', schedule)
})
</script>

<template>
    <div class="account-panel">
      <p v-if="!secure" class="social-error">请使用 HTTPS 地址登录。</p>
      <template v-else-if="error">
        <p role="alert">{{ error }}</p>
        <component :is="'button'" type="button" class="social-btn primary" @click="connect">重新授权</component>
      </template>
      <template v-else-if="challenge">
        <p>{{ props.schedule ? '请在冰岩开放平台确认读取个人资料和课表。' : '请在冰岩开放平台核对验证码，确认后返回。' }}</p>
        <div class="challenge">
          <strong>{{ challenge.userCode }}</strong>
          <span>{{ new Date(challenge.expiresAt).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'}) }} 前有效</span>
        </div>
        <footer>
          <span role="status">等待确认…</span>
          <component :is="'a'" id="social-verify" class="social-btn primary" :href="challenge.verificationUri"
            target="_blank" rel="noopener noreferrer">前往授权</component>
        </footer>
      </template>
      <p v-else role="status">正在连接…</p>
    </div>
</template>

<style scoped>
.account-panel{display:grid;gap:14px;padding:18px 16px 15px;background:linear-gradient(140deg,#fbfdff,#e9f2fc);border:1px inset #b2c6de;margin-top:5px}
.account-panel p{margin:0}.account-panel .social-btn{justify-self:end;display:inline-flex;align-items:center;text-decoration:none;padding:8px 15px}
.challenge,.account-panel footer{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.challenge{padding:12px;border:1px solid #65809d;background:#132e56;color:#e4efff;box-shadow:inset 1px 1px #071a38;font-size:12px}
.challenge strong{font:700 21px Consolas,monospace;letter-spacing:.08em;color:#c8ff86;user-select:all}
.account-panel footer{color:#486484;font-size:12px}
</style>
