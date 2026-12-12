<script setup lang="ts">
import { computed } from 'vue'
import { beijingParts } from '../atlas/clock'
import type { ScheduleSummary } from '../atlas/types'

const props = defineProps<{ schedule: ScheduleSummary; date: string; select: (date:string) => void }>()
const next = computed(() => props.schedule.dates.find(day => day > props.date))
const shift = (offset:number) => props.select(new Date(Date.parse(props.date) + offset * 86400000).toISOString().slice(0,10))
const today = () => beijingParts(Date.now()).date
</script>

<template>
  <div class="schedule-bar">
    <div class="day-picker">
      <component :is="'button'" type="button" aria-label="前一天" :disabled="date <= schedule.from" @click="shift(-1)">‹</component>
      <component :is="'input'" id="schedule-date" type="date" aria-label="查看日期" :value="date"
        :min="schedule.from" :max="schedule.to" @change="select(($event.target as HTMLInputElement).value)" />
      <component :is="'button'" type="button" aria-label="后一天" :disabled="date >= schedule.to" @click="shift(1)">›</component>
    </div>
    <div class="day-choices">
      <span>已导入 {{ schedule.lessons }} 次课 · {{ schedule.activities }} 项日程</span>
      <component :is="'button'" type="button" :disabled="today() < schedule.from || today() > schedule.to" @click="select(today())">今天</component>
      <component :is="'button'" type="button" :disabled="!next" @click="next && select(next)">下次有课</component>
    </div>
    <p v-if="schedule.skipped" role="status">另有 {{ schedule.skipped }} 条记录缺少钟点，未排入行程。</p>
  </div>
</template>

<style scoped>
.schedule-bar{padding:6px 8px;background:linear-gradient(135deg,#f9fcff,#d9e7f4);border-bottom:1px solid #8ca1bd;font-size:11px;color:#23446b}
.day-picker,.day-choices{display:flex;gap:5px;align-items:center}.day-choices{flex-wrap:wrap;margin-top:6px}.day-choices span{flex:1;min-width:96px}
.schedule-bar [type=button],.schedule-bar [type=date]{min-height:28px;background:linear-gradient(#fff,#d5e4f1);border:1px outset #aac0d8;color:#15335c;font-weight:700;cursor:pointer;padding:3px 6px;font-size:12px}.schedule-bar [type=button]:disabled{opacity:.48;cursor:default}
.day-picker [type=button]{font:700 20px/1 Arial;width:34px}.day-picker [type=date]{min-width:0;flex:1;text-align:center;background:white;border:1px inset #9eb6cd}.schedule-bar p{margin:5px 0 0;color:#8b4909}
</style>
