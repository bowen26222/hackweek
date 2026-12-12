import type { AgendaEvent, BingyanConnection, Catalog, DayRecord, ScheduleSummary } from './types'
import { validateDay } from './domain.ts'

export class SourceError extends Error {
  status: number
  constructor(status:number, message:string) { super(message); this.status=status }
}
export function asset(name:string) { return new URL(`static/${name}`, document.baseURI).href }
export async function jsonFrom(url:string, signal?:AbortSignal):Promise<unknown> {
  const r=await fetch(url,{signal,cache:'no-store'});
  if(!r.ok) throw new SourceError(r.status, `请求未成功（${r.status}）`)
  return r.json()
}
export async function bridgeAvailable() {
  try { return (await jsonFrom('/api/status') as {available?:boolean})?.available } catch { return undefined }
}
export async function readProfile(signal:AbortSignal) {
  const profile=await jsonFrom('/api/me',signal) as {nickname?:string}
  if(typeof profile?.nickname!=='string') throw new Error('读取不到账号昵称')
  return profile.nickname
}
interface Times { start_time?:string; end_time?:string }
interface Lesson extends Times {course:string; location?:string}
interface PersonalEvent extends Times {name:string}
interface ApiDay {date:string;in_term:boolean;lessons:Lesson[];events:PersonalEvent[]}

async function requestImport<T>(route:string, signal?:AbortSignal, viewer?:string):Promise<T> {
  const prefix=viewer?'/api/social/schedule':'/api/bingyan'
  const response=await fetch(`${prefix}/${route}`,{method:'POST',mode:'same-origin',cache:'no-store',signal,
    headers:viewer ? {'X-Campus-Viewer':viewer} : undefined})
  if (!response.headers.get('content-type')?.includes('application/json')) {
    throw new SourceError(response.status,'当前站点不支持导入，请使用本机服务。')
  }
  const data=await response.json()
  if (data?.error?.code === 'schedule_not_synced') throw new ScheduleNotSynced(response.status,data.error.message)
  if (!response.ok) throw new SourceError(response.status,response.status===404 && data?.error?.code==='not_found' ? '共享站点不支持导入，请使用本机服务。' : data?.error?.message || '连接失败，请重试。')
  return data
}

export class ScheduleNotSynced extends SourceError {}
export const authorizeBingyan = (refreshTerms=false, viewer?:string) =>
  requestImport<BingyanConnection>(viewer || refreshTerms ? 'terms' : 'connect', undefined, viewer)

export function convertSchedule(days:ApiDay[],from:string,to:string,catalog:Catalog) {
  const records = new Map<string,DayRecord>()
  const summary:ScheduleSummary={from,to,lessons:0,activities:0,skipped:0,dates:[]}
  for (const day of days) {
    const date=day.date
    if (date<from || date>to || records.has(date)) throw new Error('课表日期重复或超出选定范围。')
    const events:AgendaEvent[]=[]
    function add(kind:'course'|'activity', title:string, times:Times, location?:string) {
      if (!times.start_time || !times.end_time) { summary.skipped++; return }
      events.push({id:`${date}:${events.length}`,kind,title,start:times.start_time.slice(0,5),
        end:times.end_time.slice(0,5),locationRaw:location || '未提供地点',source:'bingyan'})
    }
    for (const lesson of day.lessons) add('course',lesson.course,lesson,lesson.location)
    if (events.length) summary.dates.push(date)
    summary.lessons+=events.length
    const courses=events.length
    for (const event of day.events) add('activity',event.name,event)
    summary.activities+=events.length-courses
    records.set(date,validateDay({date,inTerm:day.in_term,events},catalog))
  }
  if (records.size !== 1+(Date.parse(to)-Date.parse(from))/86400000) {
    throw new Error('课表日期不完整，请重新同步。')
  }
  summary.dates.sort()
  return {records,summary}
}

interface ImportResult { nickname:string; days:ApiDay[]; savedAt?:number }

export async function fetchSchedule(from:string,to:string,catalog:Catalog,signal:AbortSignal,viewer?:string) {
  const query=new URLSearchParams({from,to})
  const {nickname,days,savedAt}=await requestImport<ImportResult>(`schedule?${query}`,signal,viewer)
  return {nickname,viewer,savedAt,...convertSchedule(days,from,to,catalog)}
}

export async function savedSchedule(viewer:string,catalog:Catalog,signal:AbortSignal) {
  type Snapshot = ImportResult & {from:string;to:string}
  const {schedule}=await requestImport<{schedule:Snapshot|null}>('saved',signal,viewer)
  if (!schedule) return
  const {nickname,days,from,to,savedAt}=schedule
  return {nickname,viewer,savedAt,...convertSchedule(days,from,to,catalog)}
}

export const clearSchedule = (viewer:string, signal:AbortSignal) => requestImport('clear',signal,viewer)

export async function readBingyanDay(date:string, catalog:Catalog, signal:AbortSignal):Promise<DayRecord> {
  const response=await jsonFrom(`/api/day?date=${encodeURIComponent(date)}`,signal) as {days:ApiDay[]}
  return convertSchedule(response.days,date,date,catalog).records.get(date)!
}
