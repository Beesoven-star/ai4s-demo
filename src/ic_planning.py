"""Turn reported developments into reviewable, bounded IC verification proposals."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from functools import lru_cache
import hashlib
import json
import re
import sqlite3
from urllib.parse import quote, urlencode

from src import discovery, ic_hotspots, ic_judgment, ic_topic_evaluation, ic_topic_scope, ic_topics
from src import judgment_verification, research_subjects, standards_progress, task_matching


PLANS = research_subjects.ROOT / 'resources/ic_planning.json'
REFERENCES = PLANS.with_name('ic_planning_references.json')
# A formal topic can be much wider than the engineering question. Require a second
# signal in the title before using a report or paper as a technical starting point.
TECHNICAL = {
    'hbm': r'bandwidth|memory wall|带宽|容量|显存|throughput|inferenc|access|推理|访存|访问|controller|控制器',
    'chiplet': r'interconnect|network|UCIe|互连|通信|路由|routing|topolog|die.to.die|D2D|NoC|interface',
    'optics': r'loss|link|coupl|test|laser|optical I/O|interconnect|CPO|互连|光引擎|耦合|激光|损耗|测试|waveguide',
    'power-thermal': r'stack|3.?d.ic|chiplet|wafer.scale|temperature|hotspot|热阻|温升|堆叠|三维|3D|局部热点',
    'ai-accelerators': r'LLMs?|language model|大模型|MoE|transformer|解码',
    'memory-devices': r'调度|读写干扰|访问轨迹|控制器|controller|schedul|traffic|interference|fairness',
    'process': r'埋层|层间|无损|3D|三维|CD.SAXS|buried|tomography|non.destructive',
    'rtl': r'verif|debug|testbench|generat|simulat|验证|生成|回归|仿真',
    'pim': r'inference|accelerat|efficien|能效|推理|加速|功耗',
    'analog': r'optimi|design|sizing|自动|优化|设计',
    'eda-physical': r'布线|时序|routing|timing|placement',
    'sensing-embedded': r'推理|感知|inference|tinyml|classification',
    'hardware-security': r'verif|可靠性|测试|验证|coverage|assurance',
    'auto-a78e72508ea90a59': r'calibrat|error|accuracy|non.ideal|precision|误差|校准|精度',
    'auto-cd60c61849faa8f8': r'agent|repair|修复|反馈|验证|verif',
    'auto-0a2ef5a5af7d87f4': r'搜索|调优|微调|optimi|sizing|tuning|reinforcement',
}
# Within broad topics prefer the report closest to the question for the meeting
# example. This choice never alters counts or upgrades the evidence level.
FOCUS_TERMS = {
    'hbm': r'\bHBM|容量|带宽|bandwidth',
    'optics': r'损耗|耦合|能耗|插损|loss|energy|coupl',
    'chiplet': r'拥塞|延迟|时延|路由|congestion|latency|rout|traffic',
    'ai-accelerators': r'时延|延迟|吞吐|吞吐量|latency|throughput|decoding',
    'rtl': r'生成|修复|assertion|generat|repair',
}
BUSINESS = re.compile(r'融资|收购|并购|上市|营收|募资|股价|量产排期|涨价|财报|拟投资|募投|获奖|候选企业|'
                      r'战略合作|资本快讯|股权|提价|递表|冲刺IPO|IPO提速|获投|首单|'
                      r'\b(?:IPO|acquire[sd]?|revenue|funding|raises|forecast|shortage|pricing)\b', re.I)
STATUS = {'verify': '优先验证', 'evidence': '先补证', 'watch': '持续观察', 'hold': '暂缓', 'linked': '已转任务'}
SEARCH = {
    'hbm': 'HBM bandwidth LLM inference',
    'chiplet': 'chiplet interconnect routing latency',
    'optics': 'silicon photonic interconnect link energy loss',
    'power-thermal': '3D IC stacked thermal cooling',
    'ai-accelerators': 'LLM inference tail latency',
    'memory-devices': 'DRAM controller memory interference scheduling',
    'process': 'semiconductor 3D packaging void inspection',
    'rtl': 'Verilog RTL generation functional verification',
    'pim': 'compute in memory inference efficiency',
    'analog': 'analog circuit optimization process variation',
    'eda-physical': 'physical design timing placement routing',
    'sensing-embedded': 'TinyML inference energy',
    'hardware-security': 'hardware verification coverage assurance',
    'auto-a78e72508ea90a59': 'photonic neural network calibration error',
    'auto-cd60c61849faa8f8': 'LLM RTL repair verification',
    'auto-0a2ef5a5af7d87f4': 'analog circuit sizing reinforcement learning',
}
LOOKUP_CONTEXT = {
    'memory-devices': r'memory controller|DRAM controller|interference|DRAM schedul|fairness|request.level',
    'process': r'semiconductor|wafer|chiplet|3D.IC|advanced packag|integrated circuit|microelectronic',
    'optics': r'interconnect|transceiver|photonic link|optical link|coupling|co.packaged',
    'power-thermal': r'3.?d.ic|stacked|chiplet|integrated circuit|processor|semiconductor',
    'analog': r'circuit|amplifier|CMOS',
    'hbm': r'LLM|language model|inference|GPU',
}


def _read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def _key(value):
    return re.sub(r'[\W_]', '', value.casefold())


def _ref(row):
    return {k: row.get(k) or '' for k in ('id', 'title', 'date', 'url', 'source')}


def _window(edition, indexed, start, end):
    """Keep the hotspot engine's event IDs, copy suppression and media identities."""
    events = []
    unassigned = []
    excluded = 0
    for event in edition['events']:
        reports = []
        for key in event['attention']['source_ids']:
            source = edition['sources'][key]
            item = indexed.get(key)
            if not item or not start <= (item['date'] or '') <= end:
                continue
            if not item['assignments']:
                if item['review']:
                    excluded += 1
                else:
                    unassigned.append(_ref(item))
            reports.append((_ref(item) | {'org': source['organization']},
                            {a['id'] for a in item['assignments']}))
        if reports:
            events.append((event['title'], reports))
    days = {r['date'] for _, reports in events for r, _ in reports}
    return events, {
        'from': start, 'to': end, 'events': len(events), 'covered': len(days),
        'reports': sum(len(reports) for _, reports in events),
        'excluded': excluded, 'unassigned': sorted(unassigned, key=lambda x: x['date'], reverse=True),
    }


def _shared_sources(windows):
    """Restrict both denominators to media represented in both windows."""
    media = [{row['org'] for _, reports in events for row, _ in reports} for events, _ in windows]
    common = media[0] & media[1]
    for (events, meta), orgs in zip(windows, media):
        groups = [[row for row, _ in reports if row['org'] in common] for _, reports in events]
        meta['media'] = len(orgs)
        meta['common'] = {'events': sum(bool(group) for group in groups),
                          'covered': len({r['date'] for group in groups for r in group}),
                          'media': len(common)}
    return common


def _signals(events, topic, pattern, technical, progress, common):
    selected = []
    broad = 0
    shared = 0
    orgs = Counter()
    dates = set()
    for title, reports in events:
        assigned = [row for row, topics in reports if topic in topics]
        if not assigned:
            continue
        broad += 1
        hits = [row for row in assigned if pattern.search(row['title']) or pattern.search(title)]
        if not hits:
            continue
        shared += any(r['org'] in common for r in hits)
        hits.sort(key=lambda r: (r['date'], r['id']), reverse=True)
        orgs.update(row['org'] for row in hits)
        dates.update(row['date'] for row in hits)
        titles = ' '.join([title, *(r['title'] for r in hits)])
        note = next((progress[r['id']] for r in hits if r['id'] in progress), {})
        business = bool(BUSINESS.search(titles))
        selected.append({'title': title, 'reports': hits, 'date': hits[0]['date'], **note, 'business': business,
                         'technical': not business and bool(technical.search(titles))})
    selected.sort(key=lambda row: (row['date'], row['technical'], row['title']), reverse=True)
    if selected:
        terms = re.compile(FOCUS_TERMS.get(topic, r'(?!)'), re.I)
        example = max(selected, key=lambda r: (r['technical'], not r['business'], bool(terms.search(r['title'])),
                                              bool(r.get('boundary')), r['date']))
        example['highlight'] = True
    # Finance and order headlines belong in the attention trend, but should
    # never supply the extra outlet, second day or recency to justify a pilot.
    candidates = [e for e in selected if not e['business']]
    reports = [r for e in candidates for r in e['reports']]
    return {
        'broad': broad, 'events': len(selected), 'media': len(orgs), 'days': len(dates),
        'common': shared,
        'candidate': {'events': len(candidates), 'media': len({r['org'] for r in reports}),
                      'days': len({r['date'] for r in reports}), 'latest': candidates[0]['date'] if candidates else ''},
        'reports': orgs.total(), 'latest': max(dates, default=''),
        'technical': sum(e['technical'] for e in selected), 'sources': dict(orgs.most_common()),
    }, selected


def _papers(topic, pattern, technical, materials, subjects, end):
    matched = []
    for row in materials:
        if row['kind'] != 'paper' or (row['date'] or '') > end or not row['url']:
            continue
        if not any(t['id'] == topic for t in row['assignments']) or not pattern.search(row['title']):
            continue
        links = [dict(id=s['id'], name=s['name'], role=s['role'], scope=s['scope'])
                 for s in subjects.get(row['id'], {}).values()
                 if s['scope'] in ('institution', 'unit', 'team') and topic in s.get('topicIds', [topic])]
        matched.append(_ref(row) | {'technical': bool(technical.search(row['title'])),
                                     'subjects': sorted(links, key=lambda s: s['id']),
                                     'local': 'keys' in row, 'abstract': bool(row.get('evidence_text'))})
    matched.sort(key=lambda r: (r['technical'], r['abstract'], r['date'], r['id']), reverse=True)
    seen = set()
    unique = []
    for paper in matched:
        keys = ic_topic_scope.source_keys(paper['url']) | {'title:' + _key(paper['title'])}
        if not keys & seen:
            unique.append(paper)
        seen.update(keys)
    return unique


def _decision(signals, papers, cutoff):
    gaps = []
    candidate = signals.get('candidate', signals)
    if candidate['events'] < 2 or candidate['days'] < 2:
        gaps.append('补查不同日期的第二项进展，避免把单次发布当作持续需求。')
    if candidate['media'] < 2:
        gaps.append('寻找另一家媒体的独立报道，并追查双方是否引用同一原稿。')
    if candidate['latest'] < cutoff:
        gaps.append('近七天未见可计入验证判断的报道，先核实路线是否有新进展。')
    if not signals['technical']:
        gaps.append('尚未找到题名指向验证问题的技术报道，先找原始试验或技术说明。')
    if not any(p['technical'] for p in papers):
        gaps.append('库内未匹配到直接相关的论文题名，需补查方法、基线及实验条件。')
    if signals['events'] == 0:
        return 'watch', gaps
    return ('evidence' if gaps else 'verify'), gaps


def _trend(now, prev, current, previous, days):
    # Changes in total collection volume can dwarf changes in a particular topic.
    if (not current['events'] or not previous['events']
            or min(current['covered'], previous['covered']) * 2 < days):
        return '样本不足', None
    delta = round(100 * (now['events'] / current['events'] - prev['events'] / previous['events']), 1)
    if now['events'] + prev['events'] < 3:
        return '少量线索', delta
    if not prev['events']:
        return '本期出现', delta
    if not now['events']:
        return '本期未见', delta
    return ('占比上升' if delta >= 1 else '占比下降' if delta <= -1 else '占比平稳'), delta


def _leads(topics, windows, names):
    """Map changing tracker questions to formal tasks via shared, eligible sources only."""
    result = defaultdict(list)
    active = {r['id']: (r, assignments) for _, reports in windows[0][0]
              for r, assignments in reports if assignments}
    for topic in topics:
        if topic['id'] in names or topic['status'] != 'active' or not topic.get('question'):
            continue
        events = {s['id']: event for event in topic['events'] for s in event['sources']
                  if event['date'] <= windows[0][1]['to']}
        scores = Counter(key for sid in events if sid in active for key in active[sid][1])
        if not scores:
            continue
        parent = min(scores, key=lambda k: (-scores[k], k))
        periods = []
        for items, _ in windows:
            groups = []
            for _, reports in items:
                matches = [r for r, assignments in reports if parent in assignments and r['id'] in events]
                if matches:
                    groups.append(max(matches, key=lambda r: (r['date'], r['id'])))
            periods.append(sorted(groups, key=lambda r: (r['date'], r['id']), reverse=True))
        now, prior = periods
        latest = events[now[0]['id']]
        result[parent].append({
            'id': topic['id'], 'name': topic['name'], 'question': topic['question'],
            'title': latest['title'], 'boundary': latest.get('boundary') or '',
            'current': len(now), 'previous': len(prior), 'news': now[:3],
        })
    for leads in result.values():
        leads.sort(key=lambda l: (l['current'], l['news'][0]['date'], l['id']), reverse=True)
    return result


def _assemble(plans, refs, names, windows, indexed, extra, subjects, cards, standards, days, today, progress, leads):
    (events, current), (prior, previous) = windows
    common = _shared_sources(windows)
    end = today.isoformat()
    cutoff = (today - timedelta(days=6)).isoformat()
    rows = []
    materials = [*indexed.values(), *extra.values()]
    for plan in plans:
        topic = plan['topic']
        if topic not in names:
            continue
        pattern = re.compile(plan['pattern'], re.I)
        technical = re.compile(TECHNICAL[topic], re.I)
        now, developments = _signals(events, topic, pattern, technical, progress.get(topic, {}), common)
        prev, earlier = _signals(prior, topic, pattern, technical, {}, common)
        if days == 30:
            ages = [(today - date.fromisoformat(e['date'])).days for e in developments]
            now['thirds'] = [sum(lo <= a < lo + 10 for a in ages) for lo in (20, 10, 0)]
        papers = _papers(topic, pattern, technical, materials, subjects, end)
        status, gaps = _decision(now, papers, cutoff)
        trend, delta = _trend(now, prev, current, previous, days)
        common_trend, common_delta = _trend({'events': now['common']}, {'events': prev['common']},
                                             current['common'], previous['common'], days)
        if len(common) < 2:
            common_trend, common_delta = '样本不足', None
        card = cards.get(topic)
        evaluation = None
        if card and (card.get('evidence_through') or '') <= end:
            evaluation = {'through': card['evidence_through'], 'limits': card['limits']['text'],
                          'stage': card['stage']}
        resources = []
        for key in [*plan['refs'], *(['guide'] if plan['guide'] else [])]:
            title, url, use = refs[key]
            resources.append({'title': title, 'url': url, 'use': (plan['guide'] if key == 'guide' else '') + use})
        standard = next((_ref(row) for row in standards if row['family'] == plan['standard']
                         and row['status'] == 'released' and row['date'] and row['date'] <= end), None)
        proposal = {k: plan[k] for k in ('topic', 'focus', 'title', 'route', 'rationale', 'needs', 'criteria', 'stop')}
        # Keep every event for audit. Bound the paper sample and rotate across teams.
        sample = papers[:6]
        seen = {s['id'] for p in sample for s in p['subjects']}
        for paper in papers[6:]:
            ids = {s['id'] for s in paper['subjects']}
            if paper['technical'] and ids - seen and len(sample) < 10:
                sample.append(paper)
                seen.update(ids)
        rows.append(proposal | {
            'name': names[topic], 'status': status, 'gaps': gaps, 'trend': trend, 'delta': delta,
            'commonTrend': common_trend, 'commonDelta': common_delta,
            'leads': leads.get(topic, []), 'query': SEARCH[topic],
            'current': now, 'previous': prev, 'events': developments, 'earlier': earlier,
            'papers': sample, 'paperCount': len(papers), 'technicalPapers': sum(p['technical'] for p in papers),
            'evaluation': evaluation, 'references': resources, 'standard': standard,
        })
    rows.sort(key=lambda r: (list(STATUS).index(r['status']), -r['current']['candidate']['media'],
                             -r['current']['technical'], -r['current']['candidate']['days'], r['topic']))
    return {'days': days, 'current': current, 'previous': previous, 'rows': rows,
            'totals': {'news': sum(x['kind'] == 'news' for x in indexed.values()),
                       'papers': sum(x['kind'] == 'paper' for x in indexed.values()), 'extra': len(extra)}}


@lru_cache(maxsize=4)
def _briefing(path, today, signature):
    return ic_hotspots.rolling_briefing(30, path, as_of=today)


@lru_cache(maxsize=4)
def _analysis(path, days, today, signature, private_signature):
    if private_signature:
        indexed, extra, subjects = ic_topic_scope.material_subject_index(path)
    else:
        indexed, extra, subjects = ic_topic_scope.indexed_materials(path), {}, {}
    start = today - timedelta(days=days - 1)
    last = start - timedelta(days=1)
    edition = _briefing(path, today, signature)
    previous = _briefing(path, last, signature) if days == 30 else edition
    windows = (_window(edition, indexed, start.isoformat(), today.isoformat()),
               _window(previous, indexed, (start - timedelta(days=days)).isoformat(), last.isoformat()))
    standards = []
    if path.exists():
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            standards = standards_progress.public_overview(db)['events']
    progress = defaultdict(dict)
    topics = ic_topics.get_topics(path, today)
    for topic in topics:
        for event in topic['events']:
            if event['date'] > today.isoformat():
                continue
            for source in event['sources']:
                progress[topic['id']].setdefault(source['id'], {
                    'boundary': event.get('boundary') or '', 'stage': event.get('stage') or '',
                    'progress': event['id'],
                })
    return _assemble(_read_json(PLANS), _read_json(REFERENCES), ic_topic_scope.names(), windows,
                     indexed, extra, subjects, ic_topic_evaluation.published_cards(path), standards, days, today,
                     progress, _leads(topics, windows, ic_topic_scope.names()))


def analyze(days=30, path=None, *, today=None, public=False):
    if days not in (7, 30):
        raise ValueError('请选择 7 或 30 天。')
    path = discovery._path(path).resolve()
    signature = tuple(ic_topic_scope._signature(p) for p in (
        path, PLANS, REFERENCES, ic_topic_scope.RESOURCE, ic_topic_scope.REVIEW_RESOURCE, ic_topic_scope.SUBJECT_EVIDENCE))
    db = research_subjects.database_path().resolve()
    private = () if public else (db, ic_topic_scope._signature(db))
    return _analysis(path, days, today or ic_judgment.today(), signature, private)


@lru_cache(maxsize=32)
def _lookup(topic, today):
    # Only fixed public vocabulary is sent. Never include review notes or task details.
    params = urlencode({'query.title': SEARCH[topic], 'rows': 30,
                        'filter': f'from-pub-date:{today.year - 5}-01-01,until-pub-date:{today.isoformat()}',
                        'select': 'DOI,title,published,container-title,type'})
    works = judgment_verification._get('https://api.crossref.org/works?' + params)['message']['items']
    if not isinstance(works, list):
        raise ValueError('invalid metadata')
    return works


def supplement(topic):
    if topic not in SEARCH:
        raise ValueError('未知技术专题。')
    today = ic_judgment.today()
    try:
        works = _lookup(topic, today)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {'papers': [], 'warning': 'Crossref 暂时不可用，请稍后重试。本地研判未改变。'}
    indexed, extra, _ = ic_topic_scope.material_subject_index()
    seen = set()
    for paper in [*indexed.values(), *extra.values()]:
        if paper['kind'] == 'paper':
            seen.update(paper.get('keys') or ic_topic_scope.source_keys(paper['url']))
            seen.add('title:' + _key(paper['title']))
    plan = next(p for p in _read_json(PLANS) if p['topic'] == topic)
    refs = _read_json(REFERENCES)
    for key in plan['refs']:
        seen.update(ic_topic_scope.source_keys(refs[key][1]))
    pattern = plan['pattern']
    candidates = []
    for item in works:
        try:
            if item['type'] not in ('journal-article', 'proceedings-article'):
                continue
            title = re.sub(r'<[^>]*>', '', item['title'][0]).strip()
            doi = discovery.normalize_doi(item['DOI'])
            parts = item['published']['date-parts'][0]
            if not isinstance(parts, list) or not 1 <= len(parts) <= 3:
                continue
            published = date(*(parts + [1] * (3 - len(parts))))
            venue = (item.get('container-title') or ['Crossref'])[0]
        except (KeyError, ValueError, TypeError, IndexError, OverflowError):
            continue
        if not doi or not isinstance(venue, str) or published.year < today.year - 5 or published > today:
            continue
        if topic in LOOKUP_CONTEXT and not re.search(LOOKUP_CONTEXT[topic], title, re.I):
            continue
        keys = {'doi:' + doi, 'title:' + _key(title)}
        if seen & keys or not re.search(pattern, title, re.I) or not re.search(TECHNICAL[topic], title, re.I):
            continue
        seen.update(keys)
        candidates.append({'title': title[:350], 'url': 'https://doi.org/' + quote(doi, safe='/'),
                           'source': venue[:120], 'date': published.isoformat()[:{1:4, 2:7, 3:10}[len(parts)]]})
        if len(candidates) == 5:
            break
    return {'papers': candidates, 'checked': len(works)}


def save_review(topic, values):
    if topic not in ic_topic_scope.names():
        raise ValueError('未知技术专题。')
    with ic_judgment.connect(None) as db:
        ic_judgment.prepare(db)
        with db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload FROM judgment_planning_reviews WHERE topic=?', (topic,)).fetchone()
            if values['version'] != (json.loads(row[0])['version'] if row else 0):
                raise ValueError('研判记录已在别处修改，请刷新后重试。')
            review = {**values, 'version': values['version'] + 1, 'updated': ic_judgment.today().isoformat()}
            db.execute('INSERT INTO judgment_planning_reviews VALUES (?,?) '
                       'ON CONFLICT(topic) DO UPDATE SET payload=excluded.payload',
                       (topic, research_subjects.encode(review)))
    return review


def _context():
    with ic_judgment.connect(None) as db:
        ic_judgment.prepare(db)
        db.execute('BEGIN')
        reviews = {topic: json.loads(payload) for topic, payload in
                   db.execute('SELECT topic,payload FROM judgment_planning_reviews')}
        configs = {key: json.loads(payload) for key, payload in db.execute('SELECT task_id,payload FROM judgment_scopes')}
        tasks = [*task_matching.load_pilot()['tasks'],
                 *(json.loads(row[0]) for row in db.execute('SELECT payload FROM judgment_tasks ORDER BY id'))]
    result = []
    for task in tasks:
        config = configs.get(task['id'], {})
        result.append({'id': task['id'], 'title': config.get('title') or task['title'],
                       'topic': config.get('topic') or task['topic'], 'assigned': bool(config.get('owners')),
                       'origin': task.get('planning', {}).get('topic', ''),
                       'lead': task.get('planning', {}).get('lead', '')})
    return reviews, result


def board(days=30):
    data = analyze(days)
    reviews, tasks = _context()
    rows = []
    for proposal in data['rows']:
        topic = proposal['topic']
        review = reviews.get(topic, {})
        existing = [task for task in tasks if topic in (task['topic'], task['origin'])]
        linked = next((t for t in existing if t['origin'] == topic and not t['lead']), None)
        status = 'linked' if linked else 'hold' if review.get('hold') else proposal['status']
        row = {**proposal, 'review': review, 'tasks': existing, 'signalStatus': proposal['status'], 'status': status}
        # Reject a stale handoff across tabs, collection changes, or a new review.
        raw = json.dumps([days, data['current']['to'], row], sort_keys=True, ensure_ascii=False)
        rows.append(row | {'version': hashlib.sha256(raw.encode()).hexdigest()})
    return {**data, 'rows': sorted(rows, key=lambda r: list(STATUS).index(r['status']))}


def promote(topic, days, version, body, lead=''):
    data = board(days)
    row = next((r for r in data['rows'] if r['topic'] == topic), None)
    if not row or row['version'] != version:
        raise ValueError('资料或研判已更新，请刷新并核对建议后再建任务。')
    question = next((item for item in row['leads'] if item['id'] == lead), None)
    if lead and not question:
        raise ValueError('跟踪问题已变更，请重新选择。')
    if row['review'].get('hold') or (not question and row['status'] not in ('verify', 'evidence')):
        raise ValueError('当前方向已转任务、暂缓或尚无本期信号。')
    events = sorted(row['events'], key=lambda e: (not e.get('highlight'), not e['technical']))
    snapshot = {
        'topic': topic, 'days': days, 'date': data['current']['to'], 'from': data['current']['from'],
        'reviewVersion': row['review'].get('version', 0), 'status': STATUS[row['status']],
        'focus': row['focus'], 'rationale': row['rationale'], 'stop': row['stop'], 'gaps': row['gaps'],
        'events': row['current']['events'], 'previous': row['previous']['events'], 'media': row['current']['media'],
        'total': data['current']['events'], 'priorTotal': data['previous']['events'],
        'trend': row['trend'], 'commonTrend': row['commonTrend'],
        'boundary': events[0].get('boundary', '') if events else '',
        'news': [e['reports'][0] for e in events[:3]], 'papers': [_ref(p) for p in row['papers'][:3]],
        'resources': row['references'],
    }
    if question:
        snapshot.update(lead=lead, focus=question['name'], status='线索补证', rationale=question['question'],
                        stop='未核对原始材料和适用条件前，暂不进入工程验证。',
                        gaps=[question['boundary']] if question['boundary'] else [],
                        events=question['current'], previous=question['previous'], media=None,
                        news=question['news'], papers=[], resources=[], trend='', commonTrend='', boundary='')
    return ic_judgment.create_task({**body, 'topic': topic, 'owners': []}, planning=snapshot)
