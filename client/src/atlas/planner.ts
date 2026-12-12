import { ref, shallowRef, watch } from 'vue'
import { eventProblem, type PersonalEvent, type EventInput } from '../../server/personal-event.ts'

export function usePlanner(demoId: () => string) {
  const viewer = ref<string|null>(null)
  const events = shallowRef<PersonalEvent[]>([])
  const problem = ref('')
  let version = 0
  const storageKey = () => `campus.plans.${demoId() || 'guest'}`

  async function update(action:'list'|'save'|'remove', input?: EventInput) {
    const revision = ++version
    const owner = viewer.value
    problem.value = ''
    let next:PersonalEvent[]
    try {
      if (owner) {
        const response = await fetch(`/api/social/events${action==='remove'?'/remove':''}`, {
          method:action==='list'?'GET':'POST', mode:'same-origin', cache:'no-store',
          headers:{'Content-Type':'application/json','X-Campus-Viewer':owner},
          body:input && JSON.stringify(action==='remove'?{id:input.id}:input), signal:AbortSignal.timeout(8000),
        })
        const data = await response.json()
        if (!response.ok) throw new Error(data.error?.message || '日程同步失败。')
        next = data.events
      } else {
        const key = storageKey()
        next = JSON.parse(localStorage.getItem(key) || '[]')
        if (input) {
          const at = next.findIndex(item=>item.id===input.id)
          if (input.id && at<0) throw new Error('日程已被删除。')
          if (action==='remove') next.splice(at,1)
          else if (at>=0) next[at] = {...input,id:next[at].id}
          else {
            const uuid = Array.from(crypto.getRandomValues(new Uint8Array(18)), b=>b.toString(16).padStart(2,'0')).join('')
            next.push({...input,id:`plan:${uuid}`})
          }
          localStorage.setItem(key,JSON.stringify(next))
        }
      }
      if (revision !== version) return false
      events.value = next.filter(e=>!eventProblem(e) && !!e.id).sort((a,b)=>a.date.localeCompare(b.date)||a.start.localeCompare(b.start))
      return true
    } catch (cause) {
      if (revision === version) problem.value = owner && cause instanceof Error && !(cause instanceof TypeError) ? cause.message : '无法读取或保存日程，请重试。'
      return false
    }
  }
  watch(() => viewer.value || storageKey(), () => {
    events.value = []
    void update('list')
  }, {flush:'sync'})
  return { viewer, events, problem, update }
}
