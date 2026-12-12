export interface EventInput {
  id?: string
  title: string
  date: string
  start: string
  end: string
  locationRaw: string
  placeId?: string
}
export type PersonalEvent = EventInput & { id:string }

// Decimetres in the GLB coordinate frame, including the actual surface height.
export function pinAnchor(id:string):[number,number,number] | undefined {
  const parts = /^pin:(-?\d{1,5}):(-?\d{1,4}):(-?\d{1,5})$/.exec(id)
  if (!parts) return
  const x=Number(parts[1])/10, y=Number(parts[2])/10, z=Number(parts[3])/10
  if (x>=-2963.3 && x<=632.9 && z>=-1497.3 && z<=1174.4 && y>=-100 && y<=500) return [x,y,z]
}

export function eventProblem(item:EventInput) {
  if (!item || typeof item.title !== 'string' || !item.title.trim() || item.title.length > 80) return '请填写 80 字以内的日程名称。'
  if (typeof item.date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(item.date) || !Number.isFinite(Date.parse(item.date)) ||
      new Date(item.date).toISOString().slice(0,10) !== item.date || item.date.startsWith('0000')) return '请选择有效日期。'
  const time = /^(?:[01]\d|2[0-3]):[0-5]\d$/
  if (typeof item.start !== 'string' || typeof item.end !== 'string' || !time.test(item.start) || !time.test(item.end)) return '请选择开始和结束时间。'
  if (item.end <= item.start) return '结束时间应晚于开始时间，且在同一天。'
  if (typeof item.locationRaw !== 'string' || item.locationRaw.length > 120) return '地点不能超过 120 字。'
  if (item.placeId !== undefined && (typeof item.placeId !== 'string' || !item.placeId || item.placeId.length > 120)) return '请重新选择地点。'
  if (item.placeId?.startsWith('pin:') && !pinAnchor(item.placeId)) return '请在地图范围内选点。'
  if (item.id !== undefined && (typeof item.id !== 'string' || !/^plan:[a-f0-9-]{36}$/.test(item.id))) return '找不到这条日程。'
  return ''
}
