import assert from 'node:assert/strict'
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { request as httpRequest } from 'node:http'
import { tmpdir } from 'node:os'
import path from 'node:path'
import test from 'node:test'
import { createServer } from '../server/serve.mjs'

async function fixtureSite(t) {
  const root = await mkdtemp(path.join(tmpdir(), 'campus-server-'))
  t.after(() => rm(root, { recursive: true, force: true }))

  await Promise.all([
    mkdir(path.join(root, 'assets'), { recursive: true }),
    mkdir(path.join(root, 'static'), { recursive: true }),
    mkdir(path.join(root, 'icons'), { recursive: true }),
    mkdir(path.join(root, 'src'), { recursive: true }),
  ])
  await Promise.all([
    writeFile(path.join(root, 'index.html'), '<!doctype html><title>今天的校园</title>'),
    writeFile(path.join(root, 'assets', 'app.js'), 'console.log("campus")\n'),
    writeFile(path.join(root, 'assets', 'app.css'), 'body { color: #123; }\n'),
    writeFile(path.join(root, 'static', 'model.glb'), Buffer.from([0x67, 0x6c, 0x54, 0x46])),
    writeFile(path.join(root, 'static', 'data.json'), '{"days":[]}'),
    writeFile(path.join(root, 'static', 'roofprints.geojsonseq'), '{"type":"Feature","geometry":null,"properties":{}}\n'),
    writeFile(path.join(root, 'icons', 'logo.png'), Buffer.from([0x89, 0x50, 0x4e, 0x47])),
    writeFile(path.join(root, '.env'), 'BINGYAN_API_KEY=do-not-leak'),
    writeFile(path.join(root, 'secret.txt'), 'do-not-leak'),
    writeFile(path.join(root, 'serve.mjs'), 'do-not-leak'),
    writeFile(path.join(root, 'src', 'main.ts'), 'do-not-leak'),
    writeFile(path.join(root, 'assets', 'source.ts'), 'do-not-leak'),
    writeFile(path.join(root, 'assets', '.env'), 'do-not-leak'),
  ])
  return root
}

async function runningServer(t, options) {
  const server = createServer(options)
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolve)
  })
  t.after(() => new Promise((resolve) => server.close(resolve)))
  const { port } = server.address()

  return {
    port,
    request(pathname, { method = 'GET', headers = {} } = {}) {
      return new Promise((resolve, reject) => {
        const request = httpRequest({
          hostname: '127.0.0.1',
          port,
          path: pathname,
          method,
          headers,
        }, (response) => {
          const chunks = []
          response.on('data', (chunk) => chunks.push(chunk))
          response.on('end', () => {
            const body = Buffer.concat(chunks)
            resolve({
              status: response.statusCode,
              headers: response.headers,
              body,
              text: body.toString('utf8'),
              json: () => JSON.parse(body.toString('utf8')),
            })
          })
        })
        request.on('error', reject)
        request.end()
      })
    },
  }
}

function upstreamJson(payload, status = 200, headers = {}) {
  return {
    status,
    headers: new Headers(headers),
    async json() {
      if (status !== 200) throw new Error('error bodies must not be exposed')
      return payload
    },
  }
}

test('all five course categories retain missing rooms and off-site campus metadata, not class notes', async t => {
  const root = await fixtureSite(t)
  const site = await runningServer(t, {root, apiKey:'private-key', fetchImpl:async url => {
    const {searchParams} = new URL(url)
    const type = searchParams.get('type')
    assert.equal(searchParams.get('keyword'), 'A&B')
    const items = [
      {name:'课程', type, teacher:'private', classes:[{note:'private', meetings:[]}]},
      {name:'课程', type, campus:'同济', classes:[{meetings:[{address:'东九楼D101', periods:'private'}]}]},
    ]
    if (type === 're') items.push({name:'中国语文',type,classes:[]},
      {name:'生态环境法学',type,category:'思政选修课',classes:[]},
      {name:'自然语言',type,category:'中国语文',classes:[]})
    return upstreamJson({items, page:Number(searchParams.get('page')), has_more:true})
  }})
  for (const type of ['pe','me','re','le','phy']) {
    const response = await site.request(`/api/courses?keyword=A%26B&type=${type}&page=2`)
    assert.equal(response.status, 200)
    const data = response.json()
    assert.equal(data.hasMore, true)
    assert.equal(data.page, 2)
    assert.deepEqual(data.offerings.map(o=>[o.type,o.location,o.campus]), [[type,'',''],[type,'东九楼D101','同济']])
    assert.doesNotMatch(response.text, /private/)
  }
  for (const query of ['type=pe','type=bad&keyword=x','type=le&keyword=x&page=0']) {
    assert.equal((await site.request(`/api/courses?${query}`)).status, 400)
  }
  const community = await runningServer(t, {root, community:true, apiKey:'private'})
  assert.equal((await community.request('/api/courses?type=le&keyword=x')).status, 404)
})

test('serves only the packaged public files with MIME types and HEAD support', async (t) => {
  const root = await fixtureSite(t)
  const site = await runningServer(t, { root, apiKey: '' })

  const index = await site.request('/')
  assert.equal(index.status, 200)
  assert.match(index.headers['content-type'], /^text\/html/)
  assert.match(index.text, /今天的校园/)

  const cases = [
    ['/index.html', 'text/html'],
    ['/assets/app.js', 'text/javascript'],
    ['/assets/app.css', 'text/css'],
    ['/static/model.glb', 'model/gltf-binary'],
    ['/static/data.json', 'application/json'],
    ['/static/roofprints.geojsonseq', 'application/x-ndjson'],
    ['/icons/logo.png', 'image/png'],
  ]
  for (const [pathname, mime] of cases) {
    const response = await site.request(pathname)
    assert.equal(response.status, 200, pathname)
    assert.match(response.headers['content-type'], new RegExp(`^${mime.replace('/', '\\/')}`))
  }

  const head = await site.request('/assets/app.js', { method: 'HEAD' })
  assert.equal(head.status, 200)
  assert.equal(head.body.length, 0)
  assert.equal(Number(head.headers['content-length']), Buffer.byteLength('console.log("campus")\n'))

  const post = await site.request('/', { method: 'POST' })
  assert.equal(post.status, 405)
  assert.equal(post.headers.allow, 'GET, HEAD')
})

test('contains static paths and never exposes sources, dotfiles, or traversal targets', async (t) => {
  const root = await fixtureSite(t)
  const site = await runningServer(t, { root, apiKey: '' })
  const deniedPaths = [
    '/.env',
    '/secret.txt',
    '/serve.mjs',
    '/src/main.ts',
    '/assets/source.ts',
    '/assets/.env',
    '/assets/../../secret.txt',
    '/assets/%2e%2e/%2e%2e/secret.txt',
    '/assets/..%2f..%2fsecret.txt',
    '/assets/%2E%2E%5c%2E%2E%5csecret.txt',
    '/%2e%2e/secret.txt',
    '/icons/../../secret.txt',
    '/assets/',
    '/src/../index.html',
  ]

  for (const pathname of deniedPaths) {
    const response = await site.request(pathname)
    assert.ok([400, 403, 404].includes(response.status), `${pathname}: ${response.status}`)
    assert.doesNotMatch(response.text, /do-not-leak|BINGYAN_API_KEY/, pathname)
  }
})

test('external links open the public campus page without allowing cross-site reads or writes', async t => {
  const root = await fixtureSite(t)
  const host = 'campus.example:28443'
  const site = await runningServer(t, { root, community: true, origin: `https://${host}` })
  const navigation = {
    Host: host,
    Referer: 'https://github.com/',
    'Sec-Fetch-Site': 'cross-site',
    'Sec-Fetch-Mode': 'navigate',
    'Sec-Fetch-Dest': 'document',
  }
  for (const pathname of ['/', '/index.html?from=github']) {
    const page = await site.request(pathname, { headers: navigation })
    assert.equal(page.status, 200)
    assert.match(page.headers['content-type'], /^text\/html/)
    assert.match(page.text, /今天的校园/)
    assert.equal(page.headers['access-control-allow-origin'], undefined)
  }

  for (const [pathname, overrides, method] of [
    ['/', { Host: 'wrong.example' }],
    ['/', { Origin: 'https://other.example' }],
    ['/', { 'Sec-Fetch-Dest': 'iframe' }],
    ['/', { 'Sec-Fetch-Mode': 'cors' }],
    ['/', {}, 'POST'],
    ['/static/data.json', {}],
    ['/api/social/feed', {}],
    ['/api/social/posts', { Origin: `https://${host}` }, 'POST'],
    ['/api/social/schedule/terms', { Origin: `https://${host}` }, 'POST'],
  ]) {
    const response = await site.request(pathname, { method, headers: { ...navigation, ...overrides } })
    assert.equal(response.status, 403, pathname)
    assert.equal(response.json().error.code, 'forbidden')
  }

  const local = await runningServer(t, { root })
  const headers = { ...navigation, Host: `127.0.0.1:${local.port}` }
  assert.equal((await local.request('/', { headers })).status, 403)
})
test('rejects arbitrary hosts and cross-origin browser requests', async (t) => {
  const root = await fixtureSite(t)
  const site = await runningServer(t, { root, apiKey: '' })

  const sameOrigin = await site.request('/api/status', {
    headers: {
      Origin: `http://127.0.0.1:${site.port}`,
      'Sec-Fetch-Site': 'same-origin',
    },
  })
  assert.equal(sameOrigin.status, 200)
  assert.equal(sameOrigin.headers['cache-control'], 'no-store')
  assert.equal(sameOrigin.headers['access-control-allow-origin'], undefined)

  const requests = [
    ['/', { Host: 'attacker.example' }],
    ['/api/status', { Origin: 'https://attacker.example' }],
    ['/api/status', { Origin: 'null' }],
    ['/api/status', { 'Sec-Fetch-Site': 'cross-site' }],
    ['/api/status', { 'Sec-Fetch-Site': 'same-site' }],
  ]
  for (const [pathname, headers] of requests) {
    const response = await site.request(pathname, { headers })
    assert.equal(response.status, 403, pathname)
    assert.equal(response.json().error.code, 'forbidden')
    assert.equal(response.headers['access-control-allow-origin'], undefined)
  }
})

test('device connection is local, user initiated and returns only the browser challenge', async t => {
  const root = await fixtureSite(t)
  const pending = { status:'pending', verification_uri:'https://account.hust.online/device', user_code:'ABCD',
    expires_at:'2026-12-12T12:00:00Z', device_code:'private', access_token:'secret' }
  let authorized = false
  const cli = async args => {
    if (args[1]==='status') return {status:'connected',scopes:['courses:public:read']}
    if (args[1]==='login') return authorized ? {status:'connected'} : pending
    if (args[0]==='profile') return {nickname:'测试同学',major:'private'}
    if (args[1]==='list-terms') return {terms:[]}
    return {days:[{date:'2026-12-12',in_term:true,lessons:[],events:[]}]}
  }
  const path = '/api/bingyan/connect'
  const site = await runningServer(t, {root, apiKey:'',cli})
  const options = {method:'POST',headers:{Origin:`http://127.0.0.1:${site.port}`}}
  assert.equal((await site.request(path,{method:'POST'})).status,403)
  const result=await site.request(path,options)
  assert.equal(result.headers['cache-control'],'no-store')
  assert.deepEqual(result.json(),{status:'pending',verificationUri:pending.verification_uri,userCode:'ABCD',expiresAt:pending.expires_at})
  authorized=true
  assert.deepEqual((await site.request(path,options)).json(),{status:'connected',nickname:'测试同学',terms:[]})
  const day = '/api/bingyan/schedule?from=2026-12-12&to=2026-12-12'
  assert.deepEqual((await site.request(day,options)).json().days[0].lessons,[])
  const shared = await runningServer(t,{root,community:true,cli})
  for (const endpoint of [path,'/api/bingyan/terms',day]) {
    assert.equal((await shared.request(endpoint,{method:'POST',headers:{Origin:`http://127.0.0.1:${shared.port}`}})).status,404)
  }
})

test('unsynced 68-day import gives upload instructions, then refreshes terms without a second login', async t => {
  const root = await fixtureSite(t)
  let synced = false
  let logins = 0
  const from = '2026-10-12', to = '2026-12-18'
  const dateRange = `schedule?from=${from}&to=${to}`
  const cli = async args => {
    if (args[1] === 'status') return {status:'connected',scopes:['profile:self:read','schedule:self:read']}
    if (args[1] === 'login') { logins++; return {status:'pending'} }
    if (args[0] === 'profile') return {nickname:'测试账号'}
    if (args[1] === 'list-terms') return {terms:synced ? [{name:'秋季',start_date:from,end_date:to,current:true}] : []}
    if (!synced) throw Object.assign(new Error('cli error'), {stderr:JSON.stringify({
      error:{code:'not_found',message:'private',request_id:'private'},
    })})
    return {days:Array.from({length:68}, (_,i) => ({
      date:new Date(Date.parse(from)+i*86400000).toISOString().slice(0,10),in_term:true,events:[],
      lessons:i===67 ? [{course:'大学物理',start_time:'09:00',end_time:'10:00'}] : [],
    }))}
  }
  const site = await runningServer(t,{root,apiKey:'',cli})
  const post = path => site.request(`/api/bingyan/${path}`,{method:'POST',headers:{Origin:`http://127.0.0.1:${site.port}`}})
  assert.deepEqual((await post('connect')).json().terms,[])
  const missing = await post(dateRange)
  assert.equal(missing.status,404)
  assert.equal(missing.json().error.code,'schedule_not_synced')
  assert.match(missing.json().error.message,/课表云同步/)
  assert.doesNotMatch(missing.text,/private|网络|重新授权/)
  synced = true
  assert.equal((await post('terms')).json().terms[0].end,to)
  assert.equal(logins,0)
  const schedule = (await post(dateRange)).json()
  assert.equal(schedule.days[67].date,to)
  assert.equal(schedule.days[67].lessons[0].course,'大学物理')
})

test('personal API and CLI distinguish missing cloud data, denied scopes and outages', async t => {
  const root = await fixtureSite(t)
  for (const [code,status,expected] of [['not_found',404,'schedule_not_synced'],['insufficient_scope',403,'insufficient_scope'],
    ['rate_limit_exceeded',429,'rate_limited'],['upstream_unavailable',503,'upstream_unavailable']]) {
    const cli = async args => {
      if (args[0] === 'profile') return {nickname:'测试账号'}
      throw Object.assign(new Error('private'),{stderr:JSON.stringify({error:{code,message:'private'}})})
    }
    for (const apiKey of ['', 'key']) {
      const site = await runningServer(t,{root,cli,apiKey,fetchImpl:async url => url.endsWith('/me')
        ? upstreamJson({nickname:'测试账号'}) : upstreamJson({error:{code}},status)})
      const result = await site.request('/api/bingyan/schedule?from=2026-10-12&to=2026-12-18',{
        method:'POST',headers:{Origin:`http://127.0.0.1:${site.port}`},
      })
      assert.equal(result.status,status)
      assert.equal(result.json().error.code,expected)
      assert.doesNotMatch(result.text,/private/)
    }
  }
})

test('API key term import limits the range to 200 days, strips private fields and handles denied authorization',async t=>{
  const root = await fixtureSite(t)
  let denied=false
  const site=await runningServer(t,{root,apiKey:'private',fetchImpl: async url=>{
    if(denied) return upstreamJson({},403)
    if(url.endsWith('/me')) return upstreamJson({nickname:'林同学',major:'private'})
    if(url.endsWith('/terms')) return upstreamJson({terms:[{name:'春季',start_date:'2026-01-01',end_date:'2026-07-19',current:true}]})
    return upstreamJson({days:Array.from({length:200},(_,i)=>({
      date:new Date(Date.UTC(2026,0,i+1)).toISOString().slice(0,10),in_term:true,events:[],
      lessons:i===0 ? [{course:'高数',teacher:'private',location:'东九楼D101',start_time:'08:00',end_time:'09:35'}] : [],
    }))})
  }})
  const post=path=>site.request(`/api/bingyan/${path}`,{method:'POST',headers:{Origin:`http://127.0.0.1:${site.port}`}})
  assert.equal((await post('connect')).json().terms[0].name,'春季')
  const result = await post('schedule?from=2026-01-01&to=2026-07-19')
  assert.equal(result.status,200)
  assert.equal(result.json().days[0].lessons[0].location,'东九楼D101')
  assert.doesNotMatch(result.text,/private/)
  for(const suffix of ['2026-07-20','2025-12-31','2026-02-30']) {
    assert.equal((await post(`schedule?from=2026-01-01&to=${suffix}`)).status,400)
  }
  denied=true
  assert.equal((await post('connect')).status,403)
})

test('live mode is optional and unavailable mode never calls upstream', async (t) => {
  const root = await fixtureSite(t)
  let calls = 0
  const site = await runningServer(t, {
    root,
    apiKey: '',
    fetchImpl: async () => {
      calls += 1
      return upstreamJson({})
    },
  })

  const status = await site.request('/api/status')
  assert.equal(status.status, 200)
  assert.deepEqual(status.json(), { available: false })
  assert.equal(status.headers['cache-control'], 'no-store')

  for (const pathname of ['/api/me', '/api/day?date=2026-12-11']) {
    const response = await site.request(pathname)
    assert.equal(response.status, 503)
    assert.deepEqual(response.json(), {
      error: {
        code: 'live_unavailable',
        message: '本机未启用实时查询。',
      },
    })
    assert.equal(response.headers['cache-control'], 'no-store')
  }
  assert.equal(calls, 0)
})

test('authenticated profile and day requests preserve upstream JSON without exposing the key', async (t) => {
  const root = await fixtureSite(t)
  const calls = []
  const profile = { nickname: '测试用户', campus: '主校区' }
  const schedule = { days: [{ date: '2026-12-11', in_term: true, lessons: [] }] }
  const site = await runningServer(t, {
    root,
    apiKey: 'test-private-key',
    fetchImpl: async (url, options) => {
      calls.push({ url, options })
      return upstreamJson(calls.length === 1 ? profile : schedule)
    },
  })

  const status = await site.request('/api/status')
  assert.deepEqual(status.json(), { available: true })

  const me = await site.request('/api/me')
  assert.equal(me.status, 200)
  assert.deepEqual(me.json(), profile)
  assert.equal(me.headers['cache-control'], 'no-store')
  assert.doesNotMatch(me.text, /test-private-key|Bearer/)

  const day = await site.request('/api/day?date=2026-12-11')
  assert.equal(day.status, 200)
  assert.deepEqual(day.json(), schedule)
  assert.doesNotMatch(day.text, /test-private-key|Bearer/)

  assert.equal(calls.length, 2)
  assert.equal(calls[0].url, 'https://open-api.bingyan.net/v1/me')
  assert.equal(calls[1].url, 'https://open-api.bingyan.net/v1/schedule/days?from=2026-12-11&to=2026-12-11')
  for (const call of calls) {
    assert.equal(call.options.method, 'GET')
    assert.equal(call.options.redirect, 'error')
    assert.equal(call.options.headers.Authorization, 'Bearer test-private-key')
    assert.equal(call.options.headers.Accept, 'application/json')
  }

  for (const date of ['2026-02-30', '2026-2-03', 'not-a-date', '']) {
    const response = await site.request(`/api/day?date=${date}`)
    assert.equal(response.status, 400)
    assert.equal(response.json().error.code, 'invalid_date')
  }
  assert.equal(calls.length, 2)
})

test('maps upstream failures to sanitized errors and preserves safe retry metadata', async (t) => {
  const root = await fixtureSite(t)
  const responses = [
    upstreamJson({}, 401),
    upstreamJson({}, 403),
    upstreamJson({}, 404),
    upstreamJson({}, 429, { 'Retry-After': '17' }),
    upstreamJson({}, 503),
    upstreamJson({}, 500),
  ]
  const site = await runningServer(t, {
    root,
    apiKey: 'do-not-return-this-key',
    fetchImpl: async () => responses.shift(),
  })

  const expected = [
    [401, 'unauthorized'],
    [403, 'insufficient_scope'],
    [404, 'not_synced'],
    [429, 'rate_limited'],
    [503, 'upstream_unavailable'],
    [502, 'upstream_error'],
  ]
  for (const [status, code] of expected) {
    const response = await site.request('/api/me')
    assert.equal(response.status, status)
    assert.equal(response.json().error.code, code)
    assert.doesNotMatch(response.text, /do-not-return-this-key|error bodies/)
    assert.equal(response.headers['cache-control'], 'no-store')
    if (status === 429) {
      assert.equal(response.json().error.retryAfter, 17)
      assert.equal(response.headers['retry-after'], '17')
    }
  }
})

test('sanitizes network failures and malformed successful upstream responses', async (t) => {
  const root = await fixtureSite(t)
  let mode = 'network'
  const site = await runningServer(t, {
    root,
    apiKey: 'private',
    fetchImpl: async () => {
      if (mode === 'network') throw new Error('private upstream raw text')
      return {
        status: 200,
        headers: new Headers(),
        async json() { throw new Error('private invalid JSON details') },
      }
    },
  })

  const network = await site.request('/api/me')
  assert.equal(network.status, 502)
  assert.equal(network.json().error.code, 'upstream_unreachable')
  assert.doesNotMatch(network.text, /private upstream raw text/)

  mode = 'json'
  const malformed = await site.request('/api/me')
  assert.equal(malformed.status, 502)
  assert.equal(malformed.json().error.code, 'upstream_invalid_response')
  assert.doesNotMatch(malformed.text, /private invalid JSON details/)
})
