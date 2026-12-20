"""Evidence and private records for IC task comparison and visit preparation."""
from calendar import monthrange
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
EVIDENCE_META = {
    # Evaluations describe the disclosed object and its scope, without assigning a team score.
    'theoremv': (3, 'parallel', ('对照规范验证 RTL 功能', '覆盖论文所列指令和模块', '可为待测核规范对齐提供参考')),
    'codev-r1': (3, 'parallel', ('自动构建功能回归测试台', '覆盖论文所列 Verilog 基准', '可为回归测试设计提供参考')),
    'ibex-agile': (2, 'alternative', ('验证指令执行与异常响应', '限于论文所列 Ibex 仿真场景', '可补充核级回归环境')),
    'tokenstack': (2, 'parallel', ('评估堆内数据管理与 KV 缓存分层', '限于周期级模拟及论文工作负载', '可协助架构与运行时评估')),
    'hpim': (2, 'alternative', ('评估存内算子划分与带宽配置', '限于模拟配置与论文模型', '可协助算子映射和存储设计评估')),
    'tri-stack': (2, 'complementary', ('评估跨层数据通路与注意力调度', '限于综合与仿真设置', '可协助堆叠接口设计评估')),
}
SCHEMA = '''
CREATE TABLE IF NOT EXISTS judgment_scopes (task_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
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


WORK_ROUTES = {
    'theoremv': 'Lean 与 Sail 规范的形式等价验证', 'codev-r1': '大模型辅助 Verilog 生成与测试台构建',
    'ibex-agile': 'Cocotb 与 Verilator 的核级仿真', 'tokenstack': 'HBM-PIM 与 KV 缓存分层',
    'hpim': 'SRAM-PIM 和 HBM-PIM 异构加速', 'tri-stack': '三层堆叠近存计算与混合键合',
}

# These rows reuse the manually reviewed A03 cards. The support list refers to
# pilot task criteria only when the cited result actually demonstrates them.
REVIEWED_RESULTS = (
    ('ustc', 'paper', 'rtl', 3, 'parallel', 'Lean 与 Sail 规范的形式等价证明', ('riscv', 'formal'),
     ('验证处理器设计与参考规范的等价性', '覆盖论文样例中的 RISC-V 核和算术模块', '可协助规范对齐和证明环境搭建'),
     '核级证明以论文所列实现和指令范围为准。'),
    ('xiangshan', 'report', 'rtl', 3, 'alternative', 'DiffTest 与 NEMU 的逐指令状态比较', ('riscv', 'testbench'),
     ('定位处理器执行结果偏差', '覆盖香山与其参考模型的验证流程', '可为核级回归和状态对齐提供参考'),
     '开源工程记录支持回归能力，端到端形式证明待核实。'),
    ('hkustgz-lyu', 'code', 'rtl', 3, 'alternative', '基于代码分析的处理器模糊测试', ('testbench',),
     ('提高处理器模糊测试的针对性', '覆盖成果中公开的处理器与测试环境', '可补充回归覆盖和异常触发用例'),
     '开源论文配套工具的支持范围以仓库所列条件为准。'),
    ('ime-cas', 'paper', 'chiplet', 3, 'complementary', '低应力硅通孔结构与工艺样件', (),
     ('处理硅通孔工艺应力与高密度互连问题', '证据覆盖公开 TSV 样件与实验条件', '可协助堆叠互连的工艺筛选'),
     '公开实验对应 TSV 样件，整栈样片的带宽和系统能效待核实。'),
    ('yongjiang-wan', 'demo', 'chiplet', 4, 'complementary', '超精密 TSV 与晶圆减薄', (),
     ('验证薄晶圆上的微小孔径工艺', '证据覆盖公开披露的 TSV 工艺原型', '可协助堆叠工艺的样件验证'),
     '本条阶段及指标限于工艺样件，整栈 HBM 样片指标待核实。'),
    ('sjtu', 'paper', 'hbm', 3, 'complementary', 'GDDR 与 HBM 加速器间的推理调度', ('llm',),
     ('评估异构显存设备间的推理分工', '覆盖论文所列 GDDR 与 HBM GPU 系统', '可补充系统运行时和测试设计'),
     '研究基于现有加速器，任务目标中的自研 HBM 近存架构样片待核实。'),
)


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
    if planning:
        task['planning'] = planning
    scope = {'title': body['title'], 'goal': body['goal'], 'owners': body['owners'],
             'topic': body['topic'], 'indicators': [row['id'] for row in criteria]}
    with connect(path) as db:
        prepare(db)
        with db:
            if planning:
                db.execute('BEGIN IMMEDIATE')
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
                db.execute('DELETE FROM judgment_task_reviews WHERE task_id=?', (task_id,))
                db.execute('DELETE FROM judgment_team_reports WHERE task_id=?', (task_id,))
                db.execute('DELETE FROM judgment_works WHERE task_id=?', (task_id,))
                db.execute('DELETE FROM judgment_stage_checks WHERE task_id=?', (task_id,))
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


def works(data=None, path=None, topics=(), catalog=None):
    data = task_matching.load_pilot() if data is None else data
    progress = {}
    for topic in topics:
        for event in topic['events']:
            for source in event['sources']:
                if source.get('url'):
                    progress.setdefault((topic['id'], source_key(source['url'])), event['id'])
    results = []
    for row in data['evidence']:
        level, relation, dimensions = EVIDENCE_META[row['id']]
        attributed = task_matching.collaboration_work(row, data)
        results.append({**attributed, 'level': level, 'grade': 'B', 'relation': relation,
                        'evaluation': dict(zip(RUBRIC, dimensions)), 'route': WORK_ROUTES[row['id']], 'date': str(row['year']),
                        'reviewedOn': data['reviewedOn'], 'values': {},
                        'progress': progress.get((row['topic'], source_key(row['url'])))})
    if catalog is None:
        catalog = {row['id']: row for row in research_subjects.catalog(path)}
    for key, source_id, topic, level, relation, route, supports, dimensions, boundary in REVIEWED_RESULTS:
        identity = 'review-rtl-hbm-' + key
        subject = catalog.get(identity)
        if not subject:
            continue
        source = subject.get('sources', {}).get(source_id)
        work = next((row for row in subject['results'] if source_id in row['sources']), None)
        if not source or not work:
            continue
        attributed = task_matching.collaboration_work({**work, 'id': key + '-' + source_id, 'subjectId': identity}, data)
        results.append({**attributed, 'topic': topic, 'venue': VENUE_EVIDENCE.get(key + '-' + source_id, ''),
                        'level': level, 'grade': 'B', 'relation': relation, 'route': route, 'reason': dimensions[0],
                        'evaluation': dict(zip(RUBRIC, dimensions)), 'boundary': boundary, 'date': work.get('date') or str(work['year']),
                        'url': source['url'], 'sourceLabel': source['title'], 'measurements': [], 'supports': supports,
                        'reviewedOn': subject.get('reviewedOn') or data['reviewedOn'], 'values': {},
                        'progress': progress.get((topic, source_key(source['url'])))})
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
    return {'title': row['title'], 'url': row['url'], 'grade': row['grade'], 'date': row['date']}


def _local_comparison_evidence(scope, catalog, rows, indexed_cards):
    known = {}
    for row in rows:
        if row['grade'] in ('A', 'B'):
            known.setdefault(row['subjectId'], set()).update(ic_topic_scope.source_keys(row['url']))
    for identity, card in indexed_cards.items():
        subject = catalog.get(identity)
        if not subject or subject['collaborationScope'] == 'parent':
            continue
        subject_sources = known.setdefault(identity, set())
        for work in card['results']:
            if subject['collaborationScope'] == 'person' and not work.get('verifiedByline'):
                continue
            topic = next((key for key in work.get('formalTopics', ()) if key in scope), None)
            sources = work['sources']
            if not topic or work['grade'] not in ('A', 'B') or not sources:
                continue
            keys = {key for source in sources for key in ic_topic_scope.source_keys(source['url'])}
            if keys & subject_sources:
                continue
            subject_sources.update(keys)
            source = sources[0]
            yield {**work, 'id': f"public-{identity}-{source['url']}", 'subjectId': identity,
                   'topic': topic, 'url': source['url'], 'sourceLabel': source['title'],
                   'level': 0, 'relation': '', 'progress': None, 'reviewedOn': subject.get('reviewedOn', ''),
                   'values': {}, 'measurements': [], 'supports': [], 'evidenceOnly': True}


def _comparison_keys(work):
    keys = ic_topic_scope.source_keys(work['url'])
    if work.get('experiment'):
        for source in work.get('sources', ()):
            keys = keys | ic_topic_scope.source_keys(source['url'])
    return keys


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
    criteria = task['criteria'] + task['metrics']
    defaults = {'hbm': ['hbm-pim', 'llm', 'silicon', 'bandwidth', 'efficiency']}
    selected = (config or {}).get('indicators', defaults.get(task['id'], [row['id'] for row in criteria]))
    return [row for row in criteria if row['id'] in selected]


def compare(task, include_related, *, path=None, topics=None):
    data = task_matching.load_pilot()
    catalog = {row['id']: row for row in research_subjects.catalog(path)}
    domestic = domestic_subject_ids(catalog)
    config = task_config(task['id'], path)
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
    rows = []
    for row in works(data, path, topics, catalog):
        subject = catalog.get(row['subjectId'])
        direct = _standalone(row.get('topic'), task.get('planning')) and row.get('taskId') == task['id']
        if (not subject or (subject['id'] not in domestic and subject['id'] not in owners)
                or not (direct or scope.intersection(ic_topic_scope.work_topics(row))) or
                (subject['collaborationScope'] == 'parent' and subject['id'] not in owners)):
            continue
        same_task = row.get('taskId') == task['id']
        if not local_task and row.get('taskId', task['id']) != task['id']:
            continue
        if local_task and not same_task:
            if row['grade'] == 'internal':
                continue
            row = {**row, 'values': {}, 'measurements': [], 'supports': []}
        rows.append(row)
    if local_task:
        material_graph, indexed_cards = evidence_index(path)
        rows.extend(row for row in _local_comparison_evidence(scope, catalog, rows, indexed_cards)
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
        if local_task:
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
            public = [row for row in public if row.get('taskId') == task['id'] or
                      bool(keys.intersection(_comparison_keys(row)))]
        public.sort(key=lambda row: (row['level'], row['date'], row['id']), reverse=True)
        related_to_owners = {
            (partner['topic'], source_key(source['url']))
            for partner in partners.get(identity, []) if partner['id'] in owners and partner['id'] != identity
            for source in partner['sources']
        }
        public = [{**row, 'relation': 'partner'} if (row['topic'], source_key(row['url'])) in related_to_owners else row
                  for row in public]
        internal = sorted((row for row in groups.get(identity, []) if row['grade'] == 'internal'),
                          key=lambda row: (row['level'], row['date']), reverse=True) if identity in owners else []
        matrix = {}
        for indicator in indicators:
            key = indicator['id']
            cells = []
            for row in [*public, *internal]:
                measurements = [m for m in row['measurements'] if m['metricId'] == key]
                if key in row['values']:
                    cell = row['values'][key]
                    label, verdict = cell['value'], cell['status']
                    cells.append({'value': label, 'status': verdict, 'evidence': public_source(row)})
                for measurement in measurements:
                    result = task_matching.compare_measurement(indicator, measurement)
                    cells.append({'value': result['detail'], 'status': result['status'], 'evidence': public_source(row)})
                if not measurements and key not in row['values'] and key in row['supports'] and 'unit' not in indicator:
                    cells.append({'value': row['reason'], 'status': '有成果依据', 'evidence': public_source(row)})
                if task['id'] == 'hbm' and not measurements and key not in row['values']:
                    for benchmark in row.get('benchmarks', []):
                        if reference := benchmark.get('hbmTaskReferences', {}).get(key):
                            cells.append({'value': reference,
                                          'status': '相关板级实测' if key == 'silicon' else '不可直接比较',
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
                matrix[match['indicator']].append({'value': detail, 'quote': match['quote'],
                                                   'status': '不可直接比较' if conflict and match.get('fit') == 'result' else status,
                                                   'evidence': {**match['source'], 'grade': evidence['grade']}})
        attribution = {key: work for work in public for key in _comparison_keys(work)}
        for cells in matrix.values():
            for cell in cells:
                if cell['evidence']['grade'] not in ('A', 'B'):
                    continue
                work = next((attribution[k] for k in sorted(ic_topic_scope.source_keys(cell['evidence']['url']))
                             if k in attribution), None)
                if work:
                    cell.update(relation=work['relation'], help=work.get('evaluation', {}).get('enablement', ''))
        ic_decisions.add_methods(task['id'], identity, matrix, public)
        tier, explanation = _task_tier(task, public, related_matches, set(matrix)) if review is not None else (None, '')
        level = max((row['level'] for row in [*public, *internal]), default=0)
        public_level = max((row['level'] for row in public), default=0)
        return {
            'tier': tier, 'tierReason': explanation,
            'id': identity, 'name': subject['name'], 'unit': subject.get('affiliation') or
            catalog.get(subject.get('parentId') or subject.get('publicationInstitutionId'), {}).get('name') or '',
            'scope': subject['collaborationScope'],
            'level': level, 'publicLevel': public_level,
            'internalLevel': max((row['level'] for row in internal), default=0),
            'stageEvidence': [public_source(row) for row in [*public, *internal] if row['level'] == level and level],
            'publicStageEvidence': [public_source(row) for row in public if row['level'] == public_level and public_level],
            'works': [*public[:3], *internal[:3]], 'matrix': matrix,
        }

    candidates = [candidate(key) for key, evidence in groups.items() if key not in owners
                  and any(row['grade'] in ('A', 'B') for row in evidence)]
    if review is not None:
        candidates = [entry for entry in candidates if entry['works']]
    elif local_task and judgment_task_analysis._platforms(task) and any(indicator_retrieval.metric(i['label'])[0] for i in indicators):
        candidates = [entry for entry in candidates if any(entry['matrix'].values())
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
    candidates.sort(key=lambda row: (-row['level'], row['name'], row['id']))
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
        for row in rows:
            experiment = row.get('experiment')
            if row['grade'] not in ('A', 'B') or not (row.get('excerpt') or experiment):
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
    decisions = ic_decisions.outline(assigned, candidates, indicators)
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
            'indicators': indicators, 'owners': assigned, 'decisions': decisions,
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
    '存内计算': ('in-memory comput', 'computing-in-memory', 'processing-in-memory', 'pim', 'cim'),
    '近存计算': ('near-memory', 'processing-in-memory', 'pim'),
    '先进封装': ('advanced packaging', 'chiplet', 'hybrid bonding', '先进封装', '混合键合'),
    '大模型推理': ('llm inference', 'llm-inference', 'llm decoding', 'llm serving',
                 'large language model inference', '大模型解码', '大语言模型推理', '大模型推理'),
    '大模型': ('llm', 'large language model', '大语言模型'),
    '形式验证': ('formal verif', 'theorem prov', 'equivalence checking', '形式证明'),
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
    synonyms = CAPABILITY_TERMS.get(query)
    if synonyms:
        return any(term in text for term in (query, *synonyms))
    return all(word in text for word in query.split())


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
        if row.get('province') in DOMESTIC_REGIONS or row.get('city') in REGIONS:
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
        for method in ic_decisions.METHODS:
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
    links.extend((row['subjectId'], row['partnerId'], row['cooperation'], row, True) for row in rows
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
        if ai and ic_visits.INTENT.search(work['title']):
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
        for material_id, identities in subjects.items():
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
    with ic_topic_scope.classification_batch():
        graph = graph_builder(cards=research_subjects.catalog(subject_path))
        return graph, cards(subject_path, link_materials=True, material_graph=graph)


def evidence_index(path=None):
    """Read-only graph and cards. Rebuild on either database, WAL or resource change."""
    from pathlib import Path
    from src import discovery

    subjects = Path(path or research_subjects.database_path()).resolve()
    materials = discovery._path().resolve()
    resources = (ic_topic_scope.RESOURCE, ic_topic_scope.REVIEW_RESOURCE, ic_topic_scope.SUBJECT_EVIDENCE,
                 research_subjects.SEED, HBM_BENCHMARKS, CAMPUS_REVIEW, ic_collaborations.RESOURCE,
                 ic_collaborations.BYLINES)
    signature = (ic_topic_scope._signature(subjects), ic_topic_scope._signature(materials),
                 *(p.stat().st_mtime_ns for p in resources))
    # Page and global search can both request a cold index on the first visit.
    with _index_lock:
        return _evidence_index(subjects, materials, signature, ic_topic_scope.material_subject_index)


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
    cities = {place for member in [row, *related] for place in
              (member['city'], member.get('province') or REGIONS.get(member['city'])) if place}
    unit_type = next((kind for member in [row, *related] if
                      (kind := member.get('unitType') or UNIT_TYPES.get(member['id']))), '')
    if unit_type == 'enterprise':
        unit_type = 'company'
    checks = {
        'regions': not filters.get('regions') or bool(cities.intersection(filters['regions'])),
        'types': not filters.get('types') or unit_type in filters['types'],
        'scopes': not filters.get('scopes') or row['collaborationScope'] in filters['scopes'],
        'organization': not filters.get('organization') or any(member['id'] == filters['organization'] for member in related),
        'subject': not filters.get('subject') or row['id'] == filters['subject'],
    }
    return cities, unit_type, related, [key for key, passed in checks.items() if not passed]


def survey(filters, path=None, topics=None, as_of=None, *, options_only=False):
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
    emerging = {key: topic['name'] for key, topic in topic_map.items() if topic['status'] == 'active' and key not in formal}
    options = {'coverage': coverage, 'topics': [{'id': key, 'name': name, 'emerging': key in emerging}
                          for key, name in (formal | emerging).items()],
               'tasks': [{'id': task['id'], 'title': configs[task['id']].get('title') or task['title'],
                          'indicators': [{'id': item['id'], 'label': item['label']}
                                         for item in _task_indicators(task, configs[task['id']])]}
                         for task in task_records],
               'organization': catalog.get(filters.get('organization'), {}).get('name', ''),
               'material': '',
               'regions': sorted({region for row in catalog.values() if row['id'] in domestic
                                  for city in [row['city']]
                                  for region in (city, row.get('province') or REGIONS.get(city)) if region})}
    if options_only and material_id:
        (indexed, supplemental, _), _ = evidence_index(path)
        options['material'] = (indexed.get(material_id) or supplemental.get(material_id) or {}).get('title', '')
    if options_only or not any(filters.values()):
        return {'options': options, 'groups': {}, 'relax': [], 'recommendations': []}
    # The public snapshot still needs rule-based results. The local form
    # only needs labels and choices, never a second list of subjects.
    task_scope = next((task for task in task_records if task['id'] == filters.get('task')), None)
    event_links = ic_visits.topic_sources(topics, formal)
    publication_people, parent_names = {}, {}
    for person in catalog.values():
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
    task_indicators = {row['id']: row['label'] for row in (task_scope['criteria'] + task_scope['metrics'])} if task_scope else {}
    options['indicators'] = (comparison or {}).get('indicators', [])
    if comparison:
        options['taskGoal'] = comparison['task']['question']
    current_indicators = {item['id']: item['label'] for item in options['indicators']}
    selected = filters.get('indicator', '')
    focus = next((item for item in (comparison or {}).get('decisions', []) if item['id'] == selected), None)
    if selected and not focus:
        return {'options': options, 'groups': {}, 'relax': ['indicator'], 'recommendations': []}
    offers = {offer['id']: offer for offer in focus['offers']} if focus else {}
    suggestions = {}
    if task_scope:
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
    relax = set()
    for row in catalog.values():
        if row['id'] not in eligible:
            continue
        topic_ids = set(row['topics'])
        review_matches = reviewed_subjects.get(row['id'], [])
        local_review = review is not None
        suggestion = suggestions.get(row['id'])
        suggestion_keys = ic_topic_scope.source_keys(suggestion['source']['url']) if suggestion else set()
        if local_review and row['id'] not in tiers and not suggestion:
            continue
        review_keys = {key for match in review_matches for key in ic_topic_scope.source_keys(match['source']['url'])}
        material = evidence[row['id']]
        work_rows = ic_collaborations.visit_works(material)
        direction = filters.get('direction', '')
        chosen_topics = (TRACKS[direction] if direction in TRACKS else {direction}) if direction else recommended or topic_ids
        cities, unit_type, related, failed = visit_location(row, catalog, parent_names, filters)

        def topic_ids_for(work):
            # A general news roundup must not transfer every direction to all cited papers.
            linked = list(work.get('formalTopics', ()))
            for link in work.get('materialLinks', ()):
                if link['kind'] == 'paper' or link['title'] == work['title']:
                    linked.extend(sorted(event_links.get(link['id'], ())))
            return list(dict.fromkeys(linked))

        def work_matches(work, omit=''):
            work_topics = {work['topic']} if work.get('topic') else set(work.get('topics', []))
            if not work_topics and len(topic_ids) == 1 and not row.get('recordBasis'):
                work_topics = topic_ids
            linked = topic_ids_for(work)
            terms = ' '.join([work['title'], work.get('route', ''), work.get('stage') or '', work['reason'],
                              work.get('visitTitle', ''), work.get('visitContext', ''),
                              *(formal.get(k) or emerging.get(k, '') for k in linked),
                              *(task_indicators[key] for key in work.get('supports', []) if key in task_indicators),
                              *work.get('evaluation', {}).values()]).casefold()
            supported = (set(work.get('supports', [])) | set(work.get('values', {})) |
                         {item['metricId'] for item in work.get('measurements', [])})
            complement = work.get('relation') == 'complementary' and work['grade'] in ('A', 'B')
            linked_topics = set(linked) if 'formalTopics' in work and direction in formal else set(linked) | work_topics
            task_match = (not task_scope or bool(linked_topics & task_topics) and
                          (task_scope['id'].startswith('local-') or bool(task_indicators.keys() & supported or complement)))
            if local_review:
                task_match = (work.get('taskId') == task_scope['id'] or
                              any(review_keys & ic_topic_scope.source_keys(source['url']) for source in work['sources']))
            proposed = bool(suggestion_keys) and work['grade'] in ('A', 'B') and any(
                suggestion_keys & ic_topic_scope.source_keys(source['url']) for source in work['sources'])
            if proposed:
                task_match = True
            elif selected and omit != 'indicator':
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
            direction_match = not (direction or recommended) or bool(chosen_topics & direction_topics)
            # An affiliation alone says nothing about the subject of this work.
            direct = matches_term(keyword, terms)
            if not direction and (keyword or capability):
                # An inferred topic may miss a direct hit (e.g. LLM inference on HBM).
                direction_match |= direct
            if direction in TRACKS and work.get('visitTrack'):
                direction_match = work['visitTrack'] == direction
            if work.get('visitStudy') and restrict_material:
                if (ic_collaborations.study_id(selected_material.get('url', '')) == work['visitStudy']
                        and not any(ic_collaborations.matches(selected_material['url'], source)
                                    for partner in material['partners'] for source in partner['sources']
                                    if source.get('studyId') == work['visitStudy'])):
                    return False
            return (work['sources'] and (omit == 'task' or task_match) and
                    material_match and
                    (omit == 'direction' or direction_match) and
                    (omit == 'keyword' or direct or
                     (not work.get('visitStudy') and bool(keyword_topics & chosen_topics & linked_topics))) and
                    (omit == 'capability' or matches_capability(capability, work, terms)))

        relevant = [work for work in work_rows if work_matches(work)]
        if failed or not relevant:
            if len(failed) == 1 and relevant:
                relax.update(failed)
            if not failed:
                relax.update(key for key in ('task', 'indicator', 'direction', 'keyword', 'capability', 'material') if filters.get(key)
                             and any(work_matches(work, key) for work in work_rows))
            continue
        relevant_topics = list(dict.fromkeys(topic for work in relevant for topic in topic_ids_for(work)))
        relevant_sources = {key for work in relevant for source in work['sources']
                            for key in ic_topic_scope.source_keys(source['url'])}
        latest = max(relevant, key=lambda item: item['date'], default=None)
        ranked = sorted(relevant, key=lambda item: (item['grade'] == 'A', item['grade'] == 'B', item['date']), reverse=True)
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
        proof = sources[0] if group == 'priority' and sources[0].get('studyId') else None
        if proof:
            proof_keys = {s['studyId'] for s in sources if s.get('studyId')}
            ranked = [w for w in ranked if w.get('visitStudy') in proof_keys]
            ranked.sort(key=lambda work: work.get('visitStudy') != proof['studyId'])
            lead = ranked[0]
            relevant_sources = {key for source in lead['sources'] for key in ic_topic_scope.source_keys(source['url'])}
        issues = [item for item in questions.get(row['id'], ())
                  if ic_topic_scope.source_keys(item['workUrl']) & relevant_sources][:1]
        if suggestion and not suggestion_keys.intersection(relevant_sources):
            suggestion = None
        if suggestion:
            issues.insert(0, {'text': suggestion['check'], 'origin': '任务分工待核实',
                              'url': suggestion['source']['url'], 'grade': suggestion['source']['grade']})
        if proof:
            issues.append({'text': proof['question'], 'origin': 'AI 合作论文',
                           'url': proof['url'], 'grade': proof['grade']})
        if not proof and not selected and (follow_up := ic_visits.follow_up_for(
                issue_topics, topic_map, [lead], {key for source in lead['sources']
                                                 for key in ic_topic_scope.source_keys(source['url'])})):
            issues.append(follow_up)
        if proof and len(issues) < 2:
            issues.append({'text': '双方分别负责哪一部分？哪些代码、数据或测试条件可以用来做一次联合复测？',
                           'origin': '合作分工', 'url': proof['bylineUrl'], 'grade': proof['grade']})
        if not proof and latest and len(issues) < 3:
            prompt = ('目前验证到了哪一步？哪些原始记录可以共享？' if latest['grade'] in ('A', 'B')
                      else '中提到的工作与贵方有何关联？能否核实参与情况？')
            issues.append({'text': f"「{latest['title']}」{prompt}",
                           'origin': '对象最新进展', 'url': latest['sources'][0]['url'], 'grade': latest['grade']})
        if len(issues) == 1 and latest and lead and latest is not lead:
            issues.append({'text': f"「{lead['title']}」中有哪些条件或方法可用于联合验证？",
                           'origin': '代表成果', 'url': lead['sources'][0]['url'], 'grade': lead['grade']})
        elif len(issues) == 1 and lead:
            issues.append({'text': ic_visits.question_for_work(lead),
                           'origin': '代表成果' if lead['grade'] in ('A','B') else '待核实线索',
                           'url': lead['sources'][0]['url'], 'grade': lead['grade']})
        people = [{'id': person['id'], 'name': person['name']} for person in catalog.values()
                  if person['kind'] == 'person' and person.get('parentId') == row['id'] and
                  (not material_id or person['id'] in material_subjects)]
        publication_authors = [
            {'id': person['id'], 'name': person['name']} for person in publication_people.get(row['id'], [])
            if (not direction or chosen_topics.intersection(person['topics'])) and
            (not material_id or person['id'] in material_subjects)
        ][:3]
        task_evidence = [work for work in ranked if not task_scope or
                         work.get('taskId', task_scope['id']) == task_scope['id']]
        matched = {key for work in task_evidence for key in [*work.get('supports', []), *work.get('values', {})]}
        limited = set()
        limited.update(match['indicator'] for match in review_matches)
        if suggestion:
            limited.update(link['indicator'] for link in suggestion['links'])
        if selected and row['id'] in offers:
            (limited if offers[row['id']]['limited'] else matched).add(selected)
        for metric in task_scope['metrics'] if task_scope else []:
            key = metric['id']
            for work in task_evidence:
                for item in work.get('measurements', []):
                    if item['metricId'] != key:
                        continue
                    result = task_matching.compare_measurement(metric, item)
                    if result['status'] == '不可直接比较':
                        limited.add(key)
                    else:
                        matched.add(key)
        # Related methods can be useful without matching any of the task's configured indicators.
        matched_indicators = [label for key, label in current_indicators.items() if key in matched and (not selected or selected == key)]
        limited_indicators = [label for key, label in current_indicators.items() if key in limited - matched and (not selected or selected == key)]
        match_detail = [{'title': work['title'], 'reason': work['reason'], 'role': work.get('role', ''),
                         **({'stage': work.get('stage', ''), 'grade': work['grade']} if proof else {}),
                         **({'studyId': work['visitStudy']} if work.get('visitStudy') else {}),
                         'formalTopics': topic_ids_for(work), 'materialId': work.get('materialId'),
                         'sources': work['sources'], 'benchmarks': work.get('benchmarks', [])}
                        for work in (ranked if proof else ranked[:2])]
        buckets[group].append({'id': row['id'], 'name': row['name'], 'unit': row.get('affiliation') or
                               catalog.get(row.get('parentId'), {}).get('name', ''),
                               'publicationUnit': catalog.get(row.get('publicationInstitutionId'), {}).get('name', ''),
                               'scope': row['collaborationScope'], 'matchedIndicators': matched_indicators,
                               'limitedIndicators': limited_indicators,
                               'matchedWorks': match_detail, 'city': row['city'], 'unitType': unit_type, 'people': people,
                               'regions': sorted(cities), 'organizationIds': [parent['id'] for parent in related],
                               'publicationPeople': publication_authors,
                               'reason': reason, 'sources': sources, 'issues': issues,
                               'taskTitle': comparison['task']['title'] if comparison else '',
                               'taskFit': ('建议核实分工　' + suggestion['role'] if suggestion
                                           else tiers.get(row['id'], {}).get('tierReason', '')),
                               'latest': latest['date'] if latest else '', 'contact': contacts.get(row['id'], contact_status(None, as_of))})
    for tier, bucket in buckets.items():
        bucket.sort(key=lambda item: (2 if item['matchedIndicators'] else 1 if item['limitedIndicators'] else 0,
                                      ic_visits.visit_order(item, tier)), reverse=True)
    return {'options': options, 'groups': buckets, 'relax': sorted(relax) if not any(buckets.values()) else [],
            'taskAnalysis': {'references': len(review['matches'])} if review is not None else None,
            'recommendations': recommendations}


def topic_progress(record, path=None):
    rows = works(path=path, topics=[record])
    for row in rows:
        if row['topic'] != record['id'] or row['grade'] not in ('A', 'B') or row['progress']:
            continue
        record['events'].append({
            'id': 'comparison-' + row['id'], 'title': row['title'], 'date': row['date'], 'stage': row['stage'],
            'summary': row['reason'], 'boundary': row['boundary'], 'stage_changes': [],
            'subjects': [row['subjectId']],
            'sources': [{'id': row['id'], 'title': row['sourceLabel'], 'source': '研判成果依据',
                         'url': row['url'], 'content_type': 'paper'}], 'comparison_only': True,
        })
    return record
