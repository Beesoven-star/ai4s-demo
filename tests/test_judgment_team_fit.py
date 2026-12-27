"""Newly authored criteria, source attribution and automatic team matching."""
import asyncio
import json

from fastapi import BackgroundTasks, HTTPException
import pytest

from src import ic_judgment as store, judgment_team_fit as fit, research_subjects, task_matching
from src.web import ic_judgment as api


def suggestion(k='1', *, group='priority', indicator='criterion-1', **overrides):
    return {'source': k, 'group': group, 'facts': ['1'], 'role': '构造可复现的输入序列',
            'why': '团队发布了可复现的扰动样本，可用于对照。',
            'check': '先核实能否在当前平台记录输出。',
            'links': [{'indicator': indicator, 'use': '用相同输入逐次比对重建结果。'}], **overrides}


def work(title, url, **options):
    return {'title': title, 'url': url, 'date': '2026-10-04', 'grade': 'B', 'formalTopics': ['other'],
            'role': '论文给出了可复现的扰动样本及其构造方法。', 'sources': [{'title': title, 'url': url}],
            'reason': '检查敏感区间。', **options}


def test_reviewed_works_join_common_retrieval_for_an_independent_task(tmp_path, monkeypatch):
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(tmp_path / 'subjects.sqlite'))
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(tmp_path / 'discovery.sqlite'))
    data = task_matching.load_pilot()
    task_matching.install_subjects(data)
    research_subjects.install_bibliography()
    task_matching.install_collaboration_subjects(data)
    catalog = {item['id']: item for item in research_subjects.catalog()}
    cards = store.cards()
    task = {'id': 'local-independent'}
    request = {'indicators': {'new': '对比两个版本的测量结果'}}
    teams = fit._records(task, request, catalog, cards, {})
    people = fit._records(task, request, catalog, cards, {}, scopes=('person',))
    for original in data['evidence']:
        row = task_matching.collaboration_work(original, data)
        key = row['subjectId'], store.source_key(row['url'])
        matches = [r for r in teams + people if (r['id'], store.source_key(r['url'])) == key]
        assert len(matches) == 1, row['id']
        record, = matches
        assert not record['registered']
        assert not any(fact.get('reviewedFor') for fact in record['facts'])
        if catalog[key[0]]['collaborationScope'] == 'person':
            assert record in people and record['attributed']
        else:
            assert record in teams


@pytest.mark.parametrize('credit', [
    '论文合著者', '论文的通讯作者之一', '通信作者，论文署名某大学。', '论文共同作者，个人分工待核实。',
    '首位署名作者。通讯作者身份待核实。', '非易失性存储论文合著者。',
])
def test_reviewed_person_paper_is_retrievable_without_assuming_team_credit(credit):
    identity = 'author'
    catalog = {identity: {'id': identity, 'name': '甲', 'aliases': [], 'country': 'CN',
                          'collaborationScope': 'person'}}
    item = work('实验装置校准', 'https://example.org/calibration', subjectId=identity,
                role=credit, reviewedOn='2026-01-02')
    task = {'id': 'local-new'}
    request = {'indicators': {'drift': '装置校准漂移量'}}

    def records(row, scopes=('person',)):
        return fit._records(task, request, catalog, {identity: {'results': [row]}}, {}, scopes=scopes)

    source, = records(item)
    assert source['attributed'] and source['id'] == identity
    native = work('校准实验', 'https://example.org/native', role=credit)
    assert records(native)[0]['attributed']
    assert not records(item, ('team', 'unit', 'institution'))
    assert not records({**item, 'grade': 'C'})
    for change in ({'role': '仅列出论文署名单位'}, {'role': '通讯作者身份待核实'},
                   {'role': '并非合著者'}, {'role': '第一作者单位为某大学'}, {'role': '可能是共同作者'},
                   {'role': '合著者，署名待核实'}, {'role': '尚不能确定是否为通讯作者'},
                   {'verifiedByline': False}, {'subjectId': 'other'}, {'reviewedOn': ''}):
        assert not records({**item, **change})[0]['attributed']


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv('DNEWS_TEAM_ONLINE', '0')
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(tmp_path / 'subjects.sqlite'))
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(tmp_path / 'discovery.sqlite'))
    monkeypatch.setattr(store.ic_topics, 'get_topics', lambda: [])
    model = {'model': 'fixture', 'base_url': 'https://example.test', 'key_configured': True}
    monkeypatch.setattr(fit.analysis_connection, 'status', lambda: model.copy())
    task_matching.install_subjects(task_matching.load_pilot())
    catalog = {
        k: {'id': k, 'name': '单位' + k, 'country': country, 'collaborationScope': scope,
            'aliases': [], 'privateNote': 'PRIVATE_NOTE'}
        for k, country, scope in [('a', '中国', 'team'), ('b', '美国', 'team'), ('c', '中国', 'unit'),
                                  ('d', '中国', 'person'), ('e', '中国', 'parent'), ('f', '', 'institution')]
    }
    rows = {k: {'results': [work('成果' + k, 'https://example.test/' + k)]} for k in catalog}
    rows['a']['results'] += [work('PRIVATE_RESULT', 'https://example.test/internal', grade='internal'),
                             work('WEAK_LEAD', 'https://example.test/weak', grade='C'),
                             work('BAD_LINK', 'javascript:alert(1)')]
    rows['b']['results'][0].update(materialId='ab', boundary='适用范围仅限原平台。')
    material = {'ab': {'kind': 'paper', 'keys': {'url:https://example.test/b'},
                       'source_excerpt': False, 'evidence_text': 'PRIVATE_PAPER'}}
    monkeypatch.setattr(fit.research_subjects, 'catalog', lambda *args: list(catalog.values()))
    monkeypatch.setattr(store, 'evidence_index', lambda *args: ((material, {}, {}), rows))
    body = api.TaskInput(title='非预设任务', goal='验证可复现的重建结果', topic='rtl',
                         criteria=['扰动窗口重建前后逐位一致', '引脚翻转计数不增加', '负载扩展后收益不反转'])
    calls = []

    async def complete(prompt, *, policy_overrides):
        calls.append(prompt)
        limit = policy_overrides['max_tokens']
        await asyncio.sleep(0)
        if limit == 1700:
            return json.dumps({'items': {str(i): [mode, ['criterion-1'], ['1'], '可复现扰动样本']
                                        for i, mode in enumerate(('D', 'D', 'M', 'B'), 1)}})
        return json.dumps({'teams': [suggestion(), suggestion('2'), suggestion('3'), suggestion('4')]})

    monkeypatch.setattr(fit.analysis_connection, 'complete', complete)
    return body, calls, rows, model


@pytest.mark.asyncio
async def test_sample_release_does_not_prove_the_reconstruction_comparison(case):
    body, calls, _, _ = case
    key = api.add_task(body)['id']
    first = await api.recommend_teams(key)
    assert not first['groups']['priority']
    assert first['uncovered'] == body.criteria
    assert [entry['id'] for entry in first['groups']['potential']] == ['a', 'c']
    assert first == await api.recommend_teams(key) and len(calls) == 5


@pytest.mark.asyncio
async def test_creation_joins_view_and_reuses_checked_report(case):
    body, calls, rows, model = case
    rows['a']['results'][0]['role'] = '团队发布了可复现的扰动样本，并逐位比对了扰动窗口重建前后的输出。'
    background = BackgroundTasks()
    task = api.add_task(body, background)
    key = task['id']
    assert len(background.tasks) == 1
    _, first, second = await asyncio.gather(background(), api.recommend_teams(key), api.recommend_teams(key))
    assert first == second == await api.recommend_teams(key)
    assert len(calls) == 5 and all('扰动窗口重建前后逐位一致' in p for p in calls)
    assert '成果a' in calls[0] and '成果b' not in calls[0]
    assert calls[0].find('成果a') < calls[0].find('成果c')
    assert calls[1].find('成果a') > calls[1].find('成果c')
    assert '成果b' in calls[2] and '成果a' not in calls[2]
    assert not any(marker in ''.join(calls) for marker in
                   ['PRIVATE_', 'WEAK_LEAD', 'BAD_LINK', '成果d', '成果e', '单位d', '单位e'])
    assert first['screened'] == 4
    assert [r['id'] for r in first['groups']['priority']] == ['a']
    assert [r['id'] for r in first['groups']['potential']] == ['c']
    assert [r['id'] for r in first['groups']['reference']] == ['b', 'f']
    assert first['uncovered'] == body.criteria[1:]
    # Suggestions do not establish results, assign owners or trigger manual indicator analysis.
    assert not store.task_config(key)['owners'] and store.task_review(task) is None
    scope = api.Scope(**store.task_config(key))
    api.scope(key, scope.model_copy(update={'owners': ['a']}))
    await api.recommend_teams(key)
    assert len(calls) == 5
    api.scope(key, scope.model_copy(update={'goal': '新的实验条件'}))
    await api.recommend_teams(key)
    assert len(calls) == 10 and '新的实验条件' in calls[-2]
    rows['a']['results'][0]['role'] = '公布了新的复现实验。'
    await api.recommend_teams(key)
    assert len(calls) == 15
    model['model'] = 'different'
    await api.recommend_teams(key)
    assert len(calls) == 20
    api.delete_task(key)
    with store.connect(None) as db:
        assert not db.execute('SELECT 1 FROM judgment_team_reports WHERE task_id=?', (key,)).fetchone()
    with pytest.raises(HTTPException) as missing:
        await api.recommend_teams(key)
    assert missing.value.status_code == 404


def test_no_closed_vocabulary_or_topic_gate_and_no_misattribution(case):
    task = api.add_task(case[0])
    data = fit.prepare(task['id'])
    assert not any('rtl' in source['topics'] for source in data['sources'].values())
    data['sources']['2']['origin'] = True
    assert '2' in fit.reading_set(data)
    draft = [suggestion('1', name='编造的实验室', url='https://wrong.test'),
             suggestion('1'), suggestion('2', indicator='unknown'), suggestion('3', facts=['42']),
             suggestion('4', why='已达到 98.55% 的准确率'), suggestion('555')]
    groups, omitted = fit.validate({'teams': draft}, data, data['sources'], set())
    assert omitted == 5 and not groups['priority'] and not groups['reference']
    entry, = groups['potential']
    assert entry['name'] == '单位a' and entry['source']['url'] == 'https://example.test/a'
    assert entry['links'][0]['label'] == case[0].criteria[0]
    with pytest.raises(ValueError):
        fit.validate({'teams': [suggestion('3')]}, data, ['1'], set())
    with pytest.raises(ValueError):
        fit.validate({'teams': [suggestion('1', check='已达标直接交付')]}, data, ['1'], {'1'})


@pytest.mark.asyncio
async def test_broken_provider_does_not_erase_task_or_previous_review(case, monkeypatch):
    body, calls, rows, model = case
    task = api.add_task(body)
    report = await api.recommend_teams(task['id'])
    previous = fit.prepare(task['id'])
    model['model'] = 'offline'

    async def malformed(*args, **kwargs):
        return 'invalid'

    monkeypatch.setattr(fit.analysis_connection, 'complete', malformed)
    with pytest.raises(HTTPException) as err:
        await api.recommend_teams(task['id'])
    assert err.value.status_code == 422
    assert fit._read(previous) == report and api.task(task['id']) == task
    assert fit._read(fit.prepare(task['id'])) is None
    model['key_configured'] = False
    with pytest.raises(HTTPException, match='配置模型服务'):
        await api.recommend_teams(task['id'])
    rows.clear()
    empty = await api.recommend_teams(task['id'])
    assert not empty['screened'] and not any(empty['groups'].values()) and empty['model'] == ''


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['delete', 'goal', 'evidence'])
async def test_late_model_reply_cannot_overwrite_newer_state(case, monkeypatch, change):
    body, _, rows, _ = case
    task = api.add_task(body)
    key = task['id']
    complete = fit.analysis_connection.complete

    async def race(prompt, **options):
        if options['policy_overrides']['max_tokens'] == 4100:
            if change == 'delete':
                store.delete_task(key)
            elif change == 'goal':
                store.save_task_config(key, {**store.task_config(key), 'goal': '已变动'})
            else:
                rows.clear()
        return await complete(prompt, **options)

    monkeypatch.setattr(fit.analysis_connection, 'complete', race)
    with pytest.raises(HTTPException) as err:
        await api.recommend_teams(key)
    assert err.value.status_code == 409
    with store.connect(None) as db:
        assert not db.execute('SELECT 1 FROM judgment_team_reports WHERE task_id=?', (key,)).fetchone()


@pytest.mark.asyncio
async def test_survey_handoff_is_read_only_and_excludes_technical_references(case):
    body, calls, rows, _ = case
    task = api.add_task(body)
    await api.recommend_teams(task['id'])

    def pick(criterion):
        catalog = {row['id']: row for row in research_subjects.catalog()}
        return fit.for_visit(task, store.task_config(task['id']), catalog, rows, store.evidence_index()[0][0], criterion)

    assert set(pick('criterion-1')) == {'a', 'c'}
    assert not pick('criterion-2')
    rows['a']['results'][0]['grade'] = 'C'
    assert not pick('criterion-1')
    assert len(calls) == 5


def test_agreement_requires_same_indicator_and_same_role():
    first = {'kind': 'M', 'indicators': ['a'], 'facts': ['2'], 'operation': '回放'}
    other_measurement = {**first, 'indicators': ['b']}
    other_role = {**first, 'kind': 'D'}
    assert fit._agreement([first, other_measurement, other_role]) is None
    assert fit._agreement([first, None, None]) is None
    assert fit._agreement([first, other_role, first]) == first
    compound = {**other_role, 'indicators': ['a', 'b']}
    assert fit._agreement([compound, other_role, None])['indicators'] == ['a']
    assert not fit._addresses('端到端推理时延和读写带宽', '统计输入样本的条数')
    assert fit._addresses('端到端推理时延和读写带宽', '分别测量推理时延与读写带宽')
    assert fit._addresses('重建日志与原始日志逐位一致', '对照重建字符串与原 CPU 格式化输出')


@pytest.mark.asyncio
async def test_only_disagreements_are_rechecked_and_only_approved_indicators_can_pass(case, monkeypatch):
    task = api.add_task(case[0])
    key = task['id']
    original = fit.analysis_connection.complete
    batches = []

    async def classify(prompt, **options):
        if options['policy_overrides']['max_tokens'] == 1700:
            batch = list(json.loads(prompt.split('\n')[-1])['works'])
            batches.append(batch)
            answers = {k: ['M', ['criterion-1'], ['1'], '工具实测回放'] for k in batch}
            if len(batches) == 1:
                answers['3'] = ['X']
            return json.dumps({'items': answers})
        return await original(prompt, **options)

    monkeypatch.setattr(fit.analysis_connection, 'complete', classify)
    result = await api.recommend_teams(key)
    assert batches == [['1', '3'], ['3', '1'], ['3'], ['2', '4']]
    assert result['usage']['rechecked'] == 1 and result['usage']['calls'] == 6
    assert not result['groups']['priority']  # Neither the draft nor the audit can promote a partial result.
    assert [w['id'] for w in result['groups']['potential']] == ['a', 'c']



def test_display_context_is_idempotent_and_cannot_change_source_or_assignment():
    facts = [{'kind': 'excerpt', 'text': line} for line in (
        'The authors reproduced the same failure.', 'A waveform replay identifies the first difference.',
        'The same inputs were replayed.', 'The tool supports Icarus Verilog.')]
    team = {'facts': [facts[0], facts[2]], 'role': '波形回放', 'why': '可复现首个差异', 'check': '核实能否接入'}
    updated = fit._context(team, {'facts': facts})
    assert updated == {**team, 'facts': facts[:3]} and fit._context(updated, {'facts': facts}) == updated
    named = {**team, 'facts': [facts[0]], 'check': '先核实 Icarus Verilog 是否支持'}
    expanded = fit._context(named, {'facts': facts})
    assert expanded['facts'] == [facts[0], facts[3]]
    assert fit._context(expanded, {'facts': facts}) == expanded
    assert fit._context(named, {'facts': facts[1:]}) == named
