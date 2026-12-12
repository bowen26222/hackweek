import type { EventInput, PersonalEvent } from '../../server/personal-event'
export type Scope = 'mapped' | 'unknown' | 'outside'
export interface Place { id: string; name: string; anchor: [number, number, number]; focusDistance: number; aliases: string[]; diningHall?: boolean; unavailable?: boolean }
export interface Kind { id: string; label: string; activeLabel: string; color: string }
export interface Catalog { places: Place[]; kinds: Kind[]; outsideAliases: string[] }
export interface AgendaEvent { id: string; kind: string; title: string; start: string; end: string; locationRaw: string; placeId?: string; source: 'fixture'|'bingyan'|'personal' }
export interface DayRecord { date: string; inTerm: boolean; events: AgendaEvent[] }
export interface FixtureScenario { id: string; label: string; hint: string; initialTime: string; days: DayRecord[] }
export interface FixtureAccount { id: string; nickname: string; scenarios: FixtureScenario[] }
export interface Fixtures { date: string; accounts: FixtureAccount[] }
export interface Row extends AgendaEvent { status: 'later'|'soon'|'active'|'ended'; statusLabel: string; remaining: number; place: Place|null; scope: Scope; kindLabel: string; color: string }
export interface Bubble { id: string; place: Place; rows: Row[] }
export interface Projection { rows: Row[]; bubbles: Bubble[] }
export type DataState = 'loading'|'ready'|'cached'|'error'|'expired'|'disconnected'|'no-term'
export type Fault = 'none'|'offline'|'expired'
export interface Choice { id: string; label: string }
export interface ScheduleSummary {
  from:string; to:string; lessons:number; activities:number; skipped:number; dates:string[]
}
export type BingyanConnection =
  | {status:'pending'; verificationUri:string; userCode:string; expiresAt:string}
  | {status:'connected'; nickname:string; terms:{name:string; start:string; end:string; current:boolean}[]}
export interface ScreenModel extends Projection {
  coursePlaceIds: Set<string>
  schedule?:ScheduleSummary
  localBridge:boolean; personalEvents:PersonalEvent[]; eventError:string
  places: Place[]; date: string; time: string; account: string; accountId: string; accountOptions: Choice[];
  scenarioId: string; scenarioOptions: Choice[]; scenarioHint: string; source: 'demo'|'live'; liveAvailable:boolean;
  dataState: DataState; message: string; fetchedAt: string; playing: boolean; speed: number; fault: Fault;
  today: string; browsingDate: boolean; previewing: boolean; remindersEnabled: boolean
  selection: Row[]; sampleUrl: string; debugNote: string;
}
export interface Commands {
  authorize(refreshTerms?:boolean,viewer?:string):Promise<BingyanConnection>; importSchedule(from:string,to:string,viewer?:string):Promise<void>
  setViewer(viewer:string|null):void; clearSchedule():void
  saveEvent(input:EventInput):Promise<boolean>; removeEvent(event:PersonalEvent):Promise<boolean>
  reloadEvents():void; eventDate(date:string):void
  time(value:string):void; date(value:string):void; play():void; speed(value:number):void; fault(value:Fault):void;
  previewDate(value:string):void; realTime():void;
  scenario(id:string):void; account(id:string):void; source(value:'demo'|'live'):void; refresh():void; disconnect():void; reconnect():void;
  clearCache():void; reset():void; importDay(text:string):void; open(ids:string[]):void; close():void;
}
