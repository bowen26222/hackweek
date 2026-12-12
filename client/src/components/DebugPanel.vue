<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Fault, ScreenModel, Commands, Place } from '../atlas/types'
import type { CampusGPS } from '../atlas/location'
const props = defineProps<{model:ScreenModel;actions:Commands;gps:CampusGPS;address?:Place}>()
const {picking,status:gpsStatus,message:gpsMessage} = props.gps
const shortcuts = computed(() => props.model.places.filter(p=>['east9','west12','canteen','track'].includes(p.id)))
const atEnd = computed(() => props.model.schedule?.to === props.model.date && props.model.time==='23:59')
const importText = ref('')
const importFeedback = ref('')

const LAST_MINUTE = 24 * 60 - 1
const BASE_SPEEDS = [1, 10, 30, 60, 120] as const

const FAULT_OPTIONS: ReadonlyArray<{ id: Fault; label: string }> = [
  { id: 'none', label: '正常' },
  { id: 'offline', label: '断网故障' },
  { id: 'expired', label: '授权过期' },
]

const isDemo = computed(() => props.model.source === 'demo')
const isLive = computed(() => props.model.source === 'live')

const dayMinute = computed(() => props.model.time
  ? Number(props.model.time.slice(0, 2)) * 60 + Number(props.model.time.slice(3, 5))
  : 0)

const speedOptions = computed<number[]>(() => {
  const set = new Set<number>(BASE_SPEEDS)
  if (Number.isFinite(props.model.speed) && props.model.speed > 0) {
    set.add(props.model.speed)
  }
  return Array.from(set).sort((a, b) => a - b)
})

function onScrub(event: Event) {
  const minute = (event.currentTarget as HTMLInputElement).valueAsNumber
  const hh = Math.floor(minute / 60).toString().padStart(2, '0')
  const mm = (minute % 60).toString().padStart(2, '0')
  props.actions.time(`${hh}:${mm}`)
}

function onDateInputChange(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.value && input.validity.valid) props.actions.previewDate(input.value)
  else input.value=props.model.date
}

function onTimeInputChange(event: Event) {
  const value = (event.target as HTMLInputElement).value
  if (value) {
    props.actions.time(value)
  }
}

async function onImportFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  try {
    const text = await file.text()
    importText.value = text
    importFeedback.value = `已载入文件「${file.name}」并提交导入`
    props.actions.importDay(text)
  } catch {
    importFeedback.value = '读取文件失败，请改用下方文本框粘贴 JSON 导入'
  } finally {
    input.value = ''
  }
}

function submitImportTextarea() {
  const text = importText.value.trim()
  if (!text) return
  importFeedback.value = '已提交 JSON 文本导入'
  props.actions.importDay(text)
}

function clearImportTextarea() {
  importText.value = ''
  importFeedback.value = ''
}
</script>
<template>
    <section
      id="debug-panel"
      class="debug-drawer"
      aria-label="调试与演示控制面板"
    >
      <fieldset class="debug-card debug-fieldset clock-deck" :disabled="!model.time || (isLive && ['expired','disconnected'].includes(model.dataState))">
        <div class="debug-card-head">
          <h2 class="debug-heading">{{ isDemo ? '演示时钟' : '课表时钟' }}</h2>
          <span class="debug-tag" :class="{ muted: model.previewing }">{{ model.previewing ? '本地预览' : '北京时间 · UTC+8' }}</span>
        </div>
        <div class="clock-face">
          <div class="clock-display">
            <component :is="'label'" for="debug-day-range" class="dial-label">全天时间轴</component>
            <strong class="dial-time mono-num">{{ model.time || '—' }}</strong>
          </div>
          <div class="clock-dial">
            <component :is="'input'" id="debug-day-range" class="day-range" type="range"
              min="0" :max="LAST_MINUTE" step="1" :value="dayMinute" :aria-valuetext="model.time"
              :style="{ '--played': `${100 * dayMinute / LAST_MINUTE}%` }"
              @pointerdown="model.playing && actions.play()" @input="onScrub" />
            <div class="dial-scale mono-num" aria-hidden="true">
              <span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>23:59</span>
            </div>
          </div>
        </div>
        <div class="clock-settings">
          <div class="picker-pair">
            <component :is="'label'" class="picker-field" for="debug-date-input">
              <span>日期</span>
              <component :is="'input'" id="debug-date-input" type="date" class="field-input mono-num"
                :value="model.date" :min="model.schedule?.from" :max="model.schedule?.to" @change="onDateInputChange" />
            </component>
            <component :is="'label'" class="picker-field" for="debug-time-input">
              <span>精确时间</span>
              <component :is="'input'" id="debug-time-input" type="time" class="field-input mono-num"
                :value="model.time" @change="onTimeInputChange" />
            </component>
          </div>
          <div class="clock-controls-row">
            <component :is="'button'" id="debug-play-btn" type="button" class="pill-btn pill-emphasis"
              :class="{ active: model.playing }" :aria-pressed="model.playing"
              :disabled="atEnd" @click="actions.play()">
              {{ model.playing ? '暂停时钟' : '播放时钟' }}
            </component>
            <div class="pill-group" role="group" aria-label="时钟倍速">
              <component :is="'button'" v-for="spd in speedOptions" :id="`debug-speed-${spd}`" :key="spd"
                type="button" class="pill-btn mono-num" :class="{ active: model.speed === spd }"
                :aria-pressed="model.speed === spd" @click="actions.speed(spd)">
                {{ spd }}×
              </component>
            </div>
            <component v-if="model.previewing" :is="'button'" id="debug-realtime-btn" type="button" class="pill-btn" @click="actions.realTime()">恢复实时</component>
          </div>
          <p class="debug-hint-inline">{{ atEnd ? '已到课表末尾' : '拖动暂停 · ← → 微调 1 分钟' }}</p>
        </div>
      </fieldset>

      <div class="gps-deck pill-group" role="group" aria-label="虚拟定位">
        <strong class="debug-label">虚拟定位</strong>
        <component v-for="site in shortcuts" :key="site.id" :is="'button'" type="button"
          class="pill-btn" :id="`debug-gps-${site.id}`" @click="gps.simulate(site.anchor[0],site.anchor[2])">{{ site.name }}</component>
        <component :is="'button'" type="button" class="pill-btn" id="debug-pick" :class="{active:picking}"
          :aria-pressed="picking" @click="picking=!picking">{{ picking ? '取消取点' : '地图取点' }}</component>
        <component v-if="gpsStatus==='virtual'" :is="'button'" type="button" class="pill-btn pill-emphasis"
          id="debug-gps-restore" @click="gps.start()">恢复设备定位</component>
        <span class="debug-hint-inline" role="status">{{ picking ? '等待取点' : gpsStatus==='virtual' ? `模拟中 · ${address?.name ?? '正在识别'}` : gpsMessage }}</span>
      </div>

      <details class="advanced">
        <summary>更多调试：数据源、场景与导入</summary>
        <div class="debug-grid">
          <div class="debug-card">
            <div class="debug-card-head">
              <h2 class="debug-heading">数据源与维护</h2>
              <span class="debug-tag">{{ isDemo ? '当前：演示' : '当前：实况' }}</span>
            </div>
            <div class="debug-row">
              <span class="debug-label">运行模式</span>
              <div class="pill-group" role="group" aria-label="切换数据源模式">
                <component :is="'button'" id="debug-source-demo" type="button" class="pill-btn"
                  :class="{ active: isDemo }" :aria-pressed="isDemo" @click="actions.source('demo')">演示模式</component>
                <component :is="'button'" id="debug-source-live" type="button" class="pill-btn"
                  :class="{ active: isLive }" :aria-pressed="isLive" :disabled="!model.liveAvailable"
                  @click="actions.source('live')">实况模式</component>
              </div>
              <p v-if="!model.liveAvailable && !model.schedule" class="debug-hint-inline">请先导入个人课表。</p>
            </div>
            <div class="debug-row">
              <span class="debug-label">缓存与重置</span>
              <div class="pill-group">
                <component :is="'button'" id="debug-clear-cache-btn" type="button" class="pill-btn" @click="actions.clearCache()">清空缓存</component>
                <component :is="'button'" id="debug-reset-btn" type="button" class="pill-btn" @click="actions.reset()">重置状态</component>
              </div>
            </div>
            <p v-if="model.debugNote" id="debug-note" class="debug-note-box">{{ model.debugNote }}</p>
          </div>
        <fieldset class="debug-card debug-fieldset" :disabled="isLive">
          <div class="debug-card-head">
            <h2 class="debug-heading">场景、账号与故障注入</h2>
            <span class="debug-tag" :class="{ muted: isLive }">{{ isLive ? '实况下停用' : '演示专用' }}</span>
          </div>

          <div class="debug-row">
            <span class="debug-label">演示场景</span>
            <div class="pill-group" role="group" aria-label="切换演示场景">
              <component :is="'button'"
                v-for="option in model.scenarioOptions"
                :id="`debug-scenario-${option.id}`"
                :key="option.id"
                type="button"
                class="pill-btn"
                :class="{ active: isDemo && model.scenarioId === option.id }"
                :aria-pressed="isDemo && model.scenarioId === option.id"
                :disabled="isLive"
                @click="actions.scenario(option.id)"
              >
                {{ option.label }}
              </component>
            </div>
            <p v-if="model.scenarioHint" id="debug-scenario-hint" class="debug-hint-box">
              {{ model.scenarioHint }}
            </p>
          </div>

          <div class="debug-row">
            <span class="debug-label">演示账号</span>
            <div class="pill-group" role="group" aria-label="切换演示账号">
              <component :is="'button'"
                v-for="option in model.accountOptions"
                :id="`debug-account-${option.id}`"
                :key="option.id"
                type="button"
                class="pill-btn"
                :class="{ active: isDemo && model.accountId === option.id }"
                :aria-pressed="isDemo && model.accountId === option.id"
                :disabled="isLive"
                @click="actions.account(option.id)"
              >
                {{ option.label }}
              </component>
            </div>
          </div>

          <div class="debug-row">
            <span class="debug-label">网络与授权故障模拟</span>
            <div class="pill-group" role="group" aria-label="故障模式选择">
              <component :is="'button'"
                v-for="option in FAULT_OPTIONS"
                :id="`debug-fault-${option.id}`"
                :key="option.id"
                type="button"
                class="pill-btn"
                :class="{
                  active: isDemo && model.fault === option.id,
                  'pill-warn': isDemo && model.fault === option.id && option.id !== 'none',
                }"
                :aria-pressed="isDemo && model.fault === option.id"
                :disabled="isLive"
                @click="actions.fault(option.id)"
              >
                {{ option.label }}
              </component>
            </div>
          </div>
        </fieldset>

        <fieldset class="debug-card debug-fieldset" :disabled="isLive">
          <div class="debug-card-head">
            <h2 class="debug-heading">单日 JSON 导入</h2>
            <a
              v-if="model.sampleUrl"
              id="debug-sample-link"
              class="sample-link"
              :href="model.sampleUrl"
              target="_blank"
              rel="noopener noreferrer"
            >
              查看本地示例 JSON
            </a>
          </div>

          <div class="debug-row">
            <component :is="'label'"
              for="debug-import-file"
              class="file-upload-label"
              :class="{ disabled: isLive }"
            >
              <span>选择本地 JSON 文件导入</span>
              <component :is="'input'"
                id="debug-import-file"
                type="file"
                class="sr-only-input"
                accept=".json,application/json"
                :disabled="isLive"
                @change="onImportFileChange"
              />
            </component>
          </div>

          <div class="debug-row">
            <component :is="'label'" class="debug-label" for="debug-import-textarea">
              或粘贴单日 JSON 文本
            </component>
            <component :is="'textarea'"
              id="debug-import-textarea"
              :value="importText"
              @input="importText = ($event.target as HTMLTextAreaElement).value"
              class="import-textarea mono-num"
              rows="3"
              :disabled="isLive"
              placeholder='{"date":"...","inTerm":true,"events":[...]}'
            />
            <div class="import-actions">
              <component :is="'button'"
                id="debug-import-submit-btn"
                type="button"
                class="pill-btn pill-emphasis"
                :disabled="isLive || !importText.trim()"
                @click="submitImportTextarea"
              >
                导入 JSON
              </component>
              <component :is="'button'"
                id="debug-import-clear-btn"
                type="button"
                class="pill-btn"
                :disabled="isLive || !importText"
                @click="clearImportTextarea"
              >
                清空文本
              </component>
            </div>
            <p v-if="importFeedback" class="debug-hint-inline">
              {{ importFeedback }}
            </p>
          </div>
        </fieldset>
        </div>
      </details>
    </section>

</template>
<style scoped>
.debug-drawer{position:relative;z-index:15;box-sizing:border-box;padding:10px 14px;color:#102646;background:linear-gradient(180deg,#e1effa 0%,#d6e7f4 48%,#c6d7e8 100%);border-bottom:2px solid #4e678a;box-shadow:inset 0 1px 0 #f6fbff,0 2px 6px #10264624}
.debug-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,256px),1fr));gap:10px}
.debug-card{box-sizing:border-box;background:linear-gradient(180deg,#eaEFF7 0%,#d6deea 100%);border:1px solid #4e6688;border-radius:3px;box-shadow:inset 1px 1px 0 #fff,inset -1px -1px 0 #a1b2c9,0 1px 3px #10264621;padding:0 10px 10px;display:flex;flex-direction:column;gap:8px;margin:0;min-width:0}
.debug-fieldset:disabled{opacity:.78;background:#ccd6e3;border-color:#788ba4}
.debug-card-head{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:0 -10px 2px;padding:5px 9px;background:linear-gradient(90deg,#102646 0%,#174db7 18%,#2763d4 78%,#174db7 100%);border-bottom:1px solid #102646;box-shadow:inset 0 1px 0 #ffffff54}
.debug-fieldset:disabled .debug-card-head{background:linear-gradient(90deg,#536680 0%,#6f839e 100%);border-bottom-color:#4b5c73}
.debug-heading{margin:0;display:flex;align-items:center;gap:6px;font-size:12.5px;font-weight:700;color:#fff;letter-spacing:.02em;text-shadow:0 1px 1px #102646}
.debug-heading::before{content:'';width:6px;height:6px;flex-shrink:0;background:#b8f55a;border:1px solid #102646;box-shadow:0 0 4px #b8f55aa6}
.debug-fieldset:disabled .debug-heading::before{background:#c5d0de;box-shadow:none}
.debug-tag{font:700 10.5px/1.35 Consolas,'Courier New',monospace;color:#b8f55a;background:#102646;border:1px solid #6b94e6;padding:1px 6px;border-radius:2px;white-space:nowrap}
.debug-tag.muted{color:#ffe082;background:#3d2605;border-color:#d4942a}
.sample-link{font-size:11px;font-weight:700;color:#102646;background:#eef5fc;border:1px solid #102646;box-shadow:inset 1px 1px 0 #fff;border-radius:2px;padding:1px 6px;text-decoration:none;white-space:nowrap}
.sample-link:hover{background:#b8f55a;color:#102646}
.clock-deck{gap:5px}
.gps-deck{margin-top:7px;padding:6px 9px;background:#e6f0fb;border:1px solid #8da3be;gap:7px}
.gps-deck .debug-label{margin-right:4px}
.clock-face{display:grid;grid-template-columns:auto minmax(0,1fr);align-items:center;gap:14px}
.clock-display{padding:4px 10px;background:#172e36;border:2px inset #a4bac9;color:#c7ff80}
.dial-label{display:block;color:#d3e5ca;font-size:10px;letter-spacing:.08em}
.dial-time{display:block;font-size:clamp(21px,2vw,28px);line-height:1.1}
.clock-dial{min-width:0}
.day-range{width:100%;height:32px;margin:0;display:block;appearance:none;background:transparent;cursor:ew-resize;touch-action:pan-y;--track:linear-gradient(to right,#2962a5 0 var(--played),#c8d8e5 var(--played) 100%)}
.day-range::-webkit-slider-runnable-track{height:9px;border:1px inset #8da5ba;background:var(--track)}
.day-range::-moz-range-track{height:7px;border:1px inset #8da5ba;background:var(--track)}
.day-range::-webkit-slider-thumb{appearance:none;width:18px;height:24px;margin-top:-8px;border:2px outset #d1deed;border-radius:2px;background:linear-gradient(90deg,#dbe7f3 40%,#637d99 41% 50%,#e6eef6 51%)}
.day-range::-moz-range-thumb{box-sizing:border-box;width:18px;height:24px;border:2px outset #d1deed;border-radius:2px;background:linear-gradient(90deg,#dbe7f3 40%,#637d99 41% 50%,#e6eef6 51%)}
.day-range:disabled{cursor:default;opacity:.55}
.day-range:focus-visible,.advanced summary:focus-visible{outline:2px solid #174db7;outline-offset:1px}
.dial-scale{margin:0 9px;display:grid;grid-template-columns:repeat(4,minmax(0,1fr)) 0;color:#365272;font-size:10px;line-height:1.3}
.dial-scale span{width:max-content;transform:translateX(-50%)}
.dial-scale span:first-child{transform:none}.dial-scale span:last-child{transform:translateX(-100%)}
.clock-settings,.picker-pair{display:flex;align-items:center;flex-wrap:wrap;gap:7px 12px}
.advanced{margin-top:6px}.advanced summary{width:fit-content;cursor:pointer;color:#214674;font-size:12px;font-weight:700;padding:4px 2px}.advanced[open] .debug-grid{margin-top:5px}
.debug-row{display:flex;flex-direction:column;gap:5px}
.debug-label{font-size:11.5px;font-weight:700;color:#102646}
.pill-group,.clock-controls-row,.import-actions{display:flex;flex-wrap:wrap;align-items:center;gap:5px}
.pill-btn{appearance:none;min-height:29px;padding:4px 9px;font:600 12px/1.25 inherit;color:#102646;background:linear-gradient(180deg,#f8fbff 0%,#e2eaf4 52%,#cfd8e6 100%);border:1px solid;border-color:#fff #5e7494 #5e7494 #fff;box-shadow:0 0 0 1px #7d92b0;border-radius:2px;cursor:pointer}
.pill-btn:hover:not(:disabled){background:linear-gradient(180deg,#fff 0%,#e6f0fc 52%,#d3e3f7 100%);box-shadow:0 0 0 1px #174db7;color:#174db7}
.pill-btn:active:not(:disabled){background:#c5d2e3;border-color:#5e7494 #fff #fff #5e7494}
.pill-btn:disabled{opacity:.46;cursor:not-allowed}
.pill-btn.active{background:linear-gradient(180deg,#102646 0%,#173868 100%);color:#b8f55a;font-weight:700;border-color:#081529 #3b67b0 #3b67b0 #081529;box-shadow:0 0 0 1px #174db7,inset 0 1px 2px #0000006e}
.pill-btn.pill-emphasis:not(.active){background:linear-gradient(180deg,#2965d4 0%,#174db7 100%);color:#fff;border-color:#74a4f7 #0e2f73 #0e2f73 #74a4f7;box-shadow:0 0 0 1px #102646}
.pill-btn.pill-emphasis:hover:not(:disabled):not(.active){background:linear-gradient(180deg,#3875e3 0%,#1d57c7 100%);color:#fff}
.pill-btn.pill-warn{background:linear-gradient(180deg,#c92a1d 0%,#961a11 100%);color:#fff6f5;border-color:#5c0d07 #f07e75 #f07e75 #5c0d07;box-shadow:0 0 0 1px #78120a}
#debug-fault-expired.pill-warn{background:linear-gradient(180deg,#ffe082 0%,#eea912 100%);color:#102646;border-color:#8f5e00 #fff5cc #fff5cc #8f5e00;box-shadow:0 0 0 1px #855700}
.picker-field{display:flex;align-items:center;gap:5px;font-size:11px;font-weight:700;white-space:nowrap}
.picker-field .field-input{width:auto}
.field-input,.import-textarea{box-sizing:border-box;width:100%;color:#102646;background:#f7fbff;border:1px solid;border-color:#597091 #fff #fff #597091;box-shadow:inset 1px 1px 2px #10264626,0 0 0 1px #8fa6c4;border-radius:2px;padding:5px 7px;font-size:12px;font-family:inherit}
.import-textarea{resize:vertical;min-height:62px;font-size:11.5px}
.debug-hint-box,.debug-note-box{margin:0;font-size:11.5px;color:#102646;background:#d6e7f4;border:1px solid #88a5ca;border-left:4px solid #174db7;padding:5px 8px;border-radius:2px}
.debug-note-box{background:#fff6d6;border-color:#cfa03c;border-left-color:#d9820b}
.debug-hint-inline{margin:0;font-size:11.5px;color:#223c63}
.file-upload-label{position:relative;display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:31px;padding:5px 10px;border:1px dashed #174db7;border-radius:2px;background:linear-gradient(180deg,#f2f8fd 0%,#d6e7f4 100%);color:#102646;font-size:12px;font-weight:700;cursor:pointer}
.file-upload-label:hover:not(.disabled){background:#e5f1fc;border-style:solid}
.file-upload-label.disabled{opacity:.48;cursor:not-allowed}
.sr-only-input{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
.pill-btn:focus-visible,.field-input:focus-visible,.import-textarea:focus-visible,.sample-link:focus-visible,.file-upload-label:focus-within{outline:2px solid #174db7;outline-offset:2px;box-shadow:0 0 0 4px #b8f55a}
.mono-num{font-family:var(--font-mono,Consolas,'Courier New',monospace);font-variant-numeric:tabular-nums}
@media(max-width:650px){.debug-drawer{padding:8px 10px}.pill-btn{min-height:34px;padding:5px 10px}.field-input{min-height:34px;font-size:13px}.clock-face{grid-template-columns:minmax(0,1fr);gap:0}.clock-display{display:flex;align-items:center;justify-content:space-between;padding:3px 8px}.clock-settings{margin-top:4px}.day-range{height:44px}}
@media(min-width:900px){.debug-drawer{max-height:44vh;overflow-y:auto}}
</style>
