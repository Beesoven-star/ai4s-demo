// Offline experiment worksheets. File contents stay in the browser.
export interface Figure {
  text: string; unit: string; kind: 'ratio' | 'percent' | 'amount' | 'change' | 'range' | 'context' | 'subset'
  converted?: string; qualifier?: string
}
export interface Passage {
  quote: string; basis: string; values: Figure[]; samples: string[]; modes: string[]; baselines: string[]
  checks?: string[]; missing?: string[]; metrics?: string[]; more?: number; url: string
}
export interface Plan {
  id: string; label: string; observations: string[]; relation: string
  settings: string[]; unit: string; factors: string[]; record: string; suggestedFrom?: string
}
export interface Proposal {
  key: string; baseline: string; control: string; targets: Plan[]
  papers: { title: string; url: string; readings: Passage[]; more: number; state: 'unverified' | 'noNumbers' | 'figures' }[]
}
export const figureKind: Record<Figure['kind'],string> = {
  ratio: '倍数', percent: '比例', amount: '带单位数值', change: '变化幅度',
  range: '区间、变化或误差', context: '实验条件', subset: '样本计数',
}

export function formatFigure(v: Figure) {
  const value = v.text.replace(/\\times|\btimes\b/g, '×').replace(/\\[,! ]|[$\\]/g, '').replace(/--/g, '–')
  return [v.qualifier, value].filter(Boolean).join(' ') + (v.converted ? ' → ' + v.converted : '')
}

const clean = (value: string) => value.replace(/\r\n?/g, '\n').trim()
// Quoting alone does not stop Excel or WPS from evaluating untrusted cells.
function safe(value: string) {
  const text = clean(value)
  return /^[=+\-@\t\r\n＝＋－＠]/u.test(text) && !/^[+-]?\d+(?:\.\d+)?$/.test(text) ? "'" + text : text
}
export function csv(rows: string[][]) {
  return '\ufeff' + rows.map(row => row.map(value => '"' + safe(value).replace(/"/g,'""') + '"').join(',')).join('\r\n') + '\r\n'
}

export function saveTable(title: string, rows: string[][]) {
  const file = new Blob([csv(rows)], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(file)
  const link = document.createElement('a')
  link.href = url
  link.download = title.replace(/[<>:"/\\|?*\x00-\x1f]/g, '').slice(0, 85) + '.csv'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

// A quoted field may contain commas, line breaks and doubled quotes. Reject
// incomplete input instead of shifting the remaining values to other columns.
function parse(text: string) {
  if (text.length > 2_000_000 || /[\0\ufffd]/.test(text)) throw Error('请使用小于 2 MB 的 UTF-8 CSV 文件。')
  const rows: string[][] = []
  let row: string[] = [], value = '', quoted = false, closed = false
  const source = text.replace(/^\ufeff/, '').replace(/\r\n?/g, '\n') + '\n'
  for (let i=0; i<source.length; i++) {
    const c = source[i]
    if (quoted) {
      if (c !== '"') value += c
      else if (source[i+1] === '"') { value += '"'; i++ }
      else { quoted = false; closed = true }
    } else if (c === ',' || c === '\n') {
      row.push(clean(value))
      if (row.length > 45 || rows.length > 2000) throw Error('列数过多或超过 2,000 行，请按任务分表。')
      if (c === '\n') {
        if (row.some(Boolean)) rows.push(row)
        row = []
      }
      value = ''; closed = false
    } else if (c === '"' && !value && !closed) quoted = true
    else if (closed || c === '"') throw Error('CSV 引号或分隔符有误，请按原模板重新保存。')
    else value += c
  }
  if (quoted) throw Error('CSV 引号未闭合，未读取本次记录。')
  return rows
}

const fields = ['核对单版本','指标编号','指标原文','观测项','逐档改变','要求核实的条件','复测编号',
  '组间只改','基线设置','试验设置','基线读数','试验读数','基线单位','试验单位','基线记录位置','试验记录位置',
  '基线状态','试验状态','未配对原因']
export const runStates = ['完成', '失败', '超时', '未运行', '缺失']
const fixedColumns = 6
const unique = (values: string[]) => [...new Set(values)]
const levelNames = (p: Plan) => p.factors.length ? p.factors : ['']
const prefix = (key: string, p: Plan, observation: string, level: string) =>
  [key, p.id, p.label, observation, level, p.settings.join('、')].map(safe)
function blank(p: Plan) {
  return unique(['输入','环境','预算',...p.factors]).map(s=>s+'=').join('；') + '；'
}

export function template(key: string, plans: Plan[]) {
  const rows = [fields]
  for (const p of plans) for (const name of p.observations) for (const level of levelNames(p)) {
    for (const repeat of level ? ['R1','R2'] : ['R1']) {
      rows.push([...prefix(key,p,name,level), repeat, '', blank(p), blank(p), '', '', p.unit, p.unit, '', '', '', '', ''])
    }
  }
  return rows
}

function configuration(text: string) {
  const values = new Map<string,string>()
  for (const part of text.split(/[;；\n]/).filter(s=>s.trim())) {
    const pair = part.split(/[=＝]/).map(clean)
    if (pair.length !== 2 || !pair[0] || !pair[1] || /^(?:待填|待定|未知|同上|\.{2,}|[-—…?？]+)$/.test(pair[1]))
      throw Error('请把两组设置写成“名称=取值”，用分号分隔，并补齐空值。')
    if (values.has(pair[0])) throw Error('设置中重复填写了“' + pair[0] + '”。')
    values.set(pair[0], pair[1])
  }
  return values
}

function number(s: string) {
  if (!/^[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d{1,2})?$/.test(s)
      || s.split(/[Ee]/)[0].replace(/[+\-.]/g,'').replace(/^0+/,'').length>15
      || !Number.isFinite(Number(s))) throw Error('请填写不超过 15 位有效数字的读数，单位另填。')
  return Number(s)
}

interface Pair {
  row: number; name: string; level: string; repeat: string; delta: string; error: string
  baseline: string; treatment: string; excluded: string
}
interface Trial {
  pair: Pair; sameSettings: string; level: string; sign: number; unit: string
}
export interface CheckResult { pairs: Pair[]; warnings: string[]; skipped: number }

function outcome(row: string[], pair: Pair) {
  const { baseline, treatment } = pair
  if (!pair.repeat) throw Error('请填写复测编号。')
  if (!runStates.includes(baseline) || !runStates.includes(treatment))
    throw Error('两组状态请分别填写' + runStates.join('、') + '中的一种。')
  if (baseline === '完成' && treatment === '完成') {
    if (row[18]) throw Error('两组都标为完成，请核对状态和未配对原因。')
    return
  }
  if (!row[18]) throw Error('请记下未配对原因，保留超时和失败记录。')
  if ((baseline !== '未运行' && !row[14]) || (treatment !== '未运行' && !row[15]))
    throw Error('请注明已尝试各组的记录位置，资料缺失时填写排查记录位置。')
  pair.excluded = row[18]
}

function assess(row: string[], plan: Plan, pair: Pair): Trial {
  const [,, , ,axis,,repeat,variable,left,right,v0,v1,u0,u1,log0,log1] = row
  if (!repeat || !variable) throw Error('请填写复测编号和本次两组间唯一要改的设置名。')
  if (plan.factors.includes(variable)) throw Error('分档因素在同一对内须保持一致，另填组间唯一改动。')
  const a=configuration(left), b=configuration(right)
  const keys=unique(['输入','环境','预算',variable,...plan.factors,...a.keys(),...b.keys()]).sort()
  const missing=keys.filter(k=>!a.has(k)||!b.has(k))
  if (missing.length) throw Error('两组设置需要同时填写' + missing.join('、') + '。')
  const changed=keys.filter(k=>a.get(k)!==b.get(k))
  if (changed.length!==1 || changed[0]!==variable) {
    if (!changed.length) throw Error('两组设置完全相同，没有记录指定改动。')
    throw Error('实际变化为“' + changed.join('、') + '”。请只改变“' + variable + '”。')
  }
  if (!u0 || u0!==u1) throw Error('两组单位缺失或不一致，请统一口径后重新填写。')
  if (plan.unit && plan.unit!==u0) throw Error('该指标要求使用 ' + plan.unit + '，请核实换算和测量范围。')
  if (!log0 || !log1 || log0===log1) throw Error('请分别注明两组原始记录的位置。同一文件需标注不同位置。')
  const delta=number(v1)-number(v0)
  if (!Number.isFinite(delta)) throw Error('读数差值超出可计算范围。')
  pair.delta=(delta>0?'+':'') + Number(delta.toPrecision(12)) + ' ' + (u0==='%'?'个百分点':u0)
  pair.level=axis ? axis+' = '+a.get(axis) : ''
  const sameSettings=JSON.stringify(keys.filter(k=>k!==axis).map(k=>[k,a.get(k),b.get(k)]))
  return { pair, sameSettings, level: axis ? a.get(axis)! : '', sign:Math.sign(delta),unit:u0 }
}

// Each axis is a distinct scan. Repeats at a fixed setting measure
// reproducibility. Only consistent signs at different settings indicate a reversal.
function reviewGroup(plan: Plan, name: string, axis: string, trials: Trial[], warnings: string[]) {
  const tag = '「' + name + (axis ? ' · ' + axis : '') + '」'
  if (!trials.length) {
    warnings.push(tag + '缺少设置完整的记录。')
    return
  }
  if (new Set(trials.map(t => t.unit)).size > 1) {
    warnings.push(tag + '各次记录单位不一致，不合并判断。')
    return
  }
  if (new Set(trials.map(t => t.sameSettings)).size > 1) {
    warnings.push(tag + (axis ? '除分档因素外，还有设置随档位变化。' : '各次复测的设置不同。') + '不能归于单一因素。')
    return
  }
  const levels = new Map<string, number[]>()
  for (const trial of trials) {
    if (!levels.has(trial.level)) levels.set(trial.level, [])
    levels.get(trial.level)!.push(trial.sign)
  }
  if (axis && levels.size < 2) warnings.push(tag + '只有一个档位，需要至少两个不同取值才能检查变化方向。')
  const up: string[] = [], down: string[] = []
  for (const [level, values] of levels) {
    const positive = values.includes(1), negative = values.includes(-1)
    if (positive && negative) {
      warnings.push(tag + (axis ? '在 ' + level + ' 档' : '') + '复测差值有正有负，请先核对重复性。')
    } else if (positive) up.push(level)
    else if (negative) down.push(level)
  }
  if (axis && up.length && down.length)
    warnings.push(tag + '差值在 ' + down.join('、') + ' 档为负，在 ' + up.join('、') + ' 档为正，请复查反转样例。')
  if (axis && trials.some(t => !t.sign)) warnings.push(tag + '存在差值为零的档位，请核对是否仍有收益。')
  if ((plan.relation === 'series' || axis) && [...levels.values()].some(v => v.length === 1))
    warnings.push(tag + '有档位只有一次记录，建议独立复测。')
}

export function checkPairs(text: string, key: string, plans: Plan[]): CheckResult {
  const [header, ...rows] = parse(text)
  if (JSON.stringify(header) !== JSON.stringify(fields))
    throw Error('表头不匹配。请下载本页空白对照表，保留表头和各列顺序。')
  const targets = new Map<string, { plan: Plan; name: string; axis: string; trials: Trial[] }>()
  for (const plan of plans) for (const name of plan.observations) for (const axis of levelNames(plan))
    targets.set(JSON.stringify(prefix(key, plan, name, axis)), { plan, name, axis, trials: [] })

  const pairs: Pair[] = [], warnings: string[] = []
  const repeats = new Map<string, Pair>()
  let skipped = 0
  rows.forEach((row, i) => {
    if (row.length !== fields.length) throw Error('第 ' + (i + 2) + ' 行列数不一致，请检查逗号及引号。')
    const code = JSON.stringify(row.slice(0, fixedColumns))
    const target = targets.get(code)
    if (!target) throw Error('第 ' + (i + 2) + ' 行与本任务、版本或指标不符。请重新下载，不修改前六列。')
    const { plan } = target
    if (!row[7] && row[8] === blank(plan) && row[9] === blank(plan) && !row[10] && !row[11] && !row.slice(14).some(Boolean)) {
      skipped++
      return
    }
    const pair: Pair = { row: i + 2, name: row[3], level: row[4], repeat: row[6], delta: '', error: '',
      baseline: row[16], treatment: row[17], excluded: '' }
    pairs.push(pair)
    const identity = JSON.stringify([code, pair.repeat])
    const other = repeats.get(identity)
    if (other) {
      other.error = pair.error = '同一观测项与分档因素下复测编号重复，请分别编号。'
      other.delta = ''
      other.excluded = ''
      return
    }
    repeats.set(identity, pair)
    try {
      outcome(row, pair)
      if (!pair.excluded) target.trials.push(assess(row, plan, pair))
    } catch (e) { pair.error = (e as Error).message }
  })
  if (!pairs.length) throw Error('表内还没有填写对照记录。空白表不用于判定。')

  // Different quantities may use different units, but must come from
  // the same pair of runs before the results can be interpreted together.
  const runs = new Map<string, { plan: Plan; axis: string; trials: Trial[] }>()
  for (const { plan, name, axis, trials } of targets.values()) {
    const valid = trials.filter(t => !t.pair.error)
    reviewGroup(plan, name, axis, valid, warnings)
    if (plan.observations.length < 2) continue
    for (const trial of valid) {
      const id = JSON.stringify([plan.id, axis, trial.pair.repeat])
      if (!runs.has(id)) runs.set(id, { plan, axis, trials: [] })
      runs.get(id)!.trials.push(trial)
    }
  }
  for (const { plan, axis, trials } of runs.values()) {
    const label = '「' + plan.id + (axis ? ' · ' + axis : '') + ' · ' + trials[0].pair.repeat + '」'
    const missing = plan.observations.filter(name => !trials.some(t => t.pair.name === name))
    if (missing.length) warnings.push(label + '缺少同次观测的' + missing.join('、') + '，请补齐再合并解读。')
    if (new Set(trials.map(t => JSON.stringify([t.sameSettings, t.level]))).size > 1)
      warnings.push(label + '同次复测的观测项使用了不同设置，不能合并为同一组结果。')
  }
  return { pairs, warnings: unique(warnings), skipped }
}
