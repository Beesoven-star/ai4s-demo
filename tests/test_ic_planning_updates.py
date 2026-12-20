"""Task- and batch-driven planning, with synthetic public passages and no network."""
import asyncio
import json
import sqlite3

import pytest

from src import analysis_connection as service, ic_judgment, ic_planning_analysis as briefs
from src import ic_planning_updates as updates, ic_problem_discovery as discovery, ic_problem_routing as routing
from src.web import ic_judgment as api

FIRST = 'A controlled measurement protocol records every verification result.'
SECOND = 'A separate reference implementation enables direct comparison of results.'


def bundle(lane, key):
    sources = [{'kind': kind, 'title': text[:20], 'excerpt': text, 'id': key + str(i),
                'source': 'Lab', 'date': '2026-12-17', 'url': 'https://example.test/' + key + str(i)}
               for i, (kind, text) in enumerate([('news', FIRST), ('paper', SECOND)])]
    profile = {'tasks': [], 'documents': []}
    if lane == 'task':
        profile['tasks'].append({'id': 'owner-task', 'title': 'PRIVATE_TITLE', 'assigned': True,
                                 'owners': ['PRIVATE_TEAM'], 'matches': ['verification'],
                                 'focus': 'RTL 功能验证', 'focusId': 'regression', 'scopeVersion': 'v1',
                                 'indicators': [{'id': 'regression', 'label': 'PRIVATE_GOAL',
                                                 'publicLabel': '', 'status': '待测试', 'example': ''}]})
    if lane == 'research':
        profile['documents'].append({'name': 'PRIVATE_FILE', 'kind': '以往研究方向',
                                     'line': 'PRIVATE_LINE', 'terms': ['comparison']})
    return {'id': key, 'topic': 'test-' + key, 'terms': ['verification'], 'sources': sources, 'lane': lane,
            'profile': profile, 'trackers': [], 'current': 1, 'previous': 0}


def answer(marker):
    return json.dumps({'rows': [{
        'group': 'A', 'status': 'test', 'question': marker + '能否减少回归错误？', 'why': '公开报告提供了对照。',
        'value': '验证同类问题能否复现。', 'fit': '先确认条件。', 'hypothesis': '将错误隔离。',
        'baseline': '原验证方案', 'steps': ['选用公开样例', '逐项回放', '记录结果'],
        'criteria': ['可重复观察', '没有新增错误', '耗时下降'], 'stop': '无收益时停止', 'caveat': '条件有差异。',
        'citations': [{'ref': 'A1', 'passage': '1', 'quote': 'controlled measurement', 'supports': '有测试流程'},
                      {'ref': 'A2', 'passage': '1', 'quote': 'separate reference', 'supports': '有参照方法'}],
    }]}, ensure_ascii=False)


@pytest.fixture
def site(tmp_path, monkeypatch):
    materials = tmp_path / 'news.sqlite'
    monkeypatch.setenv('DNEWS_RESEARCH_DOMAIN', 'ic')
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(materials))
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(tmp_path / 'subjects.sqlite'))
    monkeypatch.setenv('DNEWS_WORK_DIR', str(tmp_path / 'docs'))
    monkeypatch.setenv('DNEWS_PLANNING_AUTO', '1')
    monkeypatch.setattr(updates, 'DEBOUNCE', 0)
    monkeypatch.setattr(service, 'status', lambda: {'key_configured': True, 'model': 'mock', 'base_url': 'https://mock.test'})
    with sqlite3.connect(materials) as db:
        db.execute('CREATE TABLE discovery_collection_jobs (id TEXT,started_at INTEGER,status TEXT,payload TEXT)')
    with ic_judgment.connect(None) as db:
        ic_judgment.prepare(db)
    monkeypatch.setattr(briefs.ic_topic_scope, 'indexed_materials', lambda: {})
    data = {'metrics': {'current': {'from': '2026-11-21', 'to': '2026-12-20', 'events': 2},
                        'previous': {}, 'tasks': 1}, 'tasks': [], 'reviews': {},
            'bundles': [bundle(lane, str(k)) for k, lane in enumerate(routing.LANES)]}
    calls = []

    async def complete(prompt, **kw):
        assert 'PRIVATE_' not in prompt
        lanes = [l for l in ('在研任务攻关', '科研基础延伸', '前沿方向探索') if l in prompt]
        assert len(lanes) == 1
        assert ('待测试' in prompt) == (lanes[0] == '在研任务攻关')
        assert ('以往研究方向' in prompt) == (lanes[0] == '科研基础延伸')
        calls.extend(lanes)
        return answer(lanes[0])

    monkeypatch.setattr(service, 'complete', complete)
    monkeypatch.setattr(discovery, 'prepare', lambda days: {**data, 'days': days})
    return materials, data, calls


def tick(path, count=1):
    for _ in range(count):
        asyncio.run(updates.process_next(path))


def batch(path, number=1, status='success', trigger='daily', inserted=1):
    with sqlite3.connect(path) as db:
        db.execute('INSERT INTO discovery_collection_jobs VALUES(?,?,?,?)', (
            'job-' + str(number), number, status, json.dumps({'trigger': trigger, 'inserted': inserted})))


def task_edit(number):
    with ic_judgment.connect(None) as db, db:
        db.execute('INSERT OR REPLACE INTO judgment_scopes VALUES(?, ?)',
                   ('rtl', json.dumps({'goal': str(number), 'owners': []})))


def refresh(days=30, **opt):
    return asyncio.run(briefs.generate(days, briefs.board(days)['version'], **opt))


def test_background_only_after_completed_job_and_a_relevant_change(site):
    path, data, calls = site
    tick(path)
    batch(path, 1, 'failed')
    batch(path, 2, 'running')
    tick(path, 2)
    assert not calls and not updates.status(30)['pending']
    batch(path, 3, 'partial')
    tick(path)
    assert updates.status(30)['pending'] and not calls
    tick(path)
    assert calls == ['在研任务攻关', '科研基础延伸', '前沿方向探索']
    assert briefs.board(30)['report']['automatic']
    assert not api.insights_status(30)['pending']
    assert api.saved_insights(30)['stale'] and not api.saved_insights(30)['version']
    tick(path, 2)
    assert len(calls) == 3
    data['metrics']['current']['to'] = '2026-12-21'
    data['metrics']['current']['events'] += 1
    data['bundles'][0]['current'] += 1
    batch(path, 4, trigger='intraday')
    tick(path, 2)
    assert updates.status(30)['outcome'] == 'unchanged'
    report = briefs.board(30)['report']
    assert report['metrics']['current']['events'] == 3 and report['rows'][0]['current'] == 2
    assert len(calls) == 3
    task_edit(1)
    tick(path)
    task_edit(2)
    tick(path)
    assert len(calls) == 3 and updates.status(30)['pending']
    data['bundles'][0]['profile']['tasks'][0]['scopeVersion'] = 'v2'
    tick(path)
    assert calls[3:] == ['在研任务攻关']
    report = briefs.board(30)['report']
    assert report['calls'] == 1 and report['reused'] == ['research', 'frontier']
    task_edit(3)
    tick(path, 2)
    assert len(calls) == 4 and not updates.status(30)['pending']


def test_cross_window_reuse_empty_category_and_no_spend_on_get(site):
    _, data, calls = site
    assert api.saved_insights(30) is None and api.planning_insights(30)['report'] is None
    assert not api.insights_status(30)['running'] and not calls
    refresh()
    assert refresh(7)['report']['calls'] == 0
    data['bundles'].pop(1)
    updated = refresh()
    assert {x['lane'] for x in updated['report']['rows']} == {'task', 'frontier'}
    assert len(calls) == 3
    data['bundles'][1]['sources'][0]['excerpt'] += ' This is new evidence.'
    assert refresh()['report']['updated'] == ['frontier'] and len(calls) == 4
    refresh(fresh=True)
    assert len(calls) == 6 and briefs.board(30)['report']['updated'] == ['frontier']


def test_fault_preserves_last_good_reuses_completed_lanes_and_does_not_spin(site, monkeypatch):
    path, data, calls = site
    tick(path)
    original = refresh()['report']
    for item in data['bundles']:
        item['sources'][0]['title'] += ' new'
    real = service.complete

    async def outage(prompt, **kwargs):
        if '科研基础延伸' in prompt:
            calls.append('timeout')
            raise ValueError('连接超时')
        return await real(prompt, **kwargs)
    monkeypatch.setattr(service, 'complete', outage)
    batch(path)
    tick(path, 4)
    assert calls[3:] == ['在研任务攻关', 'timeout']
    assert briefs.board(30)['report'] == original
    assert updates.status(30)['outcome'] == 'failed'
    batch(path, 2)
    tick(path, 2)
    assert len(calls) == 5
    monkeypatch.setattr(service, 'complete', real)
    assert refresh()['report']['updated'] == ['research', 'frontier']
    assert len(calls) == 7


def test_skip_missing_key_models_no_materials_or_disabled_worker(site, monkeypatch):
    path, data, calls = site
    tick(path)
    monkeypatch.setenv('DNEWS_PLANNING_AUTO', '0')
    batch(path)
    tick(path, 2)
    assert not calls
    monkeypatch.setenv('DNEWS_PLANNING_AUTO', '1')
    data['health'] = {'semantic': False}
    tick(path, 2)
    assert updates.status(30)['outcome'] == 'offline'
    data['health']['semantic'] = True
    monkeypatch.setattr(service, 'status', lambda: {'key_configured': False, 'model': 'x', 'base_url': 'test'})
    task_edit(1)
    tick(path, 2)
    assert updates.status(30)['outcome'] == 'unconfigured'
    data['bundles'].clear()
    batch(path, 2)
    tick(path, 2)
    assert updates.status(30)['outcome'] == 'insufficient'
    assert not calls


def test_accept_explicit_abstention_but_not_bad_citations(site, monkeypatch):
    original = service.complete

    async def abstain(prompt, **kwargs):
        if '科研基础延伸' in prompt:
            return '{"rows":[]}'
        return await original(prompt, **kwargs)
    monkeypatch.setattr(service, 'complete', abstain)
    report = refresh()['report']
    assert [r['lane'] for r in report['rows']] == ['task', 'frontier']
    assert refresh()['report'] == report


def test_keyword_collision_past_plans_and_unassigned_work_do_not_imply_a_link(site, monkeypatch):
    assert not routing._support('验证多芯粒互连拥塞下的带宽与时延', 'GPU 显存压缩提高带宽，降低时延', 'memory compression on GPU')
    assert not routing._support('RISC-V RTL 功能验证', 'Cell-embedded hardware Trojan detection', 'RTL generation')
    docs = [('未来攻关实施方案.docx', '大模型的高带宽域设计', set()),
            ('以往研究内容.docx', '端侧高性能具身智能系统', set())]
    assert len(routing._past(docs)) == 1
    row = bundle('task', '1')
    task = {**row['profile']['tasks'][0], 'assigned': False, 'lead': ''}
    seed, paper = [{**s, 'evidence_text': s['excerpt']} for s in row['sources']]
    candidate = {'item': seed, 'topic': 'test', 'matches': [(24, paper, ['regression'])]}
    monkeypatch.setattr(routing.local, 'rerank_pairs', lambda pairs: [1.2] * len(pairs))
    chosen, = routing.select([candidate], [task], [])
    assert chosen['lane'] == 'frontier' and not chosen['profile']['tasks']
    task['lead'] = 'insight-' + discovery.digest(seed['id'])[:16]
    assert not routing.select([candidate], [task], [])


def test_formal_proof_cannot_be_substituted_by_simulation_coverage():
    raw = json.loads(answer('测试台'))['rows'][0]
    item = bundle('task', '1')
    item['profile']['tasks'][0]['focus'] = '对照规范或黄金模型的端到端形式证明'
    plan = {**raw, 'lane': 'task', 'profile': item['profile']}
    with pytest.raises(ValueError, match='验证方案与任务指标不符'):
        routing.check_plan(plan)
    plan['question'] = '生成断言能否减少形式证明耗时？'
    with pytest.raises(ValueError, match='未核对证明'):
        routing.check_plan(plan)
    plan['criteria'][0] = '与黄金模型等价的可证性质数量'
    routing.check_plan(plan)


def test_short_window_reuses_only_identical_validated_evidence(site):
    _, data, calls = site
    data['bundles'].append(bundle('frontier', 'second'))
    refresh()
    assert len(calls) == 3
    # Only the first question was accepted. The narrower window keeps exactly that pair.
    extra = data['bundles'].pop()
    assert refresh(7)['report']['calls'] == 0
    data['bundles'][-1] = extra
    assert refresh(7)['report']['updated'] == ['frontier']
    extra['sources'][1]['excerpt'] += ' Corrected.'
    assert refresh(7)['report']['calls'] == 1
    assert calls[3:] == ['前沿方向探索', '前沿方向探索']


def test_deployment_context_alone_and_non_ic_chips_are_not_evidence():
    assert not routing._support('端侧高性能具身智能系统', 'physical AI applications', 'embodied edge devices')
    assert not routing._in_scope('Fully programmable valve array for microfluidic biochips')
    assert routing._in_scope('CMOS readout circuits in a microfluidic sensor')


def test_indicator_remains_independent_of_other_task_checks(monkeypatch):
    task = {'id': 'a', 'topic': 'rtl', 'title': 'RISC-V RTL 功能验证', 'assigned': True,
            '_goal': '对照参考模型验证 RTL 功能。保留日志。',
            '_query': 'RISC-V RTL 功能验证。保留日志。对照规范或黄金模型的端到端形式证明',
            'indicators': [{'id': 'formal', 'label': '对照规范或黄金模型的端到端形式证明'}]}
    pair = {'seedText': 'Formal verification of out-of-order processor cores through model checking',
            'paperText': 'Formally verified properties across equivalent RTL implementations', 'topic': 'rtl'}
    monkeypatch.setattr(routing.local, 'similarity', lambda *_: [[.86]])
    monkeypatch.setattr(routing.local, 'rerank_pairs',
                        lambda pairs: [-1.8 if q == task['_query'] else 1.4 for q, _ in pairs])
    assert routing._links([pair], [task])[0][1]['focusId'] == 'formal'
    monkeypatch.setattr(routing.local, 'rerank_pairs',
                        lambda pairs: [2.0 if q == task['_query'] else -5.0 for q, _ in pairs])
    assert not routing._links([pair], [task])
    monkeypatch.setattr(routing.local, 'rerank_pairs', lambda pairs: [3.0 for _ in pairs])
    task['indicators'] = [{'id': 'case', 'label': '已有 RISC-V 核级验证案例'}]
    assert not routing._links([pair], [task])


def test_debounce_revert_and_unchanged_cache_writes_do_not_loop(site):
    path, data, calls = site
    tick(path)
    task_edit(2)
    tick(path)
    assert updates.status(30)['pending']
    with ic_judgment.connect(None) as db, db:
        db.execute('DELETE FROM judgment_scopes WHERE task_id=?', ('rtl',))
    tick(path, 3)
    assert not updates.status(30)['pending'] and not calls
    stamp = updates._signal(path)
    refresh()
    assert updates._signal(path) == stamp
    assert len(calls) == 3
    tick(path, 2)
    assert not updates.status(30)['pending'] and len(calls) == 3
