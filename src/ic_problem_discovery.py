"""Find candidate IC questions from public events, papers and the local research record.

No dependency on the list of preset proposals. Search terms are learned from
the current corpus, with a small bilingual lexicon for cross-language recall.
"""
from collections import Counter, defaultdict
from datetime import timedelta
from functools import lru_cache
import hashlib
import json
from ipaddress import ip_address
from math import log
import os
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit

from src import discovery, ic_judgment, ic_planning, ic_topic_scope, ic_topics, research_subjects
from src.sections.relevance.workdocs import SUPPORTED_EXTS, load_work_docs

# Translation aids, not a whitelist. Rare new names in either language can match directly.
BRIDGES = {
    'rtl': '寄存器传输级|硬件描述语言|verilog|systemverilog',
    'verification': '验证|testbench|formal proof', 'debugging': '调试|debug|缺陷定位',
    'formal verification': '形式(?:化)?(?:验证|证明)|formal(?:ly)? (?:verified|sound|evaluation|proof|guarantee)|model checking',
    'coverage': '覆盖率|覆盖度', 'simulation': '仿真|simulator', 'agentic': '智能体|ai agent',
    'isolation': '隔离|隐私|privacy', 'layout': '版图|布局布线|place and route',
    'analog': '模拟电路|模拟芯片', 'compiler': '编译器|编译优化', 'chiplet': '芯粒|小芯片|多裸片',
    'packaging': '封装|interposer|中介层', 'bonding': '键合|混合键合', 'metrology': '量测|计量',
    'stacked': '堆叠|stacking|3d integration', 'lithography': '光刻|光阻',
    'process variation': '工艺偏差|工艺波动|工艺变化', 'yield': '良率', 'substrate': '衬底|基板',
    'interconnect': '互连|互联|die-to-die', 'photonics': '硅光|光子|photonic|光互连',
    'thermal': '散热|热管理|温度|cooling', 'gan': '氮化镓', 'sic': '碳化硅',
    'power delivery': '芯片供电|电源完整性', 'sensor': '传感器|感知芯片',
    'quantization': '量化|quantized', 'pruning': '剪枝', 'diffusion': '扩散模型',
    'inference': '推理|解码|decoding', 'llm': '大语言模型|大模型|large language model',
    'accelerator': '加速器|加速卡', 'bandwidth': '带宽', 'memory': '显存|存储器|内存',
    'hbm': '高带宽存储|高带宽内存', 'pim': '近存计算|存内计算|存算一体|in-memory computing|near-memory',
    'scheduling': '调度', 'sparsity': '稀疏|sparse', 'latency': '时延|延迟',
    'throughput': '吞吐', 'power consumption': '功耗|能耗', 'reliability': '可靠性',
    'edge computing': '端侧|边缘计算|on-device', 'architecture': '体系结构|架构',
    'embodied': '具身智能|physical ai', 'robotics': '机器人', 'storage': '数据存储|存储系统',
    'toolchain': '工具链', 'soc': 'system-on-chip|片上系统', 'reinforcement': '强化学习',
    'neuromorphic': '神经形态|类脑', 'security': '内生安全|硬件安全', 'multimodal': '多模态',
}
_BRIDGES = {key: re.compile(r'(?<![a-z0-9])' + re.escape(key) + r'(?![a-z])|' + val)
            for key, val in BRIDGES.items()}
_STOP = set(('the that from using with based this these their which into can each paper more through between '
             'for are how about learning design hardware model proposed presents propose new have also across '
             'and was not features results such our different approach high low than will make challenge next generation '
             'era overview chain supply processes what general many series platform see demand another effective used '
             'significant seven less show several way further provide achieves latest explores major important various '
             'electronics future beyond other applications systems system '
             'and was not features results such our different approach high low than how will make their challenge next generation via era overview chain supply processes paper challenges what study general more industry technical novel frontier year leading many series platform see demand another effective used with significant seven less show several using way further new provide achieves latest proposed explores major important various electronics future beyond other applications systems system '
             'performance news source article development technology data omits first power method study chip '
             'chips circuit circuits network networks time analysis computing efficient current research processing '
             'challenges open multiple advanced has may via under over techniques doi https com www end').split())
_CJK_STOP = set('芯片 研究 技术 发展 提出 设计 相关 系统 数据 方法 应用 器件 报道 关于 实现 行业 发布 市场 通过 计算 中国 公司 领域 提供 进行 模型 基于 其中 方面 方案 功能'.split())
_TOKEN = re.compile(r'[a-z][a-z0-9]*[-.][a-z0-9-]+|[a-z][a-z0-9]{2,}|[\u4e00-\u9fff]{2,}')
_SPACE = re.compile(r'\s+')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def plain(value):
    return _SPACE.sub(' ', value or '').strip()


@lru_cache(maxsize=8192)
def terms(text):
    text = text.casefold()
    found = {key for key, pattern in _BRIDGES.items() if pattern.search(text)}
    for token in _TOKEN.findall(text):
        if token[0] >= '\u4e00':
            found.update(token[i:i + 2] for i in range(len(token) - 1)
                         if token[i:i + 2] not in _CJK_STOP and not set(token[i:i + 2]) & set('的了和为将在与是及中有'))
        elif token not in _STOP and len(token) <= 32:
            found.add(token)
    return frozenset(found)


def _public(row, end):
    try:
        url = urlsplit(row.get('url') or '')
    except ValueError:
        return False
    host = url.hostname or ''
    try:
        if not ip_address(host).is_global:
            return False
    except ValueError:
        if '.' not in host or host.endswith(('.local', '.internal', '.localhost', '.lan')):
            return False
    return (url.scheme in ('http', 'https') and not url.username and not url.password
            and (row.get('date') or '') <= end and row.get('title')
            and not (row.get('review') and not row.get('assignments'))
            and not re.search(r'撤稿|撤回|retract(?:ed|ion)|withdrawn', row['title'], re.I))


def _source(row, size):
    body = plain(row.get('evidence_text'))
    title = plain(row['title'])
    if body == title:
        body = ''
    if len(body) > size:
        # Include the conclusion as well as the opening of an abstract.
        body = body[:size // 2] + ' … ' + body[-(size // 2):]
    return {'id': row['id'], 'title': title[:280], 'source': row.get('source', ''), 'url': row['url'],
            'date': row.get('date') or '', 'kind': row['kind'], 'excerpt': body}


def _pool(window, indexed, topics, end):
    """Use the hotspot edition's duplicate handling, including events without a formal topic."""
    by_source = defaultdict(list)
    for topic in topics:
        for event in topic.get('events', []):
            if (event.get('date') or '') <= end:
                for source in event.get('sources', []):
                    by_source[source['id']].append(topic['id'])
    representatives = {}
    for headline, reports in window:
        articles = [indexed[r['id']] for r, _ in reports if _public(indexed[r['id']], end)]
        if not articles or ic_planning.BUSINESS.search(headline):
            continue
        articles = [r for r in articles if not ic_planning.BUSINESS.search(r['title']) and not re.search(
            r'\b(?:acquisitions?|mergers?|earnings|shipments?)\b|价格|供给增幅|出货量|产业发展大会',
            r['title'] + ' ' + r.get('evidence_text', '')[:160], re.I)]
        if not articles:
            continue
        assigned = sorted({key for r in articles for key in by_source.get(r['id'], ())})
        best = max(articles, key=lambda r: (_has_text(r), len(r.get('evidence_text', '')), r['date'], r['id']))
        representatives[best['id']] = {**best, 'trackers': assigned}
    return representatives


def _paper_index(materials, end):
    papers, by_term, seen = {}, defaultdict(set), set()
    for row in sorted((r for r in materials if r['kind'] == 'paper' and _public(r, end)),
                      key=lambda r: (not _has_text(r), 'keys' not in r, r['id'])):
        keys = (row.get('keys') or ic_topic_scope.source_keys(row['url'])) | {'title:' + ic_planning._key(row['title'])}
        if keys & seen:
            continue
        seen.update(keys)
        key = row['id']
        title = terms(row['title'])
        tokens = title | (terms(row.get('evidence_text', '')) if _has_text(row) else set())
        papers[key] = row, title, tokens
        for term in tokens:
            by_term[term].add(key)
    weights = {term: min(5.0, 1 + log((1 + len(papers)) / (1 + len(ids)))) for term, ids in by_term.items()}
    return papers, by_term, weights


def _match(item, index):
    papers, by_term, weights = index
    formal = [a['id'] for a in item.get('assignments', ())]
    title = terms(item['title'])
    raw = terms(item['evidence_text'][:460]) | title
    scores = Counter()
    for word in sorted(raw):
        for key in by_term.get(word, ()):
            scores[key] += weights[word] * (1.7 if word in title else 1)
    matches = []
    for key in sorted(scores, key=lambda k: (-scores[k], k))[:70]:
        row, heading, words = papers[key]
        if not _has_text(row) or key == item['id']:
            continue
        common = raw & words
        anchors = common & (heading | title)
        # Shared classification alone is never enough.
        if not anchors or (len(common) < 2 and not any(t in title & heading and weights[t] >= 4 for t in anchors)):
            continue
        subject = any(a['id'] in formal for a in row.get('assignments', []))
        score = scores[key] + sum(weights[t] for t in sorted(heading & title)) * 1.6 + (5 if subject else 0)
        matches.append((score, row, sorted(anchors, key=lambda w: (-(w in title and w in heading), -weights[w], w))))
    return sorted(matches, key=lambda m: (-m[0], m[1]['id'])), formal


def _documents():
    root = _directory()
    if not root.is_dir():
        return []
    result = []
    for doc in load_work_docs(str(root)):
        # These are descriptions and plans, not a declaration of achieved capabilities.
        for line in doc['text'].splitlines():
            line = plain(line).strip('#* ')
            if len(line) < 8 or len(line) > 240:
                continue
            result.append((doc['name'], line, terms(line)))
    return result


def _foundation():
    from src import task_matching
    reviews, tasks = ic_planning._context()
    active = {t['id']: t for t in ic_judgment.in_progress_tasks()}
    baseline = task_matching.load_pilot()
    pilot = {t['id']: t for t in baseline['tasks']}
    published = {e['url']: e['title'] for e in baseline['evidence']}
    records = {t['id']: t for t in ic_judgment.tasks()}
    for task in tasks:
        info = active.get(task['id'])
        record = records[task['id']]
        task['assigned'] = bool(info)
        task['_goal'] = plain((info or {}).get('goal') or record.get('question'))[:220]
        task['_query'] = '。'.join([task['title'], task['_goal'],
                                   '、'.join(i['label'] for i in (info or {}).get('indicators', []))])
        task['_ownerIds'] = {o['id'] for o in (info or {}).get('owners', [])}
        if not info:
            continue
        result = ic_judgment.compare(record, True)
        task['owners'] = [o['name'] for o in info['owners']]
        task['indicators'] = []
        public = {i['id']: i['label'] for i in pilot.get(task['id'], {}).get('criteria', [])}
        for d in result['decisions']:
            for owner in d['owners']:
                basis = next((b for b in owner['basis'] if (b.get('evidence') or {}).get('url')), {})
                task['indicators'].append({
                    'id': d['id'], 'label': d['label'], 'state': 'conflict' if owner['conflict'] else owner['state'],
                    'status': '依据有分歧' if owner['conflict'] else owner['label'],
                    'publicLabel': public.get(d['id'], ''),
                    'example': published.get(basis.get('evidence', {}).get('url'), ''),
                    'basis': basis.get('value', '')[:220],
                    'source': {k: basis['evidence'][k] for k in ('url', 'title') if k in basis['evidence']} if basis else {},
                })
        task['registered'] = sum(o['workCount'] for o in info['owners'])
    return tasks, reviews


def _registered(tasks):
    """Only work of confirmed owners can stand in for our own earlier results."""
    owners = {t['id']: t['_ownerIds'] for t in tasks if t.get('registered')}
    if not owners:
        return []
    results = []
    with ic_judgment.connect(None) as db:
        for row in db.execute('SELECT task_id, payload FROM judgment_works ORDER BY id'):
            work = json.loads(row['payload'])
            if (work.get('subjectId') in owners.get(row['task_id'], set())
                    and work.get('grade') in ('A', 'B', 'internal') and work.get('title')):
                title = plain(work['title'])[:240]
                results.append(('已登记成果', title, terms(title)))
    return results


_GENERAL = set('memory architecture simulation models optimization llm chiplet energy silicon language tool tools '
               'materials framework verification efficient generation code test design computing integration '
               'performance research agentic inference gpu accelerator learning based approach computer '
               'accelerating devices industry commercial physical configurable electronics but'.split())


def _specific(words):
    # Adjacent shared bigrams identify a new Chinese phrase without a fixed vocabulary.
    pairs = {w for w in words if re.fullmatch(r'[\u4e00-\u9fff]{2}', w)}
    joined = {v for a in pairs for b in pairs if a != b and a[1] == b[0] for v in (a, b)}
    return (joined if len(joined) >= 3 else set()) | {t for t in words - _GENERAL if t in BRIDGES or (t.isascii() and re.fullmatch(r'[a-z][a-z0-9-]{2,}', t))
            or t in {'光刻', '存算', '仿真', '推理', '散热', '译码', '光子', '硅光', '编译', '封装', '量测', '良率', '互连', '键合'}}




def _has_text(row):
    if row.get('source_excerpt') is False:
        return False
    text = plain(row.get('evidence_text'))
    return len(text) >= 45 and ic_planning._key(text) != ic_planning._key(row['title'])


def _candidates(news, papers, first):
    """Retrieve by individual event, so unrelated events under a broad topic never pool their keywords."""
    for item in news.values():
        if not _has_text(item) or re.search(r'paper roundup|本周汇总|一周回顾', item['title'], re.I):
            continue
        matches, formal = _match(item, papers)
        choices = [(score, row, anchors) for score, row, anchors in matches
                   if (score >= 12 or len(_specific(set(anchors))) >= 2)
                   and ic_planning._key(item['title']) != ic_planning._key(row['title'])
                   and not ic_topic_scope.source_keys(item['url']) & ic_topic_scope.source_keys(row['url'])]
        if choices:
            yield _candidate(item, choices, formal)

    # Research can precede press coverage. Search the period's papers against the whole archive.
    for item, _, _ in papers[0].values():
        if not _has_text(item) or not item.get('date') or item['date'] < first:
            continue
        matches, formal = _match(item, papers)
        choices = [(score, row, anchors) for score, row, anchors in matches
                   if (score >= 18 or len(_specific(set(anchors))) >= 2) and len(anchors) >= 2]
        if choices:
            yield _candidate(item, choices, formal)


def _candidate(item, choices, formal):
    score, paper, anchors = choices[0]
    return {'rank': score, 'item': item, 'matches': choices, 'profile': {'tasks': [], 'documents': []},
            'topic': next((key for key in formal if key in {a['id'] for a in paper['assignments']}),
                          next(iter(formal), '')), 'anchors': anchors[:4]}


def _bundle(candidate, before, current):
    seed = candidate['item']
    news = seed['kind'] == 'news'
    papers = ([seed] if not news else []) + [r for _, r, _ in candidate['matches'][:2 if news else 1]]
    anchors = candidate['anchors']
    # A single shared acronym often measures an industry rather than this question.
    def count(pool):
        return sum(len(set(anchors) & t) >= 2 for t in pool.values()) if len(anchors) >= 2 else None
    topic = candidate['topic']
    return {'id': digest(seed['id'])[:16], 'topic': topic, 'terms': anchors, 'current': count(current),
            'previous': count(before), 'profile': candidate['profile'], 'lane': candidate.get('lane', 'frontier'),
            'trackers': seed.get('trackers', []),
            'sources': ([_source(seed, 580)] if news else []) + [_source(p, 760) for p in papers]}


def _directory():
    return Path(os.environ.get('DNEWS_WORK_DIR') or research_subjects.ROOT / 'ongoing_work_ic').resolve()


_PREPARING = threading.Lock()
_TASK_TABLES = ('judgment_tasks', 'judgment_scopes', 'judgment_works', 'judgment_planning_reviews',
                'judgment_task_reviews', 'judgment_stage_checks')


def task_fingerprint(db):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return digest([[row[0] for row in db.execute(f'SELECT payload FROM {table} ORDER BY rowid')]
                   if table in tables else [] for table in _TASK_TABLES])


@lru_cache(maxsize=3)
def _private_inputs(database, signature):
    # Writing a generated brief to the same database must not rebuild the paper index.
    with research_subjects.connect(database) as db:
        db.execute('BEGIN')
        sha = hashlib.sha256()
        for row in db.execute('SELECT CAST(payload AS BLOB) FROM subjects ORDER BY rowid'):
            sha.update(row[0])
        return (database, sha.hexdigest()), task_fingerprint(db)


@lru_cache(maxsize=1)
def _archive(path, today, signature, catalog):
    indexed, extra, _ = ic_topic_scope.material_subject_index(path)
    return indexed, _paper_index([*indexed.values(), *extra.values()], today.isoformat())


@lru_cache(maxsize=4)
def _prepare(path, days, today, signature, private_signature):
    indexed, papers = _archive(path, today, signature, private_signature[0])
    start = today - timedelta(days=days - 1)
    last = start - timedelta(days=1)
    edition = ic_planning._briefing(path, today, signature)
    previous = ic_planning._briefing(path, last, signature) if days == 30 else edition
    now, then = (ic_planning._window(edition, indexed, start.isoformat(), today.isoformat()),
                 ic_planning._window(previous, indexed, (start - timedelta(days=days)).isoformat(), last.isoformat()))
    topics = [t for t in ic_topics.get_topics(path, today) if t['status'] == 'active']
    end = today.isoformat()
    news = _pool(now[0], indexed, topics, end)
    old = _pool(then[0], indexed, topics, last.isoformat())
    def index_terms(rows):
        return {key: terms(r['title'] + ' ' + (r['evidence_text'][:460] if _has_text(r) else '')) for key, r in rows.items()}
    current, before = index_terms(news), index_terms(old)
    tasks, reviews = _foundation()
    from src import ic_problem_routing
    docs = _documents() + _registered(tasks)
    candidates = list(_candidates(news, papers, start.isoformat()))
    usable = [c for c in candidates if not any(reviews.get(a['id'], {}).get('hold')
                                               for a in c['item']['assignments'])]
    health = {'semantic': True}
    selected = ic_problem_routing.select(usable, tasks, docs, health=health)
    bundles = [_bundle(c, before, current) for c in selected]
    formal = ic_topic_scope.names()
    names = {t['id']: t['name'] for t in topics if t['id'] not in formal}
    for bundle in bundles:
        bundle['trackers'] = [names[key] for key in bundle['trackers'] if key in names][:2]
    def stats(meta):
        return {k: meta[k] for k in ('from', 'to', 'reports', 'events', 'covered')}
    metrics = {'current': stats(now[1]), 'previous': stats(then[1]), 'tracked': len(topics),
               'news': len(news), 'unassigned': sum(not r['assignments'] for r in news.values()),
               'papers': len(papers[0]), 'abstracts': sum(_has_text(r) for r, _, _ in papers[0].values()),
               'tasks': len(tasks), 'active': sum(t['assigned'] for t in tasks), 'docs': len({d[0] for d in docs}),
               'seeds': len(candidates), 'bundles': len(bundles), 'paperOnly': sum(
                   b['sources'][0]['kind'] == 'paper' for b in bundles)}
    return {'days': days, 'metrics': metrics, 'bundles': bundles, 'reviews': reviews, 'health': health,
            'tasks': [{k: t[k] for k in ('id', 'lead', 'title', 'assigned', 'topic')} for t in tasks]}


def prepare(days):
    if days not in (7, 30):
        raise ValueError('请选择 7 或 30 天。')
    from src import task_matching
    path = discovery._path().resolve()
    database = research_subjects.database_path().resolve()
    root = _directory()
    docs = sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS) if root.is_dir() else []
    signature = tuple(ic_topic_scope._signature(p) for p in (
        path, ic_topic_scope.RESOURCE, ic_topic_scope.REVIEW_RESOURCE, ic_topic_scope.SUBJECT_EVIDENCE))
    with _PREPARING:
        catalog, tasks = _private_inputs(database, ic_topic_scope._signature(database))
        local = ((catalog, ic_topic_scope._signature(research_subjects.SEED)), tasks,
                 tuple((p, ic_topic_scope._signature(p)) for p in [task_matching.PILOT, *docs]))
        return _prepare(path, days, ic_judgment.today(), signature, local)
