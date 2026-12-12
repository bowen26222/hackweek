// The GLB owns both the directory and the triangle-to-building mapping.
const kinds = { teaching: '上课地点', dining: '餐饮', shop: '商铺', dorm: '学生宿舍', named: '校内功能建筑', gate: '校门' }
const cssUrl = new URL('./atlas-inspector.css?v=mobile', import.meta.url).href
const timetableUrl = new URL('./hust-course-venues.json', import.meta.url)
const courseTypes = {pe:'公选课', me:'专选课', re:'体育课', le:'劳动课', phy:'物理实验'}
const courseKey = row => JSON.stringify([keyOf(row.title), keyOf(row.location || ''), row.campus || '', row.area || '', Boolean(row.online)])
const keyOf = text => text.normalize('NFKC').replace(/\s+/g, '').toLowerCase()

// Public PE catalog: 网球<三>（A类）. Personal timetable: 网球 三.
const sportKey = text => keyOf(text).replace(/[<>〈〉()【】]/g,'').replace(/[一二三四]/g,n=>String('一二三四'.indexOf(n)+1))
const levelLabel = item => !item.floor ? '' : item.floor < 0 ? `B${-item.floor}` : `${item.floor}F`
const tenantLabel = item => [levelLabel(item),item.unit && `${item.unit} 铺`,item.name,item.unavailable].filter(Boolean).join(' · ')

// Index by building, not just by course: different sections can meet in different rooms.
export function courseRooms(data) {
  const byFeature = new Map()
  for (const venue of Object.values(data.venues)) {
    const bySubject = new Map()
    for (const [room, names] of Object.entries(venue.rooms)) {
      for (const name of names) {
        if (!bySubject.has(name)) bySubject.set(name, [])
        bySubject.get(name).push(room)
      }
    }
    byFeature.set(venue.featureId, [...bySubject].map(([name, rooms]) => ({name, key:keyOf(name), rooms})).sort((a,b) => a.name.localeCompare(b.name,'zh-CN')))
  }
  return byFeature
}

export function featureAt(gltf, surface) {
  if (!surface) return null
  const [mesh, primitive, vertex] = surface.split(' ', 3).map(Number)
  const runs = gltf.meshes[mesh]?.primitives[primitive]?.extras?.atlasRuns
  if (!runs) return null
  let low = 0, high = runs.length
  while (low < high) {
    const mid = (low + high) >>> 1
    if (vertex < runs[mid][0]) high = mid
    else low = mid + 1
  }
  const id = runs[low]?.[1]
  return id == null ? null : gltf.scenes[gltf.scene].extras.atlasFeatures[id]
}

// A classroom suffix may extend a known venue. Never infer the venue from a title.
export function offeredAt(row, sites, names) {
  if (row.online || /同济|网安基地|网络空间安全基地|军山校区/.test(`${row.campus || ''}${row.area || ''}${row.location}`)) return null
  if (row.featureId) return sites[row.featureId] || null
  if (!row.location) return null
  const raw = keyOf(row.location)
  if (names.has(raw)) return names.get(raw)
  const text = raw.replace(/^(?:华中科技大学[-·]?)?(?:\(?主校区\)?[-·]?)?/, '')
  for (const [name, site] of names) {
    if (!text.startsWith(name)) continue
    const suffix = text.slice(name.length)
    if (/(?:球场|体育馆|球馆|游泳馆|球类馆)$/.test(name) && /^\(?第?[一二三四五六七八九十\d]{1,3}号?(?:场地?|球场|号|楼|层)\)?$/.test(suffix)) return site
    if (!suffix || /^[#\-—–_:：]*[（(]?(?:教室)?[a-z]{0,4}[-—–_]?\d{1,4}[a-z]?(?:[-—–_/、和][a-z]{0,4}\d{1,4}[a-z]?)*(?:教室|室|楼)?[）)]?$/.test(suffix)) return site
  }
  return null
}

function sessionLabel(row) {
  if (row.source === 'bingyan') return `${row.live ? '在线查询' : '公共课程库'} · 学期未标明`
  if (!row.term) return '课程目录 · 非学期排课'
  const start = Number(row.term.slice(0, 4))
  return `${start}–${start+1} 学年 · 第 ${row.term[4]} 学期`
}

export function mountInspector(viewer, focus, liveAvailable = () => false, agenda = () => []) {
  if (!document.querySelector('link[data-campus-inspector]')) {
    const css = document.createElement('link'); css.rel = 'stylesheet'; css.href = cssUrl
    css.dataset.campusInspector = ''; document.head.append(css)
  }
  const panel = document.createElement('section'); panel.className = 'atlas-inspector'; panel.setAttribute('aria-label', '建筑识别')
  panel.innerHTML = `<div class="atlas-tabs"><button type="button" class="atlas-index-toggle" aria-expanded="false" disabled>建筑图鉴</button>
    <button type="button" class="atlas-course-toggle" aria-expanded="false" disabled>选课地图</button>
    <button type="button" class="atlas-reopen" hidden>返回详情</button></div>
    <div class="atlas-index-box" hidden><div class="atlas-panel-head"><span class="atlas-heading"></span>
      <small>Life in Hust</small><button type="button" class="atlas-bingyan" aria-pressed="false" hidden>仅公共课程库</button>
      <button type="button" class="atlas-index-close" aria-label="关闭索引">关闭</button></div>
    <div class="atlas-index-body"><div class="atlas-legend" role="group" aria-label="按描边颜色筛选"></div>
    <div class="atlas-subject-types" role="group" aria-label="选择课程类别" hidden></div>
    <label>查找<input type="search" placeholder="输入楼名、课名或商家" /></label>
    <small class="atlas-timetable-status" role="status"></small>
    <select aria-label="建筑列表"></select><div class="atlas-submit"><button type="button" class="atlas-show">查看所选建筑</button>
    <button type="button" class="atlas-live" hidden>在线查询</button></div></div></div>
    <article class="atlas-facts" aria-live="polite" hidden><div class="atlas-panel-head"><span class="atlas-kind"></span><button type="button" class="atlas-close" aria-label="关闭建筑详情">关闭</button></div>
    <div class="atlas-facts-body"><h3 tabindex="-1"></h3><ul></ul>
    <details class="atlas-courses" hidden><summary></summary><label>课程<select aria-label="本楼课程"></select></label><p class="atlas-rooms"></p></details>
    <div class="atlas-tenants" hidden><label>同楼商户<select aria-label="同楼商户"></select></label><small>铺位分区示意</small></div>
    <div class="atlas-facts-actions"><button type="button" class="atlas-focus">定位建筑</button></div>
    <div class="atlas-sports" hidden><label>浏览体育场地（非本班排课）<select aria-label="浏览体育场地"></select></label>
      <button type="button">看场地</button></div>
    <nav class="atlas-references" aria-label="资料来源"></nav></div></article>`
  viewer.parentElement.append(panel)
  const get = s => panel.querySelector(s), toggle = get('.atlas-index-toggle'), box = get('.atlas-index-box'), facts = get('.atlas-facts'), list = get('select'), search = get('input'), show = get('.atlas-show')
  let gltf, byId, sorted = [], selected = null, filter = '', pointer = null, agendaDetail = false
  const courseToggle = get('.atlas-course-toggle'), types = get('.atlas-subject-types'), live = get('.atlas-live')
  const status = get('.atlas-timetable-status'), legend = get('.atlas-legend')
  const onlyBingyan = get('.atlas-bingyan')
  let courseMode = false, subjectType = 'pe', results = [], online = [], nextPage = 1, pending
  let sites, names, offerings = []
  let coursePlaces = new Set(), palette, courseSites = new Set()
  const publicSites = new Set()
  const categoryOf = item => courseSites.has(item.id) ? 'teaching' : item.category

  function refreshOutlines() {
    if (!byId) return
    const {atlasOutlineIds:ids, atlasColors:colors} = gltf.scenes[gltf.scene].extras
    const next = new Set(ids.filter(id => publicSites.has(id) || coursePlaces.has('building-' + id.replace('/', '-'))))
    if (next.size === courseSites.size && [...next].every(id => courseSites.has(id))) return
    courseSites = next
    // Every vertex of a building samples the same pixel. No second contour,
    // extra draw calls or edits to the original shared glTF are needed.
    if (!palette) {
      palette = viewer.createCanvasTexture()
      const canvas = palette.source.element
      canvas.width = ids.length
      canvas.height = 1
      palette.sampler.setMinFilter(9728) // glTF NEAREST
      palette.sampler.setMagFilter(9728)
      const ink = viewer.model.getMaterialByName('outline-named').pbrMetallicRoughness
      ink.baseColorTexture.setTexture(palette)
      ink.setBaseColorFactor([1,1,1,1])
    }
    const ctx = palette.source.element.getContext('2d')
    ids.forEach((id, i) => {
      ctx.fillStyle = courseSites.has(id) ? colors.teaching : colors.named
      ctx.fillRect(i,0,1,1)
    })
    palette.source.update()
    if (!box.hidden && !courseMode) fillList()
    if (!facts.hidden && selected) {
      facts.style.setProperty('--feature-color', colors[categoryOf(selected)])
      if (!courseMode) get('.atlas-kind').textContent = kinds[categoryOf(selected)]
    }
  }
  for (const [id, label] of Object.entries(courseTypes)) {
    const button = document.createElement('button')
    button.type = 'button'; button.dataset.type = id; button.textContent = label
    button.setAttribute('aria-pressed', String(id === subjectType)); types.append(button)
  }
  let timetable, byFeature, venueNames, loading = false, failed = false, displayedCourses = [], courseQuery = ''
  const courses = get('.atlas-courses'), courseSelect = get('.atlas-courses select')
  const sports = get('.atlas-sports'), sportsSelect = get('.atlas-sports select')
  const tenants = get('.atlas-tenants'), tenantSelect = get('.atlas-tenants select')
  const byHost = new Map()
  let sportsSites = []
  const reopen = get('.atlas-reopen')
  async function loadCourses() {
    if (loading || byFeature) return
    loading = true; failed = false
    try {
      const res = await fetch(timetableUrl, {signal:controller.signal})
      if (!res.ok) throw Error(`HTTP ${res.status}`)
      timetable = await res.json()
      venueNames = new Map(Object.values(timetable.venues).map(v => [v.featureId, [v.name, ...v.aliases].map(keyOf)]))
      byFeature = courseRooms(timetable)
      for (const venue of Object.values(timetable.venues)) {
        for (const name of venue.aliases) names.set(keyOf(name), byId[venue.featureId])
      }
      const order = row => row.source === 'bingyan' ? 5 : row.term === timetable.term.id ? (row.basis ? 1 : 0)
        : !row.term ? 2 : row.term > timetable.term.id ? 3 : 4
      offerings = timetable.offerings.map(indexOffering).sort((a,b) =>
        order(a)-order(b) || a.title.localeCompare(b.title,'zh-CN'))
      const ids = new Set([...timetable.sportsVenues, ...sorted.filter(site=>site.sports?.length).map(site=>site.id)])
      sportsSites = [...ids].map(id=>sites[id]).filter(Boolean)
      for (const row of offerings) {
        if (!row.site || row.source === 'schedule') continue
        if (!byFeature.has(row.site.id)) byFeature.set(row.site.id, [])
        byFeature.get(row.site.id).push({name:row.title, key:keyOf(row.title), offering:row})
      }
      refreshOutlines()
    } catch (e) {
      if (controller.signal.aborted) return
      failed = true
    } finally {
      loading = false
    }
    if (!box.hidden) fillList()
    if (!facts.hidden) showCourses()
  }
  function indexOffering(row) {
    const site = offeredAt(row, sites, names)
    if (site?.category === 'named') publicSites.add(site.id)
    const text = `${row.title} ${row.location || ''} ${site?.name || ''}`
    return {...row, site, key:keyOf(text), sport:row.type==='re' ? sportKey(text) : undefined}
  }
  function resetLookup() {
    pending?.abort(); pending = null; online = []; nextPage = 1
  }
  function indexOpen(open, mode = courseMode) {
    if (courseMode !== mode) { resetLookup(); search.value = '' }
    courseMode = mode; box.hidden = !open
    toggle.setAttribute('aria-expanded', String(open && !mode))
    courseToggle.setAttribute('aria-expanded', String(open && mode))
    if (!open) { pending?.abort(); pending = null; return }
    facts.hidden = true; reopen.hidden = true; legend.hidden = mode; types.hidden = !mode
    onlyBingyan.hidden = !mode; get('.atlas-panel-head small').hidden = mode
    get('.atlas-heading').textContent = mode ? '按课找地点' : '建筑索引'
    search.placeholder = mode ? '输入课程名或场地' : '输入楼名、学院、课名或商家'
    list.setAttribute('aria-label',mode ? '课程列表' : '建筑列表')
    loadCourses(); fillList()
    if (!matchMedia('(max-width:760px), (pointer:coarse)').matches) search.focus({preventScroll:true})
    get('.atlas-index-body').scrollTop = 0
  }
  // Only the selected day's actual lessons carry a class assignment. Never put
  // the user's title/location into the public course catalog or live query.
  function scheduledSports() {
    const rows = []
    for (const row of agenda()) {
      if (row.kind !== 'course' || !row.place) continue
      const site = sportsSites.find(s=>s.name===row.place.name)
      if (!site) continue
      rows.push(indexOffering({source:'agenda', type:'re', title:row.title, featureId:site.id,
        location:row.locationRaw || site.name, time:`${row.start}–${row.end}`}))
    }
    return rows
  }
  function fillSubjects(q) {
    const filtered = onlyBingyan.getAttribute('aria-pressed') === 'true'
    const pe = subjectType==='re', query = pe ? sportKey(q) : q
    const personal = pe && !filtered ? scheduledSports() : []
    results = (personal.length ? personal.concat(offerings) : offerings).filter(row => row.type === subjectType && (!filtered || row.source === 'bingyan') &&
      (pe ? row.sport : row.key).includes(query)).concat(online)
    const options = results.map((row,i) => {
      const hint = row.source === 'agenda' ? '当天课表' : row.source === 'bingyan' ? (row.live ? '在线' : '课程库') : row.basis ? '待核' : !row.term ? '目录' : row.term === timetable.term.id ? '' : sessionLabel(row)
      return new Option(`${hint ? `[${hint}] ` : ''}${row.title}${row.location ? ` · ${row.location}` : ''}`, String(i))
    })
    if (!options.length) options.push(new Option('暂无匹配课程',''))
    list.replaceChildren(...options); show.disabled = list.disabled = !results.length
    show.textContent = '查看课程与地点'
    if (byFeature) {
      const past = results.filter(row => row.term && row.term < timetable.term.id).length
      status.textContent = `${results.length} 条记录${past ? `（含往期 ${past} 条）` : ''}${filtered ? ' · 学期未标明' : results.some(r=>r.basis) ? ' · 部分类别待核实' : ''}`
    }
    live.hidden = !liveAvailable() || !nextPage
    live.disabled = !q || Boolean(pending) || !byFeature
    live.textContent = nextPage > 1 ? '更多结果' : '在线查询'
  }
  async function lookup() {
    const task = pending = new AbortController()
    const query = new URLSearchParams({keyword:search.value.trim(), type:subjectType, page:String(nextPage)})
    live.disabled = true; status.textContent = '正在查询课程…'
    try {
      const res = await fetch(`/api/courses?${query}`, {signal:task.signal})
      const data = await res.json()
      if (pending !== task) return
      if (!res.ok) { status.textContent = data.error.message; return }
      const oldSize = results.length
      const seen = new Set(results.filter(row => row.source === 'bingyan').map(courseKey))
      for (const item of data.offerings) {
        const row = indexOffering({...item, source:'bingyan', term:null, live:true})
        const id = courseKey(row)
        if (!seen.has(id)) { online.push(row); seen.add(id) }
      }
      refreshOutlines()
      nextPage = data.hasMore ? data.page + 1 : 0
      fillList()
      if (results.length > oldSize) list.selectedIndex = oldSize
      else status.textContent = '本页无新增结果。'
    } catch {
      if (!task.signal.aborted) status.textContent = '在线查询失败，仍可查看本地课程。'
    } finally {
      if (pending === task) { pending = null; live.disabled = false }
    }
  }
  function fillList() {
    const q = keyOf(search.value), opts = document.createDocumentFragment()
    status.textContent = byFeature ? `${timetable.term.name} · 本科生院楼栋课表` : failed ? '课表未加载，重新打开可重试。' : '正在加载课表…'
    if (courseMode) { fillSubjects(q); return }
    live.hidden = true; show.textContent = '查看所选建筑'
    for (const item of sorted) {
      const category = categoryOf(item)
      if (filter && category !== filter) continue
      const matches = q ? byFeature?.get(item.id)?.filter(c => c.key.includes(q)) : null
      const academic = q && (item.aliases?.some(s=>keyOf(s).includes(q)) ||
        (['named','teaching'].includes(item.category) && item.details.some(line=>keyOf(line).includes(q))))
      if (!q || keyOf(item.name).includes(q) || academic || venueNames?.get(item.id)?.some(n => n.includes(q)) || matches?.length) {
        const suffix = matches?.length ? `${matches.length} 门匹配课程` : kinds[category]
        const title = item.hostId ? tenantLabel(item) : item.name
        opts.append(new Option(`${title} · ${suffix}`, item.id))
      }
    }
    if (q && !filter) {
      results = offerings.filter(row => !byId[row.site?.id] && row.key.includes(q))
      results.forEach((row,i) => opts.append(new Option(`${row.title} · ${courseTypes[row.type]}`, `course:${i}`)))
    }
    const empty = !opts.childElementCount
    if (empty) opts.append(new Option('没有匹配的建筑或课程', ''))
    list.replaceChildren(opts); list.disabled = show.disabled = empty
  }
  function displayRooms() {
    const subject = displayedCourses[courseSelect.selectedIndex]
    get('.atlas-rooms').textContent = subject?.offering
      ? `${sessionLabel(subject.offering)} · ${subject.offering.location}` : subject ? `上课教室：${subject.rooms.join('、')}` : ''
  }
  function showCourses() {
    const all = selected && byFeature?.get(selected.id)
    courses.hidden = !all?.length
    if (courses.hidden) return
    const matches = courseQuery ? all.filter(c => c.key.includes(courseQuery)) : []
    displayedCourses = matches.length ? matches : all
    const hasProjects = all.some(c=>c.offering)
    const label = hasProjects ? '相关课程与实验' : timetable.term.name
    get('.atlas-courses summary').textContent = `${label} · ${matches.length ? '匹配 ' : ''}${displayedCourses.length} ${hasProjects ? '项' : '门课程'}`
    courseSelect.replaceChildren(...displayedCourses.map(c => new Option(c.name)))
    courses.open = Boolean(matches.length); displayRooms()
  }
  function showOffering(row) {
    if (row.source === 'agenda') {
      detail({name:row.title, category:'teaching', id:row.site.id, details:[`当天课表 · ${row.time}`, row.location],
        sources:row.site.sources || []},'',row)
      return
    }
    const [label,url] = timetable.sources[row.source]
    const location = [row.campus, row.area, row.location || '未公布上课地点'].filter(Boolean).join(' · ')
    const centerOnly = row.type === 'le' && row.source.startsWith('practiceEtc')
    const details = [sessionLabel(row), row.online ? '线上课程' : centerOnly ? `开课中心：${location}` : location]
    if (row.online && row.location) details.push(`登记地点：${location}，不作为线下上课地点。`)
    const sources = [{label:row.source === 'bingyan' ? '爱选修 · 课程查询' : label,url}]
    if (row.type === 'le' && row.source !== 'bingyan') {
      const [label,url] = timetable.sources.practiceLabor20261
      sources.push({label,url})
      if (centerOnly) {
        const [label,url] = timetable.sources.practiceEtcMap
        sources.push({label,url})
        details.push('此处仅定位开课中心，具体教室以劳动教育选课系统为准。')
      }
    }
    if (row.type === 're' && !row.site && !row.online) {
      const related = sportsSites.filter(s=>s.sports?.some(sport=>row.title.includes(sport)) ||
        (s.name==='游泳馆' && row.title.includes('游泳')))
      sportsSelect.replaceChildren(...(related.length ? related : sportsSites).map(site=>new Option(site.name,site.id)))
      details.push('请在体育教学管理系统核对所选班次的集合地点。')
      sources.push({label:'体育教学管理系统',url:'http://pejxgl.hust.edu.cn/'})
    }
    if (row.title.includes('（在线课程）') && row.source === 'schedule') {
      details.push('这里列的是楼栋课表登记的教室；线上学习和到场安排请以课程通知为准。')
    }
    if (row.basis) details.push(row.basis)
    if (row.site?.details) details.push(row.site.details[0])
    detail({name:row.title, category:row.site?.category, id:row.site?.id || '', details,
      sources:[...sources, ...(row.site?.sources || []).filter(s=>s.url!==url)]},'',row)
  }
  function detail(item, query = '', offering = null) {
    indexOpen(false); selected = offering ? offering.site : item; facts.hidden = !item
    agendaDetail = offering?.source === 'agenda'
    reopen.hidden = true
    courseQuery = query
    courses.hidden = true
    sports.hidden = offering?.type !== 're' || Boolean(selected) || offering.online
    if (!item) return
    facts.dataset.feature = item.id
    const group = byHost.get(item.hostId || item.buildingId || item.id)
    tenants.hidden = !group || (group.length === 1 && item === group[0])
    if (!tenants.hidden) {
      tenantSelect.replaceChildren(...group.map(shop=>new Option(tenantLabel(shop),shop.id)))
      if (!item.hostId) tenantSelect.prepend(new Option('选择商户',''))
      tenantSelect.value = item.hostId ? item.id : ''
    }
    const category = categoryOf(item)
    facts.style.setProperty('--feature-color', gltf.scenes[gltf.scene].extras.atlasColors[category] || '#64778c')
    get('.atlas-kind').textContent = offering ? courseTypes[offering.type] : kinds[category]
    get('h3').textContent = [item.name,levelLabel(item)].filter(Boolean).join(' · ')
    get('.atlas-focus').hidden = !selected
    get('.atlas-focus').textContent = !offering ? (item.hostId ? '定位门店' : item.sports ? '定位场地' : '定位建筑')
      : offering.source.startsWith('practiceEtc') ? '定位开课中心' : '定位上课地点'
    get('ul').replaceChildren(...item.details.map(text => { const li = document.createElement('li'); li.textContent = text; return li }))
    get('.atlas-facts-body').scrollTop = 0
    if (!offering && ['teaching','named'].includes(item.category)) { loadCourses(); showCourses() }
    const references = item.sources ? [...item.sources] : [{label:'查看来源', url:item.sourceUrl}]
    if (item.photoUrl) references.push({label:'实景对照', url:item.photoUrl})
    get('.atlas-references').replaceChildren(...references.filter(s => /^https?:\/\//i.test(s.url)).map(s => {
      const a = document.createElement('a'); a.textContent = s.label; a.href = s.url
      a.target = '_blank'; a.rel = 'noopener noreferrer'; return a
    }))
  }
  function ready() {
    gltf = viewer.originalGltfJson
    const info = gltf?.scenes[gltf.scene]?.extras
    if (!info?.atlasFeatures) return
    byId = info.atlasFeatures; sorted = Object.values(byId).sort((a,b) => a.name.localeCompare(b.name, 'zh-CN'))
    sites = {...byId}; names = new Map()
    byHost.clear()
    for (const item of sorted) if (item.hostId) {
      if (!byHost.has(item.hostId)) byHost.set(item.hostId, [])
      byHost.get(item.hostId).push(item)
    }
    for (const group of byHost.values()) group.sort((a,b)=>(a.floor??Infinity)-(b.floor??Infinity) || a.center[0]-b.center[0] || a.center[2]-b.center[2])
    for (const [id, place] of Object.entries(info.landmarks)) {
      if (!['track', 'westfield', 'centerfield'].includes(id)) continue
      const fid = `${place.osm_type}/${place.osm_id}`
      sites[fid] = {...place, id:fid, sports:['田径']}
    }
    for (const site of Object.values(sites)) {
      if (site.category && !['named','teaching'].includes(site.category)) continue
      for (const name of [site.name, ...(site.aliases || [])]) {
        const key = keyOf(name)
        names.set(key, names.has(key) && names.get(key) !== site ? null : site)
      }
    }
    legend.replaceChildren(); filter = ''
    for (const [id,name] of Object.entries(kinds)) {
      const b = document.createElement('button'); b.type = 'button'; b.dataset.category = id; b.textContent = name; b.style.setProperty('--feature-color', info.atlasColors[id]); b.setAttribute('aria-pressed', 'false'); legend.append(b)
    }
    refreshOutlines()
    toggle.disabled = courseToggle.disabled = false
  }
  const controller = new AbortController(), on = (el, type, fn, capture = false) => el.addEventListener(type, fn, {capture, signal:controller.signal})
  on(viewer, 'load', ready); if (viewer.loaded) ready()
  on(toggle, 'click', () => indexOpen(box.hidden || courseMode, false))
  on(courseToggle, 'click', () => indexOpen(box.hidden || !courseMode, true))
  on(search, 'input', () => { resetLookup(); fillList() })
  on(live, 'click', lookup)
  on(onlyBingyan, 'click', () => {
    onlyBingyan.setAttribute('aria-pressed', String(onlyBingyan.getAttribute('aria-pressed') !== 'true'))
    fillList()
  })
  on(types, 'click', e => {
    const button = e.target.closest('button')
    if (!button || subjectType === button.dataset.type) return
    subjectType = button.dataset.type; search.value = ''; resetLookup()
    for (const chip of types.children) chip.setAttribute('aria-pressed', String(chip === button))
    fillList()
  })
  on(get('.atlas-legend'), 'click', e => {
    const b = e.target.closest('button'); if (!b) return
    filter = b.dataset.category === filter ? '' : b.dataset.category
    for (const chip of b.parentElement.children) chip.setAttribute('aria-pressed', String(chip.dataset.category === filter))
    fillList()
  })
  on(courseSelect, 'change', displayRooms)
  on(tenantSelect, 'change', () => {
    const shop = byId[tenantSelect.value]
    if (shop) { detail(shop); focusSite(shop) }
  })
  function focusSite(site) {
    focus(site)
    // On a phone the open card obscures the destination at the map centre.
    if (viewer.clientWidth < 2 * facts.offsetWidth) {
      facts.hidden = true; reopen.hidden = false
      reopen.focus({preventScroll:true})
    }
  }
  on(reopen, 'click', () => {
    reopen.hidden = true; facts.hidden = false
    get('h3').focus({preventScroll:true})
  })
  on(get('.atlas-sports button'), 'click', () => focusSite(sites[sportsSelect.value]))
  on(show, 'click', () => {
    if (!list.value) return
    if (courseMode || list.value.startsWith('course:')) showOffering(results[Number(list.value.replace('course:', ''))])
    else detail(byId[list.value], keyOf(search.value))
    get('h3').focus({preventScroll:true})
  })
  on(get('.atlas-focus'), 'click', () => { if (selected) focusSite(selected) })
  function close() {
    detail(null)
    const active = courseMode ? courseToggle : toggle
    active.focus({preventScroll:true})
  }
  on(get('.atlas-close'), 'click', close)
  on(get('.atlas-index-close'), 'click', close)
  on(document, 'keydown', e => { if (e.key === 'Escape' && (!facts.hidden || !box.hidden)) close() })
  // model-viewer's drag also generates click. Only accept an unmoved single primary pointer.
  on(viewer, 'pointerdown', e => { pointer = e.isPrimary && e.button === 0 && !e.composedPath().some(n => n instanceof Element && n.slot?.startsWith('hotspot')) ? {id:e.pointerId,x:e.clientX,y:e.clientY} : null }, true)
  on(viewer, 'pointermove', e => { if (pointer?.id === e.pointerId && Math.hypot(e.clientX-pointer.x,e.clientY-pointer.y)>5) pointer=null }, true)
  on(viewer, 'pointercancel', () => { pointer=null }, true)
  on(viewer, 'click', e => { const p=pointer; pointer=null; if (p && gltf && Math.hypot(e.clientX-p.x,e.clientY-p.y)<=5) detail(featureAt(gltf,viewer.surfaceFromPoint(e.clientX,e.clientY))) })
  return {
    setCoursePlaces(ids) {
      if (coursePlaces !== ids) { coursePlaces = ids; refreshOutlines() }
      if (courseMode && !box.hidden && subjectType==='re') fillList()
      else if (agendaDetail) detail(null)
    },
    dispose() { resetLookup(); controller.abort(); panel.remove() }
  }
}
