import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { createServer as createHttpServer } from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { SocialError, SocialService, validateImage } from './social.mjs'

const MODULE_DIRECTORY = path.dirname(fileURLToPath(import.meta.url))
const LOOPBACK_HOST = '127.0.0.1'
const DEFAULT_PORT = 8770
const MAX_BODY_BYTES = 1_500_000
const MAX_IMAGE_BYTES = 1024 * 1024
const MAX_CONTENT_CHARACTERS = 180
const MAX_TITLE_CHARACTERS = 80
const MEALS = new Set(['早餐','午餐','晚餐'])
const ID_PATTERN = /^[A-Za-z0-9-]{1,64}$/
const HOST_PATTERN = /^(?:127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?$/i
const PAGE_CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
const RESOURCE_CSP = "default-src 'none'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; sandbox"

class AdminError extends Error {
  constructor(status, message, allow) {
    super(message)
    this.status = status
    this.allow = allow
  }
}

function isLoopback(address) {
  if (address === '::1') return true
  const ipv4 = /^::ffff:(127(?:\.\d{1,3}){3})$/i.exec(address || '')?.[1] ?? address
  if (typeof ipv4 !== 'string' || !ipv4.startsWith('127.')) return false
  const parts = ipv4.split('.')
  return parts.length === 4 && parts.every(part => /^\d{1,3}$/.test(part) && Number(part) <= 255)
}

function expectedOrigin(request) {
  if (!isLoopback(request.socket.remoteAddress)) {
    throw new AdminError(403, '仅允许通过本机回环地址或 SSH 隧道访问。')
  }
  const host = request.headers.host
  const match = typeof host === 'string' ? HOST_PATTERN.exec(host) : null
  if (!match || (match[1] && (Number(match[1]) < 1 || Number(match[1]) > 65535))) {
    throw new AdminError(403, '请求 Host 无效，仅允许本机回环地址。')
  }
  return new URL(`http://${host.toLowerCase()}`).origin
}

function checkRequestBoundary(request) {
  const expected = expectedOrigin(request)
  const fetchSite = request.headers['sec-fetch-site']
  if (fetchSite && !['same-origin', 'none'].includes(fetchSite.toLowerCase())) {
    throw new AdminError(403, '仅允许同源请求。')
  }
  const origin = request.headers.origin
  const write = !['GET', 'HEAD'].includes(request.method)
  if (!origin) {
    if (write) throw new AdminError(403, '写入请求必须携带同源 Origin。')
    return
  }
  if (origin !== expected) throw new AdminError(403, '仅允许同源请求。')
}

function requestPath(rawTarget) {
  if (typeof rawTarget !== 'string' || rawTarget.length > 2048 ||
      !rawTarget.startsWith('/') || rawTarget.startsWith('//') || rawTarget.includes('#')) {
    throw new AdminError(400, '请求地址无效。')
  }
  let pathname
  try {
    pathname = decodeURIComponent(rawTarget.split('?', 1)[0])
  } catch {
    throw new AdminError(400, '请求地址编码无效。')
  }
  if (/[\\:*?"<>|\u0000-\u001f\u007f]/.test(pathname) ||
      pathname.split('/').some(segment => segment === '.' || segment === '..')) {
    throw new AdminError(400, '请求路径无效。')
  }
  return pathname
}

function setSecurityHeaders(response) {
  response.setHeader('Cache-Control', 'no-store')
  response.setHeader('Content-Security-Policy', RESOURCE_CSP)
  response.setHeader('X-Content-Type-Options', 'nosniff')
  response.setHeader('Referrer-Policy', 'no-referrer')
  response.setHeader('Cross-Origin-Resource-Policy', 'same-origin')
}

function sendJson(request, response, status, payload, allow) {
  const body = Buffer.from(JSON.stringify(payload))
  if (allow) response.setHeader('Allow', allow)
  response.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': body.length,
  })
  response.end(request.method === 'HEAD' ? undefined : body)
}

function sendError(request, response, error) {
  const known = error instanceof AdminError || error instanceof SocialError
  const status = known ? error.status : 500
  sendJson(request, response, status, {
    error: known ? error.message : '管理服务暂时无法处理请求。',
  }, error.allow)
}

async function readBytes(request, limit) {
  if (Number(request.headers['content-length']) > limit) {
    request.resume()
    throw new AdminError(413, '请求正文过大。')
  }
  let size = 0
  const chunks = []
  for await (const chunk of request) {
    size += chunk.length
    if (size > limit) throw new AdminError(413, '请求正文过大。')
    chunks.push(chunk)
  }
  return Buffer.concat(chunks, size)
}

async function readJson(request) {
  const type = request.headers['content-type']
  if (typeof type !== 'string' || !/^application\/json(?:\s*;\s*charset=utf-8)?\s*$/i.test(type)) {
    throw new AdminError(415, '写入接口仅接受 UTF-8 JSON。')
  }
  const bytes = await readBytes(request, MAX_BODY_BYTES)
  let input
  try {
    input = JSON.parse(bytes.toString('utf8'))
  } catch {
    throw new AdminError(400, '请求正文不是有效的 JSON。')
  }
  if (!input || typeof input !== 'object' || Array.isArray(input)) {
    throw new AdminError(400, '请求正文必须是 JSON 对象。')
  }
  return input
}

function checkKeys(input, allowed) {
  if (Object.keys(input).some(key => !allowed.includes(key))) {
    throw new AdminError(400, '请求包含未知字段。')
  }
}

function postId(value) {
  if (typeof value !== 'string' || !ID_PATTERN.test(value)) {
    throw new AdminError(400, '留言 ID 无效。')
  }
  return value
}

function characterLength(value) {
  return [...value].length
}

function normalizeText(value, name, maximum, required = true) {
  if (typeof value !== 'string') throw new AdminError(400, `${name}必须是字符串。`)
  const text = value.trim().replace(/\r\n?/g, '\n')
  if ((required && !text) || characterLength(text) > maximum) {
    throw new AdminError(400, `${name}长度无效，最多 ${maximum} 字。`)
  }
  return text
}

function parseImage(value) {
  if (typeof value !== 'string') throw new AdminError(415, '图片必须是 JPEG data URL。')
  const match = /^data:image\/jpeg;base64,([A-Za-z0-9+/]+={0,2})$/i.exec(value)
  if (!match) throw new AdminError(400, '图片 data URL 无效。')
  const bytes = Buffer.from(match[1], 'base64')
  if (bytes.toString('base64') !== match[1]) throw new AdminError(400, '图片 Base64 编码无效。')
  if (bytes.length > MAX_IMAGE_BYTES) throw new AdminError(413, 'JPEG 图片不得超过 1 MB。')
  validateImage(bytes)
  return bytes
}

function parseSave(input, places) {
  checkKeys(input, ['id', 'title', 'content', 'placeId', 'dining', 'sentiment', 'meals', 'image'])
  const id = input.id === undefined ? null : postId(input.id)
  const title = input.title === undefined ? '' : normalizeText(input.title, '标题', MAX_TITLE_CHARACTERS, false)
  const content = normalizeText(input.content, '内容', MAX_CONTENT_CHARACTERS, false)
  if (typeof input.placeId !== 'string' || !places.has(input.placeId)) {
    throw new AdminError(400, '请选择有效的校园地点。')
  }
  if (typeof input.dining !== 'boolean') throw new AdminError(400, 'dining 必须是布尔值。')
  if (input.dining && !places.get(input.placeId).diningHall) {
    throw new AdminError(400, '餐饮留言必须关联食堂地点。')
  }
  if (input.sentiment !== undefined && !['positive', 'negative'].includes(input.sentiment)) {
    throw new AdminError(400, 'sentiment 只能是 positive 或 negative。')
  }
  if (input.meals !== undefined && !Array.isArray(input.meals)) {
    throw new AdminError(400, 'meals 必须是字符串数组。')
  }
  const meals = input.meals ?? []
  if (meals.length && (!input.dining || meals.length>MEALS.size || new Set(meals).size!==meals.length || meals.some(meal=>!MEALS.has(meal)))) {
    throw new AdminError(400, '请选择有效的餐段。')
  }
  const image = input.image === undefined ? undefined : input.image === null ? null : parseImage(input.image)
  return {
    id, title, content, placeId: input.placeId, dining: input.dining,
    diningPlaceId: input.dining ? input.placeId : null,
    sentiment: input.dining ? input.sentiment ?? 'positive' : null,
    meals: input.dining ? meals : [],
    image,
  }
}

function parseIdOperation(input, key) {
  checkKeys(input, ['id', key])
  const id = postId(input.id)
  if (key === 'hidden' && typeof input.hidden !== 'boolean') {
    throw new AdminError(400, 'hidden 必须是布尔值。')
  }
  return { id, hidden: input.hidden }
}

function mealsView(value) {
  if (value === null) return []
  try {
    const meals = JSON.parse(value)
    return Array.isArray(meals) && meals.every(meal => typeof meal === 'string') ? meals : []
  } catch {
    return []
  }
}

function createStatements(service) {
  const db = service.db
  return {
    posts: db.prepare(`SELECT p.id,p.title,p.content,p.place_id,p.created_at,p.likes,p.managed,p.hidden,p.reason,
      p.dining_place_id,p.sentiment,p.meals,EXISTS(SELECT 1 FROM social_images i WHERE i.post_id=p.id) AS has_image
      FROM social_posts p ORDER BY p.created_at_ms DESC,p.id`),
    image: db.prepare('SELECT jpeg,mime FROM social_images WHERE post_id=?'),
    editable: db.prepare(`SELECT p.managed,EXISTS(SELECT 1 FROM social_images i WHERE i.post_id=p.id) AS has_image
      FROM social_posts p WHERE p.id=?`),
    insert: db.prepare(`INSERT INTO social_posts
      (id,author_id,place_id,content,created_at_ms,created_at,dining_place_id,sentiment,virtual,managed,title,meals)
      VALUES (?,?,?,?,?,?,?,?,0,1,?,?)`),
    update: db.prepare(`UPDATE social_posts SET title=?,content=?,place_id=?,dining_place_id=?,sentiment=?,meals=?
      WHERE id=? AND managed=1`),
    insertImage: db.prepare(`INSERT INTO social_images(post_id,jpeg,mime) VALUES(?,?,'image/jpeg')
      ON CONFLICT(post_id) DO UPDATE SET jpeg=excluded.jpeg,mime=excluded.mime`),
    deleteImage: db.prepare('DELETE FROM social_images WHERE post_id=?'),
    clearCredit: db.prepare('UPDATE social_posts SET credit=NULL WHERE id=?'),
    visibility: db.prepare(`UPDATE social_posts SET hidden=?,reason=CASE WHEN ?=0 THEN NULL ELSE reason END WHERE id=?`),
    managed: db.prepare('SELECT managed FROM social_posts WHERE id=?'),
    remove: db.prepare('DELETE FROM social_posts WHERE id=? AND managed=1'),
  }
}

function listPosts(service, statements) {
  const posts = statements.posts.all().map(row => ({
    id: row.id,
    title: row.title,
    content: row.content,
    placeId: row.place_id,
    createdAt: row.created_at,
    likes: row.likes,
    managed: Boolean(row.managed),
    hidden: Boolean(row.hidden),
    reason: row.reason ?? null,
    diningPlaceId: row.dining_place_id ?? null,
    sentiment: row.sentiment ?? null,
    meals: mealsView(row.meals),
    ...(row.has_image ? { imageUrl: `/api/images/${row.id}` } : {}),
  }))
  const places = [...service.places.values()].map(place => ({
    id: place.id,
    name: place.name,
    diningHall: Boolean(place.diningHall),
  }))
  return { posts, places }
}

function savePost(service, statements, input) {
  return service.transaction(() => {
    const existing = input.id ? statements.editable.get(input.id) : null
    if (input.id && !existing) throw new AdminError(404, '留言不存在。')
    if (existing && !existing.managed) throw new AdminError(403, '只能编辑管理员留言，不能修改同学内容。')
    const hasImage = input.image === undefined ? Boolean(existing?.has_image) : input.image !== null
    if (!input.content && !hasImage) throw new AdminError(400, '请填写内容或添加一张图片。')
    const id = input.id ?? randomUUID()
    const meals = input.meals.length ? JSON.stringify(input.meals) : null
    if (existing) {
      statements.update.run(input.title, input.content, input.placeId, input.diningPlaceId,
        input.sentiment, meals, id)
    } else {
      const now = service.timestamp()
      statements.insert.run(id, service.managerId, input.placeId, input.content, now,
        new Date(now).toISOString(), input.diningPlaceId, input.sentiment, input.title, meals)
    }
    if (input.image === null) statements.deleteImage.run(id)
    else if (input.image !== undefined) statements.insertImage.run(id, input.image)
    if (input.image !== undefined) statements.clearCredit.run(id)
    return { ok: true, id }
  })
}

function createHandler(root, service, statements) {
  return async (request, response) => {
    setSecurityHeaders(response)
    try {
      checkRequestBoundary(request)
      const pathname = requestPath(request.url)
      if (pathname === '/') {
        if (!['GET', 'HEAD'].includes(request.method)) throw new AdminError(405, '管理页面仅支持读取。', 'GET, HEAD')
        let body
        try {
          body = await readFile(path.join(root, 'admin.html'))
        } catch (error) {
          if (error?.code === 'ENOENT') throw new AdminError(404, '管理页面不存在。')
          throw error
        }
        response.setHeader('Content-Security-Policy', PAGE_CSP)
        response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Content-Length': body.length })
        response.end(request.method === 'HEAD' ? undefined : body)
        return
      }
      if (pathname === '/api/posts') {
        if (!['GET', 'HEAD'].includes(request.method)) throw new AdminError(405, '留言列表仅支持读取。', 'GET, HEAD')
        sendJson(request, response, 200, listPosts(service, statements))
        return
      }
      const imageMatch = /^\/api\/images\/([A-Za-z0-9-]{1,64})$/.exec(pathname)
      if (imageMatch) {
        if (!['GET', 'HEAD'].includes(request.method)) throw new AdminError(405, '图片仅支持读取。', 'GET, HEAD')
        const row = statements.image.get(imageMatch[1])
        if (!row) throw new AdminError(404, '图片不存在。')
        if (!['image/jpeg', 'image/webp'].includes(row.mime)) throw new Error('Unsupported stored image MIME type')
        response.writeHead(200, { 'Content-Type': row.mime, 'Content-Length': row.jpeg.byteLength })
        response.end(request.method === 'HEAD' ? undefined : row.jpeg)
        return
      }
      if (pathname === '/api/save') {
        if (request.method !== 'POST') throw new AdminError(405, '保存留言仅支持 POST。', 'POST')
        const input = parseSave(await readJson(request), service.places)
        sendJson(request, response, 200, savePost(service, statements, input))
        return
      }
      if (pathname === '/api/visibility') {
        if (request.method !== 'POST') throw new AdminError(405, '设置可见性仅支持 POST。', 'POST')
        const { id, hidden } = parseIdOperation(await readJson(request), 'hidden')
        const result = service.transaction(() => statements.visibility.run(Number(hidden), Number(hidden), id))
        if (!result.changes) throw new AdminError(404, '留言不存在。')
        sendJson(request, response, 200, { ok: true, id })
        return
      }
      if (pathname === '/api/delete') {
        if (request.method !== 'POST') throw new AdminError(405, '删除留言仅支持 POST。', 'POST')
        const { id } = parseIdOperation(await readJson(request), null)
        service.transaction(() => {
          const row = statements.managed.get(id)
          if (!row) throw new AdminError(404, '留言不存在。')
          if (!row.managed) throw new AdminError(403, '只能删除管理员留言。')
          statements.remove.run(id)
        })
        sendJson(request, response, 200, { ok: true, id })
        return
      }
      throw new AdminError(404, '接口不存在。')
    } catch (error) {
      if (response.headersSent) response.destroy()
      else sendError(request, response, error)
    }
  }
}

export function createAdminServer({ root = MODULE_DIRECTORY, dataDir } = {}) {
  const publicRoot = path.resolve(root)
  const service = new SocialService({ root: publicRoot, dataDir })
  const statements = createStatements(service)
  const server = createHttpServer(createHandler(publicRoot, service, statements))
  // The standalone entry binds loopback. This second boundary also protects
  // development callers that accidentally pass a non-loopback address to listen().
  server.on('connection', socket => {
    if (!isLoopback(socket.remoteAddress)) socket.destroy()
  })
  server.on('close', () => service.close())
  return server
}

function configuredPort(environment = process.env) {
  const value = environment.CAMPUS_ADMIN_PORT?.trim()
  if (!value) return DEFAULT_PORT
  if (!/^\d+$/.test(value) || Number(value) < 1 || Number(value) > 65535) {
    throw new Error('CAMPUS_ADMIN_PORT 需要 1–65535 的整数。')
  }
  return Number(value)
}

function run() {
  let server
  try {
    const port = configuredPort()
    server = createAdminServer()
    server.on('error', error => {
      console.error(`管理服务启动失败（${error.code || '未知错误'}）。`)
      process.exitCode = 1
    })
    server.listen(port, LOOPBACK_HOST, () => {
      console.log(`校园留言管理（仅限本机或 SSH 隧道）：http://${LOOPBACK_HOST}:${port}/`)
    })
  } catch (error) {
    console.error(`管理服务配置无效：${error.message}`)
    process.exitCode = 1
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) run()
