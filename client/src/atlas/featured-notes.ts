// Public copy-link URLs, with the original slide numbers (starting at 1).
const sources = {
  west: { id: '6b1cd797000000001003fdc6', label: '小红书 · Xi Yue', date: '2026-12-12',
    url: 'https://www.xiaohongshu.com/discovery/item/6b1cd797000000001003fdc6?source=webshare&xhsshare=pc_web&xsec_token=ABsdSSl3t8-3hK7dNe1bNGn8uEL--5p--31nmOewloMCY=&xsec_source=pc_share' },
  meals: { id: '6b1b82d4000000000b03b236', label: '小红书 · 旱波嗝', date: '2026-12-11',
    url: 'https://www.xiaohongshu.com/discovery/item/6b1b82d4000000000b03b236?source=webshare&xhsshare=pc_web&xsec_token=ABLHGQkwDkPnObtvA0KMahRcQ4gRxUQTBh-o9G2scgfNY=&xsec_source=pc_share' },
  baijing: { id: '6aaeabe3000000000b00ee0c', label: '小红书 · 莫得感情的喵', date: '2026-09-19',
    url: 'https://www.xiaohongshu.com/discovery/item/6aaeabe3000000000b00ee0c?source=webshare&xhsshare=pc_web&xsec_token=AB84KczEiLH95koAX-4KEsesEd3V8_0_AAFia8shZ_SX8=&xsec_source=pc_share' },
  luo: { id: '6b0d17ee000000002b03153b', label: '小红书 · 可乐.', date: '2026-12-11', edited: true,
    url: 'https://www.xiaohongshu.com/discovery/item/6b0d17ee000000002b03153b?source=webshare&xhsshare=pc_web&xsec_token=ABiU7iM4fxgQZqPbNs-EdmT6JQyHQeFS3yIQX0KHVgSQE=&xsec_source=pc_share' },
  bbq: { id: '6b192bb9000000001100e423', label: '小红书 · 易梦', date: '2026-12-09', edited: true,
    url: 'https://www.xiaohongshu.com/discovery/item/6b192bb9000000001100e423?source=webshare&xhsshare=pc_web&xsec_token=ABdaRmpwXwU-e5DDhaJsnMc9meGQkA_-tqagCJESxhjtY=&xsec_source=pc_share' },
  sushi: { id: '6af287a40000000009023b12', label: '小红书 · WINWINwin', date: '2026-11-10',
    url: 'https://www.xiaohongshu.com/discovery/item/6af287a40000000009023b12?source=webshare&xhsshare=pc_web&xsec_token=ABhMZFgPngh42zea-wZ8QUhdyLBGbzx5Gvbvu1yQGdmKs=&xsec_source=pc_share' },
  hill: { id: '6b1b839200000000280221ea', label: '小红书 · 月男MOTM', date: '2026-12-11',
    url: 'https://www.xiaohongshu.com/discovery/item/6b1b839200000000280221ea?source=webshare&xhsshare=pc_web&xsec_token=ABLHGQkwDkPnObtvA0KMahRW1MV7QMYTz5XqOajvTXoXg=&xsec_source=pc_share' },
  east9: { id: '6b191e5a000000000e001465', label: '小红书 · blooow', date: '2026-12-10', edited: true,
    url: 'https://www.xiaohongshu.com/discovery/item/6b191e5a000000000e001465?source=webshare&xhsshare=pc_web&xsec_token=ABdaRmpwXwU-e5DDhaJsnMcyFX2ZmU2dNmFuhfAXYTizk=&xsec_source=pc_share' },
  library: { id: '6b18db31000000001b029ca1', label: '小红书 · 喻家山下', date: '2026-12-09',
    url: 'https://www.xiaohongshu.com/discovery/item/6b18db31000000001b029ca1?source=webshare&xhsshare=pc_web&xsec_token=ABd-b5UeBLXhzfgKb36PkNqOqsCd4-5lwbw1M4nkQ--ZM=&xsec_source=pc_share' },
  west12: { id: '6b1804ff0000000016008ac6', label: '小红书 · 小孩kid', date: '2026-12-09',
    url: 'https://www.xiaohongshu.com/discovery/item/6b1804ff0000000016008ac6?source=webshare&xhsshare=pc_web&xsec_token=ABd-b5UeBLXhzfgKb36PkNqKLhlnbW_bJ1tMNtbpDogA8=&xsec_source=pc_share' },
}

function photo(key: keyof typeof sources, slide: number, placeId: string, title: string, content: string) {
  const { id, ...source } = sources[key]
  const frame = id + '-' + slide
  return { id: 'guide-' + frame, placeId, title, content, imageUrl: 'static/notes/' + frame + '.webp', source: { ...source, slide } }
}

export const dishNotes = [
  { ...photo('west', 1, 'dining-node-1194992425', '西一二楼的烧鸭饭',
    '鸭肉切成厚片铺在米饭上，旁边还有一勺牛肉。原帖这份把溏心蛋换成了牛肉，分量很足。'), meals: ['午餐', '晚餐'] },
  { ...photo('meals', 9, 'canteen', '皮蛋鲜肉馄饨',
    '馅里有皮蛋的香味，鲜肉和热汤把味道衬得很柔和。原本不太敢试这个搭配的作者，吃完最喜欢的就是这口鲜。'), meals: ['早餐', '午餐'] },
  { ...photo('meals', 3, 'dining-way-103757333', '手撕鸡锅巴饭',
    '进东教工食堂往最左边走。青菜、彩椒和手撕鸡铺在热锅里，拌开之前先从锅边挖一勺带脆底的饭。'), meals: ['午餐', '晚餐'] },
  { ...photo('meals', 6, 'jijinyuan', '集锦园热干面',
    '红碗里是刚拌开一半的热干面，芝麻酱还挂在面上。原帖作者把这碗排进了自己心里的华科前三。'), meals: ['早餐'] },
  { ...photo('meals', 10, 'jixianlou', '集贤楼清汤馄饨',
    '清汤里漂着紫菜和香菜，碗边能看到薄薄的馄饨皮。想吃顿清淡的早饭，可以来集贤楼看看。'), meals: ['早餐'] },
  { ...photo('baijing', 2, 'baijingyuan', '干锅凤爪',
    '百景园三楼的嬢嬢来川。凤爪炖得软糯，底下的土豆片也吸足了酱汁。原帖点的是微辣，怕辣的话可以再减一档。'), meals: ['午餐', '晚餐'] },
  { ...photo('baijing', 3, 'baijingyuan', '冬阴功小锅米线',
    '在云南米线窗口找这碗。汤里有青柠的酸香，配上虾、番茄和鹌鹑蛋，咸辣里带一点清爽。'), meals: ['午餐', '晚餐'] },
  { ...photo('baijing', 6, 'baijingyuan', '云南杂酱小锅米线',
    '把酸菜肉末拌进米线里，挑一筷子还能带上千张、豆芽和韭菜。想吃配菜多一点的，可以试这碗。'), meals: ['午餐', '晚餐'] },
  { ...photo('bbq', 3, 'dining-node-11395851430', '红糖麻糍',
    '东区排档江湖的烧烤双人餐里，最让两位同学惦记的反倒是这盘甜点。金黄的小条装在藤篮里，趁热分着吃。'), meals: ['晚餐'] },
  { ...photo('bbq', 4, 'dining-node-11395851430', '焦香烤五花肉',
    '五花肉切得不厚，肥瘦相间，边缘煎得焦香。原帖里这一盘是和室友一起吃烧烤双人餐时拍的。'), meals: ['晚餐'] },
  { ...photo('luo', 4, 'dining-way-1462095268', '小骆川辣子鸡',
    '满盘干辣椒里藏着大块鸡肉。看起来红得厉害，原帖作者吃下来觉得辣度比想象中温和。'), meals: ['午餐', '晚餐'] },
  { ...photo('luo', 5, 'dining-way-1462095268', '鱼香肉丝',
    '酸甜口的鱼香汁裹着肉丝和配菜。几个人一起点川菜，想搭一道下饭的，可以留个位置给它。'), meals: ['午餐', '晚餐'] },
  { ...photo('sushi', 6, 'dining-node-14348566091', '三文鱼寿司',
    '光谷世界城这家寿司郎，原帖最推荐三文鱼。夹起来就能看到鱼片的厚度，鱼肉两端垂在饭团外面。'), meals: ['午餐', '晚餐'] },
]

export const campusNotes = [
  photo('hill', 1, 'peak', '喻家山的冬日慢跑',
    '石头缝里落了黄叶，头顶还是一片绿。一位跑友把喻家山当作备赛的训练场，顺着山路的起伏放慢脚步，反倒跑得更轻松。'),
  photo('east9', 1, 'east9', '去东九复习，顺路收集了一个秋天',
    '从银杏刚泛黄到落叶铺满路，期末复习也走过了好几周。骑车去东九时，树上的金光成了这段日子里最放松的几分钟。'),
  photo('library', 4, 'building-way-98867853', '东图大厅里的考研加油包',
    '东校区图书馆把祝福装进了一排排纸袋。华科明信片、暖宝宝和纸巾，是这次送给备考同学的小礼物。'),
  photo('west12', 2, 'west12', '降温后的西十二，又安静了',
    '冷空气过后，窗外的金黄换成了交错的枝条。来拍银杏的人少了，熟悉的课间也跟着安静下来。'),
]
