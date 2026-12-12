import { dishNotes } from './featured-notes.ts'

const student = { label: 'dekrt、YiNN · 华科食堂美食推荐（2023）', url: 'https://dekrt.cn/tutorial/dining-hall/' }
const alumni = { label: '自主选拔在线 · 华科毕业生分享（2023）', url: 'https://www.zizzs.com/c/202311/127268.html' }

export interface Guide {
  id: string
  placeId: string
  title: string
  content: string
  imageUrl?: string
  meals?: string[]
  source: { label: string; url: string; date?: string; edited?: boolean; slide?: number }
}

export interface DiningGuide extends Guide {
  meals: string[]
}

// These are editorial summaries, never synthetic accounts, timestamps or votes.
export const diningGuides: DiningGuide[] = [
  ...dishNotes,
  { id: 'guide-yun-breakfast', placeId: 'canteen', meals: ['早餐'], title: '早八前的一碗馄饨',
    content: '想吃点热乎的，可以从韵苑一楼中间的馄饨窗口找起。喜欢酱汁裹在馄饨皮上的口感，也可以问问有没有干拌的。', source: student },
  { id: 'guide-yun-noodles', placeId: 'canteen', meals: ['午餐', '晚餐'], title: '砂锅面里加一只炸蛋',
    content: '韵苑一楼的陕西面食里，学生攻略点名了鸡蛋砂锅面。让炸蛋在汤里多泡一会儿，配现煮的面一起吃。偏爱干拌的可以选油泼面。', source: student },
  { id: 'guide-west2', placeId: 'west2', meals: ['早餐'], title: '西区过早，选个有书架的座位',
    content: '从西区出发、早课前还有一点空闲？校友推荐去西二吃早饭，一楼的书架是认路的好标志。', source: alumni },
  { id: 'guide-west2-lunch', placeId: 'west2', meals: ['午餐', '晚餐'], title: '想自己搭配荤素，去二楼看看',
    content: '两个人口味不一样也不用迁就。校友介绍西二二楼可以自助选菜，各自搭好一盘再碰头。', source: alumni },
  { id: 'guide-baijing', placeId: 'baijingyuan', meals: ['午餐', '晚餐'], title: '换个吃法，试试鸡丝凉米线',
    content: '想吃米线又不想喝热汤，可以在百景园找云南米线窗口，问问鸡丝凉米线。同行的同学想吃米饭，也可以看看自选菜。', source: student },
  { id: 'guide-jixian', placeId: 'jixianlou', meals: ['午餐', '晚餐'], title: '中区下课，先看看集贤楼',
    content: '在中区上完课，不想为一顿饭横穿校园，可以就近去集贤楼。校友推荐它的理由是性价比，先看当天的窗口菜单再选。', source: alumni },
  { id: 'guide-east1', placeId: 'east1canteen', meals: ['午餐', '晚餐'], title: '一楼吃卤味，二楼选香锅',
    content: '一个人吃饭可以在东一一楼找卤菜、猪脚饭或小米石锅。想和朋友一起选菜、分着吃辣的，再上二楼看看麻辣香锅。', source: student },
  { id: 'guide-east3', placeId: 'east3canteen', meals: ['午餐', '晚餐'], title: '东三的饭面二选一',
    content: '想吃带卤味的米饭，可以看看黑鸭饭；更想喝口热汤，就找拉面。两样都是同学在东三列出的推荐。', source: student },
  { id: 'guide-jijin-breakfast', placeId: 'jijinyuan', meals: ['早餐'], title: '热干面配蛋酒，武汉式过早',
    content: '集锦园进门左侧找一找热干面和蛋酒。不想吃面也可以换成豆皮；喜欢汤汤水水的，附近还有粉面窗口。', source: student },
  { id: 'guide-jijin', placeId: 'jijinyuan', meals: ['午餐', '晚餐'], title: '菠萝炒饭，或者一碗排骨粉',
    content: '偏爱酸甜口可以试试菠萝炒饭。想吃汤粉，可以点排骨粉配海带结和卤蛋。攻略特别提醒这里的辣椒酱很辣，先少加一点。', source: student },
  { id: 'guide-yuyuan', placeId: 'yuyuan', meals: ['午餐', '晚餐'], title: '铁板饭选黑椒还是香辣？',
    content: '在集贸附近想吃铁板饭，可以去喻园看看黑椒肥牛和香辣五花肉。喜欢拿卤汁拌饭的话，攻略还推荐了牛肚饭。', source: student },
]

export const guidesByPlace = new Map<string, DiningGuide[]>()
for (const guide of diningGuides) {
  const menu = guidesByPlace.get(guide.placeId)
  if (menu) menu.push(guide)
  else guidesByPlace.set(guide.placeId, [guide])
}
