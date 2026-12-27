"""Publish an offline audit from completed runs. No labels or comments enter retrieval."""
import argparse
from contextlib import closing
import csv
from html import escape
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from .common import ROOT, artifact_root, digest, load, must, sha, write


def rows(run):
    return [row for task in run['data'] for row in task['rows']]


def note_key(task, row):
    # A human observation becomes stale if the inputs or cited evidence change.
    references = [(s['kind'], s.get('subjectId'), s['url'], s['text']) for s in row['sources']]
    return digest([task['scope'], row['label'], row['conditions'], references])


def score(items):
    def count(field):
        return sum(bool(r.get(field)) for r in items)
    return dict(direct=count('direct'), peers=count('peers'), offers=count('offers'),
                survey=sum(bool(r['offers'] or r.get('contacts')) for r in items))


def result_state(task):
    return dict(scope=task['scope'], owner=task['owners'],
                results=[{k: r.get(k) for k in ('label', 'conditions', 'status', 'sources',
                                                 'paperHits', 'direct', 'peers', 'offers', 'contacts')}
                         for r in task['rows']])


def reading(task, domestic=None):
    return [(w['id'], w['url']) for w in task['reading']
            if domestic is None or w['domestic'] == domestic]


def existing_check(current, existing):
    """Compare against the original task IDs without mixing registered work into the control."""
    must(existing['existing'] and all(existing[k] == current[k] for k in ('inputs', 'snapshot', 'scopes')),
         'Existing tasks and recreation require the same snapshot and requirements')

    def relevant(row):
        sources = sorted((s['kind'], s['subjectId'], s['url'], s['text']) for s in row['direct'])
        choices = [sorted((p['id'], p['workUrl'], p['limited'], (p.get('unit') or {}).get('id', ''))
                          for p in row[key]) for key in ('offers', 'peers', 'contacts')]
        return row['status'], row['publicationOnly'], sources, choices

    checked = equal = pinned = 0
    for task, original in zip(current['data'], existing['data'], strict=True):
        must(original['original'] == original['id'] == task['original'] and task['scope'] == original['scope'],
             'Wrong original task')
        pinned += sum(bool(w['origin'] or w['registered']) for w in original['reading'])
        for a, b in zip(task['rows'], original['rows'], strict=True):
            must(a['label'] == b['label'] and a['conditions'] == b['conditions'], 'Indicator or conditions changed')
            checked += 1
            equal += relevant(a) == relevant(b)
    return dict(checked=checked, equal=equal, pinned=pinned)


def check_channel(task, off, again):
    channel = task['retrieval']['haystack']
    disabled = off['retrieval']['haystack']
    must(not disabled['active'] and disabled.get('reason') == 'disabled', 'Invalid control')
    must(task['matching']['haystack'] == again['retrieval']['haystack'] == channel, 'Inconsistent retrieval')
    must(task['available'] == off['available'] == again['available'], 'Candidate pool changed')
    if channel['active']:
        must(channel['candidates'] == task['available'], 'Supplement changed the candidate pool')
    else:
        # A mixed batch can contain single-criterion tasks. Do not claim an
        # active supplement here, or silently treat a failed installation as a run.
        must(channel.get('reason') in ('not-applicable', 'no-signal'), 'Supplement failed or was disabled')
        must(reading(task) == reading(off) and result_state(task) == result_state(off), 'Fallback changed results')
    return channel


def run_at(directory):
    path = artifact_root(directory)
    run = load(path / 'results.json')
    must(not run['existing'], 'Use freshly created tasks, not the originals')
    database = path / 'tasks.sqlite'
    must(sha(database) == run['db'], 'The retained database has changed')
    with closing(sqlite3.connect(database.as_uri()+'?mode=ro&immutable=1', uri=True)) as connection:
        must(connection.execute('PRAGMA quick_check').fetchone()[0] == 'ok', 'Bad database')
        for task in run['data']:
            saved = connection.execute('SELECT payload FROM judgment_tasks WHERE id=?', (task['id'],)).fetchone()
            must(saved, 'Recreated task is missing from retained database')
            stored, scope = json.loads(saved[0]), task['scope']
            must(stored['id'] == task['id'] and stored['title'] == scope['title']
                 and stored['question'] == scope['goal'] and stored['topic'] == scope['topic']
                 and [r['label'] for r in stored['criteria']] == [r['label'] for r in scope['indicators']],
                 'Retained task differs from evaluated task')
    must(digest([t['scope'] for t in run['data']]) == run['scopes'], 'Scope digest mismatch')
    must(len(run['data']) == len(set(t['original'] for t in run['data'])), 'Duplicate source task')
    for task in run['data']:
        must([i['label'] for i in task['scope']['indicators']] == [r['label'] for r in task['rows']],
             'Indicator omission or reordering')
        must(task['id'] != task['original'], 'New task ID required')
        for row in task['rows']:
            direct = [s for s in row['sources'] if s.get('owner') == 'team' and s.get('subjectId')
                      and s['kind'] in ('record', 'annotation')]
            keys = {(s['subjectId'], s.get('workUrl') or s['url']) for s in direct if not s.get('publicationOnly')}
            peers = [o for o in row['offers'] if not o['limited'] and o['id'] not in task['owners']
                     and (o['id'], o.get('workUrl') or o['source']['url']) in keys]
            must(row['direct'] == direct and row['peers'] == peers and row['peerDirect'] == bool(peers),
                 'Independent tally failed')
    return run


def verify(current, reference, repeat, before):
    ids = set(t['original'] for t in current['data'])
    for run in (current, reference, repeat, before):
        must(run['inputs'] == current['inputs'] and run['scopes'] == current['scopes'],
             'Different database contents or task definitions')
        fresh = {t['id'] for t in run['data']}
        must(not ids & fresh and len(fresh) == len(run['data']), 'Repeated task IDs')
        ids.update(fresh)
    must(current['snapshot'] == reference['snapshot'] == repeat['snapshot'], 'Code or model drift')
    comparisons = []
    for task, off, again, old in zip(*[r['data'] for r in (current, reference, repeat, before)], strict=True):
        must(task['original'] == off['original'] == again['original'] == old['original'], 'Task order changed')
        hs = check_channel(task, off, again)
        must(result_state(task) == result_state(again), 'Repeated evidence or offer selection changed')
        must(reading(task) == reading(again), 'Repeated reading order changed')
        for r in task['rows']:
            expected = {(v['id'], v['workUrl']) for v in [*r['offers'], *r['contacts']]}
            observed = {(v['subjectId'], v['workUrl']) for v in r['survey']['plan']}
            must(not r['survey']['missing'] and expected == observed, 'Survey lost or added a work')
        summary = dict(id=task['id'], original=task['original'], hs=hs, title=task['scope']['title'],
                       before=score(old['rows']), now=score(task['rows']), off=score(off['rows']))
        for area, domestic in (('domestic', True), ('other', False)):
            a, b = reading(off, domestic), reading(task, domestic)
            summary[area] = dict(total=len(b), added=len(set(b) - set(a)), removed=len(set(a) - set(b)),
                                 moved=sum(x != y for x, y in zip(a, b)))
        comparisons.append(summary)
    return comparisons


def esc(value):
    return escape(str(value), quote=True)


def link(url, text):
    try:
        uri = urlsplit(url)
        if uri.scheme in ('http', 'https') and uri.hostname and not uri.username and not uri.password:
            return f'<a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{esc(text)} ↗</a>'
    except (TypeError, ValueError):
        pass
    return esc(text)


def csv_value(v):
    value = str(v).replace('\t', ' ').replace('\n', ' ').replace('\r', ' ')
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value


def verdict(row):
    if not row['direct']:
        return '未找到'
    if row['publicationOnly']:
        return '仅论文'
    return '有依据'


def names(items):
    return '、'.join(dict.fromkeys(o['name'] for o in items))


def contacts(row):
    return '、'.join(p['name'] + '（' + p['unit']['name'] + '）' for p in row['contacts'])


def proof_credits(row):
    people, roles, papers = {}, {}, {}
    for entry in [*row['offers'], *row['sources']]:
        a = entry.get('attribution') or {}
        if entry.get('owner') == 'external':
            continue
        for p in a.get('people', []):
            k = p['id'], p['url']
            if k not in people or p.get('contact'):
                people[k] = p
        for r in a.get('roles', []):
            if r['execution']:
                roles[r['url'], r['quote']] = r
        if study := a.get('projectEvidence'):
            papers[study['url']] = study
    return list(people.values()), list(roles.values()), list(papers.values())


def detail(row):
    pieces = []
    people, statements, studies = proof_credits(row)
    if people:
        labels = []
        for p in people:
            byline = link(p['url'], p['name'])
            if unit := p.get('contact'):
                byline += ' · ' + link(unit['url'], unit['name'])
            if byline not in labels:
                labels.append(byline)
        pieces.append('<p><b>可查的作者与联系单位</b>　' + '　'.join(labels) + '</p>')
    for r in statements:
        where = f"第 {r['page']} 页" if r.get('page') else '作者声明'
        pieces.append(f"<p><b>原文分工</b>　{esc(r['quote'])}　{link(r['url'], where)}</p>")
    for ref in studies:
        pieces.append(f"<p><b>方法线索</b>　{link(ref['catalogue'], '项目目录')} 引用了"
                      f"{link(ref['url'], ref['title']+' · '+ref['location'])}。"
                      f"该引用不证明项目组承担了论文中的实验。</p>")
    if row['offers']:
        pieces.append('<p><b>可核对的候选成果</b>　' + '　'.join(
            link(p['source']['url'], p['name']) + ('（仅供参考）' if p['limited'] else '')
            for p in row['offers']) + '</p>')
    if row['sources']:
        pieces.append('<ul>')
        for s in row['sources']:
            tag = s['basis']
            if s.get('publicationOnly'):
                tag += ' · 仅机构署名'
            if s['owner'] == 'external':
                tag += ' · 境外参考'
            pieces.append(f"<li><b>{esc(s['name'] or s['ownerLabel'])}</b>　{esc(tag)}<br>"
                          f"{link(s['url'], s['title'])}<p>{esc(s['text'])}</p></li>")
        pieces.append('</ul>')
    if not pieces:
        pieces.append('<p>本次未定位到与该项对应的来源，无法据此判断队伍能力。</p>')
    return ''.join(pieces)

STYLE = """
:root{--paper:#f7f8f6;--ink:#192f30;--muted:#536665;--rule:#d9e2de;--teal:#075f54;--rust:#95521c}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.7 "Microsoft YaHei UI","PingFang SC",sans-serif}
main{max-width:1140px;margin:0 auto;padding:40px 34px 90px}
h1,h2,h3,p,ul{margin:0}a{color:var(--teal);text-decoration:underline;text-underline-offset:3px;overflow-wrap:anywhere}
.top{display:flex;justify-content:space-between;padding-bottom:11px;border-bottom:2px solid var(--teal);color:var(--teal);font-size:13px;letter-spacing:.06em;font-weight:bold}
h1,h2{font-family:"Noto Serif CJK SC",SimSun,serif;line-height:1.38}
h1{font-size:clamp(26px,3.8vw,42px);margin:22px 0 13px}
.intro{max-width:920px;color:var(--muted);font-size:16px}
.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:1px;border:1px solid var(--rule);background:var(--rule);margin:24px 0 12px}
.metric{background:white;padding:16px 21px}.metric b{font:600 38px/1.28 Georgia;color:var(--teal);font-variant-numeric:tabular-nums}
.metric span{display:block;font-size:14px;font-weight:bold}.metric small{font-size:16px;color:var(--muted);margin-left:6px}
.sub{font-size:13px;line-height:1.75;color:var(--muted)}.note{border-left:3px solid var(--teal);padding-left:12px;margin:12px 0 19px}
.task{margin:32px 0;scroll-margin-top:20px}
h2{font-size:clamp(19px,2.3vw,25px);margin:7px 0}
.over{color:var(--teal);font-size:13px;letter-spacing:.06em;font-weight:650}
.over span{margin-left:18px;letter-spacing:.02em}
.goal{margin:0 0 14px}
.filters{display:flex;align-items:center;gap:9px;flex-wrap:wrap;padding:19px 0 6px;border-top:1px solid var(--rule)}
button{border-radius:22px;border:1px solid #adc4c1;background:transparent;font:inherit;color:var(--teal);font-size:14px;padding:5px 16px;cursor:pointer}
button[aria-pressed=true],button:hover{background:var(--teal);color:#fff;border-color:var(--teal)}
button:focus-visible,summary:focus-visible,a:focus-visible{outline:3px solid #ca7c34;outline-offset:2px}
#counter{margin-left:auto;font-size:13px;color:var(--muted)}
.panel{background:#fff;border:1px solid var(--rule);border-radius:8px;overflow:hidden}
.row{display:grid;grid-template-columns:30px minmax(140px,1.07fr) minmax(230px,1.8fr) minmax(160px,1fr);gap:16px;padding:19px 18px;line-height:1.66;overflow-wrap:anywhere}
.row+.row{border-top:1px solid var(--rule)}.row[hidden],.task[hidden]{display:none}
.head{padding-block:8px;font-size:13px;background:#e6eeea;color:#395756;font-weight:bold}.num{font:18px/1.52 Georgia;color:var(--teal)}
h3{font-size:16px}.state{display:inline-block;font-size:12px;font-weight:600;background:#eff2f1;color:#586968;border-radius:3px;padding:2px 7px;margin:7px 4px 0 0}
.yes{color:#085a4b;background:#daefe6}.paper{color:#83491c;background:#faead7}
.request{margin-top:9px;color:var(--teal);font-size:14px}
.peer{font-weight:600;color:var(--teal)}.peer+p{margin-top:6px}
aside{line-height:1.7;color:var(--muted);font-size:14px}
aside strong{display:block;margin-top:6px;color:var(--ink)}
aside .none{font-size:14px;font-weight:600;color:#4e6060}.issue{margin-top:7px}
.detail{grid-column:2/-1;color:var(--muted);font-size:13px;margin-top:-4px}
summary{color:var(--teal);cursor:pointer;width:fit-content}
.detail[open] summary{margin-bottom:12px} .detail p{margin:7px 0}.detail li{padding:8px 0;border-bottom:1px solid var(--rule)}
.detail ul{padding-left:1.3em;margin-top:7px}.detail b{color:var(--ink)}
.tech{margin:21px 0 24px;background:#fff;border:1px solid var(--rule);padding:12px 17px;border-radius:7px;font-size:14px}
.tech p{margin:10px 0}table{width:100%;border-collapse:collapse;line-height:1.55;text-align:left;table-layout:fixed}
th,td{border-bottom:1px solid var(--rule);padding:8px;overflow-wrap:anywhere}th{background:#e6eeea}td:not(:first-child),th:not(:first-child){text-align:center}
code{font:12px/1.5 Consolas,monospace;overflow-wrap:anywhere}
footer{border-top:2px solid var(--teal);padding-top:15px}
@media(max-width:760px){main{padding:20px 15px 55px}body,.intro{font-size:14px}.metrics{grid-template-columns:repeat(2,1fr)}.metric{padding:12px}.metric b{font-size:30px}
.top{font-size:12px}.row{grid-template-columns:24px 1fr;gap:8px 10px;padding:16px 13px}.head{display:none}.row>div:nth-child(3),aside,.detail{grid-column:2}.detail{margin-top:4px}
.over span{display:block;margin:2px 0 0}#counter{margin:0}button{font-size:13px;padding:5px 10px}.tech{padding:12px}th,td{font-size:12px;padding:5px}}
@media print{body,main{background:white;padding:0;font-size:10pt}.row{break-inside:avoid;grid-template-columns:20px 1fr 1.9fr 1fr;display:grid;font-size:9pt}.head{display:none}
.filters,.tech,.detail{display:none}.row[hidden]{display:grid}.task[hidden]{display:block}.metrics{grid-template-columns:repeat(4,1fr)}.metric b{font-size:23pt}
.row>div:nth-child(3),aside{grid-column:auto}h2{break-after:avoid}.peer,aside,.request{font-size:9pt}}
"""
FILTER = """
const controls = document.querySelectorAll('button[data-mode]');
const items = [...document.querySelectorAll('article[data-flags]')];
function filter(mode){
  let count=0;
  for(const c of controls) c.setAttribute('aria-pressed',String(c.dataset.mode===mode));
  for(const item of items){
    item.hidden=!item.dataset.flags.split(' ').includes(mode);
    if(!item.hidden)count++;
  }
  for(const section of document.querySelectorAll('.task'))section.hidden=!section.querySelector('article:not([hidden])');
  document.getElementById('counter').textContent='显示 '+count+' / '+items.length+' 项';
}
for(const c of controls)c.addEventListener('click',()=>filter(c.dataset.mode));
filter('all');
"""

def render_task(task, notes, ordinal, offset, export):
    count = score(task['rows'])
    t = task['scope']
    parts = [
        f"""<section class="task" id="task-{ordinal}">
        <div class="over">任务 {ordinal:02d} <span>共 {len(task['rows'])} 项　·　直接依据 {count['direct']} 项　·　独立对照 {count['peers']} 项</span></div>
        <h2>{esc(t['title'])}</h2><p class="sub goal">{esc(t['goal'])}</p>
        <div class="panel"><div class="row head"><span>序</span><span>指标与判断</span><span>依据及还要核实的问题</span><span>独立对照队伍</span></div>"""]
    for i, r in enumerate(task['rows'], offset+1):
        n = (notes or {}).get(note_key(task, r))
        if notes is not None:
            must(n is not None, 'Missing or stale review note for ' + r['label'])
        if not n:
            n = dict(short=r['label'], reason=(r['sources'] or [{}])[0].get('boundary') or
                     ('可展开核对原始出处。' if r['sources'] else '本次没有定位到对应该指标的材料。'), ask=r['ask'])
        condition = ' · '.join(r['conditions'])
        flags = ['all', 'direct' if r['direct'] else 'gap']
        if r['peers']:
            flags.append('peer')
        if r['contacts'] or r['offers']:
            flags.append('survey')
        else:
            flags.append('none')
        badge = 'paper' if r['publicationOnly'] else 'yes' if r['direct'] else ''
        tone = '直接依据' if r['direct'] and not r['publicationOnly'] else '仅论文有依据' if r['direct'] else '缺直接依据'
        compare = ''.join(f'<p class="peer">{esc(p["name"])}</p>' for p in r['peers'])
        if not compare:
            compare = '<span class="none">暂无独立对照</span>'
        if r['contacts']:
            compare += '<p class="issue">可询问作者　' + esc(names(r['contacts'])) + '</p>'
        other = [o for o in r['offers'] if o not in r['peers']]
        if other:
            compare += f'<p class="sub issue">另有 {len(other)} 条参考线索</p>'
        if not r['offers'] and not r['contacts']:
            compare += '<p class="sub issue">国内调研对象待补</p>'
        detail_label = '查看完整指标、条件和出处' if r['sources'] or r['offers'] else '查看完整指标和条件'
        parts.append(f"""
        <article class="row" data-flags="{' '.join(flags)}" id="row-{i}">
          <div class="num">{i:02d}</div>
          <div><h3>{esc(n['short'])}</h3><span class="state {badge}">{tone}</span></div>
          <div>{esc(n['reason'])}<p class="request"><b>追问　</b>{esc(n['ask'])}</p></div>
          <aside>{compare}</aside>
          <details class="detail"><summary>{detail_label}</summary>
            <p><b>原始要求</b>　{esc(r['label'])}</p>
            {('<p><b>附加或继承条件</b>　'+esc(condition)+'</p>') if condition else ''}
            {detail(r)}
          </details>
        </article>""")
        people, roles, papers = proof_credits(r)
        export.append([i, t['title'], r['label'], condition, '有' if r['direct'] else '未找到',
                       '、'.join(dict.fromkeys(s['basis'] for s in r['direct'])),
                       '是' if r['direct'] and r['publicationOnly'] else '否' if r['direct'] else '',
                       '有' if r['peers'] else '未找到', names(r['peers']), names(other),
                       contacts(r), names(people), ' | '.join(v['quote'] for v in roles), n['reason'], n['ask'],
                       ' | '.join(s['url'] for s in r['direct']),
                       ' | '.join(dict.fromkeys([s['url'] for s in r['sources']] + [s['url'] for s in papers])),
                       ' | '.join(dict.fromkeys(s['url'] for s in roles)),
                       ' | '.join(dict.fromkeys(s['unit']['url'] for s in r['contacts'])),
                       task['original'], task['id']])
    parts.append(f"""</div><p class="sub" style="margin-top:9px">重建编号　<code>{esc(task['id'])}</code></p></section>""")
    return ''.join(parts)


def render(current, reference, before, comparisons, notes, original=None):
    tasks, items = current['data'], rows(current)
    n = len(items)
    values = score(items)
    active = [c['hs'] for c in comparisons if c['hs']['active']]
    retrieval = f"共 {len(tasks)} 个任务，其中 {len(active)} 个实际启用 Haystack 补充检索。"
    if active:
        h = active[0]
        retrieval += (f"首个启用的任务使用 Haystack {esc(h['version'])} 检索 {h['documents']:,} 份去重材料，"
                      f"其中 {h['withPaperPassages']} 份补入已核对的论文片段。")
    baseline = ''
    if original:
        baseline = (f"<p>另与日常原任务逐项比较。原任务的精读名单有 {original['pinned']} 个位置对应已登记成果或建项材料。"
                    f"新建任务不继承这项优先权。{original['checked']} 项中有 {original['equal']} 项的证据状态、"
                    "直接依据、队伍与作者名单相同。这里按对象及成果核对，允许精读顺序和参考段落有差异。</p>")
    stats = tasks[0]['attribution']
    unknown = sum(bool(r['direct']) and r['publicationOnly'] for r in items)
    actors = {p['subjectId'] for r in items for p in r['survey']['plan']}
    entries = sum(len(r['survey']['plan']) for r in items)
    indicators = [('direct', '有直接成果依据'), ('peers', '可独立对照'), ('offers', '有队伍或成果线索'), ('survey', '有国内调研对象')]
    metric = ''.join(f'<div class="metric"><b>{values[k]}</b><small>/ {n}</small><span>{text}</span></div>'
                     for k, text in indicators)
    table = ''
    for name, arm in [('改动前重新建项', before), ('新关联规则，关闭 Haystack', reference),
                      ('新关联规则，开启 Haystack', current)]:
        scorecard = score(rows(arm))
        table += (f'<tr><td>{name}</td><td>{scorecard["direct"]}</td><td>{scorecard["peers"]}</td>'
                  f'<td>{scorecard["offers"]}</td><td>{scorecard["survey"]}</td></tr>')
    controls = ''.join(f'<button type="button" data-mode="{key}">{label}</button>' for key, label in (
        ('all', '全部'), ('direct', '有依据'), ('peer', '可独立对照'), ('gap', '缺直接依据'),
        ('survey', '可调研'), ('none', '待找对象')))
    export = [['序号', '任务', '指标原文', '附加或继承条件', '直接依据', '依据类型', '仅论文可证',
               '独立队伍对照', '独立队伍名称', '其他参考线索', '另可联系的作者与单位', '国内关联作者',
               '明确的实验分工原文', '核对说明', '建议追问', '直接依据链接', '核对材料链接', '分工原文链接',
               '另可联系的作者主页', '原任务编号', '重建任务编号']]
    sections = []
    for i, task in enumerate(tasks, 1):
        sections.append(render_task(task, notes, i, len(export)-1, export))
    def total(k, stat):
        return sum(r[k][stat] for r in comparisons)
    confirmed = sum(bool([o for o in r['offers'] if o.get('attribution', {}).get('roles')]) for r in items)
    body = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer">
    <title>AI4S · 指标依据与队伍对照</title><style>{STYLE}</style></head><body><main>
    <div class="top"><span>AI4S　科研信息工作台</span><span>任务匹配　／　复核记录</span></div>
    <h1>{len(tasks)} 个任务，{n} 项指标逐项核对</h1>
    <p class="intro">有 {values['direct']} 项能找到直接成果依据，其中 {unknown} 项只能确认论文有相关结果。
    有 {values['peers']} 项能找到独立队伍做技术对照。其余线索用于核实分工和实验条件。</p>
    <div class="metrics">{metric}</div>
    <p class="sub note">按指标计数，四列有重叠。直接依据包括原文和已审核的定性摘要，只说明成果支持这项要求。
    可独立对照要求队伍与直接依据中的成果一致、未列为原承担方，且该项没有参考用途限制。两者均不代表任务已验收。</p>
    <details class="tech"><summary>检索开关对照、资料范围与计数方法</summary>
    <p>用同一份资料库副本、相同任务目标、指标和继承条件调用工作台的建项与匹配流程。新编号未继承旧模型建议或阶段结论。未联网补资料，未请求外部模型。逐项说明在匹配结束后编写，不参与排序。</p>
    <table><thead><tr><th style="width:34%">对照运行</th><th>直接依据</th><th>独立对照</th><th>队伍或成果线索</th><th>国内调研对象</th></tr></thead><tbody>{table}</tbody></table>
    <p>各列均按指标计数。最后一列还包括有独立单位来源、可以就相关论文提问的作者。仅有署名或任职信息时，不计为独立队伍。</p>
    {baseline}<p>{retrieval}
    对比新规则下的检索开关，国内 {total('domestic','total')} 个精读位置有 {total('domestic','moved')} 个位置变化，换入 {total('domestic','added')} 项。
    境外参考换入 {total('other','added')} 项。精读名单影响后续阅读顺序，指标依据仍核对全部合格成果。</p>
    <p>在整个资料库的合格公开成果中，{stats['people']} 位作者与成果形成 {stats['personWorks']} 组对应关系，其中 {stats['contacts']} 组可再查到独立的联系单位来源。
    {stats['papersWithRoles']} 篇关联论文含 {stats['sourceRoles']} 条具名贡献记录，包括写作和其他工作。
    其中有 {stats['teamExecutors']} 组能同时确认同一成果、具名实验执行人和具体队伍。分工声明可以证明作者做过什么，但单凭学校或公司署名无法确定具体实验室。</p>
    <p>本轮有 {confirmed} 项指标的候选材料带有具名贡献声明。队伍和单列作者合计形成 {entries} 条“指标与调研对象”记录，涉及 {len(actors)} 个不同档案。已核对筛选结果和可加入清单的记录，未实际写入日常清单。</p>
    <p class="sub">复跑使用不同的新任务编号。已复核精读顺序、证据原文、队伍及联系线索一致。输入摘要　<code>{current['snapshot'][:20]}</code></p></details>
    <nav class="filters" aria-label="筛选指标">{controls}<span id="counter" aria-live="polite"></span></nav>
    {''.join(sections)}
    <footer class="sub">只反映本次本地资料库能够核实的内容。“未找到”表示证据不足，不能据此判断队伍没有能力。
    未计入独立队伍的境外论文、不同工况的实测值和作者信息，仍可在相应指标下查阅。</footer>
    </main><script>{FILTER}</script></body></html>"""
    return body, export


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ('current', 'control', 'repeat', 'before', 'output'):
        parser.add_argument(k, type=Path)
    parser.add_argument('--notes', type=Path)
    parser.add_argument('--existing', type=Path, help='Additional results directory from recreate --existing')
    args = parser.parse_args()
    current, control, repeat, before = (run_at(p) for p in (args.current, args.control, args.repeat, args.before))
    summary = verify(current, control, repeat, before)
    output = args.output.resolve()
    must(output.is_relative_to((ROOT/'outputs').resolve()), 'Publish only under outputs')
    notes = load(args.notes) if args.notes else None
    original = existing_check(current, load(artifact_root(args.existing)/'results.json')) if args.existing else None
    page, cells = render(current, control, before, summary, notes, original)
    output.mkdir(exist_ok=True, parents=True)
    html, csv_path = output/'指标与队伍逐项核对.html', output/'指标与队伍逐项核对.csv'
    must(not html.is_symlink() and not csv_path.is_symlink(), 'Unexpected links')
    html.write_text(page, encoding='utf-8')
    with csv_path.open('w', encoding='utf-8-sig', newline='') as f:
        csv.writer(f).writerows([csv_value(v) for v in row] for row in cells)
    write(artifact_root(args.current)/'verification.json',
          dict(summary=summary, totals=current['totals'], inputs=current['inputs'], taskHash=current['scopes'], original=original,
               db=current['db'], reports={p.name: sha(p) for p in (html, csv_path)}))
    print('Verified', len(cells)-1, 'rows', current['totals'])


if __name__ == '__main__':
    main()
