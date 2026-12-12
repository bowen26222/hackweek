<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import type { BingyanConnection, Commands, ScreenModel } from '../atlas/types'
import { beijingParts } from '../atlas/clock'
import { ScheduleNotSynced, SourceError } from '../atlas/sources'

const props = defineProps<{ actions: Commands; model: ScreenModel; viewer?:string }>()
const emit = defineEmits<{done:[];reauthorize:[]}>()
const expired = ref(false)
const connection = ref<BingyanConnection>()
const busy = ref(false)
const error = ref('')
const term = ref(-1)
const from = ref('')
const to = ref('')
const days = computed(() => (Date.parse(to.value) - Date.parse(from.value)) / 86400000 + 1)
const validRange = computed(() => days.value >= 1 && days.value <= 200)
const noTerms = computed(() => connection.value?.status === 'connected' && !connection.value.terms.length)
const refreshed = ref(false)

onMounted(proceed)
function choose(index: number) {
  term.value = index
  if (connection.value?.status !== 'connected') return
  const selected = connection.value.terms[index]
  from.value = selected?.start ?? beijingParts(Date.now()).date
  to.value = selected?.end ?? beijingParts(Date.now()+6*86400000).date
}
async function proceed() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (connection.value?.status === 'connected' && !noTerms.value) {
      await props.actions.importSchedule(from.value, to.value, props.viewer)
      emit('done')
    } else {
      const previous = connection.value
      const result = await props.actions.authorize(noTerms.value, props.viewer)
      refreshed.value = previous?.status === 'connected'
      connection.value = result
      if (result.status === 'connected' && result.terms.length) {
        const current = result.terms.findIndex(t => t.current)
        choose(current >= 0 ? current : 0)
      } else if (result.status === 'pending' && previous?.status === 'pending') {
        error.value = previous.userCode === result.userCode ? '尚未确认，请先在授权页完成验证。' : '验证码已更新，请用新验证码授权。'
      }
    }
  } catch (cause) {
    if (cause instanceof ScheduleNotSynced && connection.value?.status === 'connected') {
      connection.value.terms = []
      refreshed.value = false
    } else {
      if (cause instanceof SourceError && [401,403].includes(cause.status)) {
        connection.value = undefined
        expired.value = Boolean(props.viewer)
      }
      error.value = cause instanceof Error ? cause.message : '无法导入，请稍后重试。'
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
    <div class="by-body">
      <template v-if="!connection">
        <h2>从 Hustoday 同步</h2>
        <p v-if="model.schedule">当前范围：{{ model.schedule.from }} 至 {{ model.schedule.to }}</p>
      </template>
      <template v-else-if="connection.status === 'pending'">
        <h2>确认授权</h2>
        <p>请在授权页核对验证码，允许读取个人资料和课表后返回。</p>
        <div class="challenge"><strong>{{ connection.userCode }}</strong><small>有效至 {{ new Date(connection.expiresAt).toLocaleTimeString('zh-CN') }}</small></div>
        <a id="bingyan-verify" :href="connection.verificationUri" target="_blank" rel="noopener noreferrer">打开授权页 ↗</a>
      </template>
      <template v-else>
        <h2>已连接 · {{ connection.nickname }}</h2>
        <p v-if="viewer && !noTerms">{{ model.schedule ? '导入后将替换本账号已保存的课表。' : '导入后课表将保存到当前账号。' }}</p>
        <div v-if="noTerms" class="sync-help" role="status">
          <strong>{{ refreshed ? '已刷新，仍未收到云端课表' : '授权成功，尚未上传课表' }}</strong>
          <p>请用同一账号在 Hustoday 的「设置 → 课表云同步」中上传课表，再刷新学期。</p>
        </div>
        <template v-else>
        <label>学期
          <select :value="term" :disabled="busy" @change="choose(Number(($event.target as HTMLSelectElement).value))">
            <option v-for="(item, i) in connection.terms" :key="i" :value="i">{{ item.name }}{{ item.current ? ' · 当前' : '' }}</option>
            <option value="-1">自选日期</option>
          </select>
        </label>
        <div class="dates">
          <label>开始日期<component :is="'input'" type="date" :value="from" :disabled="busy" @change="from = ($event.target as HTMLInputElement).value; term = -1" /></label>
          <label>结束日期<component :is="'input'" type="date" :value="to" :disabled="busy" @change="to = ($event.target as HTMLInputElement).value; term = -1" /></label>
        </div>
        <p>{{ validRange ? `共 ${days} 天` : '请选择连续的 1–200 天。' }}</p>
        </template>
      </template>
      <p v-if="error" class="by-error" role="alert">{{ error }}</p>
      <div class="by-actions">
        <component v-if="expired" :is="'button'" type="button" @click="emit('reauthorize')">重新授权</component>
        <template v-else>
        <component :is="'button'" type="button" class="go" :id="noTerms ? 'bingyan-refresh-terms' : connection?.status === 'connected' ? 'bingyan-import' : 'bingyan-connect'"
          :disabled="busy || (connection?.status === 'connected' && !noTerms && !validRange)" @click="proceed">
          {{ busy ? '正在读取…' : !connection ? '重试' : connection.status === 'pending' ? '已授权，继续' : noTerms ? '刷新学期' : '导入课表' }}
        </component>
        </template>
      </div>
      <footer v-if="!viewer"><a href="https://open.bingyan.net/docs" target="_blank" rel="noopener noreferrer">连接指南</a><a href="https://open.bingyan.net/connections" target="_blank" rel="noopener noreferrer">管理授权</a></footer>
    </div>
</template>

<style scoped>
.by-actions,footer,.challenge{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.go{margin-left:auto}
.by-body{display:grid;gap:12px;padding:16px 14px;background:linear-gradient(155deg,#f9fcff,#e5edf7)}
.sync-help{display:grid;gap:7px;padding:12px;background:#fff;border:1px inset #aac0d8}
.sync-help strong{color:#174b83}
.by-body h2,.by-body p{margin:0}h2{font-size:16px;color:#103d7b}
.by-body [type=button],.by-body [type=date],.by-body select{font:inherit;border:1px solid #7690b2;background:white;color:#132e54;min-height:32px;padding:4px 9px;min-width:0}
.by-body [type=button]{font-weight:bold;background:linear-gradient(#fff,#c8d9ee);cursor:pointer;box-shadow:inset 1px 1px #fff}.by-body .go[type=button]{background:linear-gradient(#3571c9,#164183);color:white;border-color:#11366e;box-shadow:inset 1px 1px #73a8e3}.by-body [type=button]:disabled{opacity:.65;cursor:default}
.challenge{padding:12px;border:1px solid #66809d;background:#132e56;color:#ebf2ff;justify-content:space-between}.challenge strong{font:700 22px Consolas,monospace;letter-spacing:.08em;color:#c8ff86;user-select:text}
.dates{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:8px}label{display:grid;gap:4px;font-weight:bold;min-width:0}.by-error{color:#992717;background:#fff2ec;border:1px solid #d19e8c;padding:7px}
footer{border-top:1px solid #b0bfd4;justify-content:space-between;font-size:12px;padding-top:9px}a{color:#174b98;text-decoration:underline}
</style>
