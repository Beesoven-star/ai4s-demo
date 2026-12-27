// Local, user-selected slices of a published table. No inferred row joins,
// guesses about merged cells or transfer of results into task evidence.
export interface PublishedTable { header: string[]; rows: string[][] }
export interface Difference {
  metric: string; before: string; after: string; delta: string; note: string
}
export interface TableCheck {
  settings: { name: string; before: string; after: string }[]
  changed: string[]; differences: Difference[]; warning: string
}

export function readTable(raw: string): PublishedTable {
  if (raw.length > 150_000) throw Error('请只粘贴本次需要的表头和对照行。')
  const lines = raw.replace(/^\ufeff/, '').split(/\r\n?|\n/).filter(line => line.trim())
  const tsv = lines[0]?.includes('\t')
  const split = (line: string) => (tsv ? line.split('\t') :
    line.trim().replace(/^\||\|$/g, '').split('|')).map(v => v.trim())
  const [header, ...rows] = lines.map(split)
  if (!tsv && rows[0]?.every(cell => /^:?-{3,}:?$/.test(cell))) rows.shift()
  if (!header || header.length < 2 || header.length > 40 || rows.length < 2 || rows.length > 200)
    throw Error('请粘贴一行表头、2 至 200 行数据，列间用制表符或竖线分隔，最多 40 列。')
  if (header.some(v => !v || v === '^') || new Set(header).size !== header.length)
    throw Error('请补全合并表头，每列使用不同的完整名称，并注明单位。')
  const bad = rows.findIndex(row => row.length !== header.length)
  if (bad >= 0) throw Error('第 ' + (bad + 1) + ' 条数据列数与表头不同，未自动移位或补值。')
  return { header, rows }
}

function quantity(cell: string) {
  const m = cell.match(/^([+−-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d{1,2})?)\s*(%|％|×|[A-Za-zμµ°\u4e00-\u9fff][\w\u4e00-\u9fffμµ°²³/·-]*)?$/)
  if (!m || m[1].split(/[eE]/)[0].replace(/\D/g, '').replace(/^0+/, '').length > 15) return
  const value = Number(m[1].replace('−', '-'))
  if (Number.isFinite(value)) return { value, unit: (m[2] || '').replace('％', '%') }
}

function difference(metric: string, before: string, after: string): Difference {
  const data = { metric, before, after, delta: '', note: '' }
  const a = quantity(before), b = quantity(after)
  if (!a || !b) return { ...data, note: '含缺值、区间、误差或其他标记，请查原表。' }
  if (a.unit !== b.unit) return { ...data, note: '两组单位不同或一侧缺单位。' }
  const headerUnit = metric.match(/[(（\[]\s*([%％×]|[kKMGT]?[bB](?:ps|\/s)?|[kMGT]?Hz|[fpnuµμm]?[sWJV]|cycles?|次数|次|周期|秒|毫秒|分|个|μs)\s*[)）\]]$/)?.[1]?.replace('％', '%')
  const percent = headerUnit === '%' || /[%％]$/.test(metric)
  if (a.unit && ((percent && a.unit !== '%') || (headerUnit && headerUnit !== a.unit)))
    return { ...data, note: '表头与单元格单位不一致。' }
  const unit = percent || a.unit === '%' ? '个百分点' : a.unit || headerUnit || ''
  const value = b.value - a.value
  if (!Number.isFinite(value)) return { ...data, note: '数值超出可计算范围。' }
  const delta = (value > 0 ? '+' : '') + Number(value.toPrecision(12)) + (unit ? ' ' + unit : '')
  return { ...data, delta, note: unit ? '' : '原表单位待核对。' }
}

export function compareRows(table: PublishedTable, n: number, base: number, trial: number): TableCheck {
  const { header, rows } = table
  if (!Number.isInteger(n) || n < 1 || n >= header.length) throw Error('请至少保留一列条件和一列观测项。')
  if (!rows[base] || !rows[trial] || base === trial) throw Error('请选取两条不同的数据。')
  const settings = header.slice(0, n).map((name, i) => ({ name, before: rows[base][i], after: rows[trial][i] }))
  if (settings.some(v => [v.before, v.after].some(x => !x || /^(?:[-—^…]+|N\/A|同上|未知|待填)$/i.test(x))))
    throw Error('两行的实验条件需要逐列写全。请先展开合并单元格。')
  const changed = settings.filter(v => v.before !== v.after).map(v => v.name)
  const warning = !changed.length ? '条件列完全相同，无法识别本次改动。' : changed.length > 1
    ? '有多项变化，差值不能单独归因。' : ''
  const differences = header.slice(n).map((name, i) => difference(name, rows[base][n+i], rows[trial][n+i]))
  return { settings, changed, differences, warning }
}

export function sampleCoverage(total: string, matched: string, passed: string) {
  const raw = [total, matched, passed].map(v => v.trim())
  if (!raw.every(s => /^\d{1,12}$/.test(s))) throw Error('三个数量都请填写非负整数。')
  const [all, pairs, success] = raw.map(Number)
  if (!all || pairs > all || success > pairs)
    throw Error('总体须大于零，配对数不能超过总体，符合数不能超过配对数。请核对三者统计的是否为同一类样本。')
  function pct(a: number, b: number) {
    const value = (100 * a / b).toFixed(2)
    if (value === '100.00' && a < b) return '>99.99%'
    if (value === '0.00' && a > 0) return '<0.01%'
    return String(Number(value)) + '%'
  }
  return { left: all - pairs, coverage: pct(pairs, all), rate: pairs ? pct(success, pairs) : '无可比样本' }
}

// One rectangular record per quantity. Repeating the source location and
// group definitions keeps separately filtered rows interpretable.
export function publishedRows(
  title: string, url: string, location: string,
  comparison: { data: TableCheck; base: number; trial: number } | undefined,
  sample?: [string, string, string],
) {
  const rows = [[
    '论文', '出处', '原表或章节', '记录类型', '基线行', '比较行', '基线条件', '比较组条件',
    '变动项', '观测项', '基线', '比较组', '比较组减基线', '待核对',
    '样本总数', '实际配对数', '其中符合数', '未配对数', '配对覆盖率', '配对内符合率', '范围',
  ]]
  const common = [title, url, location]
  const scope = '本地手工摘录，未核实验条件，不作为任务验收或团队分工依据。'
  if (comparison) {
    const { data, base, trial } = comparison
    const condition = (side: 'before' | 'after') => data.settings.map(v => v.name + '=' + v[side]).join('；')
    for (const d of data.differences) {
      rows.push([...common, '原表对照', String(base + 1), String(trial + 1),
        condition('before'), condition('after'), data.changed.join('、'), d.metric, d.before, d.after,
        d.delta, [data.warning, d.note].filter(Boolean).join(' '), '', '', '', '', '', '', scope])
    }
  }
  if (sample) {
    const cohort = sampleCoverage(...sample)
    rows.push([...common, '样本分母', ...Array(10).fill(''), ...sample, String(cohort.left),
      cohort.coverage, cohort.rate, scope])
  }
  return rows
}
