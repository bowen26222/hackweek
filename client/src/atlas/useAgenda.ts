import { computed, onMounted, onUnmounted, ref, shallowRef } from 'vue'
import { coursePlaceIds, projectDay, validateCatalog, validateDay, validateFixtures } from './domain'
import { usePlanner } from './planner'
import { atBeijing, beijingParts, DemoClock } from './clock'
import { asset, authorizeBingyan, bridgeAvailable, clearSchedule, fetchSchedule, jsonFrom, readBingyanDay, readProfile, savedSchedule, ScheduleNotSynced, SourceError } from './sources'
import type { Catalog, Commands, DataState, DayRecord, Fault, Fixtures, Projection, ScreenModel } from './types'

const EMPTY:Projection={rows:[],bubbles:[]}
const PERSONAL_SCENARIO='$import'
export function useAgenda() {
  const catalog=shallowRef<Catalog>(), day=shallowRef<DayRecord>()
  const accountId=ref(''), source=ref<'demo'|'live'>('live'), nick=ref(''), connected=ref(true), liveAvailable=ref(false)
  const state=ref<DataState>('loading'), message=ref('正在读取校园数据…'), fetchedAt=ref('')
  const selection=ref<string[]>([]), date=ref(''), time=ref('')
  // #ifndef CAMPUS_RELEASE
  const fixtures=shallowRef<Fixtures>(), note=ref('')
  const scenarioId=ref(''), fault=ref<Fault>('none'), imported=shallowRef<DayRecord>()
  const clock=new DemoClock(Date.now()), playing=ref(false), speed=ref(1)
  const account=computed(()=>fixtures.value?.accounts.find(a=>a.id===accountId.value))
  const scenario=computed(()=>account.value?.scenarios.find(s=>s.id===scenarioId.value))
  const cache=new Map<string,{value:DayRecord;at:string}>()
  // #endif
  const timetable=shallowRef<Awaited<ReturnType<typeof fetchSchedule>>>()
  const today=ref(beijingParts(Date.now()).date)
  const localBridge=ref(false)
  const planner=usePlanner(()=>accountId.value)
  // #ifdef CAMPUS_RELEASE
  // There is no initial demo account change to trigger the planner's storage watcher.
  void planner.update('list')
  // #endif
  const ownDay=computed(()=>planner.events.value.filter(e=>e.date===date.value))
  const previewing=ref(false)
  const remindersEnabled=computed(()=>connected.value && (source.value==='demo' || previewing.value || date.value===today.value))
  // #ifndef CAMPUS_RELEASE
  const endOfRange=computed(()=>{
    const end=timetable.value?.summary.to
    return end ? atBeijing(date.value>end?date.value:end,'23:59') : Infinity
  })
  // #endif
  let pending:AbortController|undefined, revision=0, timer:number|undefined, disposed=false

  function cancel() { ++revision;pending?.abort();pending=undefined }
  function purgeView() { day.value=undefined; selection.value=[]; fetchedAt.value=''; message.value='' }
  function resetClock() {
    previewing.value=false
    // #ifndef CAMPUS_RELEASE
    clock.setPlay(false)
    clock.setSpeed(1)
    // #endif
  }
  function purgeSession(keepPreview=false) {
    cancel();purgeView();timetable.value=undefined;nick.value=''
    // #ifndef CAMPUS_RELEASE
    cache.clear();imported.value=undefined;fault.value='none';note.value=''
    // #endif
    if(!keepPreview && previewing.value) {
      resetClock()
      syncTime(false)
    }
  }
  const stamp=(ms=Date.now())=>{const p=beijingParts(ms);return `${p.date} ${p.time}`}
  function accept(record:DayRecord, at:string) { day.value=record;fetchedAt.value=at;state.value=record.inTerm?'ready':'no-term';message.value=record.inTerm?'':'该日期没有已同步学期覆盖。' }
  // #ifndef CAMPUS_RELEASE
  async function load() {
    cancel(); const ticket=revision
    if(!connected.value) {purgeView();state.value='disconnected';message.value='账号已断开，课程和气泡已清除。';return}
    if(!catalog.value||!fixtures.value) return
    if(timetable.value) { selectScheduleDate(date.value);return }
    const client=new AbortController(); pending=client
    const key=JSON.stringify([source.value,accountId.value,scenarioId.value,date.value]); const cached=cache.get(key)
    // Never leave the previous day or account visible while a different request is in flight.
    purgeView();state.value='loading';message.value='正在获取行程…'
    try {
      let record:DayRecord
      if(source.value==='demo') {
        if(fault.value==='expired') throw new SourceError(401,'演示授权已过期')
        if(fault.value==='offline') throw new SourceError(503,'模拟断网')
        const candidate=scenarioId.value===PERSONAL_SCENARIO ? (imported.value?.date===date.value?imported.value:undefined) : scenario.value?.days.find(d=>d.date===date.value)
        record=candidate??{date:date.value,inTerm:false,events:[]}
      } else {
        if(!nick.value){const n=await readProfile(client.signal);if(ticket!==revision)return;nick.value=n}
        record=await readBingyanDay(date.value,catalog.value,client.signal)
      }
      if(ticket!==revision) return
      const at=stamp();cache.set(key,{value:record,at}); accept(record,at)
    } catch(error) {
      if(ticket!==revision) return
      if(error instanceof SourceError && (error.status===401||error.status===403)) {
        cache.clear();nick.value='';state.value='expired';message.value='授权失效或权限不足，请重新连接并确认课表与资料读取权限。'
      } else if(cached) {day.value=cached.value;fetchedAt.value=cached.at;state.value='cached';message.value=cached.value.inTerm?`刷新失败，显示上次获取的数据（${cached.at}）。`:`刷新失败；上次获取时该日期无已同步学期覆盖（${cached.at}）。`}
      else {state.value='error';message.value='暂时无法获取行程，且没有该日缓存。此状态不代表没有课。'}
    }
  }
  // #endif
  function syncTime(reloadOnDate=true) {
    clearTimeout(timer)
    let simulated=false, now=Date.now(), rate=1
    // #ifndef CAMPUS_RELEASE
    simulated=source.value==='demo' || previewing.value
    if (simulated) {
      now=clock.readUntil(endOfRange.value)
      rate=clock.playing ? clock.speed : 0
    }
    playing.value=simulated && clock.playing;speed.value=clock.speed
    // #endif
    const next=beijingParts(now)
    // Browsing another day in real time is read-only. Playback follows its own midnight.
    const follow=simulated || !date.value || (date.value===today.value && (!timetable.value || timetable.value.records.has(next.date)))
    const changed=follow && next.date!==date.value
    if(!simulated) today.value=next.date
    if(follow) date.value=next.date
    time.value=next.time
    if(changed&&reloadOnDate) {
      if(timetable.value) selectScheduleDate(next.date)
      // #ifndef CAMPUS_RELEASE
      else if (fixtures.value) void load()
      // #endif
    }
    if(!document.hidden && rate>0) {
      const delay=(60000-now%60000)/rate
      timer=window.setTimeout(()=>syncTime(),Math.max(16,Math.ceil(delay)))
    }
  }
  // #ifndef CAMPUS_RELEASE
  function seedClock(d:string,t:string) {clock.setPlay(false);clock.seek(atBeijing(d,t));syncTime(false)}
  function chooseScenario(id:string) {
    if(source.value!=='demo'||!fixtures.value||(!account.value?.scenarios.some(s=>s.id===id)&&!(id===PERSONAL_SCENARIO&&imported.value))) return
    cancel();scenarioId.value=id;fault.value='none';note.value=''
    const s=scenario.value;seedClock(id===PERSONAL_SCENARIO?imported.value!.date:(s?.days[0]?.date??fixtures.value.date),s?.initialTime??'07:40');void load()
  }
  function chooseAccount(id:string) {
    if(source.value!=='demo'||!fixtures.value?.accounts.some(a=>a.id===id))return
    purgeSession();accountId.value=id;connected.value=true;chooseScenario(account.value!.scenarios[0].id)
  }
  // #endif
  function reset() {
    // #ifndef CAMPUS_RELEASE
    if (fixtures.value) {
      source.value='demo';clock.setSpeed(1);chooseAccount(fixtures.value.accounts[0].id)
      return
    }
    // #endif
    purgeSession()
    if (!catalog.value) return
    date.value=''
    syncTime(false)
    state.value='ready'
  }
  async function init() {
    try {
      const [raw,schedules]=await Promise.all([
        jsonFrom(asset('data/catalog.json')),
        // #ifndef CAMPUS_RELEASE
        jsonFrom(asset('data/fixtures.json')),
        // #endif
      ])
      if(disposed)return
      const c=validateCatalog(raw)
      // #ifndef CAMPUS_RELEASE
      fixtures.value=validateFixtures(schedules,c)
      // #endif
      catalog.value=c
      reset()
      if (planner.viewer.value) void accountSchedule(planner.viewer.value,'restore')
    } catch {
      if(!disposed){state.value='error';message.value='校园数据加载失败，请稍后重试。'}
    }
  }
  function selectScheduleDate(value:string) {
    if (!timetable.value || !Number.isFinite(atBeijing(value,'00:00'))) return
    const record=timetable.value.records.get(value) ?? {date:value,inTerm:false,events:[]}
    selection.value=[]
    date.value=value
    if (state.value==='cached' || state.value==='loading') day.value=record
    else accept(record,fetchedAt.value)
  }

  async function accountSchedule(viewer:string,operation:'restore'|'clear') {
    if (!catalog.value) return
    cancel()
    const ticket=revision, client=new AbortController()
    pending=client
    state.value='loading'
    message.value=operation==='clear' ? '正在清除课表…' : '正在读取已保存的课表…'
    const timeout=window.setTimeout(()=>client.abort(),10000)
    try {
      if (operation==='clear') {
        await clearSchedule(viewer,client.signal)
        if (ticket===revision) reset()
      } else {
        const saved=await savedSchedule(viewer,catalog.value,client.signal)
        if (ticket!==revision) return
        if (saved) applySchedule(saved)
        else reset()
      }
    } catch {
      if (ticket!==revision) return
      state.value=operation==='clear'?'cached':'error'
      message.value=operation==='clear'?'未能确认清除结果，请重新打开查看。':'未能读取已保存的课表，请重试。'
    } finally {
      clearTimeout(timeout)
      if (pending===client) pending=undefined
    }
  }
  async function importSchedule(from:string,to:string,viewer?:string) {
    if (!catalog.value) throw new Error('校园数据还未加载，请稍后重试。')
    if ((viewer ?? null)!==planner.viewer.value) throw new Error('登录账号已更换，请重新打开课表。')
    cancel()
    const ticket=revision, client=new AbortController()
    pending=client
    const next=await fetchSchedule(from,to,catalog.value,client.signal,viewer)
    if (ticket===revision) applySchedule(next)
  }
  function applySchedule(next:Awaited<ReturnType<typeof fetchSchedule>>) {
    const selected=timetable.value && next.records.has(date.value) ? date.value : undefined
    // Commit all days at once; invalid or interrupted downloads leave the current agenda intact.
    const keepPreview=previewing.value && selected!==undefined && nick.value===next.nickname
    purgeSession(keepPreview)
    source.value='live';connected.value=true
    if(!keepPreview) resetClock()
    timetable.value=next;nick.value=next.nickname
    const current=beijingParts(Date.now()).date
    date.value=selected ?? (next.records.has(current) ? current : next.summary.dates[0] ?? next.summary.from)
    syncTime(false)
    accept(next.records.get(date.value)!,stamp(next.savedAt))
  }
  async function refreshSchedule() {
    const old=timetable.value
    if (!old || state.value==='loading') return
    state.value='loading';message.value='正在同步课表…'
    try {
      await importSchedule(old.summary.from,old.summary.to,old.viewer)
    } catch (error) {
      if(old!==timetable.value) return
      if(error instanceof SourceError && [401,403].includes(error.status)) {
        state.value='cached';message.value='已保留上次导入的课表。如需同步，请在个人中心重新授权。'
      } else {
        state.value='cached'
        message.value=error instanceof ScheduleNotSynced ? `${error.message} 正在显示上次导入的课表。` : '同步失败，保留上次导入的课表。'
      }
    }
  }
  const combinedDay=computed<DayRecord|undefined>(()=>{
    if (!ownDay.value.length || !connected.value) return day.value
    return {date:date.value,inTerm:true,events:[
      ...day.value?.events ?? [],
      ...ownDay.value.map(event=>({...event,kind:'activity',source:'personal' as const}))
    ]}
  })
  const projection=computed(()=>{
    if(!combinedDay.value || !catalog.value) return EMPTY
    if(remindersEnabled.value) return projectDay(combinedDay.value,time.value,catalog.value)
    const past=date.value<today.value
    const {rows}=projectDay(combinedDay.value,past?'23:59':'00:00',catalog.value)
    for(const row of rows) {
      row.status=past?'ended':'later';row.statusLabel=past?'已结束':'未开始';row.remaining=0
    }
    return {rows,bubbles:[]}
  })
  const coursePlaces=computed(()=>{
    if (!connected.value || !catalog.value) return new Set<string>()
    if (timetable.value) return coursePlaceIds(timetable.value.records.values(),catalog.value)
    // #ifndef CAMPUS_RELEASE
    if (source.value==='demo') {
      if (scenarioId.value===PERSONAL_SCENARIO && imported.value) return coursePlaceIds([imported.value],catalog.value)
      return coursePlaceIds(scenario.value?.days ?? [],catalog.value)
    }
    // #endif
    return coursePlaceIds(day.value ? [day.value] : [],catalog.value)
  })
  const model=computed<ScreenModel>(()=>{
    let name=nick.value || '未导入课表'
    // #ifndef CAMPUS_RELEASE
    const personal=scenarioId.value===PERSONAL_SCENARIO
    const options=account.value?.scenarios.map(s=>({id:s.id,label:s.label}))??[]
    if(imported.value) options.push({id:PERSONAL_SCENARIO,label:'临时导入'})
    if (source.value==='demo') name=account.value?.nickname??'演示账号'
    // #endif
    return {...projection.value,coursePlaceIds:coursePlaces.value,places:catalog.value?.places??[],date:date.value,time:time.value,
      account:!connected.value?'未连接':state.value==='expired'?'待重新授权':name,
      accountId:accountId.value,today:today.value,browsingDate:!!date.value && date.value!==today.value,
      // #ifndef CAMPUS_RELEASE
      accountOptions:fixtures.value?.accounts.map(a=>({id:a.id,label:a.nickname}))??[],
      scenarioId:scenarioId.value,scenarioOptions:options,scenarioHint:personal?'临时导入的数据仅保留在本次演示会话。':scenario.value?.hint??'',
      sampleUrl:asset('data/sample-day.json'),debugNote:note.value,playing:playing.value,speed:speed.value,fault:fault.value,
      // #endif
      source:source.value,liveAvailable:liveAvailable.value,schedule:timetable.value?.summary,
      localBridge:localBridge.value,personalEvents:planner.events.value,eventError:planner.problem.value,
      dataState:state.value==='no-term' && ownDay.value.length?'ready':state.value,
      message:state.value==='no-term' && ownDay.value.length?'':message.value,fetchedAt:fetchedAt.value,
      previewing:previewing.value,remindersEnabled:remindersEnabled.value,
      selection:selection.value.flatMap(id=>projection.value.rows.filter(r=>r.id===id))}
  })
  // #ifndef CAMPUS_RELEASE
  function canAdjustClock() {
    return !!time.value && (source.value==='demo' || (connected.value && state.value!=='expired'))
  }
  function beginPlayback() {
    if(source.value==='live' && !previewing.value) {
      clock.seek(atBeijing(date.value,time.value))
      previewing.value=true
    }
  }
  function seek(d:string,t:string,pause=false) {
    if(!canAdjustClock() || (timetable.value && !timetable.value.records.has(d) && d!==date.value && !planner.events.value.some(e=>e.date===d)))return
    const epoch=atBeijing(d,t)
    if(!Number.isFinite(epoch))return
    previewing.value=source.value==='live'
    if(pause&&clock.playing)clock.setPlay(false)
    clock.seek(epoch);syncTime()
  }
  function realTime() {
    if(source.value!=='live')return
    resetClock()
    const current=beijingParts(Date.now()).date
    if(timetable.value?.records.has(current)) selectScheduleDate(current)
    syncTime()
  }
  // #endif
  function eventDate(value:string,pause=true) {
    // #ifndef CAMPUS_RELEASE
    if (!connected.value) { connected.value=true;void load() }
    if (!timetable.value || previewing.value) {
      if (date.value!==value) seek(value,time.value,pause)
      return
    }
    // #endif
    if (timetable.value) selectScheduleDate(value)
    else if (Number.isFinite(atBeijing(value,'00:00'))) {
      date.value=value
      selection.value=[]
    }
  }
  const actions:Commands={
    authorize:authorizeBingyan,importSchedule,
    clearSchedule(){
      if (timetable.value?.viewer) void accountSchedule(timetable.value.viewer,'clear')
      else reset()
    },
    setViewer(viewer) {
      if (planner.viewer.value===viewer) return
      planner.viewer.value=viewer
      selection.value=[]
      reset()
      if (viewer) void accountSchedule(viewer,'restore')
    },
    reloadEvents(){void planner.update('list')},
    async saveEvent(input){
      if(!await planner.update('save',input))return false
      eventDate(input.date);selection.value=[]
      return true
    },
    async removeEvent(event){
      if(!await planner.update('remove',event))return false
      selection.value=selection.value.filter(id=>id!==event.id)
      return true
    },
    eventDate,date:d=>eventDate(d,false),reset,
    refresh(){
      if(!catalog.value) void init()
      else if(timetable.value) void refreshSchedule()
      else if(planner.viewer.value && state.value==='error') void accountSchedule(planner.viewer.value,'restore')
      // #ifndef CAMPUS_RELEASE
      else void load()
      // #endif
    },
    // #ifndef CAMPUS_RELEASE
    time:t=>seek(date.value,t,true),previewDate:d=>seek(d,time.value),realTime,
    play(){
      if(!canAdjustClock())return
      beginPlayback();clock.setPlay(!clock.playing);syncTime()
    },
    speed(n){
      if(!canAdjustClock() || !Number.isFinite(n) || n<=0 || n>1440)return
      beginPlayback();clock.setSpeed(n);syncTime()
    },
    fault(f){if(source.value==='demo'){fault.value=f;void load()}},scenario:chooseScenario,account:chooseAccount,
    source(s){if(s===source.value)return;if(s==='demo'){reset();return}if(!liveAvailable.value)return;purgeSession();source.value='live';connected.value=true;resetClock();syncTime(false);void load()},
    disconnect(){if(timetable.value){reset();return}purgeSession();connected.value=false;if(scenarioId.value===PERSONAL_SCENARIO)scenarioId.value=account.value!.scenarios[0].id;void load()},
    reconnect(){connected.value=true;fault.value='none';if(!fixtures.value)void init();else void load()},
    clearCache(){if(timetable.value){reset();return}cache.clear();void load();note.value='已清除会话缓存；在线时会重新获取。'},
    importDay(text){if(source.value!=='demo'||!catalog.value||!connected.value)return;try{const d=validateDay(JSON.parse(text),catalog.value);const record={...d,events:d.events.map(e=>({...e,source:'fixture' as const}))};cache.clear();imported.value=record;chooseScenario(PERSONAL_SCENARIO);if(record.events.length)actions.time(record.events[0].start);note.value=`导入成功：${record.date}，${record.events.length} 条日程。`}catch(e){note.value=`未导入：${e instanceof Error?e.message:'格式错误'}。原数据未改变。`}},
    // #endif
    open(ids){selection.value=[...ids]},close(){selection.value=[]}
  }
  const foreground=()=>syncTime()
  onMounted(()=>{void init();void bridgeAvailable().then(b=>{if(!disposed){localBridge.value=b!==undefined;liveAvailable.value=b===true}});document.addEventListener('visibilitychange',foreground);window.addEventListener('pageshow',foreground)})
  onUnmounted(()=>{disposed=true;cancel();clearTimeout(timer);document.removeEventListener('visibilitychange',foreground);window.removeEventListener('pageshow',foreground)})
  return {model,actions}
}
