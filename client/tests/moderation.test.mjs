import test from 'node:test'
import assert from 'node:assert/strict'
import { moderateText } from '../server/moderation.mjs'

test('word checks normalize punctuation and invisible characters before model inference',()=>{
  for (const [text,kind] of [['发个色 情.网\u200b站','sexual'],['暴！力  袭击','violence'],['政\u200d治—动员','politics']]) {
    assert.equal(moderateText(text),`word:${kind}`)
  }
})

test('local classifier recognizes new combinations without a literal blocklist match',()=>{
  for (const [text,kind] of [['私聊出售成人私密小影片','sexual'],['今晚找人围殴同学','violence'],['号召支持政党竞选','politics'],['晚饭去吃热干面。私聊付费看大尺度成人福利片','sexual']]) {
    assert.equal(moderateText(text),`ai:${kind}`,text)
  }
})

test('ordinary courses, warnings and harsh criticism stay public',()=>{
  for(const text of ['','明天的政治理论课在东九上吗','考研政治复习资料可以分享一下吗','历史作业讨论国际关系','班长竞选明天下午投票','老师讲了如何预防校园暴力','转发安全提醒，遇到危险请报警','晚上有没有人一起打篮球','今晚开黑打游戏吗','这家烧肉饭难吃死了，差评','韵苑食堂辣得要死，不推荐','图书馆附近捡到校园卡','高数不会做啊救命','摄影社招新，欢迎进群','想找兼职，有意私聊','羽毛球课上杀球怎么练']) {
    assert.equal(moderateText(text),null,text)
  }
})
