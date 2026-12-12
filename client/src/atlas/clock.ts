const OFFSET=8*60*60*1000
export function beijingParts(epoch:number) {
  const iso=new Date(epoch+OFFSET).toISOString()
  return {date:iso.slice(0,10), time:iso.slice(11,16)}
}
export function atBeijing(date:string,time:string) {
  if(!/^\d{4}-\d{2}-\d{2}$/.test(date)||!/^([01]\d|2[0-3]):[0-5]\d$/.test(time)) return NaN
  const n=Date.parse(`${date}T${time}:00+08:00`)
  return Number.isFinite(n)&&beijingParts(n).date===date ? n : NaN
}
export class DemoClock {
  private base:number; private wall=Date.now(); speed=1; playing=false
  constructor(epoch:number) { this.base=epoch }
  now(wall=Date.now()) { return this.base+(this.playing?(wall-this.wall)*this.speed:0) }
  // A suspended tab may resume well beyond the final imported minute.
  readUntil(limit:number) {
    const epoch=this.now()
    if (epoch<limit) return epoch
    this.playing=false
    this.base=limit
    return limit
  }
  seek(epoch:number) { this.base=epoch;this.wall=Date.now() }
  setPlay(value:boolean) { this.seek(this.now());this.playing=value }
  setSpeed(value:number) { this.seek(this.now());this.speed=value }
}
