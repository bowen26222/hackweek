import { execFileSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { existsSync, linkSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const client = fileURLToPath(new URL('../', import.meta.url))
const android = join(client, 'android')
const web = join(client, 'dist/build/release')
const apk = resolve(client, '../release/Life-in-Hust.apk')
const manifest = JSON.parse(readFileSync(join(client, 'src/manifest.json'), 'utf8'))
if (!JSON.parse(readFileSync(join(web, 'package.json'), 'utf8')).campusRelease) throw Error('Use the production Web build')

const windows = process.platform === 'win32'
const sdk = process.env.ANDROID_HOME || process.env.ANDROID_SDK_ROOT || (windows
  ? join(process.env.LOCALAPPDATA, 'Android/Sdk')
  : join(homedir(), process.platform === 'darwin' ? 'Library/Android/sdk' : 'Android/Sdk'))
const tools = join(sdk, 'build-tools/36.0.0')
const platform = join(sdk, 'platforms/android-36/android.jar')
const aapt = join(tools, windows ? 'aapt2.exe' : 'aapt2')
const align = join(tools, windows ? 'zipalign.exe' : 'zipalign')
const run = (exe, ...args) => execFileSync(exe, args, { stdio: 'inherit' })
const sign = (...args) => run('java', '-jar', join(tools, 'lib/apksigner.jar'), ...args)
const minSdk = '26'

// All subsequent releases must use the same key. Keep both files outside the project and APK.
const keyDir = join(homedir(), '.android/life-in-hust')
const store = join(keyDir, 'release.p12')
const pass = join(keyDir, 'store.pass')
function ensureSigningKey() {
  if (!existsSync(keyDir)) {
    mkdirSync(keyDir, { recursive: true, mode: 0o700 })
    writeFileSync(pass, randomBytes(32).toString('hex'), { mode: 0o600, flag: 'wx' })
    run('keytool', '-genkeypair', '-keystore', store, '-storetype', 'PKCS12', '-storepass:file', pass,
      '-alias', 'life-in-hust', '-keyalg', 'RSA', '-keysize', '3072', '-validity', '10950',
      '-dname', 'CN=Life in Hust, O=Life in Hust, C=CN')
  }
  if (!existsSync(store) || !existsSync(pass)) throw Error(`Restore the Android release signing files in ${keyDir}`)
}

// Stage only browser resources, never the server or its dependencies.
function include(source, target) {
  mkdirSync(target, { recursive: true })
  for (const entry of readdirSync(source, { withFileTypes: true })) {
    const src = join(source, entry.name), dst = join(target, entry.name)
    if (entry.isDirectory()) include(src, dst)
    else if (entry.isFile()) linkSync(src, dst)
  }
}

const work = mkdtempSync(join(client, 'dist/android-'))
try {
  const assets = join(work, 'assets'), classes = join(work, 'classes')
  const resources = join(work, 'res.zip'), archive = join(work, 'unsigned.apk')
  const aligned = join(work, 'aligned.apk'), signed = join(work, 'release.apk')
  mkdirSync(classes)
  for (const dir of ['assets', 'static']) include(join(web, dir), join(assets, dir))
  linkSync(join(web, 'index.html'), join(assets, 'index.html'))
  run(aapt, 'compile', '--dir', join(android, 'res'), '-o', resources)
  run(aapt, 'link', '--manifest', join(android, 'AndroidManifest.xml'), '-I', platform,
    '--min-sdk-version', minSdk, '--target-sdk-version', '36', '--version-code', manifest.versionCode,
    '--version-name', manifest.versionName, '-o', archive, resources)
  run('javac', '--release', '11', '-encoding', 'UTF-8', '-classpath', platform, '-d', classes,
    join(android, 'src/CampusActivity.java'))
  run('java', '-cp', join(tools, 'lib/d8.jar'), 'com.android.tools.r8.D8', '--release', '--min-api', minSdk,
    '--lib', platform, '--output', work, ...readdirSync(classes, { recursive: true })
      .filter(name => name.endsWith('.class')).map(name => join(classes, name)))
  // Windows AAPT2 -A embeds backslashes in nested ZIP entries. jar uses Android's '/' paths.
  run('jar', '--update', '--file', archive, '-C', work, 'classes.dex', '-C', work, 'assets')
  run(align, '4', archive, aligned)
  ensureSigningKey()
  sign('sign', '--ks', store, '--ks-pass', `file:${pass}`, '--ks-key-alias', 'life-in-hust',
    '--v4-signing-enabled', 'false', '--out', signed, aligned)
  sign('verify', '--verbose', '--print-certs', signed)
  run(align, '-c', '4', signed)
  renameSync(signed, apk)
  console.log(`Android release: ${apk}`)
} finally {
  rmSync(work, { recursive: true, force: true })
}
