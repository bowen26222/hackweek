import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { createReadStream } from 'node:fs'
import { realpathSync } from 'node:fs'
import { realpath, stat } from 'node:fs/promises'
import { createServer as createHttpServer } from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { SocialError, SocialService } from './social.mjs'
import { BingyanLoginError } from './bingyan-login.mjs'

const DEFAULT_PORT = 8766
const LOOPBACK_HOST = '127.0.0.1'
const UPSTREAM_ORIGIN = 'https://open-api.bingyan.net'
const MODULE_DIRECTORY = path.dirname(fileURLToPath(import.meta.url))

const MIME_TYPES = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.glb', 'model/gltf-binary'],
  ['.hdr', 'image/vnd.radiance'],
  ['.png', 'image/png'],
  ['.json', 'application/json; charset=utf-8'],
  ['.geojsonseq', 'application/x-ndjson; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.ico', 'image/x-icon'],
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.webp', 'image/webp'],
  ['.woff', 'font/woff'],
  ['.woff2', 'font/woff2'],
  ['.ttf', 'font/ttf'],
  ['.otf', 'font/otf'],
  ['.wasm', 'application/wasm'],
  ['.npz', 'application/octet-stream'],
])

class HttpError extends Error {
  constructor(status, code, message, retryAfter) {
    super(message)
    this.status = status
    this.code = code
    this.retryAfter = retryAfter
  }
}

function isInside(parent, candidate) {
  const relative = path.relative(parent, candidate)
  return relative === '' || (
    relative !== '..' &&
    !relative.startsWith(`..${path.sep}`) &&
    !path.isAbsolute(relative)
  )
}

function communityOrigin(value, community) {
  if (value === undefined) return null
  if (!community) throw new Error('--origin 仅可用于 --community 共享站点。')
  const url = new URL(value)
  if (url.protocol !== 'https:' || (value !== url.origin && value !== `${url.origin}/`)) {
    throw new Error('--origin 必须是完整的 HTTPS 站点源，如 https://campus.example。')
  }
  return url.origin
}

function requestOrigin(value, community, publicOrigin) {
  if (typeof value !== 'string' || !value || /[\s\\/@#?]/.test(value)) return null
  try {
    // Only an explicitly configured TLS reverse proxy changes the scheme.
    // Never derive the trusted origin from client-supplied forwarding headers.
    const url = new URL(`${publicOrigin ? 'https' : 'http'}://${value}`)
    if (
      url.username || url.password || url.pathname !== '/' || url.search || url.hash ||
      (!community && !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname))
    ) return null
    return publicOrigin && url.origin !== publicOrigin ? null : url.origin
  } catch {
    return null
  }
}

function isIndexPath(pathname) {
  return pathname === '/' || pathname === '/index.html'
}

function checkRequestBoundary(request, { community, publicOrigin, pathname, requireOrigin }) {
  const expected = requestOrigin(request.headers.host, community, publicOrigin)
  if (!expected) {
    throw new HttpError(403, 'forbidden', community ? '请求主机无效。' : '仅允许通过本机回环地址访问。')
  }

  const fetchSite = request.headers['sec-fetch-site']
  if (fetchSite && !['same-origin', 'none'].includes(fetchSite.toLowerCase())) {
    // Following an external link to the public app is a navigation, not an API call.
    const publicEntry = community && isIndexPath(pathname) && request.method === 'GET' &&
      request.headers['sec-fetch-mode'] === 'navigate' && request.headers['sec-fetch-dest'] === 'document'
    if (!publicEntry) throw new HttpError(403, 'forbidden', '仅允许同源请求。')
  }

  const origin = request.headers.origin
  if (!origin) {
    if (requireOrigin) throw new HttpError(403, 'forbidden', '写入请求必须携带同源 Origin。')
    return
  }

  if (origin !== expected) {
    throw new HttpError(403, 'forbidden', '仅允许同源请求。')
  }
}

function parseRequestTarget(rawTarget) {
  if (
    typeof rawTarget !== 'string' || rawTarget.length > 8192 ||
    !rawTarget.startsWith('/') || rawTarget.startsWith('//') || rawTarget.includes('#')
  ) {
    throw new HttpError(400, 'bad_request', '请求地址无效。')
  }

  const rawPath = rawTarget.split('?', 1)[0]
  let pathname
  try {
    pathname = decodeURIComponent(rawPath)
  } catch {
    throw new HttpError(400, 'bad_request', '请求地址编码无效。')
  }

  const segments = pathname.split('/')
  if (
    /[\\:*?"<>|\u0000-\u001f\u007f]/.test(pathname) ||
    segments.some((segment) => segment === '.' || segment === '..')
  ) {
    throw new HttpError(400, 'bad_request', '请求路径无效。')
  }

  const url = new URL(rawTarget, 'http://localhost')
  if (url.origin !== 'http://localhost') {
    throw new HttpError(400, 'bad_request', '请求地址无效。')
  }
  return { pathname, searchParams: url.searchParams }
}

function sendJson(request, response, status, payload, extraHeaders = {}) {
  const body = Buffer.from(JSON.stringify(payload))
  response.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': body.length,
    'Cache-Control': 'no-store',
    ...extraHeaders,
  })
  response.end(request.method === 'HEAD' ? undefined : body)
}

function sendError(request, response, error) {
  const detail = { code: error.code, message: error.message }
  const headers = {}
  if (error.retryAfter !== undefined) {
    detail.retryAfter = error.retryAfter
    headers['Retry-After'] = String(error.retryAfter)
  }
  sendJson(request, response, error.status, { error: detail }, headers)
}

function validDate(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false
  const parsed = new Date(`${value}T00:00:00Z`)
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value
}

function upstreamFailure(response) {
  const retryValue = Number(response.headers.get('retry-after'))
  const retryAfter = Number.isInteger(retryValue) && retryValue >= 0 && retryValue <= 86400
    ? retryValue
    : undefined

  switch (response.status) {
    case 400:
      return new HttpError(400, 'upstream_rejected', '请求未被接受，请检查查询条件。')
    case 401:
      return new HttpError(401, 'unauthorized', '授权已失效，请重新连接。')
    case 403:
      return new HttpError(403, 'insufficient_scope', '当前账号缺少读取权限，请重新授权。')
    case 404:
      return new HttpError(404, 'not_synced', '尚未同步所需数据，请先在 Hustoday 中同步。')
    case 429:
      return new HttpError(429, 'rate_limited', '请求过于频繁，请稍后重试。', retryAfter)
    case 503:
      return new HttpError(503, 'upstream_unavailable', '服务暂时不可用，请稍后重试。', retryAfter)
    default:
      return new HttpError(502, 'upstream_error', '返回的数据格式异常。')
  }
}

async function fetchUpstream(fetchImpl, apiKey, pathname) {
  if (!apiKey) {
    throw new HttpError(503, 'live_unavailable', '本机未启用实时查询。')
  }
  if (typeof fetchImpl !== 'function') {
    throw new HttpError(502, 'upstream_unreachable', '当前运行环境不支持在线查询。')
  }

  let upstream
  try {
    upstream = await fetchImpl(`${UPSTREAM_ORIGIN}${pathname}`, {
      method: 'GET',
      headers: {
        Accept: 'application/json',
        Authorization: `Bearer ${apiKey}`,
      },
      redirect: 'error',
    })
  } catch {
    throw new HttpError(502, 'upstream_unreachable', '暂时无法连接，请检查网络。')
  }

  if (upstream.status !== 200) throw upstreamFailure(upstream)

  try {
    return await upstream.json()
  } catch {
    throw new HttpError(502, 'upstream_invalid_response', '无法读取返回的数据。')
  }
}

const execute = promisify(execFile)

async function runBingyan(args) {
  // Non-interactive: the official CLI holds the device code and refresh tokens.
  const { stdout } = await execute(process.env.BINGYAN_CLI || 'bingyan', args, {
    windowsHide: true, timeout: 20000, maxBuffer: 4 * 1024 * 1024, encoding: 'utf8',
  })
  try {
    return JSON.parse(stdout)
  } catch {
    throw new HttpError(502, 'invalid_result', '本机授权工具返回异常，请检查版本。')
  }
}

async function callCli(cli, args) {
  try {
    return await cli(args)
  } catch (error) {
    if (error instanceof HttpError) throw error
    if (error.code === 'ENOENT') {
      throw new HttpError(503, 'cli_missing', '未找到本机授权工具，请按「连接指南」安装后重试。')
    }
    if (error.killed) throw new HttpError(504, 'timeout', '连接超时，请稍后重试。')
    // Never echo CLI stderr: it can include private account data and request identifiers.
    let code
    try {
      code = JSON.parse(error.stderr).error?.code
    } catch {
      throw new HttpError(502, 'cli_failure', '本机授权工具运行失败，请检查网络和工具版本。')
    }
    switch (code) {
      case 'not_found':
        throw new HttpError(404, 'not_synced', '尚未同步数据。')
      case 'insufficient_scope': case 'permission_denied':
        throw new HttpError(403, 'insufficient_scope', '请重新授权读取个人资料和课表。')
      case 'not_authenticated': case 'unauthorized': case 'expired': case 'token_expired': case 'expired_token':
        throw new HttpError(401, 'authorization_required', '授权已失效，请重新连接。')
      case 'rate_limit_exceeded': case 'rate_limited':
        throw new HttpError(429, 'rate_limited', '请求过于频繁，请稍后再试。')
      case 'upstream_unavailable':
        throw new HttpError(503, 'upstream_unavailable', '服务暂时不可用，请稍后重试。')
      case 'validation_error':
        throw new HttpError(400, 'upstream_rejected', '请求未被接受，请检查日期范围。')
      default:
        throw new HttpError(502, 'cli_failure', '暂时无法完成请求，请稍后重试。')
    }
  }
}

async function connectAccount(cli) {
  const scopes = ['profile:self:read', 'schedule:self:read']
  let status
  try {
    status = await callCli(cli, ['auth', 'status', '--verify', '--json'])
  } catch (error) {
    if (error.status !== 401) throw error
  }
  if (status?.status === 'connected' && scopes.every(scope => status.scopes?.includes(scope))) {
    return status
  }
  return callCli(cli, ['auth', 'login', '--scope', scopes.join(','), '--json'])
}

async function bingyanImport(operation, query, { apiKey, fetchImpl, cli }) {
  const read = (path, args) => apiKey ? fetchUpstream(fetchImpl, apiKey, path) : callCli(cli, args)
  if (operation === 'connect' && !apiKey) {
    const auth = await connectAccount(cli)
    if (auth?.status === 'pending') {
      if (!/^https:\/\/(?:account\.hust\.online|open\.bingyan\.net)\//.test(auth.verification_uri) ||
          typeof auth.user_code !== 'string' || !Number.isFinite(Date.parse(auth.expires_at))) {
        throw new HttpError(502, 'invalid_auth', '授权地址或验证码无效。')
      }
      return { status: 'pending', verificationUri: auth.verification_uri, userCode: auth.user_code, expiresAt: auth.expires_at }
    }
  }
  const from = query.get('from'), to = query.get('to')
  if (operation === 'schedule' && (!validDate(from) || !validDate(to) || from > to ||
      Date.parse(to) - Date.parse(from) >= 200 * 86400000)) {
    throw new HttpError(400, 'bad_dates', '请选择连续 1–200 天的日期范围。')
  }
  const profile = await read('/v1/me', ['profile', 'get'])
  const nickname = profile?.nickname || '个人账号'
  if (operation === 'connect' || operation === 'terms') {
    const result = await read('/v1/schedule/terms', ['schedule', 'list-terms'])
    if (!Array.isArray(result?.terms)) throw new HttpError(502, 'invalid_terms', '无法读取学期列表。')
    const terms = result.terms.map(term => ({
      name: term.name, start: term.start_date, end: term.end_date, current: term.current,
    }))
    return { status: 'connected', nickname, terms }
  }
  let result
  try {
    result = await read(`/v1/schedule/days?from=${from}&to=${to}`,
      ['schedule', 'list-days', '--from', from, '--to', to])
  } catch (error) {
    if (error.code !== 'not_synced') throw error
    throw new HttpError(404, 'schedule_not_synced', '尚未上传课表。请在 Hustoday App 的「设置 → 课表云同步」上传学期课表，再刷新学期。')
  }
  // A partial or invalid upstream response must never replace the user's last good import.
  const invalid = () => new HttpError(502, 'invalid_schedule', '课表日期不完整或记录格式异常，请重新同步。')
  if (!Array.isArray(result?.days) || result.days.length !== 1 + (Date.parse(to) - Date.parse(from)) / 86400000) throw invalid()
  const seen = new Set()
  const entry = (item, lesson) => {
    const title = lesson ? item?.course : item?.name
    if (typeof title !== 'string' || !title.trim()) throw invalid()
    const {start_time, end_time, location} = item
    if (start_time && end_time) {
      const clock = /^(?:[01]\d|2[0-3]):[0-5]\d/
      if (typeof start_time !== 'string' || typeof end_time !== 'string' ||
          !clock.test(start_time) || !clock.test(end_time) || start_time.slice(0,5) >= end_time.slice(0,5)) throw invalid()
    }
    if (lesson && location != null && typeof location !== 'string') throw invalid()
    return lesson ? {course:title,start_time,end_time,location} : {name:title,start_time,end_time}
  }
  const days = result.days.map(day => {
    if (!validDate(day?.date) || day.date < from || day.date > to || seen.has(day.date) ||
        typeof day.in_term !== 'boolean' || !Array.isArray(day.lessons) || !Array.isArray(day.events)) throw invalid()
    seen.add(day.date)
    return {date:day.date, in_term:day.in_term,
      lessons:day.lessons.map(item => entry(item,true)), events:day.events.map(item => entry(item,false))}
  })
  return { nickname, days }
}

async function publicFile(root, pathname) {
  let base
  let candidate
  let isIndex = false

  if (isIndexPath(pathname)) {
    base = root
    candidate = path.join(root, 'index.html')
    isIndex = true
  } else {
    const match = /^\/(assets|static|icons)\/(.+)$/.exec(pathname)
    if (!match) return null
    base = path.join(root, match[1])
    candidate = path.resolve(root, `.${pathname}`)
  }

  const segments = pathname.split('/').filter(Boolean)
  if (segments.some((segment) => segment.startsWith('.')) || !isInside(base, candidate)) {
    return null
  }

  try {
    const canonicalBase = await realpath(base)
    if (!isIndex && canonicalBase !== base) return null

    const canonicalFile = await realpath(candidate)
    if (!isInside(canonicalBase, canonicalFile)) return null
    if (isIndex && canonicalFile !== candidate) return null

    const targetSegments = path.relative(canonicalBase, canonicalFile).split(path.sep)
    if (targetSegments.some((segment) => segment.startsWith('.'))) return null

    const mime = MIME_TYPES.get(path.extname(canonicalFile).toLowerCase())
    if (!mime) return null

    const info = await stat(canonicalFile)
    if (!info.isFile()) return null
    return { file: canonicalFile, mime, size: info.size }
  } catch {
    return null
  }
}

async function serveStatic(request, response, root, pathname) {
  const file = await publicFile(root, pathname)
  if (!file) throw new HttpError(404, 'not_found', '文件不存在。')

  response.writeHead(200, {
    'Content-Type': file.mime,
    'Content-Length': file.size,
    'Cache-Control': 'no-cache',
  })
  if (request.method === 'HEAD') {
    response.end()
    return
  }

  const stream = createReadStream(file.file)
  stream.on('error', () => response.destroy())
  stream.pipe(response)
}

// Only public course facts can reach the atlas. Class notes, teachers, reviews
// and enrollment data must never flow through the map's lookup endpoint.
async function coursePage(search, fetchImpl, apiKey) {
  const keyword = search.get('keyword')?.trim()
  const type = search.get('type')
  const page = Number(search.get('page') ?? 1)
  if (!keyword || [...keyword].length > 50 || !['pe','me','re','le','phy'].includes(type) ||
      !Number.isInteger(page) || page < 1 || page > 1000) {
    throw new HttpError(400, 'invalid_query', '请输入课程类别和 1 至 50 个字符的关键词。')
  }
  const params = new URLSearchParams({ keyword, type, page: String(page), page_size: '50' })
  const data = await fetchUpstream(fetchImpl, apiKey, `/v1/courses/search?${params}`)
  if (!Array.isArray(data?.items) || data.page !== page || typeof data.has_more !== 'boolean') {
    throw new HttpError(502, 'upstream_invalid_response', '未收到有效的课程列表。')
  }
  const rows = new Map()
  for (const course of data.items) {
    if (course.type !== type || typeof course.name !== 'string' || !course.name.trim()) continue
    // The live re group also contains 思政选修课 and 中国语文, including unrelated titles.
    if (type === 're' && (course.category ? course.category !== '体育选课' : /中国语文|思政/.test(course.name))) continue
    const meetings = (course.classes ?? []).flatMap(c => c.meetings ?? []).filter(m => m.address?.trim())
    for (const meeting of meetings.length ? meetings : [{}]) {
      const address = meeting.address?.trim() || ''
      const row = { type, title: course.name, location: /^(以课程为准|待通知)$/.test(address) ? '' : address,
        campus: course.campus || '', area: meeting.area === '其他' ? '' : meeting.area || '', online: course.online === true }
      rows.set(JSON.stringify(row), row)
    }
  }
  return { page, hasMore: data.has_more, offerings: [...rows.values()] }
}

function createHandler({ root, apiKey, fetchImpl, cli, community, publicOrigin, getSocialService }) {
  return async (request, response) => {
    response.setHeader('X-Content-Type-Options', 'nosniff')
    response.setHeader('Referrer-Policy', 'same-origin')
    response.setHeader('Cross-Origin-Resource-Policy', 'same-origin')

    try {
      const { pathname, searchParams } = parseRequestTarget(request.url)
      const isSocial = pathname === '/api/social' || pathname.startsWith('/api/social/')
      const isSocialWrite = isSocial && ['POST', 'PUT'].includes(request.method)
      const personal = /^\/api\/bingyan\/(connect|terms|schedule)$/.exec(pathname)
      if (personal && community) throw new HttpError(404, 'not_found', '共享站点不提供个人授权，请使用本机版。')
      checkRequestBoundary(request, { community, publicOrigin, pathname, requireOrigin: isSocialWrite || Boolean(personal) })
      if (personal) {
        if (request.method !== 'POST') throw new HttpError(405, 'method_not_allowed', '请使用 POST。')
        const result = await bingyanImport(personal[1], searchParams, { apiKey, fetchImpl, cli })
        sendJson(request, response, 200, result)
        return
      }

      if (isSocial) {
        const schedule = /^\/api\/social\/schedule\/(terms|schedule)$/.exec(pathname)
        if (schedule) {
          if (request.method !== 'POST') throw new HttpError(405,'method_not_allowed','请使用 POST。')
          const service = getSocialService()
          const grant = service.scheduleGrant(request)
          const importing = schedule[1] === 'schedule'
          const revision = importing ? service.scheduleRevision(request) : null
          try {
            const result = await bingyanImport(schedule[1],searchParams,{apiKey:grant.token,fetchImpl})
            if (service.scheduleGrant(request) !== grant) throw new HttpError(403,'account_changed','课表授权已更新。')
            if (importing) {
              result.savedAt = service.saveSchedule(request,revision,searchParams.get('from'),searchParams.get('to'),result.days)
            }
            sendJson(request,response,200,result)
          } catch (error) {
            if (error.status === 401 || error.code === 'insufficient_scope') grant.expires = 0
            throw error
          }
          return
        }
        if (community && !publicOrigin && !requestOrigin(request.headers.host, false, null) &&
            pathname.startsWith('/api/social/bingyan/')) {
          throw new HttpError(403, 'https_required', '请通过 HTTPS 或本机地址登录。')
        }
        const result = await getSocialService().handle(request, pathname, searchParams)
        if (result.image) {
          response.writeHead(result.status, {
            'Content-Type': result.mime,
            'Content-Length': result.image.byteLength,
            'Cache-Control': 'private, no-store',
            'Content-Security-Policy': "default-src 'none'; sandbox",
          })
          response.end(request.method === 'HEAD' ? undefined : result.image)
          return
        }
        sendJson(request, response, result.status, result.payload, result.headers)
        return
      }

      if (community && ['/api/status', '/api/me', '/api/day', '/api/courses'].includes(pathname)) {
        throw new HttpError(404, 'not_found', '接口不存在。')
      }

      if (!['GET', 'HEAD'].includes(request.method)) {
        throw new HttpError(405, 'method_not_allowed', '仅支持 GET 和 HEAD 请求。')
      }

      if (pathname === '/api/status') {
        sendJson(request, response, 200, { available: Boolean(apiKey) })
        return
      }
      if (pathname === '/api/me') {
        const data = await fetchUpstream(fetchImpl, apiKey, '/v1/me')
        sendJson(request, response, 200, data)
        return
      }
      if (pathname === '/api/courses') {
        sendJson(request, response, 200, await coursePage(searchParams, fetchImpl, apiKey))
        return
      }
      if (pathname === '/api/day') {
        const dates = searchParams.getAll('date')
        if (dates.length !== 1 || !validDate(dates[0])) {
          throw new HttpError(400, 'invalid_date', 'date 须为有效的 YYYY-MM-DD 日期。')
        }
        const query = `?from=${dates[0]}&to=${dates[0]}`
        const data = await fetchUpstream(fetchImpl, apiKey, `/v1/schedule/days${query}`)
        sendJson(request, response, 200, data)
        return
      }
      if (pathname === '/api' || pathname.startsWith('/api/')) {
        throw new HttpError(404, 'not_found', '接口不存在。')
      }

      await serveStatic(request, response, root, pathname)
    } catch (error) {
      if (response.headersSent) {
        response.destroy()
        return
      }
      if (error instanceof HttpError || error instanceof SocialError || error instanceof BingyanLoginError) {
        if (error.status === 405) response.setHeader('Allow', error.allow || 'GET, HEAD')
        sendError(request, response, error)
        return
      }
      sendError(request, response, new HttpError(500, 'internal_error', '本机服务暂时无法处理请求。'))
    }
  }
}

/**
 * Create an unlistened server. Social storage opens lazily on its first request.
 * Only validated imports from an authenticated account are persisted, never the host's CLI data.
 */
export function createServer(options = {}) {
  const {
    root = MODULE_DIRECTORY,
    fetchImpl = globalThis.fetch,
    community = false,
    socialDir,
    now,
  } = options
  const publicRoot = realpathSync(path.resolve(root))
  const publicOrigin = communityOrigin(options.origin, community)
  const configuredKey = community
    ? null
    : options.apiKey === undefined ? process.env.BINGYAN_API_KEY : options.apiKey
  const key = typeof configuredKey === 'string' && configuredKey.trim() ? configuredKey.trim() : null
  let socialService
  const getSocialService = () => {
    if (!socialService) {
      socialService = new SocialService({
        root: publicRoot,
        dataDir: socialDir,
        loginFetch: options.loginFetch,
        secure: Boolean(publicOrigin),
        now,
      })
    }
    return socialService
  }
  const server = createHttpServer(createHandler({
    root: publicRoot,
    apiKey: key,
    fetchImpl,
    cli: options.cli ?? runBingyan,
    community: Boolean(community),
    publicOrigin,
    getSocialService,
  }))
  server.on('close', () => {
    if (socialService) socialService.close()
  })
  return server
}

function cliArguments(argv) {
  const options = {
    port: DEFAULT_PORT,
    root: MODULE_DIRECTORY,
    host: LOOPBACK_HOST,
    community: false,
    help: false,
  }
  for (let index = 0; index < argv.length; index += 1) {
    const argument = argv[index]
    if (argument === '--help' || argument === '-h') {
      options.help = true
    } else if (argument === '--community') {
      options.community = true
    } else if (argument === '--origin' || argument.startsWith('--origin=')) {
      options.origin = argument === '--origin' ? argv[++index] : argument.slice('--origin='.length)
      if (!options.origin) throw new Error('--origin 需要一个 HTTPS 站点源。')
    } else if (argument === '--host' || argument.startsWith('--host=')) {
      const value = argument === '--host' ? argv[++index] : argument.slice('--host='.length)
      if (!value || /\s/.test(value)) throw new Error('--host 需要一个有效主机名或 IP 地址。')
      options.host = value
    } else if (argument === '--port' || argument.startsWith('--port=')) {
      const value = argument === '--port' ? argv[++index] : argument.slice('--port='.length)
      if (!/^\d+$/.test(value || '')) throw new Error('--port 需要 1–65535 的整数。')
      options.port = Number(value)
      if (options.port < 1 || options.port > 65535) throw new Error('--port 需要 1–65535 的整数。')
    } else if (argument === '--root' || argument.startsWith('--root=')) {
      const value = argument === '--root' ? argv[++index] : argument.slice('--root='.length)
      if (!value) throw new Error('--root 需要一个目录。')
      options.root = path.resolve(value)
    } else {
      throw new Error(`未知参数：${argument}`)
    }
  }
  if (!options.community && !['127.0.0.1', 'localhost', '::1'].includes(options.host)) {
    throw new Error('非回环 --host 必须同时显式使用 --community。')
  }
  return options
}

const USAGE = `用法：node serve.mjs [--port N] [--root directory]
共享站点：node serve.mjs --community --host 0.0.0.0 --port 8767
HTTPS 反向代理：node serve.mjs --community --origin https://campus.example --port 8767
默认端口 8766；私有模式仅监听回环地址。`

function runCli() {
  let options
  try {
    options = cliArguments(process.argv.slice(2))
  } catch (error) {
    console.error(`${error.message}\n${USAGE}`)
    process.exitCode = 1
    return
  }
  if (options.help) {
    console.log(USAGE)
    return
  }

  let server
  try {
    server = createServer({ root: options.root, community: options.community, origin: options.origin })
  } catch (error) {
    console.error(error.code === 'ENOENT' ? '未找到 Web 包，请先运行 npm run build。' : `启动配置无效：${error.message}`)
    process.exitCode = 1
    return
  }
  server.on('error', (error) => {
    console.error(`服务启动失败（${error.code || '未知错误'}）。`)
    process.exitCode = 1
  })
  server.listen(options.port, options.host, () => {
    console.log(`Life in Hust · 活在华科大：${options.origin || `http://${options.host}:${options.port}/`}`)
    if (options.community) {
      console.log('社区模式：个人冰岩代理与密钥读取已禁用；社交数据由所有浏览器会话共享。')
    } else {
      console.log(`仅限本机；校园留言使用本机数据库，个人冰岩课表：${process.env.BINGYAN_API_KEY?.trim() ? 'API Key' : '按需使用本机 CLI 授权'}。`)
    }
  })
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  runCli()
}
