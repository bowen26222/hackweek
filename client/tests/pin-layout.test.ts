import assert from 'node:assert/strict'
import test from 'node:test'
import { placeLabel, type LabelBox } from '../src/atlas/pin-layout.ts'

test('at lunchtime on a narrow map, titles clear the toolbars and each projected pin',()=>{
  const pins=[[120,142,112,44],[188,130,109,44],[225,178,128,60],[99,173,128,60],[256,202,128,60]] as const
  const used:LabelBox[]=[
    {left:225,top:8,right:360,bottom:39}, {left:6,top:47,right:158,bottom:75},
    {left:6,top:281,right:108,bottom:301},
    ...pins.map(([x,y])=>({left:x-4,right:x+4,top:y-4,bottom:y+4})),
  ]
  for (const [x,y,w,h] of pins) {
    const {dx,dy}=placeLabel(x,y,w,h,364,307,used)
    const left=x-w/2+dx, bottom=y-9+dy, top=bottom-h, right=left+w
    assert.ok(bottom<y || top>y,'the line must not go through its own title')
    assert.ok(top>=0 && bottom<=307 && left>=0 && right<=364)
    for (const other of used.slice(0,-1)) {
      assert.ok(right<=other.left || left>=other.right || bottom<=other.top || top>=other.bottom,'occupied space')
    }
  }
})
