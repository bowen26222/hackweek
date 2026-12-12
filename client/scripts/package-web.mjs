import { mkdir, cp, copyFile, readdir, readFile, rm, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { zipSync } from 'fflate'
import { campusNotes } from '../src/atlas/featured-notes.ts'
import { diningGuides } from '../src/atlas/dining-guides.ts'
import { includeDiningPlaces } from './dining-places.mjs'

const production=process.argv.includes('--release')
const client=fileURLToPath(new URL('../',import.meta.url)), repo=path.dirname(path.resolve(client))
const build=path.join(client,'dist/build',production?'release':'h5')
const assets=path.join(build,'static'), release=path.join(repo,'release')
await Promise.all([mkdir(assets,{recursive:true}),mkdir(release,{recursive:true})])
if (production) {
  // uni-app copies src/static wholesale. Only the place catalog belongs in the live data directory.
  await rm(path.join(assets,'data'),{recursive:true,force:true})
  await mkdir(path.join(assets,'data'))
  const pkg={name:'life-in-hust',private:true,type:'module',campusRelease:true,engines:{node:'>=22.18.0'},scripts:{start:'node serve.mjs'}}
  await writeFile(path.join(build,'package.json'),JSON.stringify(pkg,null,2)+'\n')
}
await Promise.all([
  ...['hust-campus.glb','atlas-inspector.js','atlas-inspector.css','campus-daylight.hdr','hust-campus-preview.png','hust-campus-source.osm.gz','hust-campus-map-source.json','hust-campus-dem.npz','hust-campus-dem-source.json','vendor'].map(name=>cp(path.join(repo,'product',name),path.join(assets,name),{recursive:true})),
  ...['hust-building-directory.json','hust-east-academics.json','hust-west-academics.json','hust-course-venues.json',
    'hust-campus-survey.npz','hust-campus-survey-source.json','hust-campus-context.json',
    'hust-campus-building-geometry-source.json','hust-campus-overture-buildings.geojsonseq'].map(name=>copyFile(path.join(repo,'product',name),path.join(assets,name))),
  production ? copyFile(path.join(client,'src/static/data/catalog.json'),path.join(assets,'data/catalog.json'))
    : cp(path.join(client,'src/static/data'),path.join(assets,'data'),{recursive:true}),
  copyFile(path.join(client,'server/serve.mjs'),path.join(build,'serve.mjs')),
  ...['social.mjs','moderation.mjs','admin.mjs','admin.html'].map(file=>copyFile(path.join(client,'server',file),path.join(build,file))),
  copyFile(path.join(client,'server/bingyan-login.mjs'),path.join(build,'bingyan-login.mjs')),
  copyFile(path.join(client,'server/post-location.ts'),path.join(build,'post-location.ts')),
  copyFile(path.join(client,'server/personal-event.ts'),path.join(build,'personal-event.ts')),
  ...['lib/decoder.js','LICENSE','package.json'].map(file => {
    const relative = path.join('node_modules', 'jpeg-js', file)
    return cp(path.join(client, relative), path.join(build, relative))
  }),
  ...(!production ? [copyFile(path.join(client,'TESTING.md'),path.join(build,'TESTING.md'))] : []),
])
await includeDiningPlaces(path.join(assets,'hust-campus.glb'), path.join(assets,'data/catalog.json'))
// The publisher imports these once. Neither the public file server nor the APK serves the originals.
const seeds=[...campusNotes,...diningGuides].map(({source,imageUrl,...entry})=>({
  ...entry,credit:source.label,date:source.date,image:imageUrl && path.basename(imageUrl),
}))
await writeFile(path.join(build,'post-seeds.json'),JSON.stringify(seeds))
await cp(path.join(assets,'notes'),path.join(build,'seed-images'),{recursive:true})
await rm(path.join(assets,'notes'),{recursive:true})
const entries={}
async function collect(dir) {
  for(const entry of await readdir(dir,{withFileTypes:true})){const file=path.join(dir,entry.name);if(entry.isDirectory()){await collect(file);continue}
    entries[path.relative(build,file).split(path.sep).join('/')]=await readFile(file)
  }
}
await collect(build)
if (production) {
  if (!entries['index.html']) throw new Error('Missing release index.html')
  for (const [file,data] of Object.entries(entries)) {
    if (file === 'TESTING.md' || file.endsWith('.map') ||
        (file.startsWith('assets/') && file.endsWith('.js') &&
          /debug-toggle-btn|debug-panel|演示模式|演示课表|虚拟定位|fixtures\.json|sample-day\.json/.test(data.toString()))) {
      throw new Error(`Debug content in release: ${file}`)
    }
  }
}
const zip=path.join(release,production?'life-in-hust-web-release.zip':'hust-campus-web.zip')
await writeFile(zip,zipSync(entries,{level:6}));console.log(`Web package: ${zip} (${Object.keys(entries).length} files)`)
