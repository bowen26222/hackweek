import test from 'node:test'
import assert from 'node:assert/strict'
import { courseRooms, featureAt, offeredAt } from '../../product/atlas-inspector.js'

test('lab locations need independent evidence and must not override campus or online status', () => {
  const lab = {id:'way/1',name:'逸夫科技楼'}
  const names = new Map([['科技楼', lab],['同名实验室', null]])
  const locate = row => offeredAt(row, {[lab.id]:lab}, names)
  assert.equal(locate({location:'科技楼 Ｎ２０３'}), lab)
  assert.equal(locate({location:'分光计实验室', featureId:lab.id}),lab)
  for (const row of [{location:'',title:'科技楼'}, {location:'科技楼家属楼'}, {location:'同名实验室'}, 
    {location:'科技楼N203',campus:'同济'}, {location:'科技楼N203',online:true}, {location:'科技楼',featureId:'way/2'}])
    assert.equal(locate(row),null)
})

test('sports class names never imply a campus or masquerade as a court assignment', () => {
  const east = {id:'way/1',name:'韵苑网球场'}, west = {id:'way/2',name:'西网球场'}
  const aliases = new Map([[east.name,east], [west.name,west]])
  const locate = location => offeredAt({type:'re',title:'网球 三', location},{},aliases)
  assert.equal(locate('华中科技大学主校区韵苑网球场（第3号场）'),east)
  assert.equal(locate('西网球场 2 号场地'),west)
  for (const location of ['网球场','同济韵苑网球场','韵苑网球场门口','以课程为准','']) assert.equal(locate(location),null)
})

test('same course can locate multiple buildings and multiple rooms without taking a first match', () => {
  const index = courseRooms({venues:{
    east:{featureId:'way/1',rooms:{D101:['工程数学','外语'],A201:['工程数学']}},
    west:{featureId:'relation/2',rooms:{N202:['工程数学']}}
  }})
  assert.deepEqual(index.get('way/1').find(s=>s.name==='工程数学').rooms,['D101','A201'])
  assert.deepEqual(index.get('relation/2').map(s=>s.rooms),[['N202']])
  assert.deepEqual(index.get('way/1').find(s=>s.name==='外语').rooms,['D101'])
})

test('a merged roof primitive picks the owner of the clicked vertices, not the nearest named building', () => {
  const atlasFeatures = {a:{name:'教室楼'}, b:{name:'书店'}}
  const gltf = {scene:0, scenes:[{extras:{atlasFeatures}}], meshes:[{primitives:[
    {extras:{atlasRuns:[[6,null],[10,'a'],[13,'b']]}}, {extras:{sourceMaterial:'ground'}}
  ]}]}
  assert.equal(featureAt(gltf,'0 0 5 1 4 0.1 0.2 0.7'),null)
  assert.equal(featureAt(gltf,'0 0 6 8 9 0.1 0.2 0.7'),atlasFeatures.a)
  assert.equal(featureAt(gltf,'0 0 10 12 11 0.1 0.2 0.7'),atlasFeatures.b)
  assert.equal(featureAt(gltf,'0 1 6 8 9 0.1 0.2 0.7'),null)
  assert.equal(featureAt(gltf,null),null)
})
