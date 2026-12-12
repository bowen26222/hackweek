import { createHash, randomBytes, randomUUID } from 'node:crypto'
import { BingyanLogin } from './bingyan-login.mjs'
import { eventProblem } from './personal-event.ts'
import { moderateText } from './moderation.mjs'
import { existsSync, mkdirSync, readFileSync, realpathSync } from 'node:fs'
import { homedir } from 'node:os'
import path from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import decodeJpeg from 'jpeg-js/lib/decoder.js'
import { postPlaceId, publicFix } from './post-location.ts'

const COOKIE_NAME = 'campus_social_login'
const COOKIE_MAX_AGE = 60 * 60 * 24 * 7
const MAX_BODY_BYTES = 8192
const MAX_IMAGE_BYTES = 1024 * 1024
const MAX_IMAGE_EDGE = 1600
const MAX_CONTENT_CHARACTERS = 180
const DAY = 86_400_000
const FEED_WINDOW_MS = 7 * DAY
const BEIJING_OFFSET = 8 * 3600_000
const POST_COOLDOWN_MS = 1500

// Only the sibling manifest can opt in. Ancestor manifests belong to source or
// trial checkouts; malformed or unreadable release metadata must not fail open.
function readCampusRelease() {
  try {
    const manifest = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8'))
    return manifest.campusRelease === true
  } catch (error) {
    if (error?.code === 'ENOENT') return false
    throw error
  }
}

const CAMPUS_RELEASE = readCampusRelease()

export class SocialError extends Error {
  constructor(status, code, message, { retryAfter, allow } = {}) {
    super(message)
    this.status = status
    this.code = code
    this.retryAfter = retryAfter
    this.allow = allow
  }
}

function isInside(parent, candidate) {
  const relative = path.relative(parent, candidate)
  return relative === '' || (
    relative !== '' &&
    relative !== '..' &&
    !relative.startsWith(`..${path.sep}`) &&
    !path.isAbsolute(relative)
  )
}

export function defaultSocialDirectory(environment = process.env) {
  if (environment.CAMPUS_SOCIAL_DIR?.trim()) {
    return path.resolve(environment.CAMPUS_SOCIAL_DIR.trim())
  }

  const directory = CAMPUS_RELEASE ? 'social-release' : 'social'
  if (process.platform === 'win32') {
    const base = environment.LOCALAPPDATA || environment.APPDATA || path.join(homedir(), 'AppData', 'Local')
    return path.join(base, 'HustCampusAtlas', directory)
  }
  if (process.platform === 'darwin') {
    return path.join(homedir(), 'Library', 'Application Support', 'HustCampusAtlas', directory)
  }
  const base = environment.XDG_DATA_HOME || path.join(homedir(), '.local', 'share')
  return path.join(base, 'hust-campus-atlas', directory)
}

function readPlaces(root) {
  const catalogPath = path.join(root, 'static', 'data', 'catalog.json')
  let catalog
  try {
    catalog = JSON.parse(readFileSync(catalogPath, 'utf8'))
  } catch {
    throw new Error('无法读取校园地标目录。')
  }
  if (!Array.isArray(catalog.places)) throw new Error('校园地标目录无效。')
  const ids = catalog.places.map((place) => place?.id)
  if (!ids.length || ids.some((id) => typeof id !== 'string' || !id) || new Set(ids).size !== ids.length) {
    throw new Error('校园地标目录无效。')
  }
  return new Map(catalog.places.map(place => [place.id, place]))
}

// Longest phrases win so "不推荐" isn't counted as "推荐". A concluding
// contrast or an explicit verdict matters more than an incidental adjective.
const negative = /不太?好[吃喝]|不怎么好[吃喝]|不[再会想]?(?:推荐|回购|值得|满意|建议|划算|新鲜)|不值|不行|难[吃喝闻]|踩雷|避雷|差评|失望|糟糕|恶心|别[去吃买点]|再也不|吃坏|拉肚子|腹泻|不卫生|脏|虫子|变质|没熟|齁[咸甜]|太[咸甜辣贵油腻慢差少]|油腻|排队太久|性价比低|分量少|[很真太]差|一般般|难以下咽|不好|差劲|垃圾|坑人|难受|停业|闭店/
const positive = /不难[吃喝]|没[有]?踩雷|不贵|不腻|好[吃喝]|推荐|回购|值得|满意|划算|新鲜|好评|好棒|超值|实惠|真香|便宜|性价比高|分量足|美味|不错|喜欢|惊喜|必点|绝了|安利|好赞|好香/
const opinions = new RegExp(`${negative.source}|${positive.source}`, 'g')
function sentimentOf(text) {
  let score = 0
  for (const section of text.split(/但是|可是|不过|然而|但/)) {
    score *= .5
    for (const phrase of section.match(opinions) ?? []) {
      const weight = /推荐|差评|好评|避雷|别去|再也不|不卫生|拉肚子|虫子/.test(phrase) ? 3 : 1
      score += negative.test(phrase) && !/^(不难|没.*踩雷)/.test(phrase) ? -weight : weight
    }
  }
  return score < 0 ? 'negative' : 'positive'
}

// Return a real restaurant anchor, not the lecture hall where a review was written.
function diningClassifier(places) {
  const venues = new Set()
  const aliases = new Map()
  const normalize = text => text.normalize('NFKC').replace(/\s+/gu, '').toLowerCase()
  for (const place of places.values()) {
    if (!place.diningHall) continue
    venues.add(place.id)
    for (const name of [place.name, ...place.aliases ?? []]) {
      const alias = normalize(name)
      if (alias.length >= 2) aliases.set(alias, place.id)
    }
  }

  return (placeId, content) => {
    const text = normalize(content)
    if (!text) return venues.has(placeId) ? placeId : null
    // A meeting point, lost item or study spot isn't a restaurant review.
    if (/失物|招领|捡到|遗失|丢了|寻物|校园卡|寻人|招新|招聘|寻主|寻猫|拼车/.test(text)) return null
    const food = /好吃|难吃|美味|好喝|口味|味道|口感|分量|菜品|回购|性价比|套餐|窗口|档口|排队|上新|新菜|开饭|过早|早[餐饭点]|午[餐饭]|晚[餐饭]|宵夜|夜宵|小吃|烧烤|麻辣|香锅|火锅|烤肉|烧鹅|[炒盖拌卤鸡鸭肉煲]饭|米[饭粉线]|热干面|[牛拌凉拉汤炒肉]面|豆皮|馄饨|水饺|汤包|包子|豆浆|奶茶|蛋糕|咖啡|鸡腿|烤鸭|牛肉|鸡排|[块元]钱/.test(text)
    const review = negative.test(text) || positive.test(text) || /试试|味道|性价比|[0-9]元/.test(text)
    if (/集合|等你|见面|门口见|拼桌|约饭|饭搭子|一起吃/.test(text) && !review) return null
    if (!food && /自习|复习|占座|开会|打球|夜跑|讲座|演出|拍照|风景|晚霞|银杏|上课/.test(text)) return null
    if (!review && !food && !/这家|吃了|干饭|好香|菜量|好饱|饭菜/.test(text)) return null
    let mentioned = null
    for (const [alias, id] of aliases) {
      if (!text.includes(alias)) continue
      if (mentioned && mentioned !== id) return venues.has(placeId) ? placeId : null
      mentioned = id
    }
    return mentioned ?? (venues.has(placeId) ? placeId : null)
  }
}

function tokenHash(token) {
  return createHash('sha256').update(token).digest('hex')
}

function requestToken(request) {
  const header = request.headers.cookie
  if (typeof header !== 'string' || header.length > 4096) return null
  for (const part of header.split(';')) {
    const separator = part.indexOf('=')
    if (separator < 0 || part.slice(0, separator).trim() !== COOKIE_NAME) continue
    const token = part.slice(separator + 1).trim()
    return /^[A-Za-z0-9_-]{43}$/.test(token) ? token : null
  }
  return null
}

function sessionCookie(token, secure, maxAge = COOKIE_MAX_AGE) {
  return `${COOKIE_NAME}=${token}; Path=/api/social; HttpOnly; SameSite=Strict; Max-Age=${token ? maxAge : 0}${secure ? '; Secure' : ''}`
}

function characterLength(value) {
  return [...value].length
}

function parsePost(input, postMap, image = null) {
  if (!input || typeof input !== 'object' || Array.isArray(input)) {
    throw new SocialError(400, 'invalid_json', '请求正文必须是 JSON 对象。')
  }
  const fix = input.location
  const location = fix && publicFix(postMap, fix.x, fix.z, fix.virtual, fix.radius)
  if (!location || 'placeId' in input) {
    throw new SocialError(400, 'invalid_place', '需要地图范围内的自动定位，不能手动指定地点。')
  }
  if (CAMPUS_RELEASE && location.virtual) {
    throw new SocialError(403, 'virtual_location_forbidden', '正式版仅允许使用真实位置发布留言。')
  }
  if ('image' in input || 'images' in input || 'imageUrl' in input) {
    throw new SocialError(400, 'invalid_image', '请通过图片上传控件添加一张图片。')
  }
  if (typeof input.content !== 'string') {
    throw new SocialError(400, 'invalid_content', '请填写留言内容。')
  }
  const content = input.content.trim().replace(/\r\n?/g, '\n')
  if ((!content && !image) || characterLength(content) > MAX_CONTENT_CHARACTERS) {
    throw new SocialError(400, 'invalid_content', '请添加文字或一张图片，文字最多 180 字。')
  }
  return { placeId: postPlaceId(postMap, location), virtual:location.virtual, content, image }
}

function parseLike(input) {
  if (!input || typeof input !== 'object' || Array.isArray(input) || typeof input.liked !== 'boolean') {
    throw new SocialError(400, 'invalid_like', 'liked 必须是布尔值。')
  }
  return input.liked
}

async function readBytes(request, limit) {
  if (Number(request.headers['content-length']) > limit) {
    request.resume()
    throw new SocialError(413, 'payload_too_large', '请求正文过大。')
  }

  let size = 0
  const chunks = []
  for await (const chunk of request) {
    size += chunk.length
    if (size > limit) {
      throw new SocialError(413, 'payload_too_large', '请求正文过大。')
    }
    chunks.push(chunk)
  }
  return Buffer.concat(chunks, size)
}

async function readJson(request) {
  const contentType = request.headers['content-type']
  if (typeof contentType !== 'string' || !/^application\/json(?:\s*;\s*charset=utf-8)?\s*$/i.test(contentType)) {
    throw new SocialError(415, 'unsupported_media_type', '请使用 JSON 提交，带图留言请使用表单上传。')
  }
  const bytes = await readBytes(request, MAX_BODY_BYTES)
  try {
    return JSON.parse(bytes.toString('utf8'))
  } catch {
    throw new SocialError(400, 'invalid_json', '请求正文不是有效的 JSON。')
  }
}

async function readPost(request, postMap) {
  const type = request.headers['content-type'] || ''
  if (!/^multipart\/form-data\s*;/i.test(type)) return parsePost(await readJson(request), postMap)

  const bytes = await readBytes(request, MAX_BODY_BYTES + MAX_IMAGE_BYTES)
  let form
  try {
    form = await new Response(bytes, { headers: { 'Content-Type': type } }).formData()
  } catch {
    throw new SocialError(400, 'invalid_form', '无法读取图片表单。')
  }
  const image = form.get('image')
  if (!(image instanceof File) || form.getAll('image').length !== 1 ||
      form.getAll('location').length !== 1 || form.getAll('content').length > 1 ||
      [...form.keys()].some(key => !['location', 'content', 'image'].includes(key))) {
    throw new SocialError(400, 'invalid_image', '每条留言只能附带一张图片。')
  }
  if (image.size > MAX_IMAGE_BYTES) throw new SocialError(413, 'payload_too_large', '压缩后图片不得超过 1 MB。')
  if (image.type !== 'image/jpeg') throw new SocialError(415, 'invalid_image', '请上传处理后的 JPEG 图片。')
  let location
  try { location = JSON.parse(form.get('location')) }
  catch { throw new SocialError(400, 'invalid_place', '无法读取自动定位。') }
  return parsePost({ location, content: form.get('content') ?? '' }, postMap, Buffer.from(await image.arrayBuffer()))
}

// Accept the browser's re-encoded photo, never a raw camera file or a remote URL.
export function validateImage(bytes) {
  if (bytes.length < 4 || bytes.readUInt16BE(0) !== 0xffd8 || bytes.indexOf('ffd9', 0, 'hex') !== bytes.length - 2) {
    throw new SocialError(400, 'invalid_image', '图片已损坏或包含多张图片。')
  }
  let image
  try {
    image = decodeJpeg(bytes, {
      maxResolutionInMP: MAX_IMAGE_EDGE ** 2 / 1e6, maxMemoryUsageInMB: 64,
      formatAsRGBA: false, useTArray: true, tolerantDecoding: false,
    })
  } catch {
    throw new SocialError(400, 'invalid_image', '图片无法解码或尺寸过大。')
  }
  if (!image.width || !image.height || Math.max(image.width, image.height) > MAX_IMAGE_EDGE ||
      image.exifBuffer || image.comments) {
    throw new SocialError(400, 'invalid_image', '请先移除照片元数据并缩小至 1600 像素以内。')
  }
}

const POST_FIELDS = `p.id, p.managed, p.title, p.credit, p.meals, p.place_id, p.dining_place_id, p.sentiment, p.virtual, p.content, p.created_at, p.likes,
  p.author_id = :viewer AS own,
  EXISTS(SELECT 1 FROM social_images i WHERE i.post_id = p.id) AS has_image,
  (SELECT l.created_at FROM social_likes l WHERE l.post_id = p.id AND l.user_id = :viewer) AS liked_at,
  EXISTS(SELECT 1 FROM social_bookmarks b WHERE b.post_id = p.id AND b.user_id = :viewer) AS bookmarked`
const HISTORY_FIELDS = `${POST_FIELDS},p.managed=0 AND p.dining_place_id IS NULL AND p.created_at_ms<=:cutoff AS archived`

function postView(row) {
  return {
    id: row.id,
    placeId: row.place_id,
    ...(row.managed ? {managed:true} : {}),
    ...(row.title ? {title:row.title} : {}),
    ...(row.credit ? {credit:row.credit} : {}),
    ...(row.meals ? {meals:JSON.parse(row.meals)} : {}),
    virtual: Boolean(row.virtual),
    category: row.dining_place_id ? 'dining' : 'general',
    ...(row.dining_place_id ? { diningPlaceId: row.dining_place_id, sentiment: row.sentiment } : {}),
    own: Boolean(row.own),
    ...(row.archived ? {archived:true} : {}),
    bookmarked: Boolean(row.bookmarked),
    content: row.content,
    createdAt: row.created_at,
    likes: row.likes,
    liked: Boolean(row.liked_at),
    ...(row.liked_at ? {likedAt:row.liked_at} : {}),
    ...(row.has_image ? { imageUrl: `/api/social/posts/${row.id}/image` } : {}),
  }
}

export class SocialService {
  constructor({ root, dataDir, secure = false, now = () => Date.now(), loginFetch = globalThis.fetch }) {
    this.secure = secure
    this.now = now
    this.postMap = JSON.parse(readFileSync(path.join(root, 'static', 'data', 'post-places.json'), 'utf8'))
    this.places = readPlaces(root)
    for (const site of this.postMap.sites) {
      if (site.name && !this.places.has(site.id)) this.places.set(site.id,site)
    }
    this.classifyDining = diningClassifier(this.places)

    const requestedDirectory = path.resolve(dataDir || defaultSocialDirectory())
    if (isInside(root, requestedDirectory)) {
      throw new Error('社交数据目录必须位于静态站点目录之外。')
    }
    mkdirSync(requestedDirectory, { recursive: true, mode: 0o700 })
    this.dataDirectory = realpathSync(requestedDirectory)
    if (isInside(root, this.dataDirectory)) {
      throw new Error('社交数据目录必须位于静态站点目录之外。')
    }

    this.db = new DatabaseSync(path.join(this.dataDirectory, 'campus-social.sqlite'))
    this.login = new BingyanLogin({fetchImpl:loginFetch, now, clientId:process.env.BINGYAN_SOCIAL_CLIENT_ID?.trim() || 'open-bingyan-cli'})
    this.grants = new Map()
    this.db.exec('PRAGMA foreign_keys = ON; PRAGMA busy_timeout = 5000; PRAGMA journal_mode = WAL;')
    this.transaction(() => {
      // Keep historical authors and likes, but never link legacy accounts by display name.
      if (this.db.prepare("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='social_sessions'").get()) {
        this.db.exec(`
          ALTER TABLE social_sessions RENAME TO social_accounts;
          ALTER TABLE social_accounts RENAME COLUMN token_hash TO subject_hash;
          UPDATE social_accounts SET subject_hash='legacy:' || id;
          ALTER TABLE social_accounts ADD COLUMN username TEXT;
        `)
      } else if (this.db.prepare("SELECT 1 FROM pragma_table_info('social_accounts') WHERE name='username_key'").get()) {
        this.db.exec(`
          DELETE FROM social_logins;
          ALTER TABLE social_accounts DROP COLUMN password_hash;
          ALTER TABLE social_accounts DROP COLUMN salt;
          ALTER TABLE social_accounts RENAME COLUMN username_key TO subject_hash;
          UPDATE social_accounts SET subject_hash='legacy:' || id, username='';
        `)
      }
    })
    this.db.exec(`
      CREATE TABLE IF NOT EXISTS social_accounts (
        id INTEGER PRIMARY KEY,
        subject_hash TEXT NOT NULL UNIQUE,
        username TEXT NOT NULL,
        created_at TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS social_logins (
        token_hash TEXT PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES social_accounts(id) ON DELETE CASCADE,
        expires_at_ms INTEGER NOT NULL
      ) WITHOUT ROWID;
      CREATE INDEX IF NOT EXISTS social_login_expiry ON social_logins(expires_at_ms);
      CREATE TABLE IF NOT EXISTS personal_data (
        account_id INTEGER PRIMARY KEY REFERENCES social_accounts(id) ON DELETE CASCADE,
        preferences TEXT,
        revision INTEGER NOT NULL DEFAULT 0,
        schedule TEXT
      );
      CREATE TABLE IF NOT EXISTS personal_events (
        account_id INTEGER NOT NULL REFERENCES social_accounts(id) ON DELETE CASCADE,
        id TEXT NOT NULL, day TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
        title TEXT NOT NULL, location TEXT NOT NULL, place_id TEXT,
        PRIMARY KEY(account_id, id)
      ) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS social_posts (
        id TEXT PRIMARY KEY,
        author_id INTEGER NOT NULL REFERENCES social_accounts(id) ON DELETE CASCADE,
        place_id TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at_ms INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        likes INTEGER NOT NULL DEFAULT 0 CHECK (likes >= 0)
      );
      CREATE INDEX IF NOT EXISTS social_posts_feed
        ON social_posts(created_at_ms DESC, likes DESC, id);
      CREATE INDEX IF NOT EXISTS social_posts_author
        ON social_posts(author_id, created_at_ms DESC);
      CREATE TABLE IF NOT EXISTS social_images (
        post_id TEXT PRIMARY KEY REFERENCES social_posts(id) ON DELETE CASCADE,
        jpeg BLOB NOT NULL
      ) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS social_bookmarks (
        user_id INTEGER NOT NULL REFERENCES social_accounts(id) ON DELETE CASCADE,
        post_id TEXT NOT NULL REFERENCES social_posts(id) ON DELETE CASCADE,
        saved_ms INTEGER NOT NULL, PRIMARY KEY (user_id, post_id)
      ) WITHOUT ROWID;
      CREATE INDEX IF NOT EXISTS social_bookmarked_post ON social_bookmarks(post_id);
      CREATE TABLE IF NOT EXISTS social_likes (
        post_id TEXT NOT NULL REFERENCES social_posts(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES social_accounts(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL,
        PRIMARY KEY (post_id, user_id)
      );
      CREATE INDEX IF NOT EXISTS social_likes_day ON social_likes(created_at,post_id);
      CREATE INDEX IF NOT EXISTS social_likes_user ON social_likes(user_id,created_at DESC,post_id);
      CREATE TRIGGER IF NOT EXISTS social_likes_increment
        AFTER INSERT ON social_likes
        BEGIN
          UPDATE social_posts SET likes = likes + 1 WHERE id = NEW.post_id;
        END;
      CREATE TRIGGER IF NOT EXISTS social_likes_decrement
        AFTER DELETE ON social_likes
        BEGIN
          UPDATE social_posts SET likes = likes - 1 WHERE id = OLD.post_id;
        END;
    `)

    // Local and community processes may open the same older database at once.
    this.transaction(() => {
      const columns = new Set(this.db.prepare('PRAGMA table_info(social_posts)').all().map(col => col.name))
      if (!columns.has('virtual')) this.db.exec('ALTER TABLE social_posts ADD COLUMN virtual INTEGER NOT NULL DEFAULT 0')
      if (this.db.prepare("SELECT 1 FROM pragma_table_info('social_images') WHERE name='expires_at_ms'").get()) {
        this.db.exec('DROP INDEX IF EXISTS social_images_expiry; ALTER TABLE social_images DROP COLUMN expires_at_ms')
      }
      if (!columns.has('dining_place_id')) this.db.exec('ALTER TABLE social_posts ADD COLUMN dining_place_id TEXT')
      if (!columns.has('sentiment')) this.db.exec('ALTER TABLE social_posts ADD COLUMN sentiment TEXT')
      if (!columns.has('dining_place_id') || !columns.has('sentiment')) {
        const migrate = this.db.prepare('UPDATE social_posts SET dining_place_id=?, sentiment=? WHERE id=?')
        for (const row of this.db.prepare('SELECT id,place_id,content,dining_place_id FROM social_posts').all()) {
          const venue = row.dining_place_id ?? this.classifyDining(row.place_id,row.content)
          if (venue) migrate.run(venue,sentimentOf(row.content),row.id)
        }
      }
      if (!columns.has('managed')) {
        this.db.exec(`ALTER TABLE social_posts ADD COLUMN managed INTEGER NOT NULL DEFAULT 0;
          ALTER TABLE social_posts ADD COLUMN title TEXT NOT NULL DEFAULT '';
          ALTER TABLE social_posts ADD COLUMN meals TEXT;
          ALTER TABLE social_posts ADD COLUMN credit TEXT;
          ALTER TABLE social_posts ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0;
          ALTER TABLE social_posts ADD COLUMN reason TEXT;
          ALTER TABLE social_images ADD COLUMN mime TEXT NOT NULL DEFAULT 'image/jpeg'`)
        const hide = this.db.prepare('UPDATE social_posts SET hidden=1,reason=? WHERE id=?')
        for (const post of this.db.prepare('SELECT id,content FROM social_posts').iterate()) {
          const reason = moderateText(post.content)
          if (reason) hide.run(reason,post.id)
        }
      }
      // Only pre-upgrade posts lose publisher privileges. Future admin posts stay managed.
      if (this.db.prepare('PRAGMA user_version').get().user_version === 0) {
        const hide = this.db.prepare('UPDATE social_posts SET hidden=1,reason=? WHERE id=?')
        const visible = this.db.prepare('SELECT id,title,content FROM social_posts WHERE managed=1 AND hidden=0').all()
        for (const post of visible) {
          const reason = moderateText(`${post.title}\n${post.content}`)
          if (reason) hide.run(reason,post.id)
        }
        this.db.exec('UPDATE social_posts SET managed=0 WHERE managed=1; PRAGMA user_version=1')
      }
      this.db.exec(`CREATE TABLE IF NOT EXISTS social_seeds(id TEXT PRIMARY KEY) WITHOUT ROWID`)
      this.managerId = this.db.prepare(`SELECT id FROM social_accounts WHERE subject_hash='system:publisher'`).get()?.id ??
        this.db.prepare(`INSERT INTO social_accounts(subject_hash,username,created_at) VALUES ('system:publisher','校园留言',?) RETURNING id`)
          .get(new Date(this.timestamp()).toISOString()).id
      this.importSeeds(root)
      this.db.exec('CREATE INDEX IF NOT EXISTS social_venue ON social_posts(dining_place_id, created_at_ms DESC, sentiment)')
    })

    this.statements = {
      account: this.db.prepare(`INSERT INTO social_accounts (subject_hash, username, created_at)
        VALUES (?, ?, ?) ON CONFLICT(subject_hash) DO UPDATE SET username=excluded.username RETURNING id, username`),
      preferences: this.db.prepare('SELECT preferences FROM personal_data WHERE account_id=?'),
      savePreferences: this.db.prepare(`INSERT INTO personal_data(account_id,preferences) VALUES(:viewer,json_object(:name,json(:value)))
        ON CONFLICT(account_id) DO UPDATE SET preferences=json_set(coalesce(preferences,'{}'),'$.'||:name,json(:value))`),
      clearSchedule: this.db.prepare(`INSERT INTO personal_data(account_id,revision) VALUES(?,1)
        ON CONFLICT(account_id) DO UPDATE SET revision=revision+1,schedule=NULL`),
      schedule: this.db.prepare('SELECT schedule FROM personal_data WHERE account_id=?'),
      revision: this.db.prepare('SELECT revision FROM personal_data WHERE account_id=?'),
      saveSchedule: this.db.prepare(`INSERT INTO personal_data(account_id,revision,schedule) VALUES(?,1,?)
        ON CONFLICT(account_id) DO UPDATE SET revision=revision+1,schedule=excluded.schedule WHERE revision=?`),
      events: this.db.prepare('SELECT id, day AS date, start, end, title, location AS locationRaw, place_id AS placeId FROM personal_events WHERE account_id=? ORDER BY day,start,id'),
      addEvent: this.db.prepare('INSERT INTO personal_events(day,start,end,title,location,place_id,account_id,id) VALUES(?,?,?,?,?,?,?,?)'),
      updateEvent: this.db.prepare('UPDATE personal_events SET day=?,start=?,end=?,title=?,location=?,place_id=? WHERE account_id=? AND id=?'),
      removeEvent: this.db.prepare('DELETE FROM personal_events WHERE account_id=? AND id=?'),
      session: this.db.prepare(`SELECT a.id, a.username, a.subject_hash FROM social_logins l JOIN social_accounts a ON l.account_id = a.id
        WHERE l.token_hash = ? AND l.expires_at_ms > ?`),
      insertSession: this.db.prepare('INSERT INTO social_logins (token_hash, account_id, expires_at_ms) VALUES (?, ?, ?)'),
      revoke: this.db.prepare('DELETE FROM social_logins WHERE token_hash = ?'),
      expire: this.db.prepare('DELETE FROM social_logins WHERE expires_at_ms <= ?'),
      latestPost: this.db.prepare('SELECT created_at_ms FROM social_posts WHERE author_id = ? ORDER BY created_at_ms DESC LIMIT 1'),
      insertPost: this.db.prepare('INSERT INTO social_posts (id, author_id, place_id, content, created_at_ms, created_at, dining_place_id, virtual, sentiment, hidden, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'),
      insertImage: this.db.prepare('INSERT INTO social_images (post_id, jpeg) VALUES (?, ?)'),
      image: this.db.prepare(`SELECT i.jpeg,i.mime FROM social_images i JOIN social_posts p ON p.id=i.post_id
        WHERE p.hidden=0 AND p.id=:id AND (p.managed=1 OR p.created_at_ms>:cutoff OR p.dining_place_id IS NOT NULL OR p.author_id=:viewer OR
          EXISTS(SELECT 1 FROM social_likes l WHERE l.user_id=:viewer AND l.post_id=p.id) OR
          EXISTS(SELECT 1 FROM social_bookmarks b WHERE b.user_id=:viewer AND b.post_id=p.id))`),
      insertBookmark: this.db.prepare('INSERT OR IGNORE INTO social_bookmarks(user_id,post_id,saved_ms) VALUES(?,?,?)'),
      deleteBookmark: this.db.prepare('DELETE FROM social_bookmarks WHERE user_id=? AND post_id=?'),
      insertLike: this.db.prepare('INSERT OR IGNORE INTO social_likes (post_id, user_id, created_at) VALUES (?, ?, ?)'),
      deleteLike: this.db.prepare('DELETE FROM social_likes WHERE post_id = ? AND user_id = ?'),
      post: this.db.prepare(`SELECT ${HISTORY_FIELDS} FROM social_posts p WHERE p.hidden=0 AND p.id=:id`),
      feed: this.db.prepare(`
        WITH today AS (
          SELECT post_id,count(*) AS votes FROM social_likes WHERE created_at>=:midnight AND created_at<:tomorrow GROUP BY post_id
        )
        SELECT ${POST_FIELDS} FROM social_posts p JOIN today t ON p.id=t.post_id
        WHERE p.hidden=0 AND p.managed=0 AND p.created_at_ms>:cutoff AND p.author_id<>:viewer AND p.dining_place_id IS NULL
        ORDER BY t.votes DESC,p.created_at_ms DESC,p.id LIMIT 3`),
      managed: this.db.prepare(`SELECT ${POST_FIELDS} FROM social_posts p
        WHERE p.hidden=0 AND p.managed=1 ORDER BY p.created_at_ms DESC,p.id`),
      // Shared by the chronological list and local distance ranking. A busy
      // location must not hide the fifth and older posts in the list.
      nearby: this.db.prepare(`SELECT ${POST_FIELDS} FROM social_posts p
        WHERE p.hidden=0 AND p.managed=0 AND p.created_at_ms>:cutoff AND p.author_id<>:viewer AND p.dining_place_id IS NULL
        ORDER BY p.created_at_ms DESC,p.id`),
      dining: this.db.prepare(`SELECT ${POST_FIELDS} FROM social_posts p
        WHERE p.hidden=0 AND p.managed=0 AND p.dining_place_id IS NOT NULL AND p.author_id<>:viewer AND p.sentiment='positive'
        ORDER BY p.likes DESC,p.created_at_ms DESC,p.id LIMIT 24`),
      reviewCounts: this.db.prepare(`SELECT dining_place_id AS venue,sum(sentiment='positive') AS positive,
        sum(sentiment='negative') AS negative FROM social_posts WHERE hidden=0 AND dining_place_id IS NOT NULL GROUP BY dining_place_id`),
      reviews: this.db.prepare(`SELECT ${POST_FIELDS} FROM social_posts p WHERE p.hidden=0 AND p.dining_place_id=:venue
        ORDER BY p.created_at_ms DESC,p.id`),
      liked: this.db.prepare(`SELECT ${HISTORY_FIELDS} FROM social_likes l JOIN social_posts p ON p.id=l.post_id
        WHERE p.hidden=0 AND l.user_id=:viewer ORDER BY l.created_at DESC,p.id`),
      mine: this.db.prepare(`SELECT ${HISTORY_FIELDS} FROM social_posts p
        WHERE p.hidden=0 AND p.author_id=:viewer ORDER BY p.created_at_ms DESC,p.id`),
      bookmarks: this.db.prepare(`SELECT ${HISTORY_FIELDS}
        FROM social_bookmarks b JOIN social_posts p ON p.id=b.post_id
        WHERE p.hidden=0 AND b.user_id=:viewer ORDER BY b.saved_ms DESC,p.id`),
    }
  }

  // A permanent import ledger prevents a deleted or edited post from reappearing on deploy.
  importSeeds(root) {
    const file = path.join(root,'post-seeds.json')
    if (!existsSync(file)) return
    const imported = this.db.prepare('INSERT OR IGNORE INTO social_seeds(id) VALUES (?)')
    const add = this.db.prepare(`INSERT INTO social_posts
      (id,author_id,place_id,content,created_at_ms,created_at,title,credit,meals,dining_place_id,sentiment,hidden,reason)
      VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)`)
    const photo = this.db.prepare(`INSERT INTO social_images(post_id,jpeg,mime) VALUES (?,?,'image/webp')`)
    for (const post of JSON.parse(readFileSync(file,'utf8'))) {
      if (!imported.run(post.id).changes) continue
      const place = this.places.get(post.placeId)
      if (!place || Boolean(place.diningHall)!==Boolean(post.meals)) throw new Error(`留言缺少对应地点：${post.id}`)
      const ms = post.date ? Date.parse(`${post.date}T00:00:00+08:00`) : this.timestamp()
      const reason = moderateText(`${post.title}\n${post.content}`)
      add.run(post.id,this.managerId,post.placeId,post.content,ms,new Date(ms).toISOString(),post.title,post.credit,
        post.meals ? JSON.stringify(post.meals) : null,post.meals ? post.placeId : null,post.meals ? sentimentOf(post.content) : null,
        Number(!!reason),reason)
      if (post.image) photo.run(post.id,readFileSync(path.join(root,'seed-images',path.basename(post.image))))
    }
    if (this.db.prepare(`SELECT 1 FROM sqlite_schema WHERE type='table' AND name='guide_likes'`).get()) {
      this.db.exec(`INSERT OR IGNORE INTO social_likes(post_id,user_id,created_at)
        SELECT g.guide_id,g.user_id,g.created_at FROM guide_likes g
        JOIN social_seeds s ON s.id=g.guide_id JOIN social_posts p ON p.id=s.id;
        DROP TABLE guide_likes`)
    }
  }

  timestamp() {
    const value = Number(this.now())
    if (!Number.isFinite(value)) throw new Error('时钟无效。')
    return Math.trunc(value)
  }

  session(request, required = false) {
    const token = requestToken(request)
    const account = token && this.statements.session.get(tokenHash(token), this.timestamp())
    if (required && !account) throw new SocialError(401, 'login_required', '请先登录。')
    // Distinguish sessions even when platform nicknames are identical or edited.
    if (account) account.viewer = tokenHash(`viewer:${token}`)
    const expected = request.headers['x-campus-viewer']
    if (required && expected && expected !== account.viewer) {
      throw new SocialError(401, 'login_required', '登录账号已更换，请重新打开留言。')
    }
    return account || null
  }

  personalSession(request) {
    const account = this.session(request, true)
    if (request.headers['x-campus-viewer'] !== account.viewer) throw new SocialError(401,'login_required','请重新登录。')
    return account
  }

  async personalEvents(request, remove) {
    const owner = this.personalSession(request)
    if (request.method === 'POST') {
      const input = await readJson(request)
      this.personalSession(request)
      let result
      if (remove) {
        if (typeof input?.id !== 'string') throw new SocialError(400,'invalid_event','请选择日程。')
        result = this.statements.removeEvent.run(owner.id,input.id)
      } else {
        const reason = eventProblem(input)
        if (reason) throw new SocialError(400,'invalid_event',reason)
        const command = input.id ? this.statements.updateEvent : this.statements.addEvent
        result = command.run(input.date,input.start,input.end,input.title.trim(),input.locationRaw.trim(),
          input.placeId ?? null,owner.id,input.id ?? `plan:${randomUUID()}`)
      }
      if (!result.changes) throw new SocialError(404,'event_missing','日程不存在，请刷新。')
    } else if (request.method !== 'GET' || remove) {
      throw new SocialError(405,'method_not_allowed','请求方式错误。',{allow:remove?'POST':'GET, POST'})
    }
    const events = this.statements.events.all(owner.id)
    for (const event of events) if (event.placeId === null) delete event.placeId
    return {status:200,payload:{events}}
  }

  scheduleRevision(request) {
    return this.statements.revision.get(this.personalSession(request).id)?.revision ?? 0
  }

  saveSchedule(request, revision, from, to, days) {
    const owner = this.personalSession(request)
    const savedAt = this.timestamp()
    // A clear or a newer import can finish while this request is waiting on Hustoday.
    const snapshot = JSON.stringify({from,to,days,savedAt})
    if (!this.statements.saveSchedule.run(owner.id,snapshot,revision).changes) {
      throw new SocialError(409,'schedule_changed','课表已更改，请重新打开后再同步。')
    }
    return savedAt
  }

  savedSchedule(request, clear) {
    if (request.method !== 'POST') throw new SocialError(405,'method_not_allowed','请使用 POST。',{allow:'POST'})
    const owner = this.personalSession(request)
    if (clear) {
      this.statements.clearSchedule.run(owner.id)
      return {status:200,payload:{schedule:null}}
    }
    const stored = this.statements.schedule.get(owner.id)?.schedule
    return {status:200,payload:{schedule:stored ? {...JSON.parse(stored),nickname:owner.username} : null}}
  }

  async savePreferences(request) {
    if (request.method !== 'POST') throw new SocialError(405,'method_not_allowed','请使用 POST。',{allow:'POST'})
    this.personalSession(request)
    const input = await readJson(request)
    const owner = this.personalSession(request)
    if (!['courses','dining','posts'].includes(input?.name) || typeof input.value !== 'boolean') {
      throw new SocialError(400,'invalid_preference','无效的显示设置。')
    }
    this.statements.savePreferences.run({viewer:owner.id,name:input.name,value:JSON.stringify(input.value)})
    return {status:200,payload:{name:input.name,value:input.value}}
  }

  scheduleGrant(request) {
    const account = this.personalSession(request)
    const grant = this.grants.get(account.viewer)
    if (!grant || grant.expires <= this.timestamp()) {
      this.grants.delete(account.viewer)
      throw new SocialError(403,'schedule_authorization','请重新授权读取课表。')
    }
    return grant
  }

  async authenticate(request, operation) {
    const current = requestToken(request)
    const key = current && tokenHash(current)
    if (operation === 'logout') {
      this.login.cancel(key)
      if (key) {
        this.statements.revoke.run(key)
        this.grants.delete(tokenHash(`viewer:${current}`))
      }
      return this.feed(null, { 'Set-Cookie':sessionCookie('', this.secure) })
    }
    if (operation === 'start' || operation === 'schedule') {
      const account = this.session(request)
      const schedule = operation === 'schedule'
      if (account && !schedule) return this.feed(account)
      if (account) this.personalSession(request)
      this.login.cancel(key)
      const token = account ? current : randomBytes(32).toString('base64url')
      const payload = await this.login.start(tokenHash(token), request.socket.remoteAddress, schedule, account?.subject_hash)
      return { status:200, payload, headers:account ? {} : {'Set-Cookie':sessionCookie(token, this.secure, 900)} }
    }
    const input = await readJson(request)
    const result = await this.login.check(key, input?.userCode)
    if (result.status === 'pending') return { status:200, payload:result }

    const now = this.timestamp()
    for (const [viewer, grant] of this.grants) if (grant.expires <= now) this.grants.delete(viewer)
    if (result.upgrade) {
      const account = this.personalSession(request)
      this.grants.set(account.viewer, result.grant)
      return this.feed(account)
    }
    const token = randomBytes(32).toString('base64url')
    const account = this.transaction(() => {
      const user = this.statements.account.get(result.subject, result.username, new Date(now).toISOString())
      this.statements.expire.run(now)
      this.statements.insertSession.run(tokenHash(token), user.id, now + COOKIE_MAX_AGE * 1000)
      return { ...user, viewer:tokenHash(`viewer:${token}`) }
    })
    if (result.grant) this.grants.set(account.viewer, result.grant)
    return this.feed(account, { 'Set-Cookie':sessionCookie(token, this.secure) })
  }

  transaction(operation) {
    this.db.exec('BEGIN IMMEDIATE')
    try {
      const result = operation()
      this.db.exec('COMMIT')
      return result
    } catch (error) {
      this.db.exec('ROLLBACK')
      throw error
    }
  }

  feed(account, headers = {}, params) {
    const now = this.timestamp()
    const start = Math.floor((now + BEIJING_OFFSET)/DAY)*DAY - BEIJING_OFFSET
    const midnight = new Date(start).toISOString(), tomorrow = new Date(start+DAY).toISOString()
    const viewer = account?.id ?? 0
    const range = {viewer,cutoff:now-FEED_WINDOW_MS}
    const sql = this.statements
    const venue = params?.get('venue') || ''
    const reviewCounts = Object.create(null)
    for (const {venue,positive,negative} of sql.reviewCounts.all()) reviewCounts[venue]={positive,negative}
    return { status:200, headers, payload:{
      username:account?.username ?? null, viewer:account?.viewer ?? null,
      scheduleAccess:(this.grants.get(account?.viewer)?.expires ?? 0)>now,
      preferences:account ? JSON.parse(sql.preferences.get(viewer)?.preferences ?? '{}') : {},
      posts:sql.feed.all({...range,midnight,tomorrow}).map(postView),
      nearby:params?.get('nearby')==='1' ? sql.nearby.all(range).map(postView) : [],
      dining:sql.dining.all({viewer}).map(postView), reviewCounts, venue,
      reviews:venue ? sql.reviews.all({viewer,venue}).map(postView) : [],
      mine:account ? sql.mine.all(range).map(postView) : [],
      liked:account ? sql.liked.all(range).map(postView) : [],
      managed:sql.managed.all({viewer}).map(postView),
      bookmarks:account ? sql.bookmarks.all(range).map(postView) : [],
    }}
  }

  async createPost(request) {
    this.session(request, true)
    const input = await readPost(request, this.postMap)
    if (input.image) validateImage(input.image)
    const now = this.timestamp()
    const id = randomUUID()
    const createdAt = new Date(now).toISOString()

    const row = this.transaction(() => {
      const session = this.session(request, true)
      const latest = this.statements.latestPost.get(session.id)
      if (latest && now - Number(latest.created_at_ms) < POST_COOLDOWN_MS) {
        const retryAfter = Math.max(1, Math.ceil((POST_COOLDOWN_MS - (now - Number(latest.created_at_ms))) / 1000))
        throw new SocialError(429, 'rate_limited', '发布过于频繁，请稍后重试。', { retryAfter })
      }
      const reason = moderateText(input.content)
      const venue = this.classifyDining(input.placeId, input.content)
      this.statements.insertPost.run(id, session.id, input.placeId, input.content, now, createdAt, venue,
        Number(input.virtual),venue ? sentimentOf(input.content) : null,Number(!!reason),reason)
      if (input.image) this.statements.insertImage.run(id, input.image)
      return this.statements.post.get({viewer:session.id,id,cutoff:now-FEED_WINDOW_MS})
    })
    if (!row) throw new SocialError(422,'post_hidden','留言未通过审核，已隐藏。')
    return { status: 201, payload: { post: postView(row) } }
  }

  async setLike(request, id) {
    this.session(request, true)
    const liked = parseLike(await readJson(request))
    const now = this.timestamp()

    const row = this.transaction(() => {
      const session = this.session(request, true)
      const key = {viewer:session.id,id,cutoff:now-FEED_WINDOW_MS}
      const target = this.statements.post.get(key)
      if (!target || (target.archived && !target.liked_at)) throw new SocialError(404,'not_found','留言已过期。')
      if (target.own) {
        throw new SocialError(403, 'self_like_forbidden', '不能给自己的动态点赞。')
      }
      if (liked) {
        this.statements.insertLike.run(id, session.id, new Date(now).toISOString())
      } else {
        this.statements.deleteLike.run(id, session.id)
      }
      return {post:postView(this.statements.post.get(key))}
    })
    return { status: 200, payload:row }
  }

  async setBookmark(request,id) {
    this.session(request,true)
    const input = await readJson(request)
    if (typeof input?.bookmarked!=='boolean') throw new SocialError(400,'invalid_bookmark','请选择收藏状态。')
    return this.transaction(()=>{
      const {id:viewer}=this.session(request,true)
      const sql=this.statements, now=this.timestamp()
      const row=sql.post.get({viewer,id,cutoff:now-FEED_WINDOW_MS})
      if (!row || (row.archived && !row.bookmarked && !row.own && !row.liked_at)) throw new SocialError(404,'not_found','留言已过期。')
      if (input.bookmarked) sql.insertBookmark.run(viewer,id,now)
      else sql.deleteBookmark.run(viewer,id)
      row.bookmarked=input.bookmarked
      return {status:200,payload:{post:postView(row)}}
    })
  }

  async handle(request, pathname, searchParams) {
    if (pathname === '/api/social/preferences') return this.savePreferences(request)
    if (pathname === '/api/social/schedule/saved' || pathname === '/api/social/schedule/clear') {
      return this.savedSchedule(request,pathname.endsWith('/clear'))
    }
    if (pathname === '/api/social/events' || pathname === '/api/social/events/remove') {
      return this.personalEvents(request, pathname.endsWith('/remove'))
    }
    const auth = /^\/api\/social\/(?:bingyan\/(start|schedule|check)|logout)$/.exec(pathname)
    if (auth) {
      if (request.method !== 'POST') throw new SocialError(405, 'method_not_allowed', '请使用 POST。', {allow:'POST'})
      return this.authenticate(request, auth[1] ?? 'logout')
    }
    if (pathname === '/api/social/feed') {
      if (request.method !== 'GET') {
        throw new SocialError(405, 'method_not_allowed', '此接口仅支持 GET。', { allow: 'GET' })
      }
      return this.feed(this.session(request),{},searchParams)
    }
    if (pathname === '/api/social/posts') {
      if (request.method !== 'POST') {
        throw new SocialError(405, 'method_not_allowed', '此接口仅支持 POST。', { allow: 'POST' })
      }
      return this.createPost(request)
    }
    const photo = /^\/api\/social\/posts\/([A-Za-z0-9-]{1,64})\/image$/.exec(pathname)
    if (photo) {
      if (!['GET', 'HEAD'].includes(request.method)) {
        throw new SocialError(405, 'method_not_allowed', '图片只支持读取。', { allow: 'GET, HEAD' })
      }
      const row = this.statements.image.get({id:photo[1],cutoff:this.timestamp()-FEED_WINDOW_MS,viewer:this.session(request)?.id ?? 0})
      if (!row) throw new SocialError(404, 'not_found', '图片不存在或已过期。')
      return { status: 200, image: row.jpeg, mime: row.mime }
    }
    const match = /^\/api\/social\/posts\/([A-Za-z0-9-]{1,64})\/(like|bookmark)$/.exec(pathname)
    if (match) {
      if (request.method !== 'PUT') {
        throw new SocialError(405, 'method_not_allowed', '此接口仅支持 PUT。', { allow: 'PUT' })
      }
      return match[2]==='bookmark' ? this.setBookmark(request,match[1]) : this.setLike(request, match[1])
    }
    throw new SocialError(404, 'not_found', '接口不存在。')
  }

  close() {
    this.db.close()
  }
}
