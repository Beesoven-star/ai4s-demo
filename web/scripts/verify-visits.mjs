// A visit list keeps the questions, public evidence and export scope of selected people.
import assert from 'node:assert/strict'
import { createServer } from 'vite'

globalThis.location = new URL('http://127.0.0.1/visit-screening')
const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
try {
  const { agendaQuestion, agendaTitle, byPerson, book, livePeople, liveRows, selectedFor,
    visitDetails } = await server.ssrLoadModule('/src/visit-book.ts')
  const { visitForStudy } = await server.ssrLoadModule('/src/ic-judgment.ts')
  const { visitBrief, visitSheet, visitTable } = await server.ssrLoadModule('/src/visit-exports.ts')
  const { visitSearchQuery, screeningReason } = await server.ssrLoadModule('/src/visit-screening.ts')
  const filters = { task:'brakes', indicator:'motor', regions:['A','B'], keyword:'偏差' }
  assert.deepEqual(visitSearchQuery({ view:'merge' }), {})
  assert.deepEqual(visitSearchQuery({ ...filters, view:'merge', all:'1', add:'one' }), filters)
  assert.deepEqual(visitSearchQuery({ ...filters, view:'book', entry:'x', person:'one', followTask:'t' }), filters)
  const row = (subjectId, taskId, indicator, extra = {}) => ({
    subjectId, taskId, indicator, scope:taskId + '-v1', key:[taskId, indicator, subjectId].join('/'),
    taskTitle:'试验 ' + taskId, name:'同名团队', label:'1. 轮端转矩偏差。', question:'针对「轮端转矩偏差」，怎样复测？',
    token:indicator + taskId, limited:true, kind:'match', sources:[{ title:'公开报告', url:'https://example.test/notes', grade:'A' }],
    reason:'曾搭建全负载试验台。', boundary:'只限追问', conditions:['相同负载'], wanted:'原始曲线', notes:[], ...extra,
  })
  const a = row('one', 'brakes', 'motor')
  const b = row('one', 'steering', 'motor')
  const c = row('two', 'brakes', 'motor', {limited:false})
  const d = row('two', 'brakes', 'other', {wanted:'尺寸记录', label:'1.5 mm',question:'核对误差',urgent:true})
  const e = row('three', 'steering', 'motor')
  const items = [a,b,c,d,e]
  const groups = byPerson(items)
  assert.equal(groups.length,3) // equal display names must not collapse distinct identities
  assert.deepEqual(groups[0].items,[a,b])
  assert.deepEqual(groups[1].items,[c,d])
  assert.equal(groups[2].items[0],e)
  assert.equal(agendaTitle(a),'轮端转矩偏差。')
  assert.equal(agendaQuestion(a),'怎样复测？')
  assert.equal(agendaTitle(d),'1.5 mm')
  assert.equal(agendaQuestion({...a,kind:'manual'}), a.question)
  const saved = (e,status,extra={})=>({...e,status,active:true,stale:false,feedback:{summary:'私下反馈',due:'2026-07-01'},
    review:{reviewer:'内部经办人',reason:'未公开意见'},...extra})
  const set = (...entries) => { book.value = {items:entries,subjects:[],tasks:[],today:'2026-07-01'} }
  set(saved(a,'received'))
  assert.equal(liveRows.value.length,1)
  assert.equal(selectedFor({id:a.subjectId},'',a.taskId,{entries:[a]}).checked,true)
  assert.deepEqual(selectedFor({id:a.subjectId},'',a.taskId,{entries:items}).pairs,[a])
  assert.equal(selectedFor({id:a.subjectId},'',b.taskId,{entries:[b]}).checked,false)
  assert.equal(selectedFor({id:a.subjectId},'',a.taskId,{entries:[{...a,token:'new'}]}).checked,false)
  const source = { ...a.sources[0], studyId:'study', question:'哪些工作是共同完成的？' }
  const allIssues = ['one','two','three','four'].map(id => ({ indicator:id, taskId:a.taskId, url:source.url, text:'同一个问题' }))
  const study = visitForStudy({ id:a.subjectId, issues:allIssues, sources:[source], matchedWorks:[] },source)
  assert.equal(study.issues.filter(q=>q.indicator).length,4)
  assert(study.issues.some(q=>q.text===source.question))
  const unrelated = { ...a, indicator:'unrelated', sources:[{url:'https://example.test/other'}] }
  assert.deepEqual(selectedFor(study,'',a.taskId,{entries:[a,unrelated,b]}).pairs,[a])
  // Archived or obsolete selections must stay out of the list even with legacy feedback.
  for (const hidden of [{active:false},{stale:true}]) {
    set(saved(a,'accepted',hidden),saved(b,'planned'),saved(c,'planned',hidden))
    assert.deepEqual(liveRows.value.map(r=>r.key),[b.key])
    assert.deepEqual([...livePeople.value],[b.subjectId])
    assert.equal(selectedFor({id:a.subjectId},'',a.taskId,{entries:[a]}).checked,false)
  }
  set(saved(a,'accepted'),saved(b,'partial'))
  const brief=visitBrief(book.value.items).join('\n')
  const sheet=visitSheet(book.value.items).join('\n')
  assert.equal(brief.split('## 同名团队').length-1,1)
  const table=visitTable(book.value.items)
  assert.equal(table.length,3)
  assert.deepEqual(table.slice(1).map(r=>r[3]),[a.taskTitle,b.taskTitle])
  assert(table.every(r=>r.length===table[0].length))
  for (const doc of [brief, sheet, JSON.stringify(table)]) {
    assert.match(doc,/调研理由/)
    assert.match(doc,/具体问题/)
    assert.match(doc,/曾搭建全负载试验台/)
    assert.match(doc,/怎样复测/)
    assert.doesNotMatch(doc,/私下反馈|内部经办人|未公开意见|待复核|复核支持|登记反馈|跟进人|状态未知|已移出|部分支持|会后核对/)
  }
  assert.match(brief,/试验 brakes/)
  assert.match(brief,/试验 steering/)
  assert.equal(brief.split('https://example.test/notes').length-1,1)
  const cited = saved(a,'planned')
  const linked = saved({...b,workUrl:cited.sources[0].url,sources:[{title:'附表二',url:'https://example.test/table',grade:'B'}],
    notes:[{question:'细节',sources:[{title:'补充链接',url:cited.sources[0].url}]}]},'planned')
  for (const input of [[cited,linked],[linked,cited]]) {
    const text = visitBrief(input).join('\n')
    assert.match(text,/公开报告/)
    assert.match(text,/附表二/)
    assert.doesNotMatch(text,/登记成果|补充链接/)
    assert.equal(text.split(cited.sources[0].url).length-1,1)
  }
  assert.deepEqual(visitDetails(linked).questions,['怎样复测？','细节'])
  const extra = saved({...a, notes:[{question:'怎样复测？\n有哪些偏差？',wanted:a.wanted,sources:[]}],
    sources:[...a.sources,{title:'内部资料',grade:'internal',url:'https://private.test'},
      {title:'本机文件',url:'file:///D:/data'}]},'received')
  const visible=visitDetails(extra)
  assert.deepEqual(visible.questions,['怎样复测？','有哪些偏差？'])
  assert.deepEqual(visible.materials,['原始曲线'])
  assert.deepEqual(visible.sources,a.sources)
  assert.doesNotMatch(JSON.stringify(visitTable([extra]))+visitBrief([extra]).join(''),/private.test|file:\/\/\//)
  assert.equal(visitDetails({...extra,reason:'',sources:[],notes:[]}).reason,'尚无可核实的公开依据。')
  const offer={...a,workSummary:'负载下测过轮端转矩。'}
  const person={id:a.subjectId,sources:a.sources,reason:'只作一般参考',matchedWorks:[]}
  const plan={taskId:offer.taskId, entries:[offer]}
  assert.equal(screeningReason(person,plan),offer.workSummary)
  assert.equal(screeningReason({...person,id:'another'},plan),person.reason)
  assert.equal(screeningReason({...person,topicOnly:true},plan),person.reason)
  assert.equal(screeningReason(person,{...plan,taskId:'another'}),person.reason)
  const alias={url:'https://example.test/doi'}
  const studyRow={...person,group:'priority',sources:[alias]}
  const paper={grade:'B',sources:[alias,...a.sources]}
  assert.equal(screeningReason(studyRow,plan),person.reason)
  assert.equal(screeningReason({...studyRow,matchedWorks:[paper]},plan),offer.workSummary)
  assert.equal(screeningReason({...studyRow,matchedWorks:[paper,{...paper,sources:[alias]}]},plan),person.reason)
  assert.equal(screeningReason({...studyRow,matchedWorks:[{...paper,grade:'internal'}]},plan),person.reason)
  const qualified=visitDetails(saved(offer,'planned'))
  assert(qualified.reason.includes(offer.workSummary) && qualified.reason.includes(offer.boundary))
  assert.equal(qualified.limits,offer.reason)
  console.log('Verified visit selection, public reasons, questions, active rows and private export boundaries.')
} finally {
  await server.close()
}
