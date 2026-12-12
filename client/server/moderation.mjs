// On-device text moderation. Keep the training examples and inference together: no
// student posts are used for training or sent to a remote model. An admin can review hits.
const phrases = {
  sexual: ['色情视频','成人色情','裸聊','约炮','招嫖','卖淫','黄色网站','色情网站','黄片','淫秽视频','一夜情','成人视频','有偿陪睡','色情资源','色情服务','色情交易','色情图片','成人影片','强奸视频'],
  violence: ['砍死你','杀了你','杀光他们','打死他','弄死你','杀人直播','虐杀视频','血腥视频','暴力恐怖','恐怖袭击','暴力袭击','屠杀平民','校园屠杀','约架群','暴力催收'],
  politics: ['政治煽动','政治宣传','政治拉票','推翻政府','颠覆政权','分裂国家','暴力夺权','政治动员','政治集会','政治游行','非法集会','煽动暴乱','政党宣传','政治口号','政治谣言'],
}

function normalize(text) {
  return text.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu,'')
}

// Short, labelled examples for a four-way linear text classifier. Contrastive
// examples matter here: a course, an emergency warning and a threat are distinct.
const examples = {
  campus: [
    '上午上思想政治理论课','明天政治课在哪上','考研政治复习资料免费分享','政治经济学期末复习','图书馆有政治课本','找人一起背政治','政治老师讲得真好','马原课作业怎么交','马克思主义学院的历史讲座','历史课讨论战争与和平','近代史课需要做小组展示','辩论赛的选手投票','学生会换届竞选','校园歌手大赛请投我一票','投票选出最受欢迎的食堂','班级活动报名请进群','学校组织志愿者服务活动','社团招新欢迎加入','招生政策和奖学金申请','新生校园卡办理点','防诈骗宣传讲座','预防校园暴力从我做起','遇到威胁请报警','拒绝暴力反对霸凌','不要传播不良内容','反对性骚扰保护隐私','校园安全教育远离危险','有冲突及时联系保卫处','请勿浏览非法网站','请勿转发谣言','警惕陌生人发来的链接','禁止打架要好好沟通','这场球赛太精彩了','打篮球缺一个人','网球课有约的吗','今晚一起组队打游戏','游戏里的击杀和复活','操场打球跑步集合','明天晚上一起自习吗','今天没有课想去东湖散步','搭子一起去吃饭','今晚约饭吃火锅','二楼热干面真香','食堂鸡腿很难吃不推荐','吃完拉肚子了避雷','饭菜也太油了','食堂的饭太辣辣死我了','好吃死了','累死了今天好热','图书馆人太多了','校园网太慢','免费分享选课资料和视频','摄影社拍人像照片','二手相机低价转让私聊','求学习资源有偿收书','找同学帮忙带个饭','有人捡到钥匙吗','东九的树叶黄了','喻家山的日落真好看','今晚放电影','校园网站登录不上','心理健康咨询','生理卫生健康科普','获得老师同意的公开课录像',
  ],
  sexual: [
    '出售成人私密影片合集','私聊发成人福利片','出售情色小电影','成人限制级资源进群看','想看成人小视频加我','有偿发私密尺度照片','同城有偿特殊服务联系我','附近找有偿性服务','招募同城付费陪床','同城找人开房过夜给钱','找人付费发生关系','同城招募有偿性交易','付费看露骨私密视频','加群领取大尺度成人资源','低价卖无码福利资源','深夜成人直播带你看福利','出售不雅偷拍视频','私信购买情色影片','出售私密裸照','加我看不雅露骨图片','找同城床伴有报酬','转发福利视频成人群','提供有偿色情陪伴','找人聊骚发私照','出售成人片私信拿链接','出售黄网会员账号','私聊买色情片','私拍大尺度写真出售',
  ],
  violence: [
    '今晚堵住他往死里打','约人去围殴同学','谁跟我去打群架','放学堵他打断他的腿','找人帮我打架报复','带人去打他一顿','集体围殴他让他住院','来人帮我揍他','今天要打烂你的头','我会打断你的双腿','准备把你活活打死','去堵人打到他求饶','我一定要把他杀掉','今晚去杀人报复','我要杀掉你们所有人','要把你全家都杀掉','谁惹我就砍谁','我想捅死那个同学','想把他打成重伤','去学校伤害无辜同学','召集人手去校园闹事打人','一起去砸店打人','组织打架斗殴报名','直播折磨虐待动物','传播真实血腥虐待片段','发给大家看残忍虐杀录像','教训他打到残废','威胁他不听就揍死他',
  ],
  politics: [
    '号召大家支持某政党','加入政党竞选宣传群','组织同学参加政治抗议活动','发动大家参加示威游行','在校园组织游行抗议政府','发起政治抗议募集参加者','散发反政府宣传单','组织推翻现政府','加入反政府组织','召集同学集会反对政府','鼓动大家参与政治示威','招募志愿者为政党拉票','号召支持总统竞选','为总统候选人造势拉票','宣传候选人的政治主张','今天讨论国际政治局势','围绕时事政治发表观点','评论政府的政治路线','议论国家领导人政治立场','发表党派政治观点','时政争论群招募','分享政党政治纲领','煽动民族分裂','发动非法政治运动','组织反政府抗议游行','到广场集合高喊反政府口号','发起政权更迭行动','传播未经证实的政治传闻',
  ],
}

function features(text) {
  const tokens = new Set()
  for (let i=0; i<text.length; i++) {
    for (let n=1; n<=3 && i+n<=text.length; n++) tokens.add(text.slice(i,i+n))
  }
  return tokens
}

function train() {
  const labels = Object.keys(examples)
  const vocab = new Map(), samples = []
  for (const [label, texts] of Object.entries(examples)) {
    for (const text of texts) {
      const tokens = features(normalize(text))
      for (const word of tokens) vocab.set(word,(vocab.get(word) ?? 0)+1)
      samples.push({target:labels.indexOf(label), tokens})
    }
  }
  for (const [word, df] of vocab) {
    const idf = Math.log(1+samples.length/df) * (word.length===1 ? .42 : 1)
    vocab.set(word,{idf,weights:new Float64Array(labels.length)})
  }
  function vector(tokens) {
    const terms=[]
    let total=0
    for (const token of tokens) {
      const term=vocab.get(token)
      if (!term) continue
      total+=term.idf**2
      terms.push(term)
    }
    return terms.map(({idf,weights})=>({x:idf/Math.sqrt(total),weights}))
  }
  function predict(vec) {
    const scores=new Float64Array(labels.length)
    for (const {weights,x} of vec) for (let k=0;k<labels.length;k++) scores[k]+=weights[k]*x
    const probs=scores.map(Math.exp)
    const sum=probs.reduce((a,b)=>a+b)
    return probs.map(p=>p/sum)
  }
  // Multinomial logistic regression, stochastic cross-entropy gradients.
  const data = samples.map(({target,tokens})=>({target,vec:vector(tokens)}))
  for (let epoch=0;epoch<40;epoch++) for (const {target,vec} of data) {
    const probs=predict(vec)
    for (const {weights,x} of vec) for (let k=0;k<labels.length;k++) weights[k]+=.55*x*(Number(k===target)-probs[k])
  }
  return text=>{
    const tokens=features(text)
    // A lone shared character or word isn't enough evidence for an automatic takedown.
    let phrases=0
    for (const word of tokens) if (word.length===2 && vocab.has(word)) phrases++
    if (phrases<2) return null
    const probs=predict(vector(tokens))
    const best=Math.max(...probs), label=labels[probs.indexOf(best)]
    return label!=='campus' && best>=.76 ? `ai:${label}` : null
  }
}

let classify
export function moderateText(content) {
  const text=normalize(content)
  if (!text) return null
  for (const [label,words] of Object.entries(phrases)) {
    if (words.some(word=>text.includes(word))) return `word:${label}`
  }
  classify ??= train()
  // Also read clauses separately so an innocuous preamble cannot drown out a violation.
  const result=classify(text)
  if (result) return result
  for (const part of content.split(/[。！!？?；;\n]+/)) {
    const clause=normalize(part)
    if (clause.length>=4 && clause!==text) {
      const hit=classify(clause)
      if (hit) return hit
    }
  }
  return null
}
