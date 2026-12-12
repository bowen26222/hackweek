import assert from 'node:assert/strict'
import { createHash, generateKeyPairSync, sign } from 'node:crypto'
import { copyFile, mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { request as httpRequest } from 'node:http'
import { tmpdir } from 'node:os'
import { DatabaseSync } from 'node:sqlite'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { createServer } from '../server/serve.mjs'
import { defaultSocialDirectory } from '../server/social.mjs'
import { createFeedPicker } from '../src/atlas/recommendations.ts'
import jpeg from 'jpeg-js'

const INITIAL_TIME = Date.parse('2026-12-12T12:00:00.000Z')
const anchors = {east9:0, canteen:100, track:200, restaurant:300, 'place-a':400, 'place-b':500, 'place-c':600, 'place-d':700, 'place-e':800}
const at = id => ({x:anchors[id],z:0,virtual:false})

async function fixture(t, placeIds = ['east9', 'canteen', 'track']) {
  const directory = await mkdtemp(path.join(tmpdir(), 'campus-social-'))
  const closers = new Set()
  t.after(async () => {
    for (const close of closers) await close()
    await rm(directory, { recursive: true, force: true })
  })
  const root = path.join(directory, 'site')
  await mkdir(path.join(root, 'static', 'data'), { recursive: true })
  await writeFile(path.join(root, 'index.html'), '<!doctype html><title>校园</title>')
  await writeFile(path.join(root, 'static', 'data', 'catalog.json'), JSON.stringify({
    places: placeIds.map(id => {
      if (id === 'canteen') return {id, name: '韵苑食堂', aliases: ['韵苑餐厅'], diningHall: true}
      if (id === 'restaurant') return {id, name: '校外餐厅', diningHall: true}
      return { id, name: id }
    }),
  }))
  await writeFile(path.join(root, 'static', 'data', 'post-places.json'), JSON.stringify({
    bounds:[-1000,-1000,1000,1000],
    boundary:[[[-950,-950],[950,-950],[950,950],[-950,950]],[[-600,200],[-500,200],[-500,300],[-600,300]]],
    sites:placeIds.map(id=>({id,anchor:[anchors[id],10,0],walls:id==='east9' ? [-50,-40,50,-40,50,-40,50,40,50,40,-50,40,-50,40,-50,-40] : undefined})),
  }))
  return { root, socialDir: path.join(directory, 'persistent-social'), closers }
}

const issuer = 'https://hustapp-api.hust.online'
const resource = 'https://open-api.bingyan.net'
const {publicKey, privateKey} = generateKeyPairSync('rsa', {modulusLength:2048})
const kid = 'campus-test'
const encoded = value => Buffer.from(JSON.stringify(value)).toString('base64url')

// Exercise the real device exchange and signature checks without contacting a user's account.
function authorizationServer(now) {
  const pending = new Map()
  let serial = 0
  return {
    pending,
    async fetch(url, options) {
      const body = options.body
      if (url === `${issuer}/api/oidc/device_authorization`) {
        assert.equal(body.get('resource'), resource)
        assert.match(body.get('scope'),/^openid profile profile:self:read( schedule:self:read)?$/)
        assert.equal(options.headers?.Authorization, undefined)
        const code = `CHECK-${++serial}`
        const challenge = {device_code:`private-${code}`, user_code:code, verification_uri:'https://account.hust.online/device',
          verification_uri_complete:`https://account.hust.online/device?user_code=${code}`,interval:5,expires_in:600}
        pending.set(code, {client:body.get('client_id'),scope:body.get('scope'),count:0,error:'authorization_pending'})
        return Response.json(challenge)
      }
      if (url === `${issuer}/.well-known/jwks.json`) {
        return Response.json({keys:[{...publicKey.export({format:'jwk'}),kid,alg:'RS256',use:'sig'}]})
      }
      if (url === `${issuer}/api/oidc/userinfo`) {
        assert.equal(options.headers.Authorization,'Bearer server-access')
        return Response.json({sub:'info-only'})
      }
      if (url === `${resource}/v1/me`) {
        assert.equal(options.headers.Authorization,'Bearer server-access')
        return Response.json({nickname:'平台用户'})
      }
      assert.equal(url,`${issuer}/api/oidc/token`)
      assert.equal(body.get('grant_type'),'urn:ietf:params:oauth:grant-type:device_code')
      const grant = pending.get(body.get('device_code').slice(8))
      assert.equal(body.get('client_id'), grant.client)
      grant.count++
      if (grant.error) return Response.json({error:grant.error},{status:400})
      const timestamp = Math.floor(now() / 1000)
      const claims = {iss:issuer, aud:grant.client, exp:timestamp+3600, iat:timestamp, ...grant.claims}
      const data = `${encoded({alg:'RS256',kid})}.${encoded(claims)}`
      const sig = sign('RSA-SHA256',Buffer.from(grant.tamper ? 'invalid' : data),privateKey)
      return Response.json({access_token:'server-access', refresh_token:'server-refresh',
        id_token:grant.userinfo ? undefined : `${data}.${sig.toString('base64url')}`})
    },
  }
}

async function runningServer(t, site, options = {}) {
  const provider = authorizationServer(options.now ?? Date.now)
  const server = (options.createServer ?? createServer)({
    root: site.root,
    loginFetch:provider.fetch,
    socialDir: site.socialDir,
    apiKey: '',
    ...options,
  })
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolve)
  })
  const close = () => new Promise((resolve) => {
    if (!server.listening) return resolve()
    server.close(() => resolve())
  })
  site.closers.add(close)
  const { port } = server.address()
  let sequence = 0

  return {
    port,
    close,
    grants:provider.pending,
    async member(username = `同学${++sequence}`, headers, subject = `id-${username}`) {
      const browser = this.browser()
      const response = await browser.authorize(subject, username, headers)
      assert.equal(response.status, 200, response.text)
      assert.equal(response.json().username, username)
      assert.match(response.headers['set-cookie'][0], /campus_social_login=.*HttpOnly.*SameSite=Strict/)
      if (options.origin) assert.match(response.headers['set-cookie'][0], /; Secure(?:;|$)/)
      return browser
    },
    browser(cookie = null) {
      const state = { cookie }
      const browser = {
        get cookie() { return state.cookie },
        async request(pathname, { method = 'GET', headers = {}, body, rawBody, origin } = {}) {
          const requestHeaders = { ...headers }
          const isWrite = ['POST', 'PUT'].includes(method)
          if (state.cookie) requestHeaders.Cookie = state.cookie
          if (isWrite && origin !== false) {
            requestHeaders.Origin ||= origin || `http://127.0.0.1:${port}`
          }
          let data = rawBody
          if (body !== undefined) {
            data = JSON.stringify(body)
            requestHeaders['Content-Type'] ||= 'application/json; charset=utf-8'
          }
          const response = await new Promise((resolve, reject) => {
            const outgoing = httpRequest({
              hostname: '127.0.0.1',
              port,
              path: pathname,
              method,
              headers: requestHeaders,
            }, (incoming) => {
              const chunks = []
              incoming.on('data', (chunk) => chunks.push(chunk))
              incoming.on('end', () => {
                const buffer = Buffer.concat(chunks)
                resolve({
                  status: incoming.statusCode,
                  headers: incoming.headers,
                  text: buffer.toString('utf8'),
                  buffer,
                  json: () => JSON.parse(buffer.toString('utf8')),
                })
              })
            })
            outgoing.on('error', reject)
            outgoing.end(data)
          })
          const setCookie = response.headers['set-cookie']?.[0]
          if (setCookie) state.cookie = setCookie.split(';', 1)[0]
          return response
        },
        start(headers) {
          return browser.request('/api/social/bingyan/start',{method:'POST',headers})
        },
        check(userCode, headers) {
          return browser.request('/api/social/bingyan/check',{method:'POST',headers,body:{userCode}})
        },
        logout() {
          return browser.request('/api/social/logout',{method:'POST'})
        },
        async authorize(sub, nickname, headers) {
          const start = await browser.start(headers)
          assert.equal(start.status,200,start.text)
          const {userCode} = start.json()
          Object.assign(provider.pending.get(userCode), {error:null,claims:{sub,nickname}})
          return browser.check(userCode,headers)
        },
        post(placeId, content, extra = {}) {
          return browser.request('/api/social/posts', {
            method: 'POST',
            body: { location:at(placeId), content, ...extra },
          })
        },
        feed(query='') {
          return browser.request('/api/social/feed'+query)
        },
        bookmark(id,bookmarked){
          return browser.request(`/api/social/posts/${id}/bookmark`,{method:'PUT',body:{bookmarked}})
        },
        like(id, liked) {
          return browser.request(`/api/social/posts/${id}/like`, {
            method: 'PUT',
            body: { liked },
          })
        },
      }
      return browser
    },
  }
}

test('guests can read shared photos but cannot publish, like or unlike, even with an old anonymous cookie', async t => {
  const server = await runningServer(t, await fixture(t))
  const author = await server.member('银杏')
  const {id,imageUrl} = (await sendPhoto(author,[picture],'操场')).json().post
  const peer = await server.member('梧桐')
  await peer.like(id, true)
  for (const guest of [server.browser(), server.browser('campus_social_session='+'a'.repeat(43)), server.browser('campus_social_login='+'x'.repeat(43))]) {
    const feed = await guest.feed()
    assert.equal(feed.headers['set-cookie'], undefined)
    assert.equal(feed.json().username, null)
    assert.deepEqual(feed.json().mine, [])
    assert.doesNotMatch(feed.text,/银杏|梧桐|password_hash/)
    assert.equal(feed.json().posts[0].liked,false)
    assert.deepEqual((await guest.request(imageUrl)).buffer,picture)
    assert.equal((await guest.post('east9','游客留言',{username:'银杏', authorId:1})).status,401)
    assert.equal((await sendPhoto(guest,[picture])).status,401)
    assert.equal((await guest.like(id,true)).status,401)
    assert.equal((await guest.like(id,false)).status,401)
  }
  assert.equal((await author.feed()).json().mine[0].likes,1)
  assert.deepEqual((await author.feed()).json().posts,[])
})

test('one account owns posts and like state across devices; logout, expiration and account changes revoke writes', async t => {
  let now = INITIAL_TIME
  const server = await runningServer(t, await fixture(t), { now:()=>now })
  const author = await server.member('西区Alice')
  const peer = await server.member('学友')
  const {id} = (await author.post('track','下课啦')).json().post
  assert.equal((await peer.like(id,true)).status,200)
  const second = server.browser()
  for (const path of ['login','register']) {
    assert.equal((await second.request(`/api/social/${path}`,{method:'POST',body:{username:'西区Alice',password:'unused'}})).status,404)
  }
  assert.equal((await second.post('track','无效')).status,401)
  const signedIn = (await second.authorize('id-西区Alice','学友')).json()
  assert.equal(signedIn.username,'学友')
  assert.equal((await author.feed()).json().username,'学友')
  assert.equal(signedIn.mine[0].id,id)
  assert.deepEqual(signedIn.posts,[])
  assert.equal((await second.like(id,true)).status,403)
  const old = server.browser(second.cookie)
  await second.logout()
  const swapped = (await second.authorize('id-学友','学友')).json()
  assert.equal((await old.like(id,true)).status,401)
  assert.equal(swapped.posts[0].liked,true)
  assert.deepEqual(swapped.liked.map(post=>post.id),[id])
  assert.deepEqual(swapped.mine,[])
  assert.equal((await second.like(id,true)).json().post.likes,1)
  const stale = await second.request('/api/social/posts',{method:'POST',headers:{'X-Campus-Viewer':signedIn.viewer},
    body:{location:at('track'),content:'旧账号草稿'}})
  assert.equal(stale.status,401)
  const replay = server.browser(second.cookie)
  const loggedOut = await second.logout()
  assert.match(loggedOut.headers['set-cookie'][0],/Max-Age=0/)
  assert.equal(loggedOut.json().username,null)
  assert.equal((await replay.like(id,false)).status,401)
  assert.equal((await replay.post('track','已退出')).status,401)
  assert.equal((await peer.like(id,false)).json().post.likes,0)
  assert.deepEqual((await peer.feed()).json().liked,[])
  now += 7 * 86400000
  assert.equal((await peer.post('track','已过期')).status,401)
  assert.equal((await author.feed()).json().username,null)
})

test('device authorization requires matching browser, unexpired challenge and verified provider subject', async t => {
  let now = INITIAL_TIME
  const server = await runningServer(t, await fixture(t), { now:()=>now })
  const alice = server.browser()
  const start = await alice.start()
  const {userCode, verificationUri} = start.json()
  assert.equal(new URL(verificationUri).origin,'https://account.hust.online')
  assert.doesNotMatch(start.text,/private-|device_code/)
  const grant = server.grants.get(userCode)
  assert.equal(grant.scope,'openid profile profile:self:read')
  assert.equal((await alice.post('track','pending')).status,401)
  assert.equal((await server.browser().check(userCode)).status,410)
  assert.equal((await alice.check('mismatch')).status,410)
  assert.equal((await alice.check(userCode)).json().retryAfter,5)
  grant.error = 'slow_down'
  await alice.check(userCode)
  assert.equal(grant.count,1)
  now += 5000
  assert.equal((await alice.check(userCode)).json().retryAfter,10)
  now += 10000
  Object.assign(grant,{error:null,claims:{sub:'unchanging-sub',nickname:'华科同学'}})
  const pendingCookie = alice.cookie
  const receipt = await alice.check(userCode)
  assert.equal(receipt.json().username,'华科同学')
  assert.doesNotMatch(receipt.text,/server-access|server-refresh|id_token|unchanging-sub|private-/)
  assert.notEqual(alice.cookie,pendingCookie)
  assert.equal((await server.browser(pendingCookie).check(userCode)).status,410)
  assert.equal((await server.browser(pendingCookie).post('track','replay')).status,401)
  assert.equal((await alice.post('track','已授权')).status,201)
  const other = server.browser()
  const another = (await other.start()).json()
  now += 600000
  assert.equal((await other.check(another.userCode)).status,410)
  assert.equal((await other.post('track','expired')).status,401)
})

test('denial, malformed claims, wrong signatures and expired tokens never sign in', async t => {
  const server = await runningServer(t, await fixture(t), {now:()=>INITIAL_TIME})
  const guest = server.browser()
  for (const [options, status] of [
    [{error:'access_denied'},403], [{error:'expired_token'},410], [{tamper:true},502],
    [{claims:{iss:'https://other.example'}},502], [{claims:{aud:'other'}},502],
    [{claims:{exp:1}},502], [{claims:{sub:''}},502],
  ]) {
    const {userCode} = (await guest.start()).json()
    const grant = server.grants.get(userCode)
    Object.assign(grant,{error:null, tamper:options.tamper,claims:{sub:'id',nickname:'昵称',...options.claims}})
    if (options.error) grant.error = options.error
    assert.equal((await guest.check(userCode)).status,status)
    assert.equal((await guest.check(userCode)).status,410)
    assert.equal((await guest.feed()).json().username,null)
    assert.equal((await guest.post('track','尚未登录')).status,401)
  }
  const {userCode} = (await guest.start()).json()
  Object.assign(server.grants.get(userCode),{error:null,userinfo:true})
  assert.equal((await guest.check(userCode)).json().username,'平台用户')
})

test('upgrading password accounts invalidates old sessions without assigning their posts to matching nicknames', async t => {
  const site = await fixture(t)
  await mkdir(site.socialDir)
  const db = new DatabaseSync(path.join(site.socialDir,'campus-social.sqlite'))
  const token = 'a'.repeat(43)
  db.exec(`CREATE TABLE social_accounts (id INTEGER PRIMARY KEY,username_key TEXT NOT NULL UNIQUE,username TEXT NOT NULL,
      salt BLOB NOT NULL,password_hash BLOB NOT NULL,created_at TEXT NOT NULL);
    INSERT INTO social_accounts VALUES(1,'local','Local',x'00',x'00','2026-12-12');
    CREATE TABLE social_logins (token_hash TEXT PRIMARY KEY,account_id INTEGER REFERENCES social_accounts(id),expires_at_ms INTEGER);
    CREATE TABLE social_posts (id TEXT PRIMARY KEY,author_id INTEGER REFERENCES social_accounts(id),place_id TEXT,content TEXT,
      created_at_ms INTEGER,created_at TEXT,likes INTEGER DEFAULT 0);
    INSERT INTO social_posts VALUES('before',1,'track','旧留言',${INITIAL_TIME},'2026-12-12T12:00:00.000Z',0)`)
  db.prepare('INSERT INTO social_logins VALUES(?,1,?)').run(createHash('sha256').update(token).digest('hex'),INITIAL_TIME+50000)
  db.close()
  const server = await runningServer(t,site,{now:()=>INITIAL_TIME})
  assert.equal((await server.browser(`campus_social_login=${token}`).post('track','旧会话')).status,401)
  const member = await server.member('Local')
  const feed = (await member.feed('?nearby=1')).json()
  assert.deepEqual(feed.mine,[])
  assert.equal(feed.nearby[0].content,'旧留言')
})

test('schedule consent is session-specific, cannot change accounts and never uses the host schedule',async t=>{
  const site = await fixture(t)
  let now = INITIAL_TIME
  const server = await runningServer(t,site,{community:true,now:()=>now,apiKey:'private-host-only',fetchImpl:async(url,options)=>{
    assert.equal(options.headers.Authorization,'Bearer server-access')
    if (url.endsWith('/me')) return Response.json({nickname:'同名'})
    if (url.endsWith('/terms')) return Response.json({terms:[{name:'本学期',start_date:'2026-12-01',end_date:'2026-12-31',current:true}]})
    return Response.json({days:[{date:'2026-12-12',in_term:true,lessons:[{course:'光学',start_time:'08:00',end_time:'09:00',location:'东九楼'}],events:[]}]})
  }})
  const alice = await server.member('同名',undefined,'subject-a')
  const headers = {'X-Campus-Viewer':(await alice.feed()).json().viewer}
  const terms = '/api/social/schedule/terms'
  const req = {method:'POST',headers}
  assert.equal((await alice.request(terms,req)).status,403)
  async function consent(user,sub,extra) {
    const {userCode} = (await user.request('/api/social/bingyan/schedule',{method:'POST',headers:extra})).json()
    const grant = server.grants.get(userCode)
    assert.match(grant.scope,/schedule:self:read/)
    Object.assign(grant,{error:null,claims:{sub,nickname:'同名'}})
    return user.check(userCode,extra)
  }
  assert.equal((await consent(alice,'subject-b',headers)).status,403)
  assert.equal((await alice.request(terms,req)).status,403)
  const consented = await consent(alice,'subject-a',headers)
  assert.equal(consented.json().scheduleAccess,true)
  assert.doesNotMatch(consented.text,/server-access|server-refresh/)
  assert.equal((await alice.request(terms,req)).json().terms[0].name,'本学期')
  assert.equal((await alice.request('/api/social/schedule/schedule?from=2026-12-12&to=2026-12-12',req)).json().days[0].lessons[0].course,'光学')
  const second = await server.member('同名',undefined,'subject-a')
  assert.equal((await second.request(terms,req)).status,401)
  assert.equal((await second.request(terms,{method:'POST',headers:{'X-Campus-Viewer':(await second.feed()).json().viewer}})).status,403)
  const fresh = server.browser()
  const signedIn = await consent(fresh,'subject-c')
  assert.equal(signedIn.json().scheduleAccess,true)
  const copy = server.browser(fresh.cookie)
  await fresh.logout()
  assert.equal((await copy.request(terms,{method:'POST',headers:{'X-Campus-Viewer':signedIn.json().viewer}})).status,401)
  now += 3600000
  assert.equal((await alice.request(terms,req)).status,403)
  assert.equal((await alice.feed()).json().username,'同名')
})

test('saved timetable, activity and preferences follow the account without replaying an upstream grant',async t=>{
  const site=await fixture(t)
  let now=INITIAL_TIME, reads=0
  const date='2026-12-12', end='2026-12-13'
  const lesson={course:'测试光学',start_time:'08:00',end_time:'09:20',location:'东九楼'}
  const first={date,in_term:true,lessons:[lesson],events:[{name:'班会',start_time:'15:00',end_time:'16:00'}]}
  const last={date:end,in_term:false,lessons:[],events:[]}
  const valid=[first,last]
  let days=valid, onRead
  const options={community:true,now:()=>now,fetchImpl:async url=>{
    reads++
    if (url.endsWith('/me')) return Response.json({nickname:'同名'})
    onRead?.()
    return Response.json({days:await days})
  }}
  let server=await runningServer(t,site,options)
  const user=server.browser()
  async function grant(browser,headers) {
    const {userCode}=(await browser.request('/api/social/bingyan/schedule',{method:'POST',headers})).json()
    Object.assign(server.grants.get(userCode),{error:null,claims:{sub:'stable-a',nickname:'同名'}})
    return {'X-Campus-Viewer':(await browser.check(userCode,headers)).json().viewer}
  }
  const headers=await grant(user)
  const path='/api/social/schedule/'
  const sync=`schedule?from=${date}&to=${end}`
  const post=(u,headers,route,body)=>u.request('/api/social/'+route,{method:'POST',headers,body})
  const schedule=(u,h,op='saved')=>post(u,h,'schedule/'+op)
  const settings=(name,value)=>post(user,headers,'preferences',{name,value})
  assert.equal((await schedule(user,headers)).json().schedule,null)
  assert.equal((await user.request(path+'saved',{method:'POST'})).status,401)
  assert.equal((await user.request(path+'saved',{method:'POST',headers,origin:false})).status,403)
  assert.equal((await schedule(user,headers,sync)).status,200)
  const snapshot={from:date,to:end,days:valid,nickname:'同名',savedAt:now}
  const restored=await schedule(server.browser(user.cookie),headers)
  assert.equal(restored.headers['cache-control'],'no-store')
  assert.deepEqual(restored.json().schedule,snapshot)
  assert.doesNotMatch(restored.text,/server-access|server-refresh/)
  assert.doesNotMatch((await user.feed()).text,/测试光学|班会/)
  for (days of [[first],[first,first],[last,{...first,date:'2026-12-14'}],
    [last,{...first,lessons:[{...lesson,end_time:'07:30'}]}],[last,{...first,events:null}]]) {
    assert.equal((await schedule(user,headers,sync)).status,502)
    assert.deepEqual((await schedule(user,headers)).json().schedule,snapshot)
  }
  days=valid
  assert.equal((await settings('courses',false)).status,200)
  assert.equal((await settings('posts',false)).status,200)
  assert.equal((await settings('location',true)).status,400)
  assert.equal((await settings('posts','false')).status,400)
  const plan={date,title:'晚自习',start:'19:00',end:'20:00',locationRaw:'东九楼'}
  assert.equal((await post(user,headers,'events',plan)).status,200)
  const stopAt=reads
  now+=3600000
  assert.equal((await schedule(user,headers,sync)).status,403)
  assert.deepEqual((await schedule(user,headers)).json().schedule,snapshot)
  await server.close()
  server=await runningServer(t,site,options)
  const reopened=server.browser(user.cookie)
  assert.deepEqual((await schedule(reopened,headers)).json().schedule,snapshot)
  assert.deepEqual((await reopened.feed()).json().preferences,{courses:false,posts:false})
  await reopened.logout()
  assert.equal((await schedule(server.browser(user.cookie),headers)).status,401)
  const peer=await server.member('同名',undefined,'stable-b')
  const peerFeed=(await peer.feed()).json()
  const peerHeaders={'X-Campus-Viewer':peerFeed.viewer}
  assert.deepEqual(peerFeed.preferences,{})
  assert.equal((await schedule(peer,peerHeaders)).json().schedule,null)
  assert.equal((await schedule(peer,headers,'clear')).status,401)
  now+=30*86400000
  const back=await server.member('新昵称',undefined,'stable-a')
  const backFeed=(await back.feed()).json()
  const h={'X-Campus-Viewer':backFeed.viewer}
  assert.equal(backFeed.scheduleAccess,false)
  assert.deepEqual(backFeed.preferences,{courses:false,posts:false})
  assert.deepEqual((await schedule(back,h)).json().schedule,{...snapshot,nickname:'新昵称'})
  assert.equal(reads,stopAt)
  assert.equal((await schedule(back,h,'clear')).status,200)
  assert.equal((await schedule(back,h)).json().schedule,null)
  assert.equal((await back.request('/api/social/events',{headers:h})).json().events[0].title,plan.title)
  assert.deepEqual((await back.feed()).json().preferences,backFeed.preferences)

  // An in-flight response must not restore a snapshot after another device cleared it.
  const signed=await grant(back,h)
  const pending=Promise.withResolvers(), started=Promise.withResolvers()
  onRead=started.resolve
  days=pending.promise
  const late=schedule(back,signed,sync)
  assert.equal(await Promise.race([started.promise,late.then(result=>result.status)]),undefined)
  assert.equal((await schedule(back,h,'clear')).status,200)
  pending.resolve(valid)
  assert.equal((await late).status,409)
  assert.equal((await schedule(back,h)).json().schedule,null)
})

test('manual events are private, editable across sessions and independent of synced lessons',async t=>{
  const site = await fixture(t)
  const server = await runningServer(t,site)
  const alice = await server.member('A')
  const bob = await server.member('B')
  const base = '/api/social/events'
  const event = {date:'2028-02-29',title:'夜跑',start:'18:00',end:'18:45',locationRaw:'东操场'}
  const write = async(user,body,path=base) => user.request(path,{method:'POST',headers:{'X-Campus-Viewer':(await user.feed()).json().viewer},body})
  assert.equal((await server.browser().request(base)).status,401)
  assert.equal((await alice.request(base)).status,401)
  for(const bad of [{date:'2026-02-29'},{title:'  '},{end:'18:00'},{start:'20:00'},{end:'24:00'}]){
    assert.equal((await write(alice,{...event,...bad})).status,400)
  }
  const created = (await write(alice,event)).json().events[0]
  assert.deepEqual(created,{...event,id:created.id})
  const read = async user => (await user.request(base,{headers:{'X-Campus-Viewer':(await user.feed()).json().viewer}})).json().events
  assert.deepEqual(await read(bob),[])
  assert.equal((await write(bob,created)).status,404)
  assert.equal((await write(bob,created,`${base}/remove`)).status,404)
  assert.equal((await write(alice,{...created,placeId:'pin:34567:0:1'})).status,400)
  const edited = {...created,title:'自习',placeId:'pin:-3882:98:1420',locationRaw:'东九教学楼',date:'2026-12-13'}
  assert.deepEqual((await write(alice,edited)).json().events,[edited])
  await alice.logout()
  const again = server.browser()
  await again.authorize('id-A','改名')
  assert.deepEqual(await read(again),[edited])
  assert.deepEqual((await write(again,edited,`${base}/remove`)).json().events,[])
})

test('upgrade separates anonymous history from new accounts and invalidates existing guest tokens', async t => {
  const site = await fixture(t)
  await mkdir(site.socialDir)
  const db = new DatabaseSync(path.join(site.socialDir,'campus-social.sqlite'))
  db.exec(`CREATE TABLE social_sessions (id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
    INSERT INTO social_sessions VALUES(1,'old-token-hash','2026-12-12');
    CREATE TABLE social_posts (id TEXT PRIMARY KEY, author_id INTEGER NOT NULL REFERENCES social_sessions(id),
      place_id TEXT NOT NULL, content TEXT NOT NULL, created_at_ms INTEGER NOT NULL, created_at TEXT NOT NULL,
      likes INTEGER NOT NULL DEFAULT 0 CHECK (likes >= 0));
    INSERT INTO social_posts VALUES('old',1,'track','原有留言',${INITIAL_TIME},'2026-12-12T12:00:00.000Z',0)`)
  db.close()
  const server = await runningServer(t,site,{ now:()=>INITIAL_TIME })
  const member = await server.member('新账号')
  const feed = (await member.feed('?nearby=1')).json()
  assert.deepEqual(feed.mine,[])
  assert.equal(feed.nearby[0].content,'原有留言')
  assert.equal((await member.post('track','新留言')).status,201)
  assert.equal((await member.feed()).json().mine[0].content,'新留言')
})

test('the server snaps to a nearby wall, otherwise shares only a fixed grid point with its virtual label',async t=>{
  const site=await fixture(t)
  const server=await runningServer(t,site)
  const publish=async(x,z,virtual)=> {
    const res=await (await server.member()).request('/api/social/posts',{method:'POST',body:{location:{x,z,virtual},content:'附近有花'}})
    assert.equal(res.status,201)
    return res.json().post
  }
  assert.equal((await publish(25,5,false)).placeId,'east9')
  assert.equal((await publish(65,10,false)).placeId,'east9')
  const open=await publish(70.72,-9.82,true)
  assert.equal(open.placeId,'point:70:-10')
  assert.equal(open.virtual,true)
  const peer=await server.member()
  const feed=await peer.feed('?nearby=1')
  assert.doesNotMatch(feed.text,/70\\.72|9\\.82/)
  assert.deepEqual(feed.json().nearby.find(p=>p.id===open.id),{...open,own:false})
  const liked=(await peer.like(open.id,true)).json().post
  assert.equal(liked.placeId,open.placeId)
  assert.equal(liked.virtual,true)
})

test('164 m browser fixes publish a nearby area without snapping to a building, including photo posts',async t=>{
  let now=INITIAL_TIME
  const server=await runningServer(t,await fixture(t),{now:()=>now})
  const member=await server.member()
  const fix={x:14,z:12,virtual:false,radius:164}
  const post=location=>member.request('/api/social/posts',{method:'POST',body:{content:'下雨好烦',location}})
  const first=await post(fix)
  assert.equal(first.status,201)
  assert.equal(first.json().post.placeId,'point:0:0')
  assert.equal(first.json().post.category,'general')
  now+=2000
  const photo=await sendPhoto(member,[picture],'路上','east9',{...fix,x:64,radius:200})
  assert.equal(photo.status,201)
  assert.equal(photo.json().post.placeId,'point:50:0')
  assert.deepEqual((await member.request(photo.json().post.imageUrl)).buffer,picture)
  now+=2000
  for (const invalid of [{radius:201},{radius:40},{radius:'164'},{radius:null},{virtual:true},
    {x:800},{x:970},{x:-450,z:200},{x:-550,z:210},{x:776,radius:150}]) {
    assert.equal((await post({...fix,...invalid})).status,400)
  }
  const precise=await post({x:14,z:12,virtual:false})
  assert.equal(precise.json().post.placeId,'east9')
})

test('release packages reject virtual JSON and photo posts and isolate default storage', async t => {
  const directory = await mkdtemp(path.join(fileURLToPath(new URL('.', import.meta.url)), '.campus-release-'))
  t.after(() => rm(directory, { recursive: true, force: true }))
  await Promise.all(['serve.mjs', 'social.mjs', 'moderation.mjs', 'bingyan-login.mjs', 'personal-event.ts', 'post-location.ts'].map(file =>
    copyFile(new URL(`../server/${file}`, import.meta.url), path.join(directory, file))))
  await writeFile(path.join(directory, 'package.json'), JSON.stringify({ type: 'module', campusRelease: true }))
  const release = await import(pathToFileURL(path.join(directory, 'serve.mjs')))
  const { defaultSocialDirectory: releaseDirectory } = await import(pathToFileURL(path.join(directory, 'social.mjs')))

  const environment = { LOCALAPPDATA: 'local-data', APPDATA: 'roaming-data', XDG_DATA_HOME: 'xdg-data' }
  assert.notEqual(releaseDirectory(environment), defaultSocialDirectory(environment))
  const configured = { ...environment, CAMPUS_SOCIAL_DIR: ' configured-social ' }
  assert.equal(releaseDirectory(configured), path.resolve('configured-social'))
  assert.equal(defaultSocialDirectory(configured), path.resolve('configured-social'))

  let now = INITIAL_TIME
  const server = await runningServer(t, await fixture(t), { createServer: release.createServer, now: () => now })
  const member = await server.member('正式用户')
  const virtualFix = { x: 70.72, z: -9.82, virtual: true }
  const virtual = await member.request('/api/social/posts', {
    method: 'POST', body: { location: virtualFix, content: '虚拟定位' },
  })
  assert.equal(virtual.status, 403)
  assert.equal(virtual.json().error.code, 'virtual_location_forbidden')
  const virtualPhoto = await sendPhoto(member, [picture], '虚拟定位', 'east9', virtualFix)
  assert.equal(virtualPhoto.status, 403)
  assert.equal(virtualPhoto.json().error.code, 'virtual_location_forbidden')
  assert.deepEqual((await member.feed()).json().mine, [])

  const real = await member.post('east9', '真实位置')
  assert.equal(real.status, 201)
  assert.equal(real.json().post.virtual, false)
  now += 2000
  const realPhoto = await sendPhoto(member, [picture], '真实照片')
  assert.equal(realPhoto.status, 201)
  assert.equal(realPhoto.json().post.virtual, false)
})

test('two browsers share posts while ignoring identity and counter spoofing', async (t) => {
  const site = await fixture(t)
  const server = await runningServer(t, site, { now: () => INITIAL_TIME })
  const alice = await server.member('Alice')
  const bob = await server.member('Bob')

  const created = await alice.post('east9', '东九的银杏很好看', {
    id: 'client-selected-id',
    authorId: 'bob',
    likes: 99999,
    liked: true,
    createdAt: '2000-01-01T00:00:00.000Z',
  })
  assert.equal(created.status, 201)
  const alicePost = created.json().post
  assert.equal(alicePost.placeId, 'east9')
  assert.equal(alicePost.content, '东九的银杏很好看')
  assert.equal(alicePost.likes, 0)
  assert.equal(alicePost.liked, false)
  assert.notEqual(alicePost.id, 'client-selected-id')
  assert.equal(alicePost.createdAt, '2026-12-12T12:00:00.000Z')
  assert.equal(alicePost.category, 'general')
  assert.doesNotMatch(created.text, /authorId|token_hash|author_id/)
  assert.equal(created.headers['set-cookie'], undefined)

  const bobFeed = await bob.feed('?nearby=1')
  assert.deepEqual(bobFeed.json().posts,[])
  assert.deepEqual(bobFeed.json().nearby.map((post) => post.id), [alicePost.id])
  assert.deepEqual(bobFeed.json().mine, [])
  const aliceFeed = await alice.feed()
  assert.deepEqual(aliceFeed.json().posts, [])
  assert.deepEqual(aliceFeed.json().mine.map((post) => post.id), [alicePost.id])

  const second = await bob.post('canteen', '食堂新开了一个窗口', { author: 'alice', likes: 100 })
  assert.equal(second.status, 201)
  const bobPost = second.json().post
  assert.equal(bobPost.likes, 0)
  assert.ok(alice.cookie && bob.cookie && alice.cookie !== bob.cookie)

  const aliceNext = (await alice.feed()).json()
  assert.deepEqual(aliceNext.posts, [])
  assert.deepEqual(aliceNext.dining.map(post => post.id), [bobPost.id])
  assert.deepEqual(aliceNext.mine.map((post) => post.id), [alicePost.id])
  const bobNext = (await bob.feed('?nearby=1')).json()
  assert.deepEqual(bobNext.nearby.map((post) => post.id), [alicePost.id])
  assert.deepEqual(bobNext.mine.map((post) => post.id), [bobPost.id])
})

const picture = jpeg.encode({ width: 2, height: 2, data: Buffer.alloc(16, 120) }).data

async function sendPhoto(browser, files, content = '', placeId = 'east9', location = at(placeId)) {
  const form = new FormData()
  form.set('location', JSON.stringify(location))
  form.set('content', content)
  for (const file of files) form.append('image', new Blob([file], { type: 'image/jpeg' }), 'private.jpg')
  const encoded = new Response(form)
  return browser.request('/api/social/posts', {
    method: 'POST', headers: { 'Content-Type': encoded.headers.get('content-type') },
    rawBody: Buffer.from(await encoded.arrayBuffer()),
  })
}

test('meal shares are classified by venue and text, isolated from general recommendations and never shown to their author', async t => {
  const site = await fixture(t, ['canteen','restaurant','east9'])
  let now = INITIAL_TIME
  const server = await runningServer(t, site, {now: () => now})
  const alice = await server.member('Alice')
  const bob = await server.member('Bob')
  const lost = (await alice.post('canteen', '午饭时捡到校园卡，请到服务台领取', {
    category:'dining',diningPlaceId:'restaurant',
  })).json().post
  assert.equal(lost.category, 'general')
  now += 2000
  const review = (await alice.post('east9','下课去韵苑餐厅，二楼烧鹅饭很好吃！', {category:'general'})).json().post
  assert.equal(review.placeId,'east9')
  assert.equal(review.diningPlaceId,'canteen')
  now += 2000
  const outside = (await sendPhoto(alice,[picture],'','restaurant')).json().post
  assert.equal(outside.category,'dining')
  assert.equal(outside.diningPlaceId,'restaurant')
  assert.deepEqual((await alice.feed()).json().dining,[])
  const feed = (await bob.feed('?nearby=1')).json()
  assert.deepEqual(feed.nearby.map(p => p.id),[lost.id])
  assert.deepEqual(feed.dining.map(p => p.id),[outside.id,review.id])
  assert.deepEqual((await bob.request(feed.dining[0].imageUrl)).buffer,picture)
  const liked = (await bob.like(review.id,true)).json().post
  assert.equal(liked.category,'dining')
  assert.equal(liked.diningPlaceId,'canteen')
  assert.equal((await bob.feed()).json().dining[0].id,review.id)
  assert.equal((await alice.feed()).json().mine.find(p => p.id === review.id).likes,1)
  now += 9 * 86400000
  assert.deepEqual((await bob.feed()).json().dining.map(p=>p.id),[review.id,outside.id])
  assert.deepEqual((await server.browser().request(outside.imageUrl)).buffer,picture)
})

test('pre-upgrade food posts keep their original author, photo and likes when reclassified', async t => {
  const site = await fixture(t)
  let server = await runningServer(t, site, {now:() => INITIAL_TIME})
  const author = await server.member(), viewer = await server.member()
  const { id, imageUrl } = (await sendPhoto(author,[picture],'推荐韵苑食堂的热干面')).json().post
  await viewer.like(id,true)
  await server.close()
  const db = new DatabaseSync(path.join(site.socialDir,'campus-social.sqlite'))
  db.exec(`DROP INDEX social_venue; ALTER TABLE social_posts DROP COLUMN dining_place_id;
    ALTER TABLE social_posts DROP COLUMN virtual; ALTER TABLE social_posts DROP COLUMN sentiment;
    ALTER TABLE social_images ADD COLUMN expires_at_ms INTEGER NOT NULL DEFAULT 0;
    CREATE INDEX social_images_expiry ON social_images(expires_at_ms)`)
  db.close()
  server = await runningServer(t, site, {now:() => INITIAL_TIME+1000})
  const upgraded = server.browser(viewer.cookie)
  const feed = (await upgraded.feed()).json()
  assert.equal(feed.dining[0].id,id)
  assert.equal(feed.dining[0].liked,true)
  assert.equal(feed.dining[0].diningPlaceId,'canteen')
  assert.deepEqual((await upgraded.request(imageUrl)).buffer,picture)
  assert.deepEqual((await server.browser(author.cookie).feed()).json().dining,[])
})

test('one photo survives restart, can be viewed and liked by another user and expires with the post', async t => {
  let now = INITIAL_TIME
  const site = await fixture(t)
  let server = await runningServer(t, site, { now: () => now })
  const alice = await server.member('Alice')
  const created = await sendPhoto(alice, [picture])
  assert.equal(created.status, 201)
  const { id, imageUrl, content } = created.json().post
  assert.equal(content, '')
  assert.equal(imageUrl, `/api/social/posts/${id}/image`)
  assert.equal((await alice.feed()).json().mine[0].imageUrl, imageUrl)
  await server.close()
  server = await runningServer(t, site, { now: () => now })
  const bob = await server.member('Bob')
  const recommended = await bob.feed('?nearby=1')
  assert.equal(recommended.json().nearby[0].imageUrl, imageUrl)
  assert.doesNotMatch(recommended.text, /private.jpg|base64/)
  const image = await bob.request(imageUrl)
  assert.equal(image.headers['content-type'], 'image/jpeg')
  assert.deepEqual(image.buffer, picture)
  assert.equal((await bob.request(imageUrl, {method:'HEAD'})).buffer.length, 0)
  assert.equal((await bob.like(id, true)).json().post.imageUrl, imageUrl)
  now += 7*86400000-1
  assert.equal((await bob.request(imageUrl)).status,200)
  now++
  assert.equal((await bob.request(imageUrl)).status, 404)
  assert.deepEqual((await bob.feed()).json().posts, [])
})

test('duplicate, oversized or invalid uploads cannot publish a partial post', async t => {
  const server = await runningServer(t, await fixture(t))
  const user = await server.member()
  for (const files of [[], [picture, picture], [Buffer.concat([picture, picture])],
    [Buffer.from('ffd800ffd9', 'hex')], [Buffer.from('<svg/>')]]) {
    assert.equal((await sendPhoto(user, files, '不要只发文字')).status, 400)
  }
  assert.equal((await sendPhoto(user, [Buffer.alloc(1024 * 1024 + 1)])).status, 413)
  assert.equal((await user.post('east9', 'bad', {images:['https://example.com/']})).status, 400)
  assert.deepEqual((await user.feed()).json().mine, [])
  const uploaded = await sendPhoto(user, [picture], '早上\n见')
  assert.equal(uploaded.status, 201)
  assert.equal(uploaded.json().post.content, '早上\n见')
})

test('three most liked posts today plus up to three distinct local draws, with Beijing rollover', async (t) => {
  const site = await fixture(t, ['place-a', 'place-b', 'place-c', 'place-d', 'place-e'])
  let now = INITIAL_TIME
  const server = await runningServer(t, site, { now: () => now })
  const users = []
  for (let i = 0; i < 5; i++) users.push(await server.member())
  const [alice, bob, carol, dan, viewer] = users

  const a = (await alice.post('place-a', 'A1')).json().post
  now += 2000
  const b = (await bob.post('place-b', 'B1')).json().post
  now += 2000
  const c = (await carol.post('place-c', 'C1')).json().post
  now += 2000
  const duplicateAuthor = (await alice.post('place-d', 'A2')).json().post
  now += 2000
  const duplicatePlace = (await dan.post('place-a', 'D1')).json().post
  now += 2000
  const d = (await dan.post('place-e', 'D2')).json().post

  assert.equal((await bob.like(a.id, true)).status, 200)
  assert.equal((await carol.like(a.id, true)).status, 200)
  assert.equal((await bob.like(c.id, true)).status, 200)

  assert.equal((await dan.like(c.id,true)).status,200)
  assert.equal((await viewer.like(a.id,true)).status,200)
  assert.equal((await bob.like(duplicatePlace.id,true)).status,200)
  assert.equal((await alice.like(d.id,true)).status,200)
  const {posts,nearby} = (await viewer.feed('?nearby=1')).json()
  assert.deepEqual(posts.map(p=>p.id),[a.id,c.id,d.id])
  const sites=new Map(Object.entries(anchors).map(([id,x])=>[id,{anchor:[x,50,0]}]))
  const pick=createFeedPicker(()=>.45)
  const unlocated=pick(posts,nearby,sites,null)
  assert.deepEqual(unlocated.map(p=>p.id),[a.id,c.id,d.id,duplicatePlace.id,duplicateAuthor.id,b.id])
  assert.deepEqual(unlocated.map(p=>p.recommendation),['popular','popular','popular','recent','recent','recent'])
  const east=pick(posts,nearby,sites,[405,0,0])
  assert.deepEqual(east.map(p=>p.id),[a.id,c.id,d.id,duplicatePlace.id,b.id,duplicateAuthor.id])
  assert.deepEqual(east.slice(3).map(p=>p.distance),[5,95,295])
  const coarse=pick(posts,nearby,sites,[405,0,0],true)
  assert.deepEqual(coarse.map(p=>p.id),east.map(p=>p.id))
  assert.ok(coarse.every(p=>p.distance===undefined))
  assert.deepEqual((await viewer.feed()).json().nearby,[])
  now = Date.parse('2026-12-12T16:00:00Z')
  assert.deepEqual((await viewer.feed()).json().posts,[])
  const rollover=(await viewer.feed('?nearby=1')).json()
  assert.deepEqual(pick(rollover.posts,rollover.nearby,sites,null).map(p=>p.id),[d.id,duplicatePlace.id,duplicateAuthor.id])
  await viewer.like(b.id,true)
  assert.deepEqual((await viewer.feed()).json().posts.map(p=>p.id),[b.id])
  now += 7*86400000
  assert.deepEqual((await viewer.feed('?nearby=1')).json().nearby,[])
  const history=(await (await server.member('同学1')).feed()).json().mine
  assert.deepEqual(history.map(p=>p.id),[duplicateAuthor.id,a.id])
  assert.ok(history.every(p=>p.archived))
})

test('recent messages from a busy building remain browsable for seven days without GPS', async t=>{
  let now=INITIAL_TIME
  const server=await runningServer(t,await fixture(t),{now:()=>now})
  const a=await server.member('Sender'), b=await server.member('Reader')
  const ids=[]
  for (let i=0;i<6;i++) {
    ids.unshift((await a.post('east9',`东九自习 ${i}`)).json().post.id)
    now+=2000
  }
  await b.post('east9','我自己的留言')
  now=INITIAL_TIME+86400000
  const browse=async reader=> (await reader.feed('?nearby=1')).json().nearby.map(post=>post.id)
  assert.deepEqual(await browse(b),ids)
  now=INITIAL_TIME+7*86400000
  // The original session also expires after seven days. Keep the author
  // filter in force by signing back in before testing the post boundary.
  assert.deepEqual(await browse(await server.member('Reader')),ids.slice(0,-1))
})

test('private post, like and bookmark history survive a year and a restart without extending the public feed',async t=>{
  let now=INITIAL_TIME
  const site=await fixture(t)
  let server=await runningServer(t,site,{now:()=>now})
  const sender=await server.member('Sender'), reader=await server.member('Reader')
  const {id,imageUrl}=(await sendPhoto(sender,[picture],'看晚霞')).json().post
  assert.equal((await server.browser().bookmark(id,true)).status,401)
  assert.equal((await reader.bookmark(id,'yes')).status,400)
  assert.equal((await reader.bookmark(id,true)).json().post.bookmarked,true)
  assert.equal((await reader.bookmark(id,true)).json().post.likes,0)
  assert.deepEqual((await sender.feed()).json().bookmarks,[])
  assert.deepEqual((await reader.feed()).json().liked,[])
  await reader.like(id,true)
  await server.close()
  now+=365*86400000
  server=await runningServer(t,site,{now:()=>now})
  const returning=await server.member('Reader'), other=await server.member('Other')
  await sendPhoto(other,[picture],'新图片')
  const {bookmarks,liked,posts,nearby}=(await returning.feed('?nearby=1')).json()
  assert.deepEqual(bookmarks.map(p=>p.content),['看晚霞'])
  assert.equal(bookmarks[0].archived,true)
  assert.deepEqual(liked.map(p=>[p.id,p.liked,p.archived]),[[id,true,true]])
  const author=await server.member('改名后',undefined,'id-Sender')
  const history=(await author.feed()).json()
  assert.deepEqual(history.mine.map(p=>[p.id,p.own,p.likes,p.archived]),[[id,true,1,true]])
  assert.deepEqual(history.bookmarks,[])
  assert.deepEqual((await author.request(imageUrl)).buffer,picture)
  assert.deepEqual((await other.feed()).json().liked,[])
  assert.deepEqual((await other.feed()).json().bookmarks,[])
  assert.ok(![...posts,...nearby].some(p=>p.id===id))
  assert.equal((await other.request(imageUrl)).status,404)
  assert.equal((await other.bookmark(id,true)).status,404)
  assert.equal((await other.like(id,true)).status,404)
  assert.deepEqual((await returning.request(imageUrl)).buffer,picture)
  assert.equal((await returning.bookmark(id,false)).json().post.bookmarked,false)
  assert.deepEqual((await returning.feed()).json().bookmarks,[])
  assert.deepEqual((await returning.request(imageUrl)).buffer,picture)
  assert.equal((await returning.like(id,false)).json().post.likes,0)
  assert.deepEqual((await returning.feed()).json().liked,[])
  assert.equal((await returning.request(imageUrl)).status,404)
  assert.equal((await returning.like(id,true)).status,404)
  assert.deepEqual((await author.request(imageUrl)).buffer,picture)
  assert.equal((await author.feed()).json().mine[0].likes,0)
})

test('venue reviews retain positive and negative comments, match explicit destinations and outlive the feed',async t=>{
  let now=INITIAL_TIME
  const site=await fixture(t,['east9','canteen','restaurant'])
  const server=await runningServer(t,site,{now:()=>now})
  const author=await server.member(), guest=server.browser()
  for (const [location,text,rating] of [['east9','韵苑食堂的米粉很实惠，推荐','positive'],['canteen','看着不错，但是太咸了，不推荐','negative'],['canteen','韵苑食堂，难吃，避雷','negative'],['canteen','校外餐厅真不错','positive']]) {
    assert.equal((await author.post(location,text,{sentiment:'positive'})).json().post.sentiment,rating)
    now+=2000
  }
  now+=30*86400000
  const directory=(await guest.feed('?venue=canteen')).json()
  assert.deepEqual(directory.reviewCounts,{canteen:{positive:1,negative:2},restaurant:{positive:1,negative:0}})
  assert.deepEqual(directory.reviews.map(p=>p.sentiment),['negative','negative','positive'])
  assert.ok(directory.dining.every(p=>p.sentiment==='positive'))
  assert.deepEqual((await guest.feed('?venue=restaurant')).json().reviews.map(p=>p.content),['校外餐厅真不错'])
  assert.deepEqual((await guest.feed('?venue=east9')).json().reviews,[])
})

test('migrated posts share the like, image, bookmark and venue APIs and never reset on restart',async t=>{
  const site=await fixture(t)
  let server=await runningServer(t,site,{now:()=>INITIAL_TIME})
  await server.member('同名',undefined,'reader-a')
  await server.close()
  const database=path.join(site.socialDir,'campus-social.sqlite')
  const old=new DatabaseSync(database)
  old.exec(`CREATE TABLE guide_likes(guide_id TEXT,user_id INTEGER,created_at TEXT);
    INSERT INTO guide_likes SELECT 'guide-campus',id,'2026-12-12T10:00:00.000Z' FROM social_accounts WHERE username='同名'`)
  old.close()
  const id='guide-campus',dish='guide-meal'
  await writeFile(path.join(site.root,'post-seeds.json'),JSON.stringify([
    {id,placeId:'east9',title:'银杏',content:'落叶了',date:'2026-12-10',credit:'摄影同学'},
    {id:dish,placeId:'canteen',title:'热干面',content:'好吃',credit:'投稿',meals:['早餐'],date:'2024-12-12'},
    {id:'guide-blocked',placeId:'track',title:'今晚找人围殴同学',content:'操场',credit:'投稿'},
  ]))
  server=await runningServer(t,site,{now:()=>INITIAL_TIME})
  const guest=server.browser(),a=await server.member('同名',undefined,'reader-a'),b=await server.member('同名',undefined,'reader-b')
  assert.equal((await guest.like(id,true)).status,401)
  assert.equal((await a.like('guide-unknown',true)).status,404)
  assert.deepEqual((await a.feed()).json().liked.map(p=>p.id),[id])
  assert.equal((await a.like(id,true)).json().post.likes,1)
  assert.equal((await a.bookmark(id,true)).json().post.bookmarked,true)
  assert.equal((await a.like(dish,true)).json().post.likes,1)
  assert.equal((await b.like(id,true)).json().post.likes,2)
  const publicFeed=(await guest.feed('?nearby=1&venue=canteen')).json()
  assert.deepEqual(publicFeed.managed,[])
  assert.deepEqual(publicFeed.posts.map(p=>[p.id,p.likes]),[[id,2]])
  assert.deepEqual(publicFeed.nearby.map(p=>[p.id,p.credit]),[[id,'摄影同学']])
  assert.deepEqual(publicFeed.dining.map(p=>p.id),[dish])
  assert.ok([...publicFeed.nearby,...publicFeed.dining].every(p=>!p.managed && !p.liked && !p.archived && !p.bookmarked && !p.own && !p.source))
  assert.deepEqual(publicFeed.reviews.map(p=>[p.id,p.likes,p.meals]),[[dish,1,['早餐']]])
  assert.deepEqual(publicFeed.reviewCounts,{canteen:{positive:1,negative:0}})
  for (const list of ['mine','liked']) assert.deepEqual(publicFeed[list],[])
  await server.close()
  const db=new DatabaseSync(database)
  db.exec(`UPDATE social_posts SET title='新标题' WHERE id='guide-campus'; DELETE FROM social_posts WHERE id='guide-meal'`)
  db.close()
  server=await runningServer(t,site,{now:()=>INITIAL_TIME+10*86400000})
  const back=await server.member('另一个昵称',undefined,'reader-a')
  const history=(await back.feed('?nearby=1&venue=canteen')).json()
  for (const list of ['managed','nearby','dining','reviews']) assert.deepEqual(history[list],[])
  assert.deepEqual(history.bookmarks.map(p=>[p.id,p.title,p.likes,p.archived]),[[id,'新标题',2,true]])
  assert.equal((await back.like(id,false)).json().post.likes,1)
  assert.deepEqual((await back.feed()).json().liked,[])
})

test('upgrade converts existing posts and reviews once, preserving the 3+3 pool, photos, moderation and interactions',async t=>{
  const site=await fixture(t)
  const now=()=>INITIAL_TIME
  let server=await runningServer(t,site,{now})
  const reader=await server.member('读者')
  await server.close()
  const db=new DatabaseSync(path.join(site.socialDir,'campus-social.sqlite'))
  site.closers.add(()=>db.close())
  const author=db.prepare("SELECT id FROM social_accounts WHERE subject_hash='system:publisher'").get().id
  const readerId=db.prepare("SELECT id FROM social_accounts WHERE username='读者'").get().id
  const created=new Date(INITIAL_TIME-86400000).toISOString()
  const publish=db.prepare(`INSERT INTO social_posts
    (id,author_id,place_id,content,created_at_ms,created_at,managed,title,credit)
    VALUES (?,?,'east9','校园影像',?,?,1,?,'摄影社')`)
  const add=id=>publish.run(id,author,Date.parse(created),created,id)
  for (const id of ['a','b','c','d','e','f','dish','hidden','flagged']) add(id)
  db.exec(`PRAGMA user_version=0;
    INSERT INTO social_seeds SELECT id FROM social_posts WHERE id<>'f';
    UPDATE social_posts SET place_id='canteen',dining_place_id='canteen',meals='["早餐"]',sentiment='positive' WHERE id='dish';
    UPDATE social_posts SET hidden=1,reason='manual' WHERE id='hidden';
    UPDATE social_posts SET content='今晚找人围殴同学' WHERE id='flagged'`)
  const like=db.prepare('INSERT INTO social_likes VALUES (?,?,?)')
  for (const id of ['a','b','c','dish']) like.run(id,readerId,new Date(INITIAL_TIME).toISOString())
  db.prepare("INSERT INTO social_bookmarks VALUES (?,'dish',?)").run(readerId,INITIAL_TIME)
  db.prepare("INSERT INTO social_images(post_id,jpeg) VALUES ('dish',?)").run(picture)
  server=await runningServer(t,site,{now})
  const client=server.browser(reader.cookie)
  const feed=(await client.feed('?nearby=1&venue=canteen')).json()
  assert.deepEqual(feed.managed,[])
  assert.deepEqual(feed.nearby.map(p=>p.id),['a','b','c','d','e','f'])
  const picks=createFeedPicker(()=>0.5)(feed.posts,feed.nearby,new Map([['east9',{anchor:[0,0,0]}]]),[1,0,0])
  assert.deepEqual(picks.map(p=>[p.id,p.recommendation]),[
    ['a','popular'],['b','popular'],['c','popular'],['d','nearby'],['e','nearby'],['f','nearby']])
  const [dish]=feed.reviews
  assert.deepEqual(feed.dining,[dish])
  assert.deepEqual(feed.bookmarks,[dish])
  assert.deepEqual([dish.id,dish.createdAt,dish.title,dish.credit,dish.meals,dish.likes,dish.liked,dish.bookmarked],
    ['dish',created,'dish','摄影社',['早餐'],1,true,true])
  assert.deepEqual((await client.request(dish.imageUrl)).buffer,picture)
  assert.deepEqual(db.prepare('SELECT id,reason,managed FROM social_posts WHERE hidden=1 ORDER BY id').all().map(Object.values),
    [['flagged','ai:violence',0],['hidden','manual',0]])
  await server.close()
  add('announcement')
  server=await runningServer(t,site,{now:()=>INITIAL_TIME+7*86400000})
  const after=(await server.browser().feed('?nearby=1&venue=canteen')).json()
  assert.deepEqual(after.managed.map(p=>p.id),['announcement'])
  assert.deepEqual(after.nearby,[])
  assert.deepEqual(after.reviews.map(p=>p.id),['dish'])
})

test('a blocked public post has no visible content, photos, interactions, review totals or private-map exceptions',async t=>{
  const site=await fixture(t)
  let now=INITIAL_TIME
  const server=await runningServer(t,site,{now:()=>now})
  const user=await server.member('写作者'), peer=await server.member('路人')
  const db=new DatabaseSync(path.join(site.socialDir,'campus-social.sqlite'))
  site.closers.add(()=>db.close())
  for (const [text,reason] of [['韵苑食堂热干面，色情 网 站','word:sexual'],['今晚找人围殴同学','ai:violence'],['号召支持政党竞选','ai:politics']]) {
    const blocked=await sendPhoto(user,[picture],text,'canteen')
    assert.equal(blocked.status,422,blocked.text)
    assert.equal(blocked.json().error.code,'post_hidden')
    assert.doesNotMatch(blocked.text,/word:|ai:/)
    const row=db.prepare('SELECT id,hidden,reason FROM social_posts WHERE content=?').get(text)
    assert.equal(row.hidden,1);assert.equal(row.reason,reason)
    for (const client of [user,peer,server.browser()]) {
      const feed=(await client.feed('?venue=canteen&nearby=1')).json()
      for (const k of ['nearby','mine','managed','dining','reviews','liked','bookmarks','posts']) assert.deepEqual(feed[k],[])
      assert.deepEqual(feed.reviewCounts,{})
      assert.equal((await client.request(`/api/social/posts/${row.id}/image`)).status,404)
    }
    assert.equal((await peer.like(row.id,true)).status,404)
    assert.equal((await peer.bookmark(row.id,true)).status,404)
    now+=2000
  }
  const p=(await sendPhoto(user,[picture],'跑步')).json().post
  await peer.bookmark(p.id,true);await peer.like(p.id,true)
  db.prepare('UPDATE social_posts SET hidden=1 WHERE id=?').run(p.id)
  const hidden=(await peer.feed('?nearby=1')).json()
  for (const key of ['liked','bookmarks','nearby','posts']) assert.deepEqual(hidden[key],[])
  assert.equal((await peer.request(p.imageUrl)).status,404)
  assert.deepEqual((await user.feed()).json().mine,[])
  db.prepare('UPDATE social_posts SET hidden=0 WHERE id=?').run(p.id)
  assert.deepEqual((await peer.feed()).json().bookmarks.map(v=>[v.id,v.liked]),[[p.id,true]])
})

test('like and unlike are atomic, idempotent, forbidden for authors, and persistent across restart', async (t) => {
  const site = await fixture(t)
  let server = await runningServer(t, site, { now: () => INITIAL_TIME })
  const alice = await server.member('Alice')
  const bob = await server.member('Bob')
  const post = (await alice.post('track', '傍晚一起跑步')).json().post

  const liked = await bob.like(post.id, true)
  assert.equal(liked.status, 200)
  assert.equal(liked.json().post.likes, 1)
  assert.equal(liked.json().post.liked, true)
  assert.equal((await bob.like(post.id, true)).json().post.likes, 1)

  const selfLike = await alice.like(post.id, true)
  assert.equal(selfLike.status, 403)
  assert.equal(selfLike.json().error.code, 'self_like_forbidden')
  assert.equal((await alice.feed()).json().mine[0].likes, 1)
  assert.equal((await alice.feed()).json().mine[0].liked, false)

  assert.equal((await bob.like(post.id, false)).json().post.likes, 0)
  const repeatedUnlike = (await bob.like(post.id, false)).json().post
  assert.equal(repeatedUnlike.likes, 0)
  assert.equal(repeatedUnlike.liked, false)
  assert.equal((await bob.like(post.id, true)).json().post.likes, 1)

  await server.close()
  server = await runningServer(t, site, { now: () => INITIAL_TIME + 1000 })
  const restoredBob = server.browser(bob.cookie)
  const restoredAlice = server.browser(alice.cookie)
  const restored = (await restoredBob.feed()).json().posts.find((candidate) => candidate.id === post.id)
  assert.equal(restored.likes, 1)
  assert.equal(restored.liked, true)
  assert.equal((await restoredAlice.feed()).json().mine[0].content, '傍晚一起跑步')
})

test('validates catalog places, Unicode content, JSON writes, rate limits, and same-origin boundaries', async (t) => {
  const site = await fixture(t)
  let now = INITIAL_TIME
  const server = await runningServer(t, site, { now: () => now })
  const browser = await server.member()

  for (const [body, code] of [
    [{ placeId: 'not-in-catalog', content: 'hello' }, 'invalid_place'],
    [{ placeId:'east9', location:at('canteen'), content:'手动地点' }, 'invalid_place'],
    [{ location:{x:1001,z:0,virtual:false}, content:'图外' }, 'invalid_place'],
    [{ location:{x:'10',z:0,virtual:true}, content:'无效坐标' }, 'invalid_place'],
    [{ location:at('east9'), content: '' }, 'invalid_content'],
    [{ location:at('east9'), content: '   ' }, 'invalid_content'],
    [{ location:at('east9'), content: '🙂'.repeat(181) }, 'invalid_content'],
  ]) {
    const response = await browser.request('/api/social/posts', { method: 'POST', body })
    assert.equal(response.status, 400)
    assert.equal(response.json().error.code, code)
  }

  const unicode = await browser.post('east9', '🙂'.repeat(180))
  assert.equal(unicode.status, 201)
  assert.equal(unicode.json().post.content.length, 360)
  const limited = await browser.post('canteen', 'too soon')
  assert.equal(limited.status, 429)
  assert.deepEqual(limited.json(), {
    error: { code: 'rate_limited', message: '发布过于频繁，请稍后重试。', retryAfter: 2 },
  })
  assert.equal(limited.headers['retry-after'], '2')
  now += 1500
  assert.equal((await browser.post('canteen', 'after cooldown')).status, 201)

  const invalidLike = await browser.request(`/api/social/posts/${unicode.json().post.id}/like`, {
    method: 'PUT', body: { liked: 'yes' },
  })
  assert.equal(invalidLike.status, 400)
  assert.equal(invalidLike.json().error.code, 'invalid_like')

  const malformed = await browser.request('/api/social/posts', {
    method: 'POST', rawBody: '{', headers: { 'Content-Type': 'application/json' },
  })
  assert.equal(malformed.status, 400)
  assert.equal(malformed.json().error.code, 'invalid_json')
  const wrongType = await browser.request('/api/social/posts', {
    method: 'POST', rawBody: 'placeId=east9', headers: { 'Content-Type': 'text/plain' },
  })
  assert.equal(wrongType.status, 415)
  const oversized = await browser.request('/api/social/posts', {
    method: 'POST', rawBody: 'x'.repeat(8193), headers: { 'Content-Type': 'application/json' },
  })
  assert.equal(oversized.status, 413)
  assert.equal(oversized.json().error.code, 'payload_too_large')

  for (const options of [
    { method: 'POST', body: { placeId: 'east9', content: 'cross origin' }, origin: 'https://attacker.example' },
    { method: 'POST', body: { placeId: 'east9', content: 'missing origin' }, origin: false },
    { method: 'POST', body: { placeId: 'east9', content: 'cross site' }, headers: { 'Sec-Fetch-Site': 'cross-site' } },
  ]) {
    const response = await browser.request('/api/social/posts', options)
    assert.equal(response.status, 403)
    assert.equal(response.json().error.code, 'forbidden')
    assert.equal(response.headers['access-control-allow-origin'], undefined)
  }

  const options = await browser.request('/api/social/feed', { method: 'OPTIONS' })
  assert.equal(options.status, 405)
  assert.equal(options.headers.allow, 'GET')
  assert.equal(options.headers['access-control-allow-origin'], undefined)
})

test('HTTPS community behind a proxy binds both Host and Origin for posting and liking', async t => {
  const site = await fixture(t)
  const host = 'campus.example:8443'
  const origin = `https://${host}`
  assert.throws(() => createServer({ root: site.root, origin }), /community/)
  for (const bad of ['http://campus.example', `${origin}/path`, `${origin}?q=1`]) {
    assert.throws(() => createServer({ root: site.root, community: true, origin: bad }), /HTTPS/)
  }

  const server = await runningServer(t, site, { community: true, origin })
  const headers = { Host: host, Origin: origin, 'Sec-Fetch-Site': 'same-origin' }
  assert.equal((await server.browser().start()).status,403)
  const alice = await server.member('Alice', headers)
  const bob = await server.member('Bob', headers)
  const body = { location:at('east9'), content: '东九自习' }
  for (const overrides of [
    { Origin: `http://${host}` },
    { Origin: 'https://campus.example' },
    { Origin: 'null' },
    { Host: 'other.example', Origin: 'https://other.example', 'X-Forwarded-Host': host },
    { Host: '127.0.0.1', 'X-Forwarded-Proto': 'https' },
  ]) {
    const denied = await alice.request('/api/social/posts', {
      method: 'POST', headers: { ...headers, ...overrides }, body,
    })
    assert.equal(denied.status, 403)
  }
  const created = await alice.request('/api/social/posts', { method: 'POST', headers, body })
  assert.equal(created.status, 201)
  const { id } = created.json().post
  const feed = await bob.request('/api/social/feed?nearby=1', { headers: { Host: host } })
  assert.equal(feed.json().nearby[0].id, id)
  const like = await bob.request(`/api/social/posts/${id}/like`, {
    method: 'PUT', headers, body: { liked: true },
  })
  assert.equal(like.status, 200)
  assert.equal((await alice.request('/api/social/feed', { headers })).json().mine[0].likes, 1)
  assert.equal((await bob.request('/api/me', { headers })).status, 404)
})

test('community mode serves shared social data but never personal Bingyan routes or keys', async (t) => {
  const site = await fixture(t)
  let upstreamCalls = 0
  const server = await runningServer(t, site, {
    community: true,
    apiKey: 'do-not-read-or-return',
    fetchImpl: async () => {
      upstreamCalls += 1
      throw new Error('personal upstream must not be called')
    },
  })
  const browser = server.browser()

  for (const pathname of ['/api/status', '/api/me', '/api/day?date=2026-12-12']) {
    const response = await browser.request(pathname)
    assert.equal(response.status, 404)
    assert.equal(response.json().error.code, 'not_found')
    assert.doesNotMatch(response.text, /do-not-read-or-return|personal upstream/)
  }
  assert.equal(upstreamCalls, 0)

  const host = `campus.example:${server.port}`
  const headers = { Host: host, Origin: `http://${host}` }
  assert.equal((await browser.start(headers)).status,403)
  assert.equal((await browser.check('untrusted',headers)).status,403)
  const writer = await server.member()
  const created = await writer.post('east9', '共享站点动态')
  assert.equal(created.status, 201)
  const shared = await browser.request('/api/social/feed?nearby=1',{ headers })
  assert.equal(shared.json().nearby[0].id,created.json().post.id)
  const denied = await browser.request('/api/social/posts', {
    method: 'POST',
    headers: { Host: host, Origin: 'https://attacker.example' },
    body: { placeId: 'east9', content: '跨站写入' },
  })
  assert.equal(denied.status, 403)
  assert.equal(denied.headers['access-control-allow-origin'], undefined)
  assert.equal(upstreamCalls, 0)
})
