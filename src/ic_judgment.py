"""Evidence and private records for IC task comparison and visit preparation."""
from calendar import monthrange
from collections import Counter
from datetime import date, datetime
from functools import lru_cache
import hashlib
import json
from itertools import combinations
import re
from threading import Lock
from urllib.parse import urlsplit
from uuid import uuid4

from src import ic_collaborations, ic_decisions, ic_visits, indicator_retrieval, ic_topic_scope, ic_topics, judgment_task_analysis, paper_authorship, research_subjects, task_matching
from src.ic_topic_evaluation import RUBRIC
from src.ic_observations import SHANGHAI
from src import ic_result_evidence


STAGES = {
    1: '公开方案', 2: '仿真或建模', 3: '实验验证', 4: '样片或原型',
    5: '实际部署', 6: '量产或供货',
}
RELATIONS = {'parallel': '同路线并跑', 'alternative': '替代路线',
             'complementary': '上下游互补', 'partner': '已合作'}
UNIT_TYPES = {
    'ict-cas': 'institute', 'ict-processors-lab': 'platform',
    'trial-uestc-software': 'university', 'trial-pku': 'university',
    'trial-beihang': 'university', 'trial-bupt': 'university',
    'review-rtl-hbm-ustc': 'university', 'review-rtl-hbm-hkustgz-lyu': 'university',
    'review-rtl-hbm-jishou-cee': 'university', 'review-rtl-hbm-ime-cas': 'institute',
    'review-rtl-hbm-yongjiang-wan': 'platform', 'review-rtl-hbm-xiangshan': 'platform',
    **{f'review-rtl-hbm-{key}': 'company' for key in ('univista', 'xepic', 'innosilicon', 'hygon', 'metax')},
}
REGIONS = {
    '北京': '北京', '上海': '上海', '成都': '四川', '广州': '广东', '深圳': '广东',
    '合肥': '安徽', '吉首': '湖南', '南京': '江苏', '宁波': '浙江', '杭州': '浙江',
    '天津': '天津', '重庆': '重庆', '武汉': '湖北', '长沙': '湖南', '济南': '山东',
    '西安': '陕西', '大连': '辽宁', '江阴': '江苏', '福州': '福建', '哈尔滨': '黑龙江',
    '厦门': '福建', '桂林': '广西', '沈阳': '辽宁', '芜湖': '安徽', '海口': '海南',
    '长春': '吉林', '香港': '香港', '澳门': '澳门', '新竹': '台湾',
}
DOMESTIC_REGIONS = set(REGIONS.values()) | {
    '河北', '山西', '内蒙古', '江西', '河南', '贵州', '云南', '西藏', '甘肃', '青海', '宁夏', '新疆',
}
DOMESTIC_COUNTRIES = {'cn', 'chn', 'china', 'prc', '中国', '中华人民共和国', '中国大陆', '大陆'}
COLLABORATION_FORMS = {
    'preprint': '联合公开预印本',
    'paper': '联合发表论文', 'byline': '论文共同署名', 'project': '联合承担项目', 'platform': '共建平台', 'deployment': '落地使用',
}
TRACKS = {'ai-for-ic': {'rtl', 'analog', 'eda-physical', 'auto-cd60c61849faa8f8', 'auto-0a2ef5a5af7d87f4'},
          'ic-for-ai': {'hbm', 'pim', 'chiplet', 'optics', 'power-thermal', 'ai-accelerators', 'memory-devices'}}
SCHEMA = '''
CREATE TABLE IF NOT EXISTS judgment_scopes (task_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS judgment_review_versions (task_id TEXT PRIMARY KEY, version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS judgment_tasks (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS judgment_planning_reviews (topic TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS judgment_task_reviews (task_id TEXT PRIMARY KEY, signature TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS judgment_team_reports (task_id TEXT PRIMARY KEY, signature TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS judgment_visit_reports (
    signature TEXT PRIMARY KEY, created TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS judgment_team_searches (
    signature TEXT PRIMARY KEY, expires TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS judgment_works (id TEXT PRIMARY KEY, task_id TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS judgment_stage_checks (
    task_id TEXT NOT NULL, subject_id TEXT NOT NULL, signature TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (task_id, subject_id, signature)
);
CREATE TABLE IF NOT EXISTS judgment_contacts (subject_id TEXT PRIMARY KEY REFERENCES subjects(id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS judgment_names (
    context TEXT NOT NULL, name TEXT NOT NULL, subject_id TEXT NOT NULL REFERENCES subjects(id),
    PRIMARY KEY (context, name)
);
'''


def today():
    return datetime.now(SHANGHAI).date()


def connect(path):
    return research_subjects.connect(path)


def prepare(db):
    db.executescript(SCHEMA)


def _read_task_config(db, task_id):
    row = db.execute('SELECT payload FROM judgment_scopes WHERE task_id = ?', (task_id,)).fetchone()
    return json.loads(row['payload']) if row else None


def _require_active_task(db, task_id):
    if task_id.startswith('local-') and not db.execute('SELECT 1 FROM judgment_tasks WHERE id=?', (task_id,)).fetchone():
        raise ValueError('该任务已删除或不存在。')


def task_config(task_id, path=None):
    with connect(path) as db:
        prepare(db)
        return _read_task_config(db, task_id)


def tasks(path=None):
    pilot = task_matching.load_pilot()['tasks']
    with connect(path) as db:
        prepare(db)
        return [*pilot, *(json.loads(row['payload']) for row in
                          db.execute('SELECT payload FROM judgment_tasks ORDER BY rowid'))]


def in_progress_tasks(path=None):
    catalog = {row['id']: row for row in research_subjects.catalog(path)}
    topic_names = ic_topic_scope.names()
    with connect(path) as db:
        prepare(db)
        db.execute('BEGIN')
        configs = {row['task_id']: json.loads(row['payload']) for row in
                   db.execute('SELECT task_id, payload FROM judgment_scopes')}
        records = [*task_matching.load_pilot()['tasks'], *(json.loads(row['payload']) for row in
                   db.execute('SELECT payload FROM judgment_tasks ORDER BY rowid DESC'))]
        registered = {}
        for record in db.execute('SELECT task_id, payload FROM judgment_works'):
            work = json.loads(record['payload'])
            if work['grade'] in ('A', 'B', 'internal'):
                registered.setdefault((record['task_id'], work['subjectId']), []).append(work)

    result = []
    for task in records:
        config = configs.get(task['id'], {})
        owners = [catalog[key] for key in config.get('owners', []) if key in catalog]
        if not owners:
            continue
        selected = set(config.get('indicators', []))
        indicators = [row for row in task['criteria'] + task['metrics'] if row['id'] in selected]
        teams = []
        for subject in owners:
            works = registered.get((task['id'], subject['id']), [])
            covered = {key for work in works for key in work.get('values', {})}
            covered.update(item['metricId'] for work in works for item in work.get('measurements', []))
            teams.append({
                'id': subject['id'], 'name': subject['name'],
                'stage': STAGES.get(max((work['level'] for work in works), default=0), ''),
                'workCount': len(works), 'indicatorCount': len(covered & selected),
                'latestWorkDate': max((work['date'] for work in works), default=''),
            })
        topic = config.get('topic', task['topic'])
        result.append({'id': task['id'], 'title': config.get('title') or task['title'],
                       'goal': config.get('goal') or task['question'], 'topic': topic,
                       'topicName': topic_names.get(topic, '单独跟踪' if _standalone(topic, task.get('planning')) else ''),
                       'indicators': indicators, 'owners': teams})
    return result


def _review_input(task, config):
    config = config or {}
    task = {**task, 'title': config.get('title') or task['title'], 'question': config.get('goal') or task['question']}
    indicators = [row for row in task['criteria'] if row['id'] in config.get('indicators', [])]
    primary = config.get('topic', task['topic'])
    signature = hashlib.sha256(research_subjects.encode([task['title'], task['question'], primary, indicators]).encode()).hexdigest()
    return task, indicators, primary, signature


def task_review(task, path=None):
    if not task['id'].startswith('local-'):
        return None
    with connect(path) as db:
        prepare(db)
        _, indicators, _, signature = _review_input(task, _read_task_config(db, task['id']))
        row = db.execute('SELECT payload FROM judgment_task_reviews WHERE task_id=? AND signature=?',
                         (task['id'], signature)).fetchone()
    return judgment_task_analysis.checked_review(json.loads(row['payload']), indicators) if row else None


def task_review_sources(task, path=None):
    task, indicators, primary, signature = _review_input(task, task_config(task['id'], path))
    catalog = {row['id']: row for row in research_subjects.catalog(path)}
    documents = judgment_task_analysis.collect(task, indicators, primary, catalog, domestic_subject_ids(catalog),
                                               works(path=path, catalog=catalog))
    return task, indicators, signature, documents


def save_task_review(task, signature, review, path=None, *, verification=None, expected=None):
    with connect(path) as db:
        prepare(db)
        with db:
            db.execute('BEGIN IMMEDIATE')
            _require_active_task(db, task['id'])
            _, _, primary, actual = _review_input(task, _read_task_config(db, task['id']))
            if actual != signature:
                raise ValueError('任务范围已变更，请重新分析。')
            if expected is not None:
                prior = db.execute('SELECT payload FROM judgment_task_reviews WHERE task_id=? AND signature=?',
                                   (task['id'], signature)).fetchone()
                if not prior or prior['payload'] != expected:
                    raise ValueError('任务分析已更新，请刷新后重新核对。')
            if verification is not None:
                from src import judgment_verification
                judgment_verification.apply(db, review, verification, primary, today().isoformat())
            db.execute('INSERT OR REPLACE INTO judgment_task_reviews VALUES (?, ?, ?)',
                       (task['id'], signature, research_subjects.encode(review)))


def verify_task_sources(task, path=None, source_url=''):
    from src import judgment_verification
    with connect(path) as db:
        prepare(db)
        _, _, _, signature = _review_input(task, _read_task_config(db, task['id']))
        prior = db.execute('SELECT payload FROM judgment_task_reviews WHERE task_id=? AND signature=?',
                           (task['id'], signature)).fetchone()
    if not prior or not any(s.get('online') for s in json.loads(prior['payload']).get('sources', [])):
        raise ValueError('请先对当前任务进行联网分析。')
    review = json.loads(prior['payload'])
    sources = [s for s in review['sources'] if s.get('online') and (not source_url or s['url'] == source_url)]
    if not sources:
        raise ValueError('只能核对当前报告内的联网论文。')
    batch = judgment_verification.collect(sources)
    batch[0]['partial'] = bool(source_url)
    save_task_review(task, signature, review, path, verification=batch, expected=prior['payload'])
    return review['verification']


def _standalone(topic, planning):
    """Only a verified planning handoff can reserve its own non-catalogue scope."""
    return bool(planning and topic and topic == planning.get('lead') and topic.startswith('insight-'))


def create_task(body, path=None, *, planning=None):
    from src.judgment_alignment import carry_protocol
    if body['topic'] not in ic_topic_scope.names() and not _standalone(body['topic'], planning):
        raise ValueError('请先确认正式技术专题')
    allowed_owners = {row['id'] for row in research_subjects.catalog(path)
                      if row['collaborationScope'] not in ('person', 'parent')}
    if not set(body['owners']) <= allowed_owners:
        raise ValueError('请将承担队伍落实到具体院系、团队或机构')
    labels = list(dict.fromkeys(criterion.strip() for criterion in body['criteria'] if criterion.strip()))
    if not 3 <= len(labels) <= 5:
        raise ValueError('请填写 3–5 项不同的核对指标')
    task_id = 'local-' + uuid4().hex[:12]
    criteria = [{'id': f'criterion-{i}', 'label': label} for i, label in enumerate(labels, 1)]
    task = {'id': task_id, 'title': body['title'], 'question': body['goal'], 'topic': body['topic'],
            'relatedTopics': [], 'criteria': criteria, 'metrics': [], 'directCriteria': []}
    task = carry_protocol(task, tasks(path))
    if planning:
        task['planning'] = planning
    scope = {'title': body['title'], 'goal': body['goal'], 'owners': body['owners'],
             'topic': body['topic'], 'indicators': [row['id'] for row in criteria]}
    with connect(path) as db:
        prepare(db)
        with db:
            if planning:
                db.execute('BEGIN IMMEDIATE')
                if assessment := planning.get('feasibility'):
                    from src import ic_feasibility
                    db.execute(ic_feasibility.SCHEMA)
                    ic_feasibility.guard(db, assessment['signature'], assessment['revision'])
                expected = {body['topic']: planning['reviewVersion']}
                if planning.get('originTopic'):
                    expected[planning['originTopic']] = planning['originReviewVersion']
                for topic, version in expected.items():
                    row = db.execute('SELECT payload FROM judgment_planning_reviews WHERE topic=?', (topic,)).fetchone()
                    review = json.loads(row[0]) if row else {}
                    if review.get('hold') or review.get('version', 0) != version:
                        raise ValueError('研判记录已更新，请刷新后再确认。')
                for record in db.execute('SELECT payload FROM judgment_tasks'):
                    existing = json.loads(record[0])
                    origin = existing.get('planning', {})
                    same = (origin.get('topic') == body['topic'] or planning.get('lead', '').startswith('insight-')) and (
                        origin.get('lead', '') == planning.get('lead', ''))
                    if same or existing['title'] == task['title']:
                        raise ValueError('已有相同任务或已从该方向建项，请刷新后打开已有任务。')
            db.execute('INSERT INTO judgment_tasks VALUES (?, ?)', (task_id, research_subjects.encode(task)))
            db.execute('INSERT INTO judgment_scopes VALUES (?, ?)', (task_id, research_subjects.encode(scope)))
    return task


def delete_task(task_id, path=None):
    if not task_id.startswith('local-'):
        raise ValueError('只能删除自建任务。')
    with connect(path) as db:
        prepare(db)
        with db:
            deleted = db.execute('DELETE FROM judgment_tasks WHERE id=?', (task_id,)).rowcount
            if deleted:
                db.execute('DELETE FROM judgment_scopes WHERE task_id=?', (task_id,))
                db.execute('DELETE FROM judgment_review_versions WHERE task_id=?', (task_id,))
                db.execute('DELETE FROM judgment_task_reviews WHERE task_id=?', (task_id,))
                db.execute('DELETE FROM judgment_team_reports WHERE task_id=?', (task_id,))
                db.execute('DELETE FROM judgment_works WHERE task_id=?', (task_id,))
                db.execute('DELETE FROM judgment_stage_checks WHERE task_id=?', (task_id,))
                from src.visit_records import forget_task
                forget_task(db, task_id)
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='judgment_feasibility'").fetchone():
                    db.execute('DELETE FROM judgment_feasibility WHERE signature LIKE ?', (task_id + '/%',))
    return bool(deleted)


def save_task_config(task_id, config, path=None):
    task = next((row for row in tasks(path) if row['id'] == task_id), None)
    if task is None:
        raise KeyError(task_id)
    if config['topic'] not in ic_topic_scope.names() and not _standalone(config['topic'], task.get('planning')):
        raise ValueError('请选择正式技术专题')
    ids = set(config['owners'])
    if ids and not ids <= {row['id'] for row in research_subjects.catalog(path)
                          if row['collaborationScope'] not in ('person', 'parent')}:
        raise ValueError('请将承担队伍落实到院系、团队或有明确承担职责的机构')
    with connect(path) as db:
        prepare(db)
        with db:
            db.execute('BEGIN IMMEDIATE')
            _require_active_task(db, task_id)
            previous = _read_task_config(db, task_id)
            if review_scope(task, previous) != review_scope(task, config):
                db.execute('INSERT INTO judgment_review_versions VALUES (?,1) ON CONFLICT(task_id) '
                           'DO UPDATE SET version=version+1', (task_id,))
            elif previous is not None:
                # Keep the original serialisation used by legacy confirmations
                # when the only change is the order of owners or indicators.
                return
            db.execute('INSERT INTO judgment_scopes VALUES (?, ?) ON CONFLICT(task_id) DO UPDATE SET payload=excluded.payload',
                       (task_id, research_subjects.encode(config)))


def source_key(url):
    parsed = urlsplit(url)
    host = parsed.netloc.lower()
    route = parsed.path.rstrip('/').lower()
    if host == 'arxiv.org':
        identifier = route.split('/')[-1].removesuffix('.pdf').split('v')[0]
        return host, identifier
    return host, route, parsed.query


HBM_BENCHMARKS = research_subjects.ROOT / 'resources/ic_hbm_benchmarks.json'
CAMPUS_REVIEW = research_subjects.ROOT / 'resources/ic_campus_review_20261213.json'


@lru_cache(maxsize=1)
def _reviewed_venues(modified_at):
    # A university news article can cover distinct papers from several groups.
    return {(r['name'], r['title'], r['url']): (r['venue'], r['venueReviewedOn'])
            for r in json.loads(CAMPUS_REVIEW.read_text(encoding='utf-8')) if r.get('venueReviewedOn')}


@lru_cache(maxsize=1)
def _benchmark_index(modified_at):
    records = json.loads(HBM_BENCHMARKS.read_text(encoding='utf-8'))
    return {source_key(url): row['benchmarks'] for row in records for url in row['sources']}


def _benchmarks(urls, index=None):
    if index is None:
        index = _benchmark_index(HBM_BENCHMARKS.stat().st_mtime_ns)
    return next((index[key] for url in urls if (key := source_key(url)) in index), [])


def _review_bindings(data, row):
    """Resolve legacy catalogue links only inside their original, unambiguous scope.

    A topic is not a task ID. Local tasks can reuse both the topic and indicator
    IDs, so the old review must carry its original label as well. Never infer a
    registration, a measurement or an owner from this link.
    """
    matches = [task for task in data.get('tasks', ()) if row.get('topic')
               and row['topic'] in (task.get('topic'), *task.get('relatedTopics', ()))
               and set(row.get('supports', ())) <= {item['id'] for item in task.get('criteria', ())}]
    if len(matches) != 1 or not row.get('supports') or row.get('taskId'):
        return {}
    task = matches[0]
    return {task['id']: {item['id']: item['label'] for item in task.get('criteria', ())
                         if item['id'] in row['supports']}}


def works(data=None, path=None, topics=(), catalog=None):
    data = task_matching.load_pilot() if data is None else data
    progress = {}
    for topic in topics:
        for event in topic['events']:
            for source in event['sources']:
                if source.get('url'):
                    progress.setdefault((topic['id'], source_key(source['url'])), event['id'])
    results = []
    reviewed = task_matching.review_catalog()
    for row in data['evidence']:
        entry = reviewed['works'].get(row['id'])
        if not entry:
            continue
        attributed = task_matching.collaboration_work(row, data)
        results.append({**attributed, 'level': entry['level'], 'grade': 'B', 'relation': entry['relation'],
                        'evaluation': dict(entry['evaluation']), 'route': entry['route'], 'date': str(row['year']),
                        'reviewedOn': data['reviewedOn'], 'values': {},
                        'progress': progress.get((row['topic'], source_key(row['url'])))})
    if catalog is None:
        catalog = {row['id']: row for row in research_subjects.catalog(path)}
    for work_id, entry in reviewed['catalogWorks'].items():
        identity, source_id, topic = entry['subjectId'], entry['source'], entry['topic']
        subject = catalog.get(identity)
        if not subject:
            continue
        source = subject.get('sources', {}).get(source_id)
        work = next((row for row in subject['results'] if source_id in row['sources']), None)
        if not source or not work:
            continue
        attributed = task_matching.collaboration_work({**work, 'id': work_id, 'subjectId': identity}, data)
        results.append({**attributed, 'topic': topic, 'venue': VENUE_EVIDENCE.get(work_id, ''),
                        'level': entry['level'], 'grade': 'B', 'relation': entry['relation'], 'route': entry['route'],
                        'reason': entry['evaluation']['bottleneck'], 'evaluation': dict(entry['evaluation']),
                        'boundary': entry['boundary'], 'date': work.get('date') or str(work['year']),
                        'url': source['url'], 'sourceLabel': source['title'], 'measurements': [], 'supports': list(entry['supports']),
                        'reviewedOn': subject.get('reviewedOn') or data['reviewedOn'], 'values': {},
                        'progress': progress.get((topic, source_key(source['url'])))})
    # Only these two reviewed collections predate explicit task IDs.
    for row in results:
        if bindings := _review_bindings(data, row):
            row['reviewBindings'] = bindings
    with connect(path) as db:
        prepare(db)
        for record in db.execute('SELECT payload FROM judgment_works'):
            row = json.loads(record['payload'])
            results.append({**row, 'progress': progress.get((row['topic'], source_key(row['url'])))})
    seen = {(row['subjectId'], source_key(row['url'])) for row in results}
    for review in ic_topic_scope.subject_evidence()['comparison']:
        identity = review['subject']
        subject = catalog.get(identity)
        if not subject or not (source := subject.get('sources', {}).get(review['source'])):
            continue
        evidence_key = source_key(source['url'])
        if (identity, evidence_key) in seen:
            continue
        work = next((row for row in subject['results'] if review['source'] in row['sources']), None)
        if not work or work.get('grade') not in ('A', 'B'):
            continue
        seen.add((identity, evidence_key))
        results.append({
            **work, **review, 'id': f"reviewed-{identity}-{review['source']}", 'subjectId': identity,
            'url': source['url'], 'sourceLabel': source['title'], 'relation': 'complementary',
            'reason': review['evaluation']['bottleneck'], 'values': {}, 'measurements': [],
            'reviewedOn': subject['reviewedOn'], 'progress': progress.get((review['topic'], evidence_key)),
        })
    for row in results:
        if benchmarks := _benchmarks([row['url']]):
            row['benchmarks'] = benchmarks
    return results


def public_source(row):
    return {'title': row['title'], 'url': row['url'], 'grade': row['grade'], 'date': row['date'],
            **({'reviewedOn': row['reviewedOn']} if row.get('reviewedOn') else {})}


def _public_anchor(identity, topic, url):
    key = json.dumps([identity, topic, source_key(url)], ensure_ascii=False)
    return 'evidence-' + hashlib.sha256(key.encode('utf-8')).hexdigest()[:24]


def _local_comparison_evidence(scope, catalog, rows, indexed_cards, *, active=(), topic_pool=True, related=True):
    known = {}
    for row in rows:
        if row['grade'] in ('A', 'B'):
            known.setdefault(row['subjectId'], set()).update(_comparison_keys(row))
    for identity, card in indexed_cards.items():
        subject = catalog.get(identity)
        if not subject or subject['collaborationScope'] == 'parent':
            continue
        subject_sources = known.setdefault(identity, set())
        for work in card['results']:
            if subject['collaborationScope'] == 'person' and not work.get('verifiedByline'):
                continue
            topic = next((key for key in work.get('formalTopics', ()) if key in scope), None)
            sources = [s for s in work['sources'] if s.get('grade', work['grade']) in ('A', 'B')
                       and ic_visits.usable_url(s.get('url'))]
            if work['grade'] not in ('A', 'B') or not sources:
                continue
            chosen = (identity, sources[0]['url']) in active
            if not (topic_pool and topic or chosen and (topic or related)):
                continue
            topic = topic or next(iter(work.get('formalTopics', ())), work.get('topic', ''))
            # A lab homepage or a shared secondary citation does not make
            # two articles by the same team the same publication.
            keys = _comparison_keys({**work, 'url': sources[0]['url'], 'sources': sources})
            if keys & subject_sources:
                continue
            subject_sources.update(keys)
            source = sources[0]
            anchor = _public_anchor(identity, topic, source['url'])
            yield {**work, 'id': anchor, 'subjectId': identity,
                   'topic': topic, 'url': source['url'], 'sourceLabel': source['title'],
                   'level': 0, 'relation': '', 'progress': anchor, 'reviewedOn': work.get('reviewedOn', ''),
                   'values': {}, 'measurements': [], 'supports': [], 'evidenceOnly': True}


def _comparison_keys(work):
    from src.judgment_alignment import work_keys
    return work_keys(work)


def _task_tier(task, public, matches, selected):
    # Only a reviewer can confirm comparable conditions on a custom indicator.
    for work in public:
        if work.get('taskId') == task['id'] and any(
                key in selected and cell['status'] == '已核实同口径' for key, cell in work.get('values', {}).items()):
            return 'priority', '至少一项指标已人工核实同口径，其他指标仍需逐项确认。'
    platforms = judgment_task_analysis._platforms(task)
    for work in public:
        keys = _comparison_keys(work)
        linked = [m for m in matches if m['indicator'] in selected and keys & ic_topic_scope.source_keys(m['source']['url'])]
        context = work['title'] + ' ' + work['reason']
        verified = (platforms and (work.get('excerpt') or work.get('verifiedAbstract')) and
                    judgment_task_analysis._platform_hits(context, platforms) == len(platforms)
                    and judgment_task_analysis.RESULT_TEXT.search(work.get('excerpt') or work['verifiedAbstract']))
        if any(m.get('fit') == 'result' for m in linked) or (verified and linked):
            return 'potential', work['reason'] + ' ' + (work.get('boundary') or '需补核任务要求的测试条件。')
        if work.get('taskId') == task['id'] and (selected.intersection(work.get('values', {})) or
                                                work.get('relation') in ('parallel', 'alternative')):
            return 'potential', work['reason'] + ' 需补核同口径测试记录。'
    return 'other', (matches[0]['relevance'] if matches else public[0]['reason'] if public else '')


def _task_indicators(task, config):
    from src.judgment_alignment import current_protocol
    task = current_protocol(task, config)
    criteria = task['criteria'] + task['metrics']
    selected = (config or {}).get('indicators', task.get('defaultIndicators', [row['id'] for row in criteria]))
    return [row for row in criteria if row['id'] in selected]


def review_scope(task, config):
    """Canonical task description shared by review, matching and surveys."""
    config = config or {}
    return {'title': config.get('title') or task['title'], 'goal': config.get('goal') or task['question'],
            'topic': config.get('topic') or task.get('topic', ''), 'owners': sorted(set(config.get('owners', []))),
            'indicators': _task_indicators(task, config)}


def compare(task, include_related, *, path=None, topics=None):
    from src import judgment_alignment, judgment_team_fit as fit
    data = task_matching.load_pilot()
    catalog = {row['id']: row for row in research_subjects.catalog(path)}
    domestic = domestic_subject_ids(catalog)
    config = task_config(task['id'], path)
    task = judgment_alignment.current_protocol(task, config)
    task = {**task, 'title': (config or {}).get('title') or task['title'],
            'question': (config or {}).get('goal') or task['question']}
    owners = (config or {}).get('owners', [])
    primary = (config or {}).get('topic', task['topic'])
    scope = {primary}
    review = task_review(task, path)
    if include_related:
        scope.update([task['topic'], *task['relatedTopics']])
        if review:
            scope.update(row['id'] for row in judgment_task_analysis.topic_recommendations(task, task['criteria']))
    indicators = _task_indicators(task, config)
    if topics is None:
        topics = ic_topics.get_topics()
    local_task = task['id'].startswith('local-')
    material_graph, indexed_cards = evidence_index(path)
    pool = fit.candidate_pool(task, config, catalog, indexed_cards, material_graph[0])
    aligned, suggested = fit.comparison_links(task, pool, path)
    active = aligned.keys() | suggested.keys()
    source_rank = {(r['id'], r['url']): n for n, r in enumerate(pool['sources'].values(), 1)}

    def pair(work):
        return work['subjectId'], work['url']

    rows = []
    for row in works(data, path, topics, catalog):
        subject = catalog.get(row['subjectId'])
        direct = _standalone(row.get('topic'), task.get('planning')) and row.get('taskId') == task['id']
        connected = pair(row) in active and row['grade'] in ('A', 'B')
        if (not subject or (subject['id'] not in domestic and subject['id'] not in owners)
                or not (direct or scope.intersection(ic_topic_scope.work_topics(row)) or include_related and connected) or
                (subject['collaborationScope'] == 'parent' and subject['id'] not in owners)):
            continue
        same_task = row.get('taskId') == task['id']
        foreign = row.get('taskId', task['id']) != task['id']
        if not local_task and foreign and not connected:
            continue
        if (local_task and not same_task) or foreign:
            if row['grade'] == 'internal':
                continue
            row = {**row, 'values': {}, 'measurements': [], 'supports': [], 'relation': ''}
        rows.append(row)
    rows.extend(row for row in _local_comparison_evidence(
        scope, catalog, rows, indexed_cards, active=active, topic_pool=local_task, related=include_related)
        if row['subjectId'] in domestic or row['subjectId'] in owners)
    groups = {}
    for row in rows:
        groups.setdefault(row['subjectId'], []).append(row)
    partners = partnerships(rows, catalog)
    measured_references = [match for match in (review or {}).get('matches', []) if match.get('fit') == 'result']

    def candidate(identity):
        subject = catalog[identity]
        public = [row for row in groups.get(identity, []) if row['grade'] in ('A', 'B')]
        related_matches = [match for match in (review or {}).get('matches', []) if identity in match['subjects']]
        if local_task and subject['collaborationScope'] == 'person':
            for work in public:
                if work.get('taskId') == task['id']:
                    continue
                for indicator in indicators:
                    if any(m['indicator']==indicator['id'] and _comparison_keys(work) & ic_topic_scope.source_keys(m['source']['url']) for m in related_matches):
                        continue
                    found = indicator_retrieval.local_reference(task, indicator, work)
                    if found:
                        related_matches.append(found)
        if review is not None:
            keys = {key for match in related_matches for key in ic_topic_scope.source_keys(match['source']['url'])}
            public = [row for row in public if pair(row) in active or row.get('taskId') == task['id'] or
                      bool(keys.intersection(_comparison_keys(row)))]
        public.sort(key=lambda row: (pair(row) in active, row['level'], row['date'], row['id']), reverse=True)
        # Cooperation is directional and scoped to the current owners. A
        # generic "partner" label from a different task does not transfer.
        partner_rows = partners.get(identity, [])
        if local_task:
            partner_rows = [*partner_rows, *indexed_cards.get(identity, {}).get('partners', [])]
        public = [ic_decisions.owner_relation(work, identity, owners, partner_rows) for work in public]
        internal = sorted((row for row in groups.get(identity, []) if row['grade'] == 'internal'),
                          key=lambda row: (row['level'], row['date']), reverse=True) if identity in owners else []
        matrix = {}
        for indicator in indicators:
            key = indicator['id']
            cells = []
            for row in [*public, *internal]:
                attribution = ic_decisions.work_link(row)
                measurements = [m for m in row['measurements'] if m['metricId'] == key]
                if key in row['values']:
                    cell = row['values'][key]
                    label, verdict = cell['value'], cell['status']
                    cells.append({**attribution, 'value': label, 'status': verdict, 'evidence': public_source(row)})
                for measurement in measurements:
                    result = task_matching.compare_measurement(indicator, measurement)
                    cells.append({**attribution, 'value': result['detail'], 'status': result['status'], 'evidence': public_source(row)})
                if (not measurements and key not in row['values'] and key in row['supports']
                        and 'unit' not in indicator and key not in aligned.get(pair(row), {})):
                    # A catalogue link is a reason to inspect a source, not
                    # an exemption from the proof used for new tasks.
                    cells.append({**attribution, 'value': row['reason'], 'basisKind': 'review',
                                  'status': '方法参考 · 不可直接比较', 'evidence': public_source(row)})
                if not measurements and key not in row['values']:
                    for benchmark in row.get('benchmarks', []):
                        refs = benchmark.get('taskReferences', {}).get(task['id'], {})
                        if reference := refs.get(key):
                            cells.append({**attribution, 'value': reference['value'],
                                          'status': reference['status'],
                                          'evidence': {**public_source(row), **benchmark['source']}})
            matrix[key] = cells
        for match in related_matches:
            keys = ic_topic_scope.source_keys(match['source']['url'])
            evidence = next((row for row in public if keys & _comparison_keys(row)), None)
            if evidence and match['indicator'] in matrix and (match.get('fit') == 'result' or evidence.get('excerpt') or evidence.get('verifiedAbstract')
                                                              or evidence.get('verifiedByline')):
                status = '公开结果 · 待核对口径' if match.get('fit') == 'result' else '方法参考 · 不可直接比较'
                notes = match.get('conditionGaps', [])
                conflict = match.get('differentGeneration') or any('不能' in n or '未对应' in n or '未见 P99' in n for n in notes)
                detail = match['relevance'] + ('（' + '、'.join(notes) + '）' if notes else '')
                matrix[match['indicator']].append({**ic_decisions.work_link(evidence), 'value': detail, 'quote': match['quote'],
                                                   'status': '不可直接比较' if conflict and match.get('fit') == 'result' else status,
                                                   'evidence': {**match['source'], 'grade': evidence['grade']}})
        ic_decisions.add_methods(task['id'], identity, matrix, public)
        recommended = {}
        for work in public:
            key = pair(work)
            recommended.update(suggested.get(key, {}))
            for code, link in aligned.get(key, {}).items():
                if code not in matrix:
                    continue
                # A registered observation or manual review always has precedence.
                if any(ic_topic_scope.source_keys(c.get('workUrl') or c['evidence']['url']) & _comparison_keys(work)
                       for c in matrix[code]):
                    continue
                source = ic_decisions.work_link(work)
                matrix[code].append({**link, 'relation': source['relation'], 'partnerName': source['partnerName']})
        for cells in matrix.values():
            # A loose passage must not displace a reviewed link, regardless
            # of which article happens to sort first on the parent card.
            cells.sort(key=lambda cell: cell.get('basisKind') in ('passage', 'citation'))
        tier, explanation = _task_tier(task, public, related_matches, set(matrix)) if review is not None else (None, '')
        level = max((row['level'] for row in [*public, *internal]), default=0)
        public_level = max((row['level'] for row in public), default=0)
        # Deduplicate presentation only after collecting all indicator cells.
        # Prefer the current registration when a source was entered twice.
        publications = {}
        for work in public:
            if work['url'] not in publications or work.get('taskId') == task['id']:
                publications[work['url']] = work
        return {
            'tier': tier, 'tierReason': explanation,
            'id': identity, 'name': subject['name'], 'unit': subject.get('affiliation') or
            catalog.get(subject.get('parentId') or subject.get('publicationInstitutionId'), {}).get('name') or '',
            'scope': subject['collaborationScope'],
            'level': level, 'publicLevel': public_level,
            'internalLevel': max((row['level'] for row in internal), default=0),
            'stageEvidence': [public_source(row) for row in [*public, *internal] if row['level'] == level and level],
            'publicStageEvidence': [public_source(row) for row in public if row['level'] == public_level and public_level],
            'works': [*(ic_result_evidence.annotated(w) for n, w in enumerate(publications.values())
                        if n < 3 or pair(w) in active), *internal[:3]], 'matrix': matrix,
            'recommended': recommended,
            'candidateRank': min((source_rank[pair(w)] for w in public if pair(w) in source_rank), default=None),
        }

    candidates = [candidate(key) for key, evidence in groups.items() if key not in owners
                  and any(row['grade'] in ('A', 'B') for row in evidence)]
    if review is not None:
        candidates = [entry for entry in candidates if entry['works']]
    elif local_task and judgment_task_analysis._platforms(task) and any(indicator_retrieval.metric(i['label'])[0] for i in indicators):
        candidates = [entry for entry in candidates if any(entry['matrix'].values()) or entry['recommended']
                      or any(w.get('taskId') == task['id'] for w in entry['works'])]
    if local_task:
        # Count one team per shared publication, keeping independent author results.
        covered = {}
        for team in candidates:
            for member in catalog[team['id']].get('verifiedMembers', []):
                covered.setdefault(member, set()).update(
                    (key,cell['evidence']['url']) for key,cells in team['matrix'].items() for cell in cells)
        def duplicates_team(entry):
            cells = {(key,cell['evidence']['url']) for key,items in entry['matrix'].items() for cell in items}
            return cells and cells <= covered.get(entry['id'],set()) and not any(
                w.get('taskId')==task['id'] for w in entry['works'])
        candidates = [entry for entry in candidates if not duplicates_team(entry)]
    def order(team):
        direct = sum(any(c['status'] in ic_decisions.DIRECT for c in cells) for cells in team['matrix'].values())
        covered = sum(bool(cells) for cells in team['matrix'].values())
        return (-direct, -covered, -len(team['recommended']), team['candidateRank'] or 10**6,
                -team['level'], team['name'], team['id'])

    candidates.sort(key=order)
    leads = [{'id': key, 'name': catalog[key]['name'], 'sources': [public_source(row) for row in evidence if row['grade'] in ('C', 'D')]}
             for key, evidence in groups.items() if key not in owners and
             not any(row['grade'] in ('A', 'B') for row in evidence) and any(row['grade'] in ('C', 'D') for row in evidence)]
    if local_task and review is None:
        existing = {entry['id'] for entry in candidates} | set(owners)
        lead_by_id = {entry['id']: entry for entry in leads}
        materials, supplemental, links = material_graph
        for material in sorted([*materials.values(), *supplemental.values()],
                               key=lambda item: item['date'] or '', reverse=True):
            if not any(topic['id'] in scope for topic in material['assignments']):
                continue
            for subject in links[material['id']].values():
                if subject['id'] not in domestic or subject['id'] in existing or subject['scope'] == 'person':
                    continue
                entry = lead_by_id.setdefault(subject['id'], {'id': subject['id'], 'name': subject['name'], 'sources': []})
                if len(entry['sources']) < 3 and material['url'] not in {source['url'] for source in entry['sources']}:
                    entry['sources'].append({'title': material['title'], 'url': material['url'],
                                             'grade': 'C', 'date': material['date']})
        leads = list(lead_by_id.values())
    if review is not None:
        existing = {entry['id'] for entry in candidates} | set(owners)
        leads_by_id = {entry['id']: entry for entry in leads
                       if any(work.get('taskId') == task['id'] for work in groups.get(entry['id'], []))}
        for match in measured_references:
            for identity in match['subjects']:
                if identity in existing or identity not in catalog or identity not in domestic:
                    continue
                entry = leads_by_id.setdefault(identity, {'id': identity, 'name': catalog[identity]['name'], 'sources': []})
                if match['source'] not in entry['sources']:
                    entry['sources'].append(match['source'])
        leads = list(leads_by_id.values())
    related_tests = []
    if local_task and (platforms := judgment_task_analysis._platforms(task)):
        relevant = {pair(row) for row in rows if row.get('taskId') == task['id']}
        relevant.update(aligned)
        for match in (review or {}).get('matches', ()):
            keys = ic_topic_scope.source_keys(match['source']['url'])
            relevant.update(pair(row) for row in rows if row['subjectId'] in match['subjects']
                            and keys & _comparison_keys(row))
        for row in rows:
            experiment = row.get('experiment')
            if (pair(row) not in relevant or row['grade'] not in ('A', 'B')
                    or not (row.get('excerpt') or experiment)):
                continue
            text = row['title'] + ' ' + row['reason']
            if judgment_task_analysis._platform_hits(text, platforms) == len(platforms):
                source = public_source(row)
                if experiment:
                    source.update(url=experiment['url'], title=row['title'] + ' · ' + experiment['location'])
                    if any(test['source']['url'] == source['url'] for test in related_tests):
                        continue
                related_tests.append({'subject': catalog[row['subjectId']]['name'], 'id': row['subjectId'],
                                      'source': source, 'result': row['reason'], 'boundary': row['boundary']})
    assigned = [candidate(key) for key in owners if key in catalog]
    decisions = ic_decisions.outline(assigned, candidates, indicators, task_id=task['id'])
    from src import work_attribution
    work_attribution.connect_decisions(indexed_cards, decisions, pool.get('contacts', {}), owners, pool['request'])
    defaults = ic_decisions.default_peers(candidates, indicators)
    nearby = [] if defaults else judgment_alignment.related_methods(
        pool, owners, None if include_related else scope)
    with connect(path) as db:
        checks = {(row['subject_id'], row['signature']): json.loads(row['payload']) for row in
                  db.execute('SELECT * FROM judgment_stage_checks WHERE task_id=?', (task['id'],))}
    checkable = [t for t in [*assigned, *candidates] if t['scope'] != 'person' and t['level']]
    for team in checkable:
        signature = ic_decisions.stage_signature(task, config, team, include_related)
        team.update(stageSignature=signature, check=checks.get((team['id'], signature)))
    # Match the count to the public evidence actually available on the displayed teams.
    shown = [t for t in [*assigned, *candidates] if t['id'] in domestic and t['scope'] != 'person']
    records = [work for team in shown for work in [*team['works'], *team['publicStageEvidence']]
               if work['grade'] in ('A', 'B')]
    records.extend(cell['evidence'] for team in shown for cells in team['matrix'].values()
                   for cell in cells if cell['evidence']['grade'] in ('A', 'B'))
    sources = {source_key(s['url']) for s in records}
    return {'task': task, 'config': config, 'analysis': review, 'relatedTests': related_tests, 'formalTopics': ic_topic_scope.names(),
            'indicators': indicators, 'owners': assigned, 'decisions': decisions, 'defaultPeers': defaults,
            'relatedMethods': nearby,
            'matching': {'records': sum(r['domestic'] for r in pool['records']),
                         'subjects': len({r['id'] for r in pool['records'] if r['domestic']}),
                         'screened': sum(pool['sources'][k]['domestic'] for k in fit.reading_set(pool)),
                         'embedding': pool['retrieval']['embedding'], 'reranked': pool['retrieval']['reranked'],
                         'haystack': pool['retrieval'].get('haystack', {'active': False}),
                         'recommended': len({key[0] for key in suggested})},
            'audit': ic_decisions.stage_audit(checkable, {key for key, _ in checks}),
            'peers': candidates, 'leads': leads, 'stages': STAGES, 'relations': RELATIONS,
            'reviewedOn': max([data['reviewedOn'], *(s['reviewedOn'] for s in records if s.get('reviewedOn'))]),
            'coverage': len(sources)}


def save_stage_check(task, body, path=None):
    result = compare(task, body['related'], path=path)
    team = next((t for t in [*result['owners'], *result['peers']] if t['id'] == body['subjectId']), None)
    if not team or not team.get('stageSignature') or team['stageSignature'] != body['signature']:
        raise ValueError('阶段或依据已变化，请刷新对照后再登记。')
    record = {'level': body['level'], 'date': today().isoformat()}
    with connect(path) as db, db:
        db.execute('BEGIN IMMEDIATE')
        _require_active_task(db, task['id'])
        key = task['id'], team['id'], team['stageSignature']
        if body['level'] is None:
            db.execute('DELETE FROM judgment_stage_checks WHERE task_id=? AND subject_id=? AND signature=?', key)
        else:
            db.execute('INSERT OR REPLACE INTO judgment_stage_checks VALUES (?,?,?,?)',
                       (*key, research_subjects.encode(record)))
    return {'saved': True}


def add_work(task, body, path=None):
    current = task_config(task['id'], path)
    standalone = _standalone(body['topic'], task.get('planning'))
    if body['topic'] not in ic_topic_scope.names() and not standalone:
        raise ValueError('请选择正式技术专题')
    if not set(body['values']) <= {row['id'] for row in task['criteria'] + task['metrics']}:
        raise ValueError('指标不属于此任务')
    if body['grade'] == 'internal' and (not current or body['subjectId'] not in current['owners']):
        raise ValueError('内部材料只可用于已确认的承担队伍')
    if body.get('relation') == 'partner' and body.get('partnerId') not in (current or {}).get('owners', []):
        raise ValueError('“已合作”需提供与本任务承担队伍的合作证据。其他合作请单独登记合作方和形式。')
    if not body['subjectId'] and (not body['name'] or not body['city']):
        raise ValueError('新建队伍需要名称和所在城市')
    now = today().isoformat()
    identity = body['subjectId'] or uuid4().hex
    fingerprint = json.dumps({'task': task['id'], **body}, ensure_ascii=False, sort_keys=True)
    work_id = hashlib.sha256(fingerprint.encode()).hexdigest()[:32]
    work = {**body, 'id': work_id, 'taskId': task['id'], 'subjectId': identity, 'reviewedOn': now,
            'year': int(body['date'][:4]), 'stage': STAGES[body['level']], 'sourceLabel': body['title'],
            'measurements': [], 'supports': [], 'role': '工作人员核对'}
    with connect(path) as db:
        prepare(db)
        with db:
            db.execute('BEGIN IMMEDIATE')
            _require_active_task(db, task['id'])
            prior = db.execute('SELECT payload FROM judgment_works WHERE id=?', (work_id,)).fetchone()
            if prior:
                return json.loads(prior['payload'])['subjectId']
            row = db.execute('SELECT payload FROM subjects WHERE id = ?', (identity,)).fetchone()
            if body['subjectId'] and (row is None or research_subjects.collaboration_scope(json.loads(row['payload'])) == 'parent'):
                raise ValueError('请选择已建档的个人、院系、团队或具体机构')
            if body['partnerId'] and (identity == body['partnerId'] or not db.execute(
                'SELECT 1 FROM subjects WHERE id=?', (body['partnerId'],)
            ).fetchone()):
                raise ValueError('合作方须为另一位已建档主体')
            if not row and any(
                research_subjects.normalize_name(name) == research_subjects.normalize_name(body['name'])
                for existing in db.execute('SELECT payload FROM subjects') for card in [json.loads(existing['payload'])]
                for name in [card['name'], *card['aliases']]
            ):
                raise ValueError('主体库已有同名候选，请核对后选择已有主体')
            if not row:
                if research_subjects.collaboration_scope({'kind': 'institution', 'name': body['name']}) == 'parent':
                    raise ValueError('请填写具体的院系、实验室或团队名称')
                card = {'id': identity, 'kind': 'team', 'name': body['name'], 'aliases': [], 'city': body['city'],
                        'province': REGIONS.get(body['city'], ''), 'unitType': body['unitType'],
                        'affiliation': body['affiliation'], 'summary': '', 'topics': [] if standalone else [body['topic']],
                        'identitySources': [], 'results': [], 'reviewedOn': now}
                db.execute('INSERT INTO subjects VALUES (?, NULL, ?)', (identity, research_subjects.encode(card)))
            elif body['grade'] in ('A', 'B') and not standalone:
                card = json.loads(row['payload'])
                card['topics'] = list(dict.fromkeys([*card['topics'], body['topic']]))
                card['reviewedOn'] = max(card.get('reviewedOn') or '', now)
                db.execute('UPDATE subjects SET payload=? WHERE id=?', (research_subjects.encode(card), identity))
            db.execute('INSERT INTO judgment_works VALUES (?, ?, ?)', (work_id, task['id'], research_subjects.encode(work)))
    return identity


def contact_status(record, as_of):
    if not record or record['status'] == 'unknown':
        return {'status': 'unknown', 'date': '', 'contact': ''}
    updated = date.fromisoformat(record['updated'])
    months = updated.year * 12 + updated.month - 1 + 6
    year, month = divmod(months, 12)
    expires = date(year, month + 1, min(updated.day, monthrange(year, month + 1)[1]))
    return {**record, 'status': 'unknown' if as_of >= expires else record['status']}


def contact_records(path=None, as_of=None):
    with connect(path) as db:
        prepare(db)
        return {row['subject_id']: contact_status(json.loads(row['payload']), as_of or today())
                for row in db.execute('SELECT * FROM judgment_contacts')}


def save_contact(subject_id, record, path=None):
    with connect(path) as db:
        prepare(db)
        with db:
            if not db.execute('SELECT 1 FROM subjects WHERE id=?', (subject_id,)).fetchone():
                raise KeyError(subject_id)
            db.execute('INSERT INTO judgment_contacts VALUES (?, ?) ON CONFLICT(subject_id) DO UPDATE SET payload=excluded.payload',
                       (subject_id, research_subjects.encode({**record, 'updated': today().isoformat()})))


def resolve_name(context, name, subject_id=None, path=None):
    key = research_subjects.normalize_name(name)
    with connect(path) as db:
        prepare(db)
        if subject_id is not None:
            with db:
                row = db.execute('SELECT payload FROM subjects WHERE id=?', (subject_id,)).fetchone()
                if not row:
                    raise KeyError(subject_id)
                card = json.loads(row['payload'])
                names = [card['name'], *card['aliases']]
                matches = key in map(research_subjects.normalize_name, names)
                if card['kind'] == 'person':
                    matches |= paper_authorship.name_key(name) in map(paper_authorship.name_key, names)
                if not matches:
                    raise ValueError('名称与所选主体不符')
                db.execute('INSERT INTO judgment_names VALUES (?, ?, ?) ON CONFLICT(context, name) DO UPDATE SET subject_id=excluded.subject_id',
                           (context, key, subject_id))
            return subject_id
        row = db.execute('SELECT subject_id FROM judgment_names WHERE context=? AND name=?', (context, key)).fetchone()
        return row['subject_id'] if row else None

VENUE_EVIDENCE = {
    'hkustgz-lyu-code': 'DATE',
    'ime-cas-paper': 'Engineering',
}
CAPABILITY_TERMS = {
    '存内计算': ('in-memory computing', 'in-memory computation', 'computing-in-memory', 'processing-in-memory', 'pim', 'cim', '存算一体'),
    '近存计算': ('near-memory', 'processing-in-memory', 'pim'),
    '先进封装': ('advanced packaging', 'chiplet', 'hybrid bonding', '先进封装', '混合键合'),
    '大模型推理': ('llm inference', 'llm-inference', 'llm decoding', 'llm serving',
                 'large language model inference', '大模型解码', '大语言模型推理', '大模型推理'),
    '大模型': ('llm', 'large language model', '大语言模型'),
    '形式验证': ('formal verification', 'theorem proving', 'theorem prover', 'equivalence checking', '形式证明', '形式化验证'),
    '高带宽内存': ('hbm', 'high-bandwidth memory', 'high bandwidth memory'),
}
SILICON_MEASUREMENT = re.compile(
    r'样[片品][^，；。]{0,24}实测|测试硅片.{0,8}(?:验证|实测)|硅后(?:验证|实测)|流片(?:验证|实测)|silicon (?:measurement|validation)', re.I)
BOARD_MEASUREMENT = re.compile(r'板级.{0,12}(?:实测|测试)|board[- ]level (?:measurement|test)', re.I)
UNCONFIRMED_STAGE = re.compile(r'预计|计划|待核|尚未|未见|planned|pending', re.I)
CAPABILITY_STAGES = {
    **dict.fromkeys(('流片验证', '样片实测', '硅后实测', 'silicon measurement', 'silicon validation'), SILICON_MEASUREMENT),
    **dict.fromkeys(('板级实测', '板级测试', 'board-level measurement', 'board-level test'), BOARD_MEASUREMENT),
}


def matches_term(query, text):
    return ic_visits.matches_term(query, text, CAPABILITY_TERMS.get(query, ()))


def matches_capability(query, work, terms):
    if pattern := CAPABILITY_STAGES.get(query.strip()):
        stage = work.get('stage') or ''
        return work['grade'] in ('A', 'B') and not UNCONFIRMED_STAGE.search(stage) and bool(pattern.search(stage))
    return matches_term(query, terms)


def affiliations(subject, catalog, parent_names):
    related = []
    def parent_ids(row):
        matches = parent_names.get(research_subjects.normalize_name(row.get('affiliation') or ''), [])
        return [row.get('parentId'), row.get('publicationInstitutionId'), *(matches if len(matches) == 1 else [])]

    pending = parent_ids(subject)
    seen = {subject['id']}
    while pending:
        key = pending.pop(0)
        if not key or key in seen or key not in catalog:
            continue
        seen.add(key)
        row = catalog[key]
        related.append(row)
        pending.extend(parent_ids(row))
    return related


def domestic_subject_ids(catalog):
    parent_names = {}
    for row in catalog.values():
        if row['collaborationScope'] == 'parent':
            for name in {research_subjects.normalize_name(value) for value in [row['name'], *row['aliases']]}:
                parent_names.setdefault(name, []).append(row['id'])

    def location(row):
        country = (row.get('country') or '').strip().casefold()
        if country:
            return country in DOMESTIC_COUNTRIES
        if (ic_visits.region_name(row.get('province') or '') in DOMESTIC_REGIONS
                or ic_visits.region_name(row.get('city') or '') in REGIONS):
            return True
        return None

    def is_domestic(row):
        direct = location(row)
        if direct is not None:
            return direct
        related = affiliations(row, catalog, parent_names)
        return {location(member) for member in related} - {None} == {True}

    return {row['id'] for row in catalog.values() if is_domestic(row)}


def capability_evidence(subject, rows, seed_sources, *, benchmarks=None, venues=None):
    result = []
    indexed = {}
    for row in sorted(rows, key=lambda work: (work['grade'] in ('A', 'B'), work['date'], work['id']), reverse=True):
        if row['subjectId'] != subject['id'] or row['grade'] == 'internal':
            continue
        item = {**row, 'sources': [public_source(row)]}
        for method in task_matching.review_catalog()['methods']:
            if method['team'] == subject['id'] and method['work'] == row['id']:
                item['sources'].append({'title': method['title'], 'url': method['url'], 'grade': 'B',
                                        'reviewedOn': method['reviewedOn']})
        indexed[source_key(row['url'])] = item
        result.append(item)
    sources = seed_sources | subject.get('sources', {})
    for item in sorted(subject['results'], key=lambda row: row['year'], reverse=True):
        links = [sources[key] for key in item['sources'] if key in sources]
        if not links:
            continue
        if prior := next((indexed[source_key(link['url'])] for link in links if source_key(link['url']) in indexed), None):
            seen = {entry['url'] for entry in prior['sources']}
            prior['sources'].extend({**source, 'grade': prior['grade']} for source in links if source['url'] not in seen)
            if item.get('venue') and item.get('grade') in ('A', 'B') and not prior.get('venue'):
                prior['venue'] = item['venue']
            continue
        grade = item.get('grade') or ('C' if subject.get('externalId') else '待核定')
        result.append({**item, 'grade': grade, 'date': item.get('date', str(item['year'])),
                       'sources': [{**source, 'grade': grade} for source in links],
                       'reason': item.get('reason') or item['role'], 'evaluation': item.get('evaluation', {})})
    for item in result:
        if not item.get('venue') and venues and item['grade'] in ('A', 'B'):
            for source in item['sources']:
                record = venues.get((subject['name'], item['title'], source['url']))
                if record:
                    item['venue'], item['venueReviewedOn'] = record
                    break
        item['formalTopics'] = ic_topic_scope.work_topics(item)
        if not item.get('benchmarks') and (match := _benchmarks((s['url'] for s in item['sources']), benchmarks)):
            item['benchmarks'] = match
    return result


def _publication_partnerships(material_graph, catalog):
    indexed, supplemental, attributions = material_graph
    verified = ic_topic_scope.subject_evidence().get('publication_collaborations', {})
    for material in [*indexed.values(), *supplemental.values()]:
        if material['kind'] != 'paper' or not material['assignments']:
            continue
        ids = attributions[material['id']]
        keys = material.get('keys') or ic_topic_scope.source_keys(material['url'])
        reviewed = {tuple(sorted(pair)) for key in keys for pair in verified.get(key, ())}
        for left, right in combinations(sorted(ids), 2):
            first, second = ids[left], ids[right]
            if left not in catalog or right not in catalog or (first['scope'] == 'person') != (second['scope'] == 'person'):
                continue
            if (left, right) in reviewed:
                form, grade = 'paper', 'B'
            else:
                a = set(first.get('authorKeys', ()))
                b = set(second.get('authorKeys', ()))
                if not (a - b and b - a):
                    continue
                form, grade = 'byline', 'C'
            yield left, right, form, {**material, 'topic': material['assignments'][0]['id'], 'grade': grade}, False


def partnerships(rows, catalog, material_graph=None, path=None):
    result = {}
    records = ic_collaborations.reviewed()
    if material_graph is not None and (saved := ic_collaborations.saved_reviews(path)):
        leads = collaboration_candidates(material_graph, catalog)
        current = ic_collaborations.current_reviews(leads, saved)
        records = records | {key: item['paper'] for key, item in current.items() if item['status'] == 'confirmed'}
    links = list(ic_collaborations.edges(catalog, records,
                                         rows if material_graph is None else None))
    # Older records were entered under the explicit "实质 AI 合作" field.
    links.extend((row['subjectId'], row['partnerId'], row['cooperation'], row, row.get('cooperationIsAI', True)) for row in rows
                 if row.get('cooperation') and row['grade'] in ('A', 'B'))
    if material_graph is not None:
        explicit_papers = {}
        for left, right, form, work, _ in links:
            if form in ('paper', 'preprint'):
                explicit_papers.setdefault(frozenset((left, right)), set()).update(ic_topic_scope.source_keys(work['url']))
        links.extend(link for link in _publication_partnerships(material_graph, catalog)
                     if not (ic_topic_scope.source_keys(link[3]['url']) &
                             explicit_papers.get(frozenset(link[:2]), set())))
    for left, right, form, work, ai in links:
        if left not in catalog or right not in catalog or not form:
            continue
        if (not ic_visits.usable_url(work.get('url')) or ic_collaborations.EXCLUDED.search(work['title'])
                or ic_visits.INTENT.search(work['title'])):
            continue
        for identity, partner in ((left, right), (right, left)):
            group = result.setdefault(identity, {})
            entry = group.setdefault((partner, form, work['topic'], ai),
                                     {'id': partner, 'name': catalog[partner]['name'], 'form': COLLABORATION_FORMS[form],
                                      'topic': work['topic'], 'sources': [], 'ai': False})
            entry['ai'] = ai
            source = work if work.get('studyId') else public_source(work)
            if source['url'] not in {item['url'] for item in entry['sources']}:
                entry['sources'].append(source)
    return {identity: list(group.values()) for identity, group in result.items()}


def cards(path=None, *, link_materials=False, material_graph=None):
    data = task_matching.load_pilot()
    seed = json.loads(research_subjects.SEED.read_text(encoding='utf-8'))
    catalog = {row['id']: row for row in research_subjects.catalog(path)}
    rows = works(data, path, catalog=catalog)
    if link_materials and material_graph is None:
        material_graph = ic_topic_scope.material_subject_index(cards=list(catalog.values()))
    partners = partnerships(rows, catalog, material_graph, path)
    benchmarks = _benchmark_index(HBM_BENCHMARKS.stat().st_mtime_ns)
    venues = _reviewed_venues(CAMPUS_REVIEW.stat().st_mtime_ns)
    result = {
        subject['id']: {'results': capability_evidence(subject, rows, seed['sources'], benchmarks=benchmarks, venues=venues),
                        'partners': partners.get(subject['id'], [])}
        for subject in catalog.values()
    }
    if link_materials:
        indexed, _, subjects = material_graph
        # A card may point to multiple versions of the same paper. Make the
        # final topic assignment independent of set iteration and PYTHONHASHSEED.
        def material_order(key):
            entry = indexed.get(key, {})
            return bool(entry.get('review')), str(entry.get('date') or ''), key

        for material_id in sorted(subjects, key=material_order):
            identities = subjects[material_id]
            if material_id not in indexed:
                continue
            material = indexed[material_id]
            topics = material['assignments']
            for identity, relationship in identities.items():
                if identity not in result:
                    continue
                works_for_subject = result[identity]['results']
                material_link = {'id': material_id, 'title': material['title'], 'kind': material['kind']}
                citations = relationship.get('citedPapers') or [relationship.get('citedPaper')]
                for citation in citations:
                    source_url = citation['url'] if citation else relationship.get('evidenceUrl', '')
                    evidence_keys = ic_topic_scope.source_keys(source_url)
                    if not citation:
                        evidence_keys |= material['keys']
                    matching = next((work for work in works_for_subject if any(
                        evidence_keys.intersection(ic_topic_scope.source_keys(source['url']))
                        for source in work['sources']
                    )), None)
                    if matching:
                        links = matching.setdefault('materialLinks', [])
                        if (topics or material['review']) and (
                            material['kind'] == 'paper' or
                            (not source_url and not any(link['kind'] == 'paper' for link in links))
                        ):
                            matching['formalTopics'] = [row['id'] for row in topics]
                        if material_link not in links:
                            links.append(material_link)
                        if not matching.get('materialId') or material['kind'] == 'paper':
                            matching['materialId'] = material_id
                    elif topics:
                        sources = [{'title': material['title'], 'url': material['url'], 'grade': 'C'}]
                        topic_ids = [row['id'] for row in topics]
                        title, role = material['title'], relationship['role']
                        if 'topicIds' in relationship:
                            topic_ids = [key for key in topic_ids if key in relationship['topicIds']]
                        if not citation and source_url:
                            sources.append({'title': '一手来源', 'url': source_url, 'grade': 'C'})
                        if citation:
                            title = citation['title']
                            role = '报道引用该主体署名的论文。'
                            sources.append({'title': title, 'url': citation['url'], 'grade': 'C'})
                            topic_ids = [key for key in topic_ids if key in citation['topicIds']]
                        works_for_subject.append({'title': title, 'date': material['date'] or '',
                                                  'year': int((material['date'] or '0000')[:4]), 'grade': 'C',
                                                  'reason': role, 'role': role, 'evaluation': {},
                                                  'sources': sources, 'materialId': material_id,
                                                  'materialLinks': [material_link], 'formalTopics': topic_ids})
    return result


_index_lock = Lock()


@lru_cache(maxsize=2)
def _evidence_index(subject_path, discovery_path, signature, graph_builder):
    from src.judgment_alignment import EvidenceCards
    with ic_topic_scope.classification_batch():
        subjects = list(research_subjects.catalog(subject_path))
        graph = graph_builder(cards=subjects)
        public = cards(subject_path, link_materials=True, material_graph=graph)
        from src import paper_store, work_attribution
        collection = EvidenceCards(public, tasks(subject_path), task_matching.review_catalog()['methods'])
        collection.papers = paper_store.load(*signature[-1])
        collection.attributions = work_attribution.WorkAttributions(
            {s['id']: s for s in subjects}, collection, collection.papers)
        return graph, collection


def evidence_index(path=None):
    """Read-only graph and cards. Rebuild on either database, WAL or resource change."""
    from pathlib import Path
    from src import discovery

    subjects = Path(path or research_subjects.database_path()).resolve()
    materials = discovery._path().resolve()
    resources = (ic_topic_scope.RESOURCE, ic_topic_scope.REVIEW_RESOURCE, ic_topic_scope.SUBJECT_EVIDENCE,
                 research_subjects.SEED, HBM_BENCHMARKS, CAMPUS_REVIEW, ic_collaborations.RESOURCE,
                 ic_collaborations.BYLINES, task_matching.PILOT, task_matching.REVIEW_CATALOG)
    from src import paper_store
    signature = (ic_topic_scope._signature(subjects), ic_topic_scope._signature(materials),
                 *(p.stat().st_mtime_ns for p in resources), paper_store.signature(materials))
    # Page and global search can both request a cold index on the first visit.
    with _index_lock:
        return _evidence_index(subjects, materials, signature, ic_topic_scope.material_subject_index)


def subject_progress(card):
    """Stable, public events for a capability card. Mirrors and co-authors count once."""
    records = {}

    def add(source, work=None):
        work = work or {}
        url = source.get('url', '')
        grade = source.get('grade') or work.get('grade') or '待核定'
        if grade == 'internal' or work.get('grade') == 'internal' or not ic_visits.usable_url(url):
            return
        keys = ic_topic_scope.source_keys(url)
        identity = next((k for k in sorted(keys) if k.startswith(('doi:', 'arxiv:'))), None)
        identity = identity or repr(source_key(url))
        key = hashlib.sha256(identity.encode('utf-8')).hexdigest()[:24]
        level = work.get('level', 0) or 0
        event = {'key': key, 'title': work.get('title') or source.get('title') or '公开材料', 'url': url,
                 'date': work.get('date') or source.get('date') or '', 'grade': grade,
                 'level': level if grade in ('A', 'B') else 0}
        prior = records.get(key)
        if not prior or (event['level'], grade in ('A', 'B'), event['date']) > (
                prior['level'], prior['grade'] in ('A', 'B'), prior['date']):
            records[key] = event

    for work in card['results']:
        source = next((s for s in work.get('sources', ()) if s.get('grade') != 'internal'
                       and ic_visits.usable_url(s.get('url'))), None)
        if source:
            add(source, work)
    for partner in card['partners']:
        for source in partner.get('sources', ()):
            add(source)
    return sorted(records.values(), key=lambda event: (event['date'], event['key']), reverse=True)


def collaboration_candidates(graph=None, catalog=None, path=None):
    if catalog is None:
        catalog = {row['id']: row for row in research_subjects.catalog(path)}
    domestic = domestic_subject_ids(catalog)
    eligible = {key for key in domestic if catalog[key]['collaborationScope'] != 'parent'}
    if graph is None:
        graph = evidence_index(path)[0]
    return ic_collaborations.discover(graph, catalog, eligible)


def collaboration_queue(path=None):
    leads = collaboration_candidates(path=path)
    checked = ic_collaborations.current_reviews(leads, ic_collaborations.saved_reviews(path))
    items = [{**candidate, **checked.get(key, {'status': 'pending'})} for key, candidate in leads.items()]
    items.sort(key=lambda row: (not row['blocker'], row['date'], row['studyId']), reverse=True)
    return {'items': items, 'topics': ic_topic_scope.names()}


def review_collaboration(body, path=None):
    candidate = collaboration_candidates(path=path).get(body['studyId'])
    if candidate and ic_visits.INTENT.search(candidate['title'] + ' ' + body['aiUse']):
        raise ValueError('签约、意向或宣传记录不能确认为实质合作。')
    return ic_collaborations.save_review(candidate, body, today(), path)


def visit_location(row, catalog, parent_names, filters):
    """The same hard constraints apply to both the evidence browser and visit advice."""
    related = affiliations(row, catalog, parent_names)
    cities = {ic_visits.region_name(place) for member in [row, *related] for place in
              (member['city'], member.get('province') or REGIONS.get(ic_visits.region_name(member['city']))) if place}
    unit_type = next((kind for member in [row, *related] if
                      (kind := member.get('unitType') or UNIT_TYPES.get(member['id']))), '')
    if unit_type == 'enterprise':
        unit_type = 'company'
    checks = {
        'regions': not filters.get('regions') or bool(cities.intersection(map(ic_visits.region_name, filters['regions']))),
        'types': not filters.get('types') or unit_type in filters['types'],
        'scopes': not filters.get('scopes') or row['collaborationScope'] in filters['scopes'],
        'organization': not filters.get('organization') or any(member['id'] == filters['organization'] for member in related),
        'subject': not filters.get('subject') or row['id'] == filters['subject'],
    }
    return cities, unit_type, related, [key for key, passed in checks.items() if not passed]


def survey(filters, path=None, topics=None, as_of=None, *, options_only=False, include_suggestions=False,
           include_visit_plan=False):
    filters = {k: v.strip() if isinstance(v, str) else v for k, v in filters.items()}
    for field in ('types', 'scopes', 'regions'):
        filters[field] = list(dict.fromkeys(v.strip() for v in filters.get(field, ()) if v.strip()))
    if topics is None:
        topics = ic_topics.get_topics()
    if as_of is None:
        as_of = today()
    topic_map = {topic['id']: topic for topic in topics if topic['status'] != 'merged'}
    catalog = {row['id']: row for row in research_subjects.catalog(path)}
    domestic = domestic_subject_ids(catalog)
    eligible = {key for key in domestic if catalog[key]['collaborationScope'] != 'parent'}
    coverage = {'catalog': len(catalog), 'outside': len(catalog) - len(domestic),
                'parents': len(domestic) - len(eligible), 'eligible': len(eligible)}
    material_id = filters.get('material', '')
    task_records = tasks(path)
    configs = {task['id']: task_config(task['id'], path) or {} for task in task_records}
    formal = ic_topic_scope.names()
    routes = ic_visits.direction_routes(topics)
    if filters.get('direction') in routes:
        filters['direction'] = routes[filters['direction']]
    emerging = {key: topic['name'] for key, topic in topic_map.items() if topic['status'] == 'active' and key not in formal}
    options = {'coverage': coverage, 'directionRoutes': routes, 'topics': [{'id': key, 'name': name, 'emerging': key in emerging}
                          for key, name in (formal | emerging).items()],
               'tasks': [{'id': task['id'], 'title': configs[task['id']].get('title') or task['title'],
                          'indicators': [{'id': item['id'], 'label': item['label']}
                                         for item in _task_indicators(task, configs[task['id']])]}
                         for task in task_records],
               'organization': catalog.get(filters.get('organization'), {}).get('name', ''),
               'material': '',
               'regions': sorted({ic_visits.region_name(region) for row in catalog.values() if row['id'] in domestic
                                  for city in [ic_visits.region_name(row['city'])]
                                  for region in (city, row.get('province') or REGIONS.get(city)) if region})}
    if options_only and material_id:
        (indexed, supplemental, _), _ = evidence_index(path)
        options['material'] = (indexed.get(material_id) or supplemental.get(material_id) or {}).get('title', '')
    if options_only or not any(filters.get(k) for k in (*ic_visits.FOCUS, *ic_visits.LIMITS)):
        return {'options': options, 'groups': {}, 'relax': [], 'recommendations': []}
    task_scope = next((task for task in task_records if task['id'] == filters.get('task')), None)
    if filters.get('task') and not task_scope:
        return {'options': options, 'groups': {}, 'relax': ['task'], 'recommendations': []}
    event_links = ic_visits.topic_sources(topics, formal)
    publication_people, team_people, parent_names = {}, {}, {}
    for person in catalog.values():
        if person['kind'] == 'person' and person.get('parentId'):
            team_people.setdefault(person['parentId'], []).append(person)
        if person['kind'] == 'person' and person.get('publicationInstitutionId'):
            publication_people.setdefault(person['publicationInstitutionId'], []).append(person)
        if person['collaborationScope'] == 'parent':
            for label in {research_subjects.normalize_name(text) for text in [person['name'], *person['aliases']]}:
                parent_names.setdefault(label, []).append(person['id'])
    if path is None or material_id:
        (indexed, supplemental, relationships), evidence = evidence_index(path)
    else:
        indexed, supplemental, relationships = {}, {}, {}
        evidence = cards(path)
    selected_material = indexed.get(material_id) or supplemental.get(material_id) or {}
    coverage['strongResults'] = sum(any(w['grade'] in ('A', 'B') and w['sources']
                                        for w in evidence[key]['results']) for key in eligible)
    options['material'] = selected_material.get('title', '')
    material_subjects = relationships.get(material_id, {})
    material_topics = {topic['id'] for topic in selected_material.get('assignments', ())} | event_links.get(material_id, set())
    material_keys = ic_topic_scope.source_keys(selected_material.get('url', ''))
    comparison = compare(task_scope, True, path=path, topics=topics) if task_scope else None
    review = comparison['analysis'] if comparison else None
    tiers = {peer['id']: peer for peer in (comparison or {}).get('peers', [])}
    reviewed_subjects = {}
    for match in (review or {}).get('matches', []):
        for identity in match['subjects']:
            reviewed_subjects.setdefault(identity, []).append(match)
    primary = configs[task_scope['id']].get('topic', task_scope['topic']) if task_scope else ''
    task_topics = {primary, *task_scope['relatedTopics']} if task_scope else set()
    options['indicators'] = (comparison or {}).get('indicators', [])
    if comparison:
        options['taskGoal'] = comparison['task']['question']
    current_indicators = {item['id']: item['label'] for item in options['indicators']}
    selected = filters.get('indicator', '')
    focus = next((item for item in (comparison or {}).get('decisions', []) if item['id'] == selected), None)
    if selected and not focus:
        return {'options': options, 'groups': {}, 'relax': ['indicator'], 'recommendations': []}
    offers = {offer['id']: offer for offer in focus['offers']} if focus else {}
    author_leads = {}
    for decision in (comparison or {}).get('decisions', ()):
        if selected and selected != decision['id']:
            continue
        for person in decision.get('contacts', ()):
            author_leads.setdefault((person['id'], person['workUrl']), {})[decision['id']] = person
    indicator_links = ic_visits.indicator_links(comparison, selected)
    task_links = ic_visits.indicator_links(comparison) if selected else indicator_links
    suggestions = {}
    if task_scope and include_suggestions:
        from src import judgment_team_fit
        suggestions = judgment_team_fit.for_visit(task_scope, configs[task_scope['id']], catalog,
                                                  evidence, indexed, selected, path)
    # An exploratory search must not borrow a different task's open questions.
    questions = ic_visits.task_questions(comparison, selected) if comparison else {}
    keyword = filters.get('keyword', '').casefold()
    capability = filters.get('capability', '').casefold()
    recommendations = ic_topic_scope.recommend(keyword, '', capability)
    recommended = {row['id'] for row in recommendations if row['score'] >= 5}
    keyword_topics = {row['id'] for row in ic_topic_scope.recommend(keyword) if row['score'] >= 5} if capability else recommended
    contacts = contact_records(path, as_of)
    buckets = {'priority': [], 'potential': [], 'other': []}
    relax = Counter()
    direction = filters.get('direction', '')
    chosen_topics = TRACKS.get(direction, {direction}) if direction else recommended
    for row in catalog.values():
        if row['id'] not in eligible:
            continue
        identity = row['id']
        topic_ids = set(row['topics'])
        review_matches = reviewed_subjects.get(row['id'], [])
        local_review = review is not None
        suggestion = suggestions.get(row['id'])
        proposed_works = judgment_team_fit.contributions(suggestion) if suggestion else []
        suggestion_keys = {key for w in proposed_works for key in ic_topic_scope.source_keys(w['source']['url'])}
        review_keys = {key for match in review_matches for key in ic_topic_scope.source_keys(match['source']['url'])}
        material = evidence[row['id']]
        work_rows = ic_collaborations.visit_works(material)
        if not material_id and not selected and not task_scope and capability not in CAPABILITY_STAGES:
            work_rows = [*work_rows, *ic_visits.project_works(row)]
        work_rows = [{**work, 'sources': valid} for work in work_rows if work.get('grade') != 'internal'
                     and (valid := [{**s, 'date': s.get('date') or work.get('date') or ''} for s in work['sources'] if s.get('grade') != 'internal'
                                    and ic_visits.usable_url(s.get('url'))])]
        cities, unit_type, related, failed = visit_location(row, catalog, parent_names, filters)
        if len(failed) > 1 or not work_rows:
            continue

        def topic_ids_for(work):
            # A general news roundup must not transfer every direction to all cited papers.
            linked = list(work.get('formalTopics', ()))
            linked.extend(sorted(ic_visits.cited_topics(work, event_links)))
            for link in work.get('materialLinks', ()):
                if link['kind'] == 'paper' or link['title'] == work['title']:
                    linked.extend(sorted(event_links.get(link['id'], ())))
            return list(dict.fromkeys(linked))

        def work_matches(work, omit=''):
            work_topics = {work['topic']} if work.get('topic') else set(work.get('topics', []))
            if not work_topics and len(topic_ids) == 1 and not row.get('recordBasis') and not work.get('grant'):
                work_topics = topic_ids
            linked = topic_ids_for(work)
            belongs = not task_scope or work.get('taskId', task_scope['id']) == task_scope['id']
            terms = ' '.join([work['title'], work.get('route', ''), work.get('stage') or '', work['reason'],
                              work.get('visitTitle', ''), work.get('visitContext', ''),
                              work.get('verifiedAbstract') or '', work.get('excerpt') or '',
                              *(work.get('values', {})[k].get('value', '') for k in work.get('values', {}) if belongs),
                              *work.get('evaluation', {}).values()]).casefold()
            evidence_keys = {key for source in work['sources'] for key in ic_topic_scope.source_keys(source['url'])}
            supported = bool(evidence_keys.intersection(task_links.get(identity, {})))
            complement = work.get('relation') == 'complementary' and work['grade'] in ('A', 'B')
            linked_topics = set(linked) if 'formalTopics' in work and direction in formal else set(linked) | work_topics
            task_match = (not task_scope or supported or bool(linked_topics & task_topics) and
                          (task_scope['id'].startswith('local-') or complement))
            if local_review:
                task_match = (identity in tiers or identity in task_links) and (
                    supported or work.get('taskId') == task_scope['id'] or bool(review_keys & evidence_keys))
            proposed = work['grade'] in ('A', 'B') and bool(suggestion_keys & evidence_keys)
            # A person is eligible for follow-up solely on the work where
            # authorship and indicator relevance were both checked.
            author_lead = (identity, work['sources'][0]['url']) in author_leads and work['grade'] in ('A', 'B')
            if proposed or author_lead:
                task_match = True
            elif selected and omit not in ('task', 'indicator'):
                offer = offers.get(row['id'])
                if not offer or not any(ic_topic_scope.source_keys(offer['workUrl']) &
                                        ic_topic_scope.source_keys(s['url']) for s in work['sources']):
                    return False
                task_match = True
            restrict_material = bool(material_id and omit != 'material')
            material_match = (not restrict_material or row['id'] in material_subjects and (
                any(link['id'] == material_id for link in work.get('materialLinks', ())) or
                (material_id in supplemental and any(ic_topic_scope.source_keys(source['url']) & material_keys
                                                     for source in work['sources']))
            ))
            direction_topics = material_topics & linked_topics if restrict_material else linked_topics
            direction_match = not direction or bool(chosen_topics & direction_topics)
            direct = matches_term(keyword, terms)
            if direction in TRACKS and work.get('visitTrack'):
                direction_match = work['visitTrack'] == direction
            if work.get('visitStudy') and restrict_material:
                if (ic_collaborations.study_id(selected_material.get('url', '')) == work['visitStudy']
                        and not any(ic_collaborations.matches(selected_material['url'], source)
                                    for partner in material['partners'] for source in partner['sources']
                                    if source.get('studyId') == work['visitStudy'])):
                    return False
            inferred = keyword_topics & linked_topics
            if direction and omit != 'direction':
                inferred &= chosen_topics
            if not ((omit == 'task' or task_match) and material_match and
                    (omit == 'direction' or direction_match) and
                    (omit == 'keyword' or direct or inferred) and
                    (omit == 'capability' or matches_capability(capability, work, terms))):
                return False
            # A suggested direction is a way to find leads. It cannot make
            # unrelated research into evidence for the requested keyword.
            if not direct and omit != 'keyword':
                return 'topic'
            if task_scope and omit != 'task' and not (proposed or supported or author_lead):
                return 'task-topic'
            return 'matched'

        hits = [(work, match) for work in work_rows if (match := work_matches(work))]
        direct_hits = [work for work, match in hits if match == 'matched']
        task_leads = [work for work, match in hits if match == 'task-topic']
        relevant = direct_hits or task_leads or [work for work, _ in hits]
        if failed or not relevant:
            if len(failed) == 1 and relevant:
                relax.update(failed)
            if not failed:
                relax.update(key for key in (*ic_visits.FOCUS, 'indicator') if filters.get(key)
                             and any(work_matches(work, key) for work in work_rows))
            continue
        relevant_topics = list(dict.fromkeys(topic for work in relevant for topic in topic_ids_for(work)))
        relevant_sources = {key for work in relevant for source in work['sources']
                            for key in ic_topic_scope.source_keys(source['url'])}
        latest = max(relevant, key=lambda item: item['date'], default=None)
        ranked = sorted(relevant, key=lambda item: (item['grade'] == 'A', item['grade'] == 'B',
                                                   item['grade'] == 'C', item['date']), reverse=True)
        lead = ranked[0]
        issue_topics = [key for key in relevant_topics if not (direction or recommended) or key in chosen_topics]
        eligible_topics = set(issue_topics)
        if direction in emerging or not direction:
            eligible_topics.update(relevant_topics)
        if direction in TRACKS:
            eligible_topics.update(topic for work in relevant if work.get('visitTrack') == direction
                                   for topic in work['formalTopics'])
        if task_scope:
            eligible_topics &= task_topics
        group, reason, sources = ic_visits.qualify(row, material['partners'], ranked, eligible_topics, as_of,
                                                   bool(capability or material_id or selected or task_scope or keyword or direction in emerging))
        if not direct_hits:
            reason = ('仅命中任务专题，未见可对照本任务指标的具体材料。' if task_leads else
                      '仅命中关键词关联的专题，原始成果是否涉及所问问题仍需核实。')
            group, sources = 'other', lead['sources']
        sources = sorted(sources, key=lambda s: (s.get('grade') == 'A', s.get('grade') == 'B',
                                                  not s.get('studyId', '').startswith('arxiv:'),
                                                  s.get('date') or ''), reverse=True)
        proof = sources[0] if direct_hits and sources[0].get('studyId') and sources[0].get('question') else None
        if proof:
            proof_keys = {s['studyId'] for s in sources if s.get('studyId')}
            ranked = [w for w in ranked if w.get('visitStudy') in proof_keys]
            ranked.sort(key=lambda work: work.get('visitStudy') != proof['studyId'])
            lead = ranked[0]
            relevant_sources = {key for source in lead['sources'] for key in ic_topic_scope.source_keys(source['url'])}
        elif group != 'other':
            primary_keys = ic_topic_scope.source_keys(sources[0]['url'])
            ranked.sort(key=lambda w: not any(primary_keys & ic_topic_scope.source_keys(s['url']) for s in w['sources']))
            lead = ranked[0]
        author_matches = {key: person for w in ranked
                          for key, person in author_leads.get((identity, w['sources'][0]['url']), {}).items()}
        issues = [item for item in questions.get(row['id'], ())
                  if (item['indicator'] in author_matches if item.get('authorContact')
                      else ic_topic_scope.source_keys(item['workUrl']) & relevant_sources)]
        if author_matches:
            person = next(iter(author_matches.values()))
            reason = f"「{person['source']['title']}」的署名作者，可通过{person['unit']['name']}核实本人分工和实验材料。"
        if not direct_hits:
            focus_label = comparison['task']['title'] if task_leads and comparison else filters.get('keyword', '')
            if focus_label:
                issues.append({'text': f"就「{focus_label}」，这项工作有哪些可对照的环节？如有，能否提供具体测试条件和记录？",
                               'origin': '专题关联待核实', 'url': lead['sources'][0]['url'], 'grade': lead['grade']})
        proposed_works = [w for w in proposed_works
                          if ic_topic_scope.source_keys(w['source']['url']) & relevant_sources]
        suggestion = proposed_works[0] if proposed_works else None
        if proposed_works:
            proposed = proposed_works[0]
            issues.append({'text': proposed['check'], 'origin': '任务分工待核实',
                           'url': proposed['source']['url'], 'grade': proposed['source']['grade']})
        if proof:
            issues.append({'text': proof['question'], 'origin': 'AI 合作论文' if group == 'priority' else '联合预印本',
                           'url': proof['url'], 'grade': proof['grade']})
        if not proof and not selected and (follow_up := ic_visits.follow_up_for(
                issue_topics, topic_map, [lead], {key for source in lead['sources']
                                                 for key in ic_topic_scope.source_keys(source['url'])})):
            issues.append(follow_up)
        if condition := ic_visits.question_for_conditions(lead):
            issues.append(condition)
        if proof and len(issues) < 2:
            prompt = ('双方分别负责哪一部分？哪些代码、数据或测试条件可以用来做一次联合复测？'
                      if group == 'priority' else '是否已有正式发表版本或共同项目记录，可用于核对双方分工和完成进度？')
            issues.append({'text': prompt, 'origin': '合作分工', 'url': proof.get('bylineUrl') or proof['url'],
                           'grade': proof['grade']})
        if not proof and latest and len(issues) < 3:
            prompt = ('有哪些已公开的阶段成果？可否提供项目验收或进度记录？' if latest.get('grant')
                      else '目前验证到了哪一步？哪些原始记录可以共享？' if latest['grade'] in ('A', 'B')
                      else '中提到的工作与贵方有何关联？能否核实参与情况？')
            issues.append({'text': f"「{latest['title']}」{prompt}",
                           'origin': '对象最新进展', 'url': latest['sources'][0]['url'], 'grade': latest['grade']})
        issues = ic_visits.agenda(issues)
        if len(issues) < 2 and latest and lead and latest is not lead:
            issues.append({'text': f"「{lead['title']}」中有哪些条件或方法可用于联合验证？",
                           'origin': '代表成果', 'url': lead['sources'][0]['url'], 'grade': lead['grade']})
        if len(issues) < 2:
            issues.append({'text': ic_visits.question_for_work(lead),
                           'origin': '代表成果' if lead['grade'] in ('A','B') else '待核实线索',
                           'url': lead['sources'][0]['url'], 'grade': lead['grade']})
        issues = ic_visits.agenda([*issues, {'text': '能否提供该项工作的负责单位、分工清单和可共享的验证材料？',
                                              'origin': '分工待核实', 'url': lead['sources'][0]['url'],
                                              'grade': lead['grade']}], limit=max(2, len(issues)))
        members = {p['id']: p for p in team_people.get(identity, ())}
        members.update({key: catalog[key] for key in row.get('verifiedMembers', ())
                        if key in catalog and catalog[key]['kind'] == 'person'})
        people = [{'id': p['id'], 'name': p['name']} for p in members.values()
                  if not material_id or p['id'] in material_subjects]
        author_keys = {k for w in (ranked[:1] if proof else ranked[:2]) if not w.get('grant') for s in w['sources']
                       for k in ic_topic_scope.source_keys(s['url'])}
        publication_authors = ic_visits.authors_for(author_keys, publication_people.get(identity, ()),
                                                   evidence, material_id, material_subjects)
        matched, limited = set(), set()
        for source_key_id in relevant_sources:
            for key, direct in indicator_links.get(identity, {}).get(source_key_id, {}).items():
                (matched if direct else limited).add(key)
        limited.update(link['indicator'] for w in proposed_works for link in w['links'])
        limited.update(author_matches)
        # Related methods can be useful without matching any of the task's configured indicators.
        matched_indicators = [label for key, label in current_indicators.items() if key in matched and (not selected or selected == key)]
        limited_indicators = [label for key, label in current_indicators.items() if key in limited - matched and (not selected or selected == key)]
        def study_links(work):
            if not work.get('visitStudy') or not current_indicators:
                return {}
            ids, partial = set(), set()
            for source in work['sources']:
                for canonical in ic_topic_scope.source_keys(source['url']):
                    for key, direct in indicator_links.get(identity, {}).get(canonical, {}).items():
                        (ids if direct else partial).add(key)
            return {'matchedIndicators': [v for k, v in current_indicators.items() if k in ids],
                    'limitedIndicators': [v for k, v in current_indicators.items() if k in partial - ids]}

        match_detail = [{'title': work['title'], 'reason': work['reason'], 'role': work.get('role', ''),
                         **study_links(work),
                         'stage': work.get('stage', ''), 'grade': work['grade'],
                         **({'studyId': work['visitStudy']} if work.get('visitStudy') else {}),
                         'formalTopics': topic_ids_for(work), 'materialId': work.get('materialId'),
                         'sources': work['sources'], 'benchmarks': work.get('benchmarks', [])}
                        for work in (ranked if proof else ranked[:2])]
        if task_scope:
            from src import work_attribution
            for detail in match_detail:
                work_attribution.attach(evidence, detail, identity, detail['sources'][0]['url'])
        buckets[group].append({'id': row['id'], 'name': row['name'], 'unit': row.get('affiliation') or
                               catalog.get(row.get('parentId'), {}).get('name', ''),
                               'publicationUnit': catalog.get(row.get('publicationInstitutionId'), {}).get('name', ''),
                               'scope': row['collaborationScope'], 'matchedIndicators': matched_indicators,
                               'limitedIndicators': limited_indicators,
                               'indicatorSources': [
                                   {'indicator': decision['id'], 'workUrl': offer['workUrl'],
                                    'evidenceUrl': offer['source']['url'], 'limited': offer['limited']}
                                   for decision in (comparison or {}).get('decisions', ())
                                   if not selected or decision['id'] == selected
                                   for offer in [*decision['offers'], *decision.get('contacts', ())]
                                   if offer['id'] == identity and
                                   (decision['id'] in author_matches if offer.get('unit')
                                    else ic_topic_scope.source_keys(offer['workUrl']) & relevant_sources)
                               ],
                               'matchedWorks': match_detail, 'city': row['city'], 'unitType': unit_type, 'people': people,
                               'regions': sorted(cities), 'organizationIds': [parent['id'] for parent in related],
                               'publicationPeople': publication_authors,
                               'group': group, 'topicOnly': not direct_hits,
                               'reason': reason, 'sources': sources, 'issues': issues,
                               'taskTitle': comparison['task']['title'] if comparison else '',
                               'taskFit': ('建议核实分工　' + '、'.join(dict.fromkeys(w['role'] for w in proposed_works)) if suggestion
                                           else tiers.get(row['id'], {}).get('tierReason', '')),
                               'latest': latest['date'] if latest else '', 'contact': contacts.get(row['id'], contact_status(None, as_of))})
    for tier, bucket in buckets.items():
        bucket.sort(key=lambda item: (item['name'], item['id']))
        bucket.sort(key=lambda item: (not item['topicOnly'], ic_visits.visit_order(item, tier),
                                      bool(item['matchedIndicators']), bool(item['limitedIndicators'])), reverse=True)
    context = None
    if any(buckets.values()):
        relax.clear()
    elif focus and not offers:
        context = {'reason': '对照表中尚无队伍能为这项指标提供可引用的公开依据。可取消指标限制，查看同一任务的其他线索。',
                   'task': task_scope['id'], 'indicator': selected}
    elif direction in emerging:
        context = ic_visits.empty_topic(topic_map[direction], formal, indexed, supplemental,
                                        relationships, eligible, domestic)
    extra = {}
    if include_visit_plan and comparison:
        from src import visit_records
        extra['visitPlan'] = visit_records.for_survey(task_scope, comparison, buckets, selected, path)
    return {**extra, 'options': options, 'groups': buckets, 'relax': sorted(relax), 'relaxCounts': dict(relax),
            'emptyContext': context,
            'withSuggestions': bool(task_scope and include_suggestions),
            'taskAnalysis': {'references': len(review['matches'])} if review is not None else None,
            'recommendations': recommendations}


def topic_progress(record, path=None, *, focus=''):
    rows = works(path=path, topics=[record])
    if focus and re.fullmatch(r'evidence-[0-9a-f]{24}', focus):
        # Only append the requested card evidence. This keeps unrelated
        # research out of the regular topic timeline and topic notifications.
        for identity, card in evidence_index(path)[1].items():
            for work in card['results']:
                if work['grade'] not in ('A', 'B') or record['id'] not in work.get('formalTopics', ()):
                    continue
                source = next((s for s in work['sources'] if s.get('grade', work['grade']) in ('A', 'B')
                               and ic_visits.usable_url(s.get('url'))), None)
                if not source or _public_anchor(identity, record['id'], source['url']) != focus:
                    continue
                if not any(event['id'] == focus for event in record['events']):
                    record['events'].append({
                        'id': focus, 'title': work['title'], 'date': work['date'],
                        'stage': work.get('stage') or '阶段待核实', 'summary': work['reason'],
                        'boundary': work.get('boundary') or '仅供核对该项公开成果，不据此判定任务达标。',
                        'subjects': [identity], 'stage_changes': [], 'comparison_only': True,
                        'sources': [{'id': focus, 'title': source['title'], 'source': '能力卡公开成果',
                                     'url': source['url'], 'content_type': 'paper'}],
                    })
                break
            else:
                continue
            break
    for row in rows:
        if row['topic'] != record['id'] or row['grade'] not in ('A', 'B') or row.get('progress'):
            continue
        record['events'].append({
            'id': 'comparison-' + row['id'], 'title': row['title'], 'date': row['date'], 'stage': row.get('stage') or '阶段待核实',
            'summary': row['reason'], 'boundary': row.get('boundary', ''), 'stage_changes': [],
            'subjects': [row['subjectId']],
            'sources': [{'id': row['id'], 'title': row['sourceLabel'], 'source': '研判成果依据',
                         'url': row['url'], 'content_type': 'paper'}], 'comparison_only': True,
        })
    return record
