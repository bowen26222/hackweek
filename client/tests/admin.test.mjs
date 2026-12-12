import assert from 'node:assert/strict'
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises'
import { request as httpRequest } from 'node:http'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import test from 'node:test'
import jpeg from 'jpeg-js'
import { createAdminServer } from '../server/admin.mjs'

const NOW = Date.parse('2026-12-12T12:00:00.000Z')
const picture = jpeg.encode({ width: 2, height: 2, data: Buffer.alloc(16, 127) }, 90).data
const replacement = jpeg.encode({ width: 1, height: 1, data: Buffer.from([20, 180, 30, 255]) }, 90).data
const webp = Buffer.concat([Buffer.from('RIFF'), Buffer.from([4, 0, 0, 0]), Buffer.from('WEBP'), Buffer.alloc(4)])
const dataUrl = bytes => `data:image/jpeg;base64,${bytes.toString('base64')}`

async function fixture(t) {
  const directory = await mkdtemp(path.join(tmpdir(), 'campus-admin-'))
  const root = path.join(directory, 'site')
  const dataDir = path.join(directory, 'data')
  await mkdir(path.join(root, 'static', 'data'), { recursive: true })
  await Promise.all([
    writeFile(path.join(root, 'admin.html'), '<!doctype html><title>留言管理</title><style>body{color:#222}</style><script>fetch("/api/posts")</script>'),
    writeFile(path.join(root, 'post-seeds.json'), '[]'),
    writeFile(path.join(root, 'static', 'data', 'catalog.json'), JSON.stringify({ places: [
      { id: 'east9', name: '东九楼' },
      { id: 'canteen', name: '韵苑食堂', diningHall: true, aliases: ['韵苑餐厅'] },
      { id: 'track', name: '操场' },
    ] })),
    writeFile(path.join(root, 'static', 'data', 'post-places.json'), JSON.stringify({
      bounds: [-1000, -1000, 1000, 1000], guideIds: [],
      sites: ['east9', 'canteen', 'track'].map(id => ({ id, anchor: [0, 10, 0] })),
    })),
  ])

  const server = createAdminServer({ root, dataDir })
  const db = new DatabaseSync(path.join(dataDir, 'campus-social.sqlite'))
  db.exec('PRAGMA foreign_keys=ON')
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolve)
  })
  t.after(async () => {
    if (server.listening) await new Promise(resolve => server.close(resolve))
    db.close()
    await rm(directory, { recursive: true, force: true })
  })
  const authorId = db.prepare(`INSERT INTO social_accounts(subject_hash,username,created_at)
    VALUES('test:student','测试同学',?) RETURNING id`).get(new Date(NOW).toISOString()).id
  const { port } = server.address()

  function insertPost({ id = 'student-post', content = '同学原文', createdAtMs = NOW, likes = 0,
    hidden = false, reason = null, managed = false, title = '', diningPlaceId = null, sentiment = null,
    meals = null, credit = null, placeId = 'east9' } = {}) {
    db.prepare(`INSERT INTO social_posts
      (id,author_id,place_id,content,created_at_ms,created_at,likes,dining_place_id,sentiment,virtual,managed,title,meals,credit,hidden,reason)
      VALUES(?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?)`).run(id, managed ? db.prepare("SELECT id FROM social_accounts WHERE subject_hash='system:publisher'").get().id : authorId,
      placeId, content, createdAtMs, new Date(createdAtMs).toISOString(), likes, diningPlaceId, sentiment,
      Number(managed), title, meals, credit, Number(hidden), reason)
    return id
  }

  async function request(pathname, { method = 'GET', headers = {}, body, rawBody, origin } = {}) {
    const requestHeaders = { ...headers }
    if (!['GET', 'HEAD'].includes(method) && origin !== false) {
      requestHeaders.Origin ||= origin || `http://127.0.0.1:${port}`
    }
    let data = rawBody
    if (body !== undefined) {
      data = JSON.stringify(body)
      requestHeaders['Content-Type'] ||= 'application/json; charset=utf-8'
    }
    return new Promise((resolve, reject) => {
      const outgoing = httpRequest({ hostname: '127.0.0.1', port, path: pathname, method, headers: requestHeaders }, incoming => {
        const chunks = []
        incoming.on('data', chunk => chunks.push(chunk))
        incoming.on('end', () => {
          const buffer = Buffer.concat(chunks)
          resolve({
            status: incoming.statusCode,
            headers: incoming.headers,
            buffer,
            text: buffer.toString('utf8'),
            json: () => JSON.parse(buffer.toString('utf8')),
          })
        })
      })
      outgoing.on('error', reject)
      outgoing.end(data)
    })
  }

  return {
    root, dataDir, server, db, port, request, insertPost,
    save(body, options = {}) { return request('/api/save', { method: 'POST', body, ...options }) },
    posts() { return request('/api/posts') },
    image(id, options = {}) { return request(`/api/images/${id}`, options) },
  }
}

function assertSecure(response) {
  assert.equal(response.headers['cache-control'], 'no-store')
  assert.equal(response.headers['x-content-type-options'], 'nosniff')
  assert.match(response.headers['content-security-policy'], /default-src 'none'/)
  assert.equal(response.headers['access-control-allow-origin'], undefined)
}

test('admin page and API include hidden and expired posts and private WebP images', async t => {
  const site = await fixture(t)
  const createdAtMs = NOW - 40 * 86_400_000
  site.insertPost({ id: 'old-hidden', content: '需要复核', createdAtMs, likes: 7, hidden: true, reason: 'sexual' })
  site.db.prepare('INSERT INTO social_images(post_id,jpeg,mime) VALUES(?,?,\'image/webp\')').run('old-hidden', webp)

  const page = await site.request('/')
  assert.equal(page.status, 200)
  assert.match(page.text, /留言管理/)
  assert.match(page.headers['content-type'], /^text\/html/)
  assert.match(page.headers['content-security-policy'], /script-src 'unsafe-inline'/)
  assertSecure(page)
  const head = await site.request('/', { method: 'HEAD' })
  assert.equal(head.status, 200)
  assert.equal(head.buffer.length, 0)

  const response = await site.posts()
  assert.equal(response.status, 200)
  assertSecure(response)
  assert.deepEqual(response.json().places, [
    { id: 'east9', name: '东九楼', diningHall: false },
    { id: 'canteen', name: '韵苑食堂', diningHall: true },
    { id: 'track', name: '操场', diningHall: false },
  ])
  assert.deepEqual(response.json().posts, [{
    id: 'old-hidden', title: '', content: '需要复核', placeId: 'east9',
    createdAt: new Date(createdAtMs).toISOString(), likes: 7, managed: false,
    hidden: true, reason: 'sexual', diningPlaceId: null, sentiment: null,
    meals: [], imageUrl: '/api/images/old-hidden',
  }])

  const image = await site.image('old-hidden')
  assert.equal(image.status, 200)
  assert.equal(image.headers['content-type'], 'image/webp')
  assert.deepEqual(image.buffer, webp)
  assertSecure(image)
  const imageHead = await site.image('old-hidden', { method: 'HEAD' })
  assert.equal(imageHead.status, 200)
  assert.equal(imageHead.buffer.length, 0)
  assert.equal(Number(imageHead.headers['content-length']), webp.length)
  assert.equal((await site.image('missing')).status, 404)
})

test('managed saves preserve ownership and history, retain omitted images, and clear replaced image credit', async t => {
  const site = await fixture(t)
  const created = await site.save({ title: '  校园通知  ', content: ' 原始内容 ', placeId: 'east9', dining: false, image: dataUrl(picture) })
  assert.equal(created.status, 200, created.text)
  assert.deepEqual(Object.keys(created.json()).sort(), ['id', 'ok'])
  assert.equal(created.json().ok, true)
  const id = created.json().id
  assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
  let stored = site.db.prepare(`SELECT p.*,a.subject_hash FROM social_posts p JOIN social_accounts a ON a.id=p.author_id WHERE p.id=?`).get(id)
  assert.equal(stored.subject_hash, 'system:publisher')
  assert.equal(stored.managed, 1)
  assert.equal(stored.title, '校园通知')
  assert.equal(stored.content, '原始内容')
  assert.equal(stored.hidden, 0)
  assert.equal(stored.dining_place_id, null)
  assert.equal(stored.sentiment, null)
  assert.deepEqual((await site.image(id)).buffer, picture)

  // Simulate an imported seed's attribution, engagement and moderation state.
  site.db.prepare("UPDATE social_posts SET credit='原图署名',likes=9,hidden=1,reason='review' WHERE id=?").run(id)
  const originalCreatedAt = stored.created_at
  const edited = await site.save({ id, title: '新标题', content: '新内容', placeId: 'track', dining: false })
  assert.equal(edited.status, 200, edited.text)
  stored = site.db.prepare('SELECT * FROM social_posts WHERE id=?').get(id)
  assert.equal(stored.created_at, originalCreatedAt)
  assert.equal(stored.likes, 9)
  assert.equal(stored.hidden, 1)
  assert.equal(stored.reason, 'review')
  assert.equal(stored.credit, '原图署名')
  assert.equal(stored.place_id, 'track')
  assert.deepEqual((await site.image(id)).buffer, picture)

  const replaced = await site.save({ id, title: '新标题', content: '新内容', placeId: 'track', dining: false, image: dataUrl(replacement) })
  assert.equal(replaced.status, 200, replaced.text)
  assert.equal(site.db.prepare('SELECT credit FROM social_posts WHERE id=?').get(id).credit, null)
  const replacedImage = await site.image(id)
  assert.equal(replacedImage.headers['content-type'], 'image/jpeg')
  assert.deepEqual(replacedImage.buffer, replacement)

  const removed = await site.save({ id, title: '新标题', content: '新内容', placeId: 'track', dining: false, image: null })
  assert.equal(removed.status, 200, removed.text)
  assert.equal((await site.image(id)).status, 404)
  const post = (await site.posts()).json().posts.find(post => post.id === id)
  assert.equal(post.imageUrl, undefined)
  assert.equal(post.hidden, true)
  assert.equal(post.reason, 'review')

  const dining = await site.save({
    title: '窗口调整', content: '二楼新窗口', placeId: 'canteen', dining: true,
    sentiment: 'negative', meals: ['早餐', '午餐'],
  })
  assert.equal(dining.status, 200, dining.text)
  const diningPost = (await site.posts()).json().posts.find(post => post.id === dining.json().id)
  assert.equal(diningPost.managed, true)
  assert.equal(diningPost.diningPlaceId, 'canteen')
  assert.equal(diningPost.sentiment, 'negative')
  assert.deepEqual(diningPost.meals, ['早餐', '午餐'])
  assert.equal(site.db.prepare('SELECT meals FROM social_posts WHERE id=?').get(dining.json().id).meals, '["早餐","午餐"]')
})

test('visibility reviews any post while editing and deletion protect student content', async t => {
  const site = await fixture(t)
  site.insertPost({ id: 'student', content: '不能篡改', hidden: true, reason: 'violence' })
  const managed = await site.save({ content: '管理员内容', placeId: 'east9', dining: false, image: dataUrl(picture) })
  const managedId = managed.json().id

  const forbiddenEdit = await site.save({ id: 'student', content: '篡改', placeId: 'track', dining: false })
  assert.equal(forbiddenEdit.status, 403)
  assert.equal(typeof forbiddenEdit.json().error, 'string')
  assert.equal(site.db.prepare('SELECT content,place_id FROM social_posts WHERE id=\'student\'').get().content, '不能篡改')
  assert.equal((await site.request('/api/delete', { method: 'POST', body: { id: 'student' } })).status, 403)
  assert.equal(site.db.prepare('SELECT count(*) AS count FROM social_posts WHERE id=\'student\'').get().count, 1)

  const restored = await site.request('/api/visibility', { method: 'POST', body: { id: 'student', hidden: false } })
  assert.deepEqual(restored.json(), { ok: true, id: 'student' })
  const restoredRow = site.db.prepare('SELECT hidden,reason FROM social_posts WHERE id=\'student\'').get()
  assert.equal(restoredRow.hidden, 0)
  assert.equal(restoredRow.reason, null)
  await site.request('/api/visibility', { method: 'POST', body: { id: managedId, hidden: true } })
  const listed = (await site.posts()).json().posts.find(post => post.id === managedId)
  assert.equal(listed.hidden, true)
  assert.equal((await site.image(managedId)).status, 200)

  const deleted = await site.request('/api/delete', { method: 'POST', body: { id: managedId } })
  assert.deepEqual(deleted.json(), { ok: true, id: managedId })
  assert.equal(site.db.prepare('SELECT count(*) AS count FROM social_posts WHERE id=?').get(managedId).count, 0)
  assert.equal(site.db.prepare('SELECT count(*) AS count FROM social_images WHERE post_id=?').get(managedId).count, 0)
  assert.equal((await site.image(managedId)).status, 404)
  assert.equal((await site.request('/api/delete', { method: 'POST', body: { id: managedId } })).status, 404)
  assert.equal((await site.request('/api/visibility', { method: 'POST', body: { id: 'missing', hidden: true } })).status, 404)

  for (const body of [
    { id: 'student', hidden: 'false' },
    { id: '../student', hidden: false },
    { id: 'student', hidden: false, managed: true },
  ]) {
    const response = await site.request('/api/visibility', { method: 'POST', body })
    assert.equal(response.status, 400)
    assert.equal(typeof response.json().error, 'string')
  }
})

test('save validates fields and JPEG bytes including image-only posts and failed edit rollback', async t => {
  const site = await fixture(t)
  const invalid = [
    [{ placeId: 'east9', dining: false }, 400],
    [{ content: 'x', title: 3, placeId: 'east9', dining: false }, 400],
    [{ content: 'x', title: null, placeId: 'east9', dining: false }, 400],
    [{ content: 'x', placeId: 'unknown', dining: false }, 400],
    [{ content: 'x', placeId: 'east9', dining: 'false' }, 400],
    [{ content: 'x', placeId: 'east9', dining: true }, 400],
    [{ content: 'x', placeId: 'canteen', dining: true, sentiment: null }, 400],
    [{ content: 'x', placeId: 'canteen', dining: true, sentiment: 'mixed' }, 400],
    [{ content: 'x', placeId: 'canteen', dining: true, meals: '面' }, 400],
    [{ content: 'x', placeId: 'canteen', dining: true, meals: [''] }, 400],
    [{ content: 'x', placeId: 'canteen', dining: true, meals: ['早餐','早餐'] }, 400],
    [{ content: 'x', placeId: 'canteen', dining: true, meals: ['热干面'] }, 400],
    [{ content: 'x'.repeat(181), placeId: 'east9', dining: false }, 400],
    [{ content: 'x', placeId: 'east9', dining: false, hidden: true }, 400],
    [{ content: 'x', placeId: 'east9', dining: false, image: 'data:image/png;base64,AAAA' }, 400],
    [{ content: 'x', placeId: 'east9', dining: false, image: dataUrl(Buffer.from('not a jpeg')) }, 400],
    [{ content: '', placeId: 'east9', dining: false }, 400],
  ]
  for (const [body, status] of invalid) {
    const response = await site.save(body)
    assert.equal(response.status, status, `${body.content}: ${response.text}`)
    assert.equal(typeof response.json().error, 'string')
  }
  const wide = jpeg.encode({ width: 1601, height: 1, data: Buffer.alloc(1601 * 4) }, 80).data
  assert.equal((await site.save({ content: '超大图片', placeId: 'east9', dining: false, image: dataUrl(wide) })).status, 400)

  const imageOnly = await site.save({ content: '', placeId: 'east9', dining: false, image: dataUrl(picture) })
  assert.equal(imageOnly.status, 200, imageOnly.text)
  const id = imageOnly.json().id
  const before = site.db.prepare('SELECT content,place_id FROM social_posts WHERE id=?').get(id)
  const failed = await site.save({ id, content: '不会保存', placeId: 'track', dining: false, image: 'broken' })
  assert.equal(failed.status, 400)
  assert.deepEqual(site.db.prepare('SELECT content,place_id FROM social_posts WHERE id=?').get(id), before)
  assert.deepEqual((await site.image(id)).buffer, picture)
  assert.equal((await site.save({ id, content: '', placeId: 'east9', dining: false, image: null })).status, 400)
  assert.deepEqual((await site.image(id)).buffer, picture)

  const malformed = await site.request('/api/save', { method: 'POST', rawBody: '{', headers: { 'Content-Type': 'application/json' } })
  assert.equal(malformed.status, 400)
  assert.equal((await site.request('/api/save', { method: 'POST', rawBody: '[]', headers: { 'Content-Type': 'application/json' } })).status, 400)
  assert.equal((await site.request('/api/save', { method: 'POST', rawBody: 'content=x', headers: { 'Content-Type': 'text/plain' } })).status, 415)
  const oversized = await site.request('/api/save', { method: 'POST', rawBody: 'x'.repeat(1_500_001), headers: { 'Content-Type': 'application/json' } })
  assert.equal(oversized.status, 413)
})

test('loopback Host, Origin, fetch metadata, POST JSON and security headers form the admin boundary', async t => {
  const site = await fixture(t)
  for (const host of ['attacker.example', '127.0.0.1.attacker.example', '127.0.0.1@attacker.example', 'localhost.attacker.example', '127.0.0.1:99999']) {
    const response = await site.request('/api/posts', { headers: { Host: host } })
    assert.equal(response.status, 403, host)
    assert.equal(typeof response.json().error, 'string')
    assertSecure(response)
  }
  for (const headers of [
    { Origin: 'https://attacker.example' },
    { Origin: 'null' },
    { 'Sec-Fetch-Site': 'cross-site' },
    { 'Sec-Fetch-Site': 'same-site' },
  ]) {
    const response = await site.request('/api/posts', { headers })
    assert.equal(response.status, 403)
    assertSecure(response)
  }
  for (const options of [
    { origin: false },
    { origin: 'https://attacker.example' },
    { headers: { 'Sec-Fetch-Site': 'cross-site' } },
  ]) {
    const response = await site.save({ content: 'CSRF', placeId: 'east9', dining: false }, options)
    assert.equal(response.status, 403)
  }

  const put = await site.request('/api/save', { method: 'PUT', body: { content: 'x', placeId: 'east9', dining: false } })
  assert.equal(put.status, 405)
  assert.equal(put.headers.allow, 'POST')
  const wrongWriteRoute = await site.request('/api/posts', { method: 'POST', body: {} })
  assert.equal(wrongWriteRoute.status, 405)
  assert.equal(wrongWriteRoute.headers.allow, 'GET, HEAD')
  const optionsResponse = await site.request('/api/posts', { method: 'OPTIONS' })
  assert.equal(optionsResponse.status, 405)
  assertSecure(optionsResponse)

  // An SSH local forward may use a different local port from the remote listener.
  const forwarded = await site.request('/api/posts', {
    headers: { Host: '127.0.0.1:45678', Origin: 'http://127.0.0.1:45678', 'Sec-Fetch-Site': 'same-origin' },
  })
  assert.equal(forwarded.status, 200)
  const localhost = await site.save({ content: '同源本机写入', placeId: 'east9', dining: false }, {
    headers: { Host: `localhost:${site.port}`, 'Sec-Fetch-Site': 'none' }, origin: `http://localhost:${site.port}`,
  })
  assert.equal(localhost.status, 200, localhost.text)
  assertSecure(localhost)
  assert.equal((await site.request('/not-found')).status, 404)
  assert.equal(typeof (await site.request('/not-found')).json().error, 'string')
})
