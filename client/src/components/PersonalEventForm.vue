<script setup lang="ts">
import { computed, ref } from 'vue'
import { eventProblem, type PersonalEvent } from '../../server/personal-event'
import type { ScreenModel, Commands, Place } from '../atlas/types'
import { beijingParts } from '../atlas/clock'

const props = defineProps<{model:ScreenModel; actions:Commands; event?:PersonalEvent; guest:boolean; pickPlace:()=>Promise<Place|undefined>}>()
const emit = defineEmits<{saved:[]}>()
const now = beijingParts(Date.now())
const [h,m] = (props.model.time || now.time).split(':').map(Number)
const minutes = Math.min(23*60,Math.ceil((h*60+m+1)/15)*15)
const fmt = (n:number) => `${String(Math.floor(n/60)).padStart(2,'0')}:${String(n%60).padStart(2,'0')}`
const name = ref(props.event?.title ?? '')
const date = ref(props.event?.date ?? (props.model.date || now.date))
const start = ref(props.event?.start ?? fmt(minutes))
const end = ref(props.event?.end ?? fmt(Math.min(minutes+60,1439)))
const location = ref(props.event?.locationRaw ?? '')
const chosen = ref(props.event?.placeId)
const searching = ref(false)
const busy = ref(false)
const error = ref('')
const suggestions = computed(()=>{
  const text = location.value.trim().toLowerCase()
  return props.model.places.filter(p=>!text || p.name.toLowerCase().includes(text) || p.aliases.some(a=>a.toLowerCase().includes(text))).slice(0,6)
})
function choose(p:Place) {
  location.value=p.name
  chosen.value=p.id
  searching.value=false
}
async function fromMap() {
  searching.value=false
  const place = await props.pickPlace()
  if (place) choose(place)
}
function changeLocation(e:Event) {
  location.value=(e.target as HTMLInputElement).value
  chosen.value=undefined
  searching.value=true
}
async function submit() {
  if (busy.value) return
  const event = {id:props.event?.id,title:name.value.trim(),date:date.value,start:start.value,end:end.value,locationRaw:location.value.trim(),placeId:chosen.value}
  error.value=eventProblem(event)
  if (error.value) return
  busy.value=true
  try {
    if (await props.actions.saveEvent(event)) emit('saved')
    else error.value=props.model.eventError || '未保存，请重试。'
  } finally { busy.value=false }
}
</script>

<template>
  <component :is="'form'" class="event-form" @submit.prevent="submit">
    <component :is="'label'" for="event-title">日程名称</component>
    <component :is="'input'" id="event-title" placeholder="例如：读书会" type="text" maxlength="80" :value="name" @input="name=$event.target.value" autofocus />
    <component :is="'label'" for="event-date">日期</component>
    <component :is="'input'" id="event-date" type="date" :value="date" @input="date=$event.target.value" />
    <div class="times">
      <component :is="'label'" for="event-start">开始<component :is="'input'" id="event-start" type="time" :value="start" @input="start=$event.target.value" /></component>
      <component :is="'label'" for="event-end">结束<component :is="'input'" id="event-end" type="time" :value="end" @input="end=$event.target.value" /></component>
    </div>
    <div class="location-title">
      <component :is="'label'" for="event-location">地点 <small>{{chosen?.startsWith('pin:')?'已标记':'选填'}}</small></component>
      <component :is="'button'" id="event-pick" type="button" class="social-btn" :disabled="busy" @click="fromMap">地图选点</component>
    </div>
    <component :is="'input'" id="event-location" type="text" maxlength="120" autocomplete="off" :value="location" placeholder="搜索校园地点或填写地址"
      @focus="searching=true" @input="changeLocation" @keydown.esc.stop.prevent="searching=false" />
    <div v-if="searching && suggestions.length" class="suggestions">
      <component v-for="place in suggestions" :key="place.id" :is="'button'" :data-choice="place.id" type="button" @click="choose(place)">{{ place.name }}</component>
    </div>
    <p v-if="error" role="alert" class="social-error">{{ error }}</p>
    <footer><small>{{ guest ? '仅保存在此浏览器' : '仅自己可见' }}</small>
      <component :is="'button'" type="submit" id="event-save" class="social-btn primary" :disabled="busy">{{ busy?'保存中…':'保存日程' }}</component>
    </footer>
  </component>
</template>

<style scoped>
.location-title{display:flex;align-items:center;justify-content:space-between;margin-top:-3px}
.event-form{background:#f7fbff;display:grid;gap:6px;grid-template-columns:minmax(0,1fr);padding:13px 16px;color:#173e70;border:1px inset #a1bad4}
.event-form [for]{font-weight:bold;display:grid;gap:5px;grid-template-columns:auto auto;justify-content:start;align-items:center}
.event-form [type=text],.event-form [type=date],.event-form [type=time]{min-width:0;box-sizing:border-box;width:100%;min-height:36px;border:1px solid #7a94b1;padding:5px 8px;box-shadow:inset 1px 1px #c3d2e2;background:white;color:#122c4e;font:14px Tahoma,sans-serif;margin-bottom:6px}
.times{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.times [for]{grid-template-columns:minmax(0,1fr);min-width:0}
.suggestions{display:flex;gap:5px;flex-wrap:wrap}.suggestions [type=button]{font-size:12px;border:1px solid #90aec9;border-radius:2px;background:#e7f2ff;color:#1a4c87;padding:5px 8px;cursor:pointer}
.suggestions [type=button]:hover{background:#d5eab3;color:#163418}small{color:#506583;font-weight:400;font-size:12px}
@media(max-width:540px){.event-form [type=text],.event-form [type=date],.event-form [type=time]{font-size:16px}}
footer{display:flex;justify-content:space-between;align-items:center;border-top:1px solid #b3c7dc;padding-top:10px;margin-top:5px}
</style>
