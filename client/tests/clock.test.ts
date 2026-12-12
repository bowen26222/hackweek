import test from 'node:test'
import assert from 'node:assert/strict'
import { atBeijing, beijingParts, DemoClock } from '../src/atlas/clock.ts'

test('demo playback catches up after backgrounding across Beijing midnight, pause freezes it', t=>{
  t.mock.timers.enable({apis:['Date'],now:0}); const start=atBeijing('2026-12-07','23:59'), clock=new DemoClock(start)
  clock.setSpeed(60);clock.setPlay(true);t.mock.timers.tick(2000)
  assert.deepEqual(beijingParts(clock.now()),{date:'2026-12-08',time:'00:01'});clock.setPlay(false)
  t.mock.timers.tick(30000);assert.equal(clock.now(),start+120000)
})
test('personal playback crosses Beijing midnight but stops at the last imported minute after suspension',t=>{
  t.mock.timers.enable({apis:['Date'],now:0})
  const clock=new DemoClock(atBeijing('2026-10-12','23:59'))
  const end=atBeijing('2026-10-13','23:59')
  clock.setSpeed(120);clock.setPlay(true)
  t.mock.timers.tick(500)
  assert.deepEqual(beijingParts(clock.readUntil(end)),{date:'2026-10-13',time:'00:00'})
  t.mock.timers.tick(86400000)
  assert.equal(clock.readUntil(end),end)
  assert.equal(clock.playing,false)
  t.mock.timers.tick(5000)
  assert.equal(clock.now(),end)
  clock.seek(atBeijing('2026-10-13','07:39'))
  clock.setPlay(true);t.mock.timers.tick(500)
  assert.equal(beijingParts(clock.readUntil(end)).time,'07:40')
})
test('reject dates that would silently roll into another day',()=>{
  assert.ok(Number.isNaN(atBeijing('2026-02-29','12:00')));assert.ok(Number.isNaN(atBeijing('2026-12-07','24:00')))
})
