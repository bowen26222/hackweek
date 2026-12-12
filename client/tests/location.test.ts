import test, { type TestContext } from 'node:test'
import assert from 'node:assert/strict'
import { effectScope } from 'vue'
import { useCampusLocation } from '../src/atlas/location.ts'
import { campusPoint, CAMPUS_ORIGIN } from '../src/atlas/campus-geo.ts'

interface WatchRecord {
  id: number
  success: PositionCallback
  error: PositionErrorCallback
  options?: PositionOptions
}

class MockGeolocation {
  records: WatchRecord[] = []
  cleared: number[] = []
  requests: {success:PositionCallback; error:PositionErrorCallback; options:PositionOptions}[] = []
  getCurrentPosition(success:PositionCallback, error:PositionErrorCallback, options:PositionOptions) {
    this.requests.push({success,error,options})
  }
  watchPosition(success: PositionCallback, error: PositionErrorCallback, options?: PositionOptions) {
    const id = this.records.length
    this.records.push({ id, success, error, options })
    return id
  }
  clearWatch(id: number) { this.cleared.push(id) }
  emit(index: number, lon: number, lat: number, accuracy = 4, timestamp?: number) {
    this.records[index].success({ coords: { longitude: lon, latitude: lat, accuracy }, timestamp } as GeolocationPosition)
  }
  fail(index: number, code: number) {
    this.records[index].error({ code } as GeolocationPositionError)
  }
}

function mockBrowser(api: MockGeolocation | null, secure = true) {
  const navigatorDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  const secureDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'isSecureContext')
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: api ? { geolocation: api } : {},
  })
  Object.defineProperty(globalThis, 'isSecureContext', { configurable: true, value: secure })
  return () => {
    if (navigatorDescriptor) Object.defineProperty(globalThis, 'navigator', navigatorDescriptor)
    else Reflect.deleteProperty(globalThis, 'navigator')
    if (secureDescriptor) Object.defineProperty(globalThis, 'isSecureContext', secureDescriptor)
    else Reflect.deleteProperty(globalThis, 'isSecureContext')
  }
}

function permissionEnvironment(t:TestContext, state:PermissionState) {
  const permission=Object.assign(new EventTarget(),{state})
  const doc=Object.assign(new EventTarget(),{hidden:false})
  const store=new Map<string,string>()
  const storage={getItem:(key:string)=>store.get(key),setItem:(key:string,value:string)=>store.set(key,value),removeItem:(key:string)=>store.delete(key)}
  function install(name:string,value:unknown) {
    const original=Object.getOwnPropertyDescriptor(globalThis,name)
    Object.defineProperty(globalThis,name,{configurable:true,value})
    t.after(()=>{if (original) Object.defineProperty(globalThis,name,original);else Reflect.deleteProperty(globalThis,name)})
  }
  install('localStorage',storage)
  install('document',doc)
  Object.assign(navigator,{permissions:{query:async()=>permission}})
  return {permission,doc,install}
}

const settle=async()=>{await Promise.resolve();await Promise.resolve()}

test('only an enabled switch and a current grant can resume tracking after reopening',async t=>{
  const api=new MockGeolocation(), restore=mockBrowser(api)
  const {permission,doc}=permissionEnvironment(t,'granted')
  let scope=effectScope()
  t.after(()=>{scope.stop();restore()})
  const reopen=async()=>{
    scope.stop()
    scope=effectScope()
    const gps=scope.run(()=>useCampusLocation())!
    await settle()
    return gps
  }
  const first=await reopen()
  assert.equal(api.records.length,0)
  first.start()
  await settle()
  api.emit(0,CAMPUS_ORIGIN.lon,CAMPUS_ORIGIN.lat)
  const second=await reopen()
  assert.equal(api.records.length,2)
  assert.equal(second.active.value,true)
  assert.equal(second.point.value,null)
  doc.hidden=true;doc.dispatchEvent(new Event('visibilitychange'))
  assert.deepEqual(api.cleared,[0,1])
  doc.hidden=false;doc.dispatchEvent(new Event('visibilitychange'))
  await settle()
  assert.equal(api.records.length,3)
  second.stop()
  assert.equal((await reopen()).active.value,false)
  assert.equal(api.records.length,3)
  for (const state of ['prompt','denied'] as const) {
    const current=await reopen()
    current.start()
    await settle()
    scope.stop()
    permission.state=state
    const before:number=api.records.length
    assert.equal((await reopen()).active.value,false)
    assert.equal(api.records.length,before)
    permission.state='granted'
    assert.equal((await reopen()).active.value,false)
  }
})

test('permission prompt, revocation and a late permission query cannot start a second position request',async t=>{
  t.mock.timers.enable({apis:['setTimeout','Date'],now:100_000})
  const api=new MockGeolocation(), restore=mockBrowser(api), scope=effectScope()
  const {permission,doc}=permissionEnvironment(t,'prompt')
  t.after(()=>{scope.stop();restore()})
  const gps=scope.run(()=>useCampusLocation())!
  gps.start()
  await settle()
  t.mock.timers.tick(5000)
  assert.equal(api.requests.length,0)
  permission.state='granted';permission.dispatchEvent(new Event('change'))
  t.mock.timers.tick(20000)
  assert.equal(gps.active.value,true)
  api.emit(0,CAMPUS_ORIGIN.lon,CAMPUS_ORIGIN.lat)
  assert.ok(gps.point.value)
  doc.hidden=true;doc.dispatchEvent(new Event('visibilitychange'))
  doc.hidden=false;doc.dispatchEvent(new Event('visibilitychange'))
  gps.stop()
  await settle()
  assert.equal(api.records.length,1)
  gps.start()
  await settle()
  api.emit(1,CAMPUS_ORIGIN.lon,CAMPUS_ORIGIN.lat)
  permission.state='denied';permission.dispatchEvent(new Event('change'))
  assert.equal(gps.active.value,false)
  assert.equal(gps.point.value,null)
  assert.equal(gps.status.value,'denied')
  assert.deepEqual(api.cleared,[0,1])
})

test('Android uses the OS grant, not a WebView site decision, and never restores an expired one-time grant',async t=>{
  const api=new MockGeolocation(), restore=mockBrowser(api)
  const {install}=permissionEnvironment(t,'prompt')
  let granted=true
  install('CampusLocationAccess',{granted:()=>granted})
  let scope=effectScope()
  t.after(()=>{scope.stop();restore()})
  scope.run(()=>useCampusLocation())!.start()
  scope.stop()
  scope=effectScope()
  const next=scope.run(()=>useCampusLocation())!
  await settle()
  assert.equal(next.active.value,true)
  scope.stop()
  granted=false
  scope=effectScope()
  const expired=scope.run(()=>useCampusLocation())!
  await settle()
  assert.equal(expired.active.value,false)
  assert.equal(api.records.length,2)
  expired.start()
  api.fail(2,1)
  assert.equal(expired.status.value,'denied')
  scope.stop()
  scope=effectScope()
  scope.run(()=>useCampusLocation())
  await settle()
  assert.equal(api.records.length,3)
})

test('watching is opt-in, updates position and accuracy, clears outside points and stops', t => {
  const api = new MockGeolocation()
  const restore = mockBrowser(api)
  const scope = effectScope()
  const location = scope.run(() => useCampusLocation())!
  t.after(() => { scope.stop(); restore() })
  assert.equal(location.status.value, 'idle')
  assert.equal(api.records.length, 0)

  location.start()
  assert.equal(location.status.value, 'locating')
  assert.equal(location.active.value, true)
  assert.equal(api.records.length, 1)
  assert.deepEqual(api.records[0].options, { enableHighAccuracy: true, maximumAge: 0, timeout: 15_000 })

  api.emit(0, CAMPUS_ORIGIN.lon, CAMPUS_ORIGIN.lat, 7)
  assert.equal(location.status.value, 'inside')
  assert.deepEqual(location.point.value, campusPoint(CAMPUS_ORIGIN.lon, CAMPUS_ORIGIN.lat))
  assert.equal(location.accuracy.value, 7)

  api.emit(0, CAMPUS_ORIGIN.lon + 0.02, CAMPUS_ORIGIN.lat, 11)
  assert.equal(location.status.value, 'outside')
  assert.equal(location.point.value, null)
  assert.equal(location.accuracy.value, 11)

  const staleSuccess = api.records[0].success
  location.stop()
  assert.equal(location.active.value, false)
  assert.equal(location.status.value, 'idle')
  assert.equal(location.point.value, null)
  assert.equal(location.accuracy.value, null)
  assert.deepEqual(api.cleared, [0])
  staleSuccess({ coords: { longitude: CAMPUS_ORIGIN.lon, latitude: CAMPUS_ORIGIN.lat, accuracy: 2 } } as GeolocationPosition)
  assert.equal(location.status.value, 'idle')
  assert.equal(location.point.value, null)
})

test('a coarse fix cannot pinpoint a building; jitter is reduced, motion preserved, off-campus positions disappear',t=>{
  const api=new MockGeolocation(), restore=mockBrowser(api), scope=effectScope()
  const gps=scope.run(()=>useCampusLocation())!
  t.after(()=>{scope.stop();restore()})
  gps.start()
  const {lon,lat}=CAMPUS_ORIGIN
  api.emit(0,lon,lat,350)
  assert.equal(gps.status.value,'coarse')
  assert.equal(gps.point.value,null)
  assert.equal(gps.approximate.value,null)
  assert.equal(gps.accuracy.value,350)
  assert.equal(gps.message.value,'定位精度约 350 米，正在重试')
  api.emit(0,lon,lat,100)
  assert.equal(gps.point.value,null)
  assert.deepEqual(gps.approximate.value,campusPoint(lon,lat))
  assert.equal(gps.message.value,'校内附近 · 精度约 100 米')
  api.emit(0,lon,lat,5)
  api.emit(0,lon+.00002,lat,5)
  const x=Number(gps.point.value?.[0])
  assert.ok(x>0 && x<1.1)
  api.emit(0,lon+.00003,lat,23)
  assert.equal(gps.point.value?.[0],x)
  api.emit(0,lon+.001,lat,4)
  assert.deepEqual(gps.point.value,campusPoint(lon+.001,lat))
  api.emit(0,114.409,30.507,4)
  assert.equal(gps.message.value,'校外')
  assert.equal(gps.point.value,null)
  gps.simulate(-167,-308)
  assert.equal(gps.message.value,'校外')
  assert.equal(gps.point.value,null)
})

test('virtual mode replaces the device watch, ignores stale callbacks and restores real tracking', t => {
  const api=new MockGeolocation(), restore=mockBrowser(api), scope=effectScope()
  const gps=scope.run(()=>useCampusLocation())!
  t.after(()=>{scope.stop();restore()})
  gps.start()
  gps.simulate(92,23)
  assert.deepEqual(api.cleared,[0])
  api.emit(0,CAMPUS_ORIGIN.lon,CAMPUS_ORIGIN.lat)
  assert.equal(gps.status.value,'virtual')
  assert.equal(gps.point.value?.[0],92)
  gps.start()
  assert.equal(gps.point.value,null)
  api.emit(1,CAMPUS_ORIGIN.lon,CAMPUS_ORIGIN.lat)
  assert.equal(gps.status.value,'inside')
  assert.equal(gps.active.value,true)
})

test('transient errors preserve fresh fixes; denial clears every position and permits recovery', t => {
  const api = new MockGeolocation()
  const restore = mockBrowser(api)
  const scope = effectScope()
  const location = scope.run(() => useCampusLocation())!
  t.after(() => { scope.stop(); restore() })
  location.start()
  api.emit(0, CAMPUS_ORIGIN.lon, CAMPUS_ORIGIN.lat, 5)
  for (const code of [2, 3]) {
    api.fail(0, code)
    assert.equal(location.status.value, 'inside')
    assert.ok(location.point.value)
    assert.deepEqual(location.approximate.value, campusPoint(CAMPUS_ORIGIN.lon, CAMPUS_ORIGIN.lat))
    assert.equal(location.accuracy.value, 5)
    assert.equal(location.active.value, true)
  }
  api.fail(0, 1)
  assert.equal(location.status.value, 'denied')
  assert.equal(location.active.value, false)
  assert.equal(location.point.value, null)
  assert.equal(location.approximate.value, null)
  assert.equal(location.accuracy.value, null)
  api.emit(0, CAMPUS_ORIGIN.lon, CAMPUS_ORIGIN.lat)
  assert.equal(location.point.value, null)
  assert.equal(location.approximate.value, null)
  location.start()
  assert.equal(location.point.value, null)
  assert.equal(location.status.value, 'locating')
  api.emit(1, CAMPUS_ORIGIN.lon, CAMPUS_ORIGIN.lat, 5)
  assert.equal(location.status.value, 'inside')
})

test('retry replaces the watch, stale callbacks are ignored and scope disposal releases it', t => {
  const api = new MockGeolocation()
  const restore = mockBrowser(api)
  const scope = effectScope()
  const location = scope.run(() => useCampusLocation())!
  t.after(restore)
  location.start()
  location.start()
  assert.deepEqual(api.cleared, [0])
  api.emit(0, CAMPUS_ORIGIN.lon, CAMPUS_ORIGIN.lat)
  assert.equal(location.status.value, 'locating')
  assert.equal(location.point.value, null)
  api.emit(1, CAMPUS_ORIGIN.lon, CAMPUS_ORIGIN.lat)
  assert.equal(location.status.value, 'inside')

  const staleError = api.records[1].error
  scope.stop()
  assert.equal(location.status.value, 'idle')
  assert.equal(location.active.value, false)
  assert.deepEqual(api.cleared, [0, 1])
  staleError({ code: 1 } as GeolocationPositionError)
  assert.equal(location.status.value, 'idle')
  location.stop()
  location.stop()
  assert.deepEqual(api.cleared, [0, 1])
  location.start()
  assert.equal(api.records.length, 3)
  assert.equal(location.status.value, 'locating')
  location.stop()
  assert.deepEqual(api.cleared, [0, 1, 2])
})

test('approximate and precise pins expire; old callbacks cannot move or clear a fresh pin', t => {
  t.mock.timers.enable({ apis:['setTimeout','Date'], now:100_000 })
  const api = new MockGeolocation(), restore = mockBrowser(api), scope = effectScope()
  const gps = scope.run(() => useCampusLocation())!
  t.after(() => { scope.stop(); restore() })
  gps.start()
  const {lon,lat} = CAMPUS_ORIGIN
  const expected = campusPoint(lon,lat)
  api.emit(0,lon,lat,150)
  assert.equal(gps.status.value,'coarse')
  assert.equal(gps.point.value,null)
  assert.deepEqual(gps.approximate.value,expected)
  api.emit(0,lon+.02,lat,5,90_000)
  api.emit(0,lon+.001,lat,5,90_000)
  assert.equal(gps.status.value,'coarse')
  assert.equal(gps.point.value,null)
  assert.deepEqual(gps.approximate.value,expected)
  t.mock.timers.tick(9_999)
  assert.deepEqual(gps.approximate.value,expected)
  t.mock.timers.tick(1)
  assert.equal(gps.approximate.value,null)

  api.emit(0,lon,lat,201)
  assert.equal(gps.approximate.value,null)
  assert.equal(gps.point.value,null)
  api.emit(0,lon,lat,40)
  assert.equal(gps.status.value,'inside')
  assert.deepEqual(gps.point.value,expected)
  assert.deepEqual(gps.approximate.value,expected)
  t.mock.timers.tick(10_000)
  assert.equal(gps.approximate.value,null)
  assert.equal(gps.point.value,null)
  assert.equal(gps.status.value,'coarse')
  assert.equal(gps.message.value,'上次位置 · 精度约 40 米')
  assert.deepEqual(gps.lastKnown.value,expected)

  api.emit(0,lon+.02,lat,100)
  assert.equal(gps.status.value,'outside')
  assert.equal(gps.lastKnown.value,null)
  assert.equal(gps.point.value,null)
  assert.equal(gps.approximate.value,null)
})

test('fresh coarse fixes never acquire-timeout; transient errors retain the approximation', t => {
  t.mock.timers.enable({ apis:['setTimeout','Date'], now:100_000 })
  const api = new MockGeolocation(), restore = mockBrowser(api), scope = effectScope()
  const gps = scope.run(() => useCampusLocation())!
  t.after(() => { scope.stop(); restore() })
  gps.start()
  const {lon,lat} = CAMPUS_ORIGIN
  const expected = campusPoint(lon,lat)
  for (let index=0; index<5; index++) {
    api.emit(0,lon,lat,100)
    assert.equal(gps.status.value,'coarse')
    assert.equal(gps.point.value,null)
    assert.deepEqual(gps.approximate.value,expected)
    if (index<4) t.mock.timers.tick(5_000)
  }
  assert.equal(gps.active.value,true)
  assert.equal(gps.message.value,'校内附近 · 精度约 100 米')
  assert.deepEqual(api.cleared,[])
  assert.equal(api.records.length,1)
  assert.equal(gps.active.value,true)
  for (const code of [2,3]) {
    api.fail(0,code)
    assert.equal(gps.status.value,'coarse')
    assert.deepEqual(gps.approximate.value,expected)
    assert.equal(gps.accuracy.value,100)
  }
  t.mock.timers.tick(9_999)
  assert.deepEqual(gps.approximate.value,expected)
  t.mock.timers.tick(1)
  assert.equal(gps.approximate.value,null)
  assert.equal(gps.status.value,'coarse')
  assert.equal(gps.active.value,true)
  api.emit(0,lon,lat,5)
  assert.equal(gps.status.value,'inside')
  assert.ok(gps.point.value)
  assert.deepEqual(api.cleared,[])
})

test('very poor accuracy remains honest and stable, and manual retry is usable', t => {
  t.mock.timers.enable({ apis:['setTimeout','Date'], now:100_000 })
  const api = new MockGeolocation(), restore = mockBrowser(api), scope = effectScope()
  const gps = scope.run(() => useCampusLocation())!
  t.after(() => { scope.stop(); restore() })
  gps.start()
  const {lon,lat} = CAMPUS_ORIGIN
  api.emit(0,lon,lat,500)
  assert.equal(gps.status.value,'coarse')
  assert.equal(gps.accuracy.value,500)
  assert.equal(gps.point.value,null)
  assert.equal(gps.approximate.value,null)
  assert.equal(gps.message.value,'定位精度约 500 米，正在重试')
  t.mock.timers.tick(60_000)
  assert.equal(gps.status.value,'coarse')
  assert.equal(gps.active.value,true)
  assert.equal(gps.message.value,'定位精度约 500 米，正在重试')
  api.fail(0,3)
  assert.equal(gps.status.value,'coarse')
  assert.equal(gps.accuracy.value,500)
  const staleSuccess = api.records[0].success
  gps.start()
  assert.equal(gps.status.value,'locating')
  assert.equal(gps.accuracy.value,null)
  assert.equal(api.records.length,2)
  assert.deepEqual(api.cleared,[0])
  staleSuccess({ coords:{ longitude:lon, latitude:lat, accuracy:5 } } as GeolocationPosition)
  assert.equal(gps.status.value,'locating')
  api.emit(1,lon,lat,120)
  assert.equal(gps.status.value,'coarse')
  assert.deepEqual(gps.approximate.value,campusPoint(lon,lat))
})

test('constant stale or broken callbacks have one finite deadline and never create pins', t => {
  t.mock.timers.enable({ apis:['setTimeout','Date'], now:100_000 })
  const api = new MockGeolocation(), restore = mockBrowser(api), scope = effectScope()
  const gps = scope.run(() => useCampusLocation())!
  t.after(() => { scope.stop(); restore() })
  gps.start()
  const {lon,lat} = CAMPUS_ORIGIN
  for (let index=0; index<4; index++) {
    api.emit(0,lon,lat,100,90_000)
    assert.equal(gps.status.value,'coarse')
    assert.equal(gps.point.value,null)
    assert.equal(gps.approximate.value,null)
    t.mock.timers.tick(5_000)
  }
  assert.equal(gps.status.value,'timeout')
  assert.equal(gps.active.value,false)
  assert.equal(gps.accuracy.value,null)
  assert.deepEqual(api.cleared,[0])

  gps.start()
  for (let index=0; index<4; index++) {
    if (index%2) api.emit(1,Number.NaN,lat,5)
    else api.emit(1,lon,lat,Number.NaN)
    assert.equal(gps.status.value,'coarse')
    assert.equal(gps.point.value,null)
    assert.equal(gps.approximate.value,null)
    t.mock.timers.tick(5_000)
  }
  assert.equal(gps.status.value,'timeout')
  assert.equal(gps.active.value,false)
  assert.deepEqual(api.cleared,[0,1])
})

test('precise fixes recover after transient timeouts and cancel pending acquisition deadlines', t => {
  t.mock.timers.enable({ apis:['setTimeout','Date'], now:100_000 })
  const api = new MockGeolocation(), restore = mockBrowser(api), scope = effectScope()
  const gps = scope.run(() => useCampusLocation())!
  t.after(() => { scope.stop(); restore() })
  gps.start()
  const {lon,lat} = CAMPUS_ORIGIN
  api.emit(0,lon,lat,100)
  t.mock.timers.tick(5_000)
  api.fail(0,3)
  assert.equal(gps.status.value,'coarse')
  assert.equal(gps.active.value,true)
  assert.deepEqual(gps.approximate.value,campusPoint(lon,lat))
  t.mock.timers.tick(5_000)
  api.emit(0,lon,lat,5)
  assert.equal(gps.status.value,'inside')
  assert.ok(gps.point.value)
  t.mock.timers.tick(15_000)
  assert.equal(gps.status.value,'coarse')
  assert.equal(gps.point.value,null)
  assert.equal(gps.active.value,true)
  assert.equal(api.records.length,1)
  assert.deepEqual(api.cleared,[])
  api.emit(0,lon,lat,5)
  assert.equal(gps.status.value,'inside')
  assert.ok(gps.point.value)
})

test('no-callback deadlines end unconfirmed watches and cancelled timers cannot alter virtual or closed states', t => {
  t.mock.timers.enable({ apis:['setTimeout','Date'], now:100_000 })
  const api = new MockGeolocation(), restore = mockBrowser(api), scope = effectScope()
  const gps = scope.run(() => useCampusLocation())!
  t.after(() => { scope.stop(); restore() })
  gps.start()
  t.mock.timers.tick(19_999)
  assert.equal(gps.status.value,'locating')
  assert.equal(gps.active.value,true)
  t.mock.timers.tick(1)
  assert.equal(gps.status.value,'timeout')
  assert.equal(gps.active.value,false)
  assert.equal(gps.point.value,null)
  assert.equal(gps.approximate.value,null)
  assert.deepEqual(api.cleared,[0])

  api.emit(0,CAMPUS_ORIGIN.lon,CAMPUS_ORIGIN.lat,5)
  assert.equal(gps.status.value,'timeout')
  assert.equal(gps.point.value,null)
  gps.start()
  assert.equal(api.records.length,2)
  t.mock.timers.tick(5_000)
  gps.stop()
  assert.equal(gps.status.value,'idle')
  assert.deepEqual(api.cleared,[0,1])
  t.mock.timers.tick(50_000)
  assert.equal(gps.status.value,'idle')
  assert.equal(api.records.length,2)

  gps.start()
  t.mock.timers.tick(5_000)
  gps.simulate(92,23)
  assert.equal(gps.status.value,'virtual')
  assert.deepEqual(api.cleared,[0,1,2])
  t.mock.timers.tick(50_000)
  api.emit(2,CAMPUS_ORIGIN.lon,CAMPUS_ORIGIN.lat,5)
  assert.equal(gps.status.value,'virtual')
  assert.equal(gps.point.value?.[0],92)
  assert.equal(api.records.length,3)
})

test('stationary timestamp cannot extend the lifetime of a 90 m fix or create a building pin', async t => {
  t.mock.timers.enable({apis:['setTimeout','Date'],now:100_000})
  const api = new MockGeolocation(), restore = mockBrowser(api), scope = effectScope()
  const gps = scope.run(()=>useCampusLocation())!
  t.after(()=>{scope.stop();restore()})
  const {lon:longitude,lat:latitude}=CAMPUS_ORIGIN
  permissionEnvironment(t,'granted')
  gps.start()
  await settle()
  api.emit(0,longitude,latitude,90,100_000)
  t.mock.timers.tick(7_000)
  api.requests[0].success({coords:{longitude,latitude,accuracy:90},timestamp:100_000} as GeolocationPosition)
  t.mock.timers.tick(24_000)
  api.fail(0,3)
  api.emit(0,longitude,latitude,90,100_000)
  assert.equal(gps.active.value,true)
  assert.deepEqual(gps.lastKnown.value,campusPoint(longitude,latitude))
  assert.equal(gps.message.value,'上次位置 · 精度约 90 米')
  assert.equal(gps.point.value,null)
  assert.equal(gps.approximate.value,null)
  t.mock.timers.tick(89_000)
  assert.equal(gps.lastKnown.value,null)
  api.emit(0,longitude,latitude,5)
  assert.equal(gps.status.value,'inside')
  assert.deepEqual(gps.point.value,campusPoint(longitude,latitude))
  t.mock.timers.tick(10_000)
  api.fail(0,1)
  assert.equal(gps.lastKnown.value,null)
  assert.equal(gps.active.value,false)
})

test('stationary browser can improve a coarse watch via a fresh one-shot fix without restarting', async t => {
  t.mock.timers.enable({ apis:['setTimeout','Date'], now:100_000 })
  const api = new MockGeolocation(), restore = mockBrowser(api), scope = effectScope()
  const gps = scope.run(()=>useCampusLocation())!
  t.after(()=>{scope.stop();restore()})
  const {lon:longitude,lat:latitude}=CAMPUS_ORIGIN
  permissionEnvironment(t,'granted')
  gps.start()
  await settle()
  t.mock.timers.tick(4_000)
  assert.equal(api.requests[0].options.enableHighAccuracy,false)
  const fix = (accuracy:number) => ({coords:{longitude,latitude,accuracy},timestamp:Date.now()} as GeolocationPosition)
  api.requests[0].success(fix(92))
  for(let i=1;i<=3;i++) {
    t.mock.timers.tick(7_000)
    assert.equal(api.requests[i].options.enableHighAccuracy,true)
    assert.equal(gps.point.value,null)
    assert.deepEqual(gps.approximate.value,campusPoint(longitude,latitude))
    api.requests[i].success(fix(i===3?8:92))
  }
  assert.equal(gps.status.value,'inside')
  assert.equal(gps.accuracy.value,8)
  assert.deepEqual(gps.point.value,campusPoint(longitude,latitude))
  t.mock.timers.tick(7_000)
  gps.stop()
  api.requests[4].success(fix(3))
  assert.equal(gps.point.value,null)
  assert.equal(gps.status.value,'idle')
})

test('a granted browser recovers from timeout and duplicate timestamps while writing; no prompt on compose',async t=>{
  t.mock.timers.enable({apis:['setTimeout','Date'],now:100_000})
  const api=new MockGeolocation(),restore=mockBrowser(api),scope=effectScope()
  const {permission}=permissionEnvironment(t,'prompt')
  t.after(()=>{scope.stop();restore()})
  const gps=scope.run(()=>useCampusLocation())!
  const longitude=114.4257035, latitude=30.5152280
  const fix=(accuracy:number,timestamp=Date.now())=>({coords:{longitude,latitude,accuracy},timestamp} as GeolocationPosition)
  gps.refresh()
  assert.equal(api.records.length,0)
  gps.start()
  await settle()
  t.mock.timers.tick(21_000)
  gps.refresh()
  assert.equal(api.requests.length,0)
  permission.state='granted'
  permission.dispatchEvent(new Event('change'))
  gps.refresh()
  assert.equal(api.requests.length,1)
  api.requests[0].error({code:3} as GeolocationPositionError)
  t.mock.timers.tick(2_000)
  const first=fix(164)
  api.requests[1].success(first)
  assert.equal(gps.point.value,null)
  assert.deepEqual(gps.approximate.value,campusPoint(longitude,latitude))
  assert.equal(gps.message.value,'校内附近 · 精度约 164 米')
  t.mock.timers.tick(5_000)
  api.requests[2].success(first)
  t.mock.timers.tick(2_000)
  api.requests[3].error({code:2} as GeolocationPositionError)
  t.mock.timers.tick(4_000)
  assert.equal(gps.approximate.value,null)
  api.requests[4].success(fix(6))
  assert.deepEqual(gps.point.value,campusPoint(longitude,latitude))
  gps.refresh()
  api.requests[5].success(fix(164))
  assert.equal(gps.accuracy.value,6)
  gps.refresh()
  api.requests[6].error({code:1} as GeolocationPositionError)
  t.mock.timers.tick(30_000)
  gps.refresh()
  assert.equal(api.requests.length,7)
  assert.equal(gps.status.value,'denied')
  assert.equal(gps.point.value,null)
  assert.equal(gps.approximate.value,null)
})

test('insecure and unsupported starts do not create watches and can be retried', t => {
  const api = new MockGeolocation()
  const restore = mockBrowser(api, false)
  const scope = effectScope()
  const location = scope.run(() => useCampusLocation())!
  t.after(() => { scope.stop(); restore() })
  location.start()
  assert.equal(location.status.value, 'insecure')
  assert.equal(location.active.value, false)
  assert.equal(api.records.length, 0)

  Object.defineProperty(globalThis, 'isSecureContext', { configurable: true, value: true })
  location.start()
  assert.equal(location.status.value, 'locating')
  assert.equal(api.records.length, 1)
  location.stop()

  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: {} })
  location.start()
  assert.equal(location.status.value, 'unsupported')
  assert.equal(location.active.value, false)
  assert.equal(api.records.length, 1)
})
