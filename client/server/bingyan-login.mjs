import { createHash, createPublicKey, verify } from 'node:crypto'

// Public metadata: https://open-api.bingyan.net/.well-known/oauth-protected-resource
// https://hustapp-api.hust.online/.well-known/openid-configuration
const ISSUER = 'https://hustapp-api.hust.online'
const RESOURCE = 'https://open-api.bingyan.net'
const DEVICE_GRANT = 'urn:ietf:params:oauth:grant-type:device_code'

export class BingyanLoginError extends Error {
  constructor(status, code, message) {
    super(message)
    this.status = status
    this.code = code
  }
}

const invalid = () => new BingyanLoginError(502, 'invalid_identity', '未能验证账号，请重新授权。')
const expired = () => new BingyanLoginError(410, 'expired_login', '授权已过期，请重试。')
const unavailable = () => new BingyanLoginError(503, 'login_unavailable', '暂时无法连接授权服务，请重试。')
const seconds = (value, fallback) => Number.isSafeInteger(value) && value > 0 ? value : fallback

function verificationLink(data) {
  let url
  try { url = new URL(data.verification_uri_complete || data.verification_uri) }
  catch { throw invalid() }
  if (url.origin !== 'https://account.hust.online' || url.pathname !== '/device' || url.username || url.password) throw invalid()
  return url.href
}

function parseClaim(encoded) {
  try { return JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8')) }
  catch { throw invalid() }
}

export class BingyanLogin {
  constructor({ fetchImpl, now, clientId }) {
    this.fetch = fetchImpl
    this.now = now
    this.clientId = clientId
    this.pending = new Map()
    this.attempts = new Map()
  }

  async request(url, options = {}) {
    try {
      const response = await this.fetch(url, { ...options, redirect:'error', signal:AbortSignal.timeout(6500) })
      const data = await response.json()
      if (response.status === 429) throw new BingyanLoginError(429, 'rate_limited', '请求过于频繁，请稍后再试。')
      if (response.status >= 500 || !data) throw unavailable()
      if (!response.ok && !data.error) throw invalid()
      return data
    } catch (error) {
      if (error instanceof BingyanLoginError) throw error
      throw unavailable()
    }
  }

  async identity(data) {
    // Accept only the issuer's own token response, never browser-supplied tokens or profile fields.
    if (!data.access_token || typeof data.access_token !== 'string') throw invalid()
    const headers = { Authorization:`Bearer ${data.access_token}` }
    let claims
    if (data.id_token) {
      if (typeof data.id_token !== 'string') throw invalid()
      const parts = data.id_token.split('.')
      if (parts.length !== 3) throw invalid()
      const [head, body, signature] = parts
      const header = parseClaim(head)
      if (header?.alg !== 'RS256' || !header.kid) throw invalid()
      const jwks = await this.request(`${ISSUER}/.well-known/jwks.json`)
      const key = jwks.keys?.find(k => k.kid === header.kid && k.kty === 'RSA' && k.use === 'sig' && k.alg === 'RS256')
      if (!key || !verify('RSA-SHA256', Buffer.from(`${head}.${body}`), createPublicKey({ key, format:'jwk' }), Buffer.from(signature,'base64url'))) throw invalid()
      claims = parseClaim(body)
      const audience = Array.isArray(claims?.aud) ? claims.aud : [claims?.aud]
      const now = this.now() / 1000
      if (claims?.iss !== ISSUER || !audience.includes(this.clientId) ||
          ((audience.length > 1 || claims.azp != null) && claims.azp !== this.clientId) ||
          !Number.isFinite(claims.exp) || claims.exp <= now || !Number.isFinite(claims.iat) || claims.iat > now + 60 || claims.nbf > now + 60) throw invalid()
    } else {
      claims = await this.request(`${ISSUER}/api/oidc/userinfo`, {headers})
    }
    if (typeof claims?.sub !== 'string' || !claims.sub.trim() || claims.error) throw invalid()
    let nickname = claims.nickname
    if (typeof nickname !== 'string' || !nickname.trim()) {
      const profile = await this.request(`${RESOURCE}/v1/me`, {headers})
      nickname = profile.nickname
    }
    if (typeof nickname !== 'string' || !nickname.trim()) throw invalid()
    return { subject:createHash('sha256').update(`${ISSUER}\0${claims.sub}`).digest('hex'), username:nickname.trim() }
  }

  async start(key, ip, schedule, subject) {
    const now = this.now()
    for (const [k, item] of this.pending) if (item.expiry <= now) this.pending.delete(k)
    for (const [host, item] of this.attempts) if (item.until <= now) this.attempts.delete(host)
    const attempts = this.attempts.get(ip) ?? { count:0, until:now + 60_000 }
    if (attempts.count >= 30 || this.pending.size >= 256) {
      throw new BingyanLoginError(429, 'rate_limited', '请求过于频繁，请稍后再试。')
    }
    attempts.count++
    this.attempts.set(ip, attempts)
    const data = await this.request(`${ISSUER}/api/oidc/device_authorization`, {
      method:'POST', body:new URLSearchParams({client_id:this.clientId, resource:RESOURCE,
        scope:'openid profile profile:self:read' + (schedule ? ' schedule:self:read' : '')}),
    })
    if (data.error || typeof data.device_code !== 'string' || !data.device_code || typeof data.user_code !== 'string' || !data.user_code || !seconds(data.expires_in,0)) throw invalid()
    const expiry = now + Math.min(data.expires_in, 900) * 1000
    const challenge = {status:'pending', verificationUri:verificationLink(data), userCode:data.user_code, expiresAt:new Date(expiry).toISOString()}
    const interval = seconds(data.interval,5)
    this.pending.set(key, {challenge, code:data.device_code, expiry, interval, next:0, checking:false, schedule, subject})
    return {...challenge, retryAfter:interval}
  }

  cancel(key) { this.pending.delete(key) }

  async check(key, userCode) {
    const item = this.pending.get(key)
    if (!item || item.challenge.userCode !== userCode) throw expired()
    const now = this.now()
    if (item.expiry <= now) {
      this.cancel(key)
      throw expired()
    }
    const pending = () => ({...item.challenge, retryAfter:Math.max(1, Math.ceil((item.next - this.now()) / 1000))})
    if (item.checking || now < item.next) return pending()
    item.checking = true
    try {
      const data = await this.request(`${ISSUER}/api/oidc/token`, {
        method:'POST', body:new URLSearchParams({client_id:this.clientId, grant_type:DEVICE_GRANT, device_code:item.code, resource:RESOURCE}),
      })
      if (data.error === 'authorization_pending' || data.error === 'slow_down') {
        if (data.error === 'slow_down') item.interval += 5
        item.next = this.now() + item.interval * 1000
        return pending()
      }
      if (data.error === 'expired_token') throw expired()
      if (data.error === 'access_denied') throw new BingyanLoginError(403,'access_denied','已拒绝授权。')
      if (data.error) throw invalid()
      const account = await this.identity(data)
      if (item.subject && item.subject !== account.subject) {
        throw new BingyanLoginError(403, 'account_changed', '授权账号与当前账号不同，请使用同一账号。')
      }
      if (item.schedule) {
        if (typeof data.scope === 'string' && !data.scope.split(/\s+/).includes('schedule:self:read')) {
          throw new BingyanLoginError(403, 'scope_missing', '未授予课表读取权限。')
        }
        account.grant = {token:data.access_token, expires:this.now() + Math.min(3600, seconds(data.expires_in,3600)) * 1000}
        account.upgrade = Boolean(item.subject)
      }
      if (item.expiry <= this.now() || this.pending.get(key) !== item) throw expired()
      this.cancel(key)
      return account
    } catch (error) {
      this.cancel(key)
      throw error
    } finally {
      item.checking = false
    }
  }
}
