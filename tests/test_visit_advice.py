"""Local visit screening should stay grounded even without an existing task or paid report."""
import asyncio
import json

from fastapi import HTTPException
import pytest

from src import analysis_connection as service, ic_judgment as store, research_subjects
from src import judgment_visit_advice as advice, visit_retrieval as retrieval, team_local_rank
from src.web import ic_judgment as api

TITLE = 'RISC-V RTL 仿真日志追踪'
QUERY = {'keyword': TITLE}


def person(key, scope='person', **extra):
    return {'id': key, 'name': '本地姓名' + key, 'collaborationScope': scope, 'country': '中国',
            'city': '上海', 'unitType': 'university', 'aliases': [], 'topics': ['rtl'],
            'kind': 'institution' if scope == 'parent' else scope, **extra}


def work(key, **change):
    return {'title': TITLE + ' ' + key, 'role': '论文共同作者，已核实署名。',
            'verifiedAbstract': '实测 RTL 仿真中记录信号变化并重放执行。', 'reason': '支持在仿真器中回放。',
            'grade': 'B', 'formalTopics': ['rtl'], 'date': '2026-01-01',
            'sources': [{'url': 'https://example.org/paper/' + key, 'grade': 'B'}], **change}


def grant(**change):
    return {'title': 'RISC-V RTL 仿真缺陷定位与测试', 'proof': '通过公开项目页核实',
            'role': '主持', 'source': 'https://example.org/grant/1', 'sponsor': '科学基金',
            'period': '2024', 'awardKey': 'award:1', 'grantId': '00001', **change}


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(tmp_path/'visits.sqlite'))
    subjects = [person('one', parentId='host'), person('two', 'team', city='北京'),
                person('host', 'parent', publicProfile={'projects': [grant(role='承担')]}),
                person('grant', publicProfile={'projects': [grant()]}),
                person('none', publicProfile={'projects': [grant(role='分工未说明')]}),
                person('abroad', country='US'), person('unconfirmed'), person('internal'), person('low')]
    cards = {r['id']: {'results': [work(r['id'])], 'partners': []} for r in subjects}
    cards['one']['results'][0].update(materialId='doc', materialLinks=[{'id': 'doc', 'kind': 'paper', 'title': TITLE}])
    cards['host']['results'][0].update(title='HOST_ONLY')
    cards['grant']['results'].clear()
    cards['none']['results'].clear()
    cards['unconfirmed']['results'][0].update(role='同单位', title='未核实作者')
    cards['internal']['results'][0].update(grade='internal', title='私有材料')
    cards['low']['results'][0].update(grade='C', title='弱线索')
    material = {'kind': 'paper', 'title': TITLE + ' one', 'url': 'https://example.org/paper/one',
                'assignments': [{'id': 'rtl'}], 'source_excerpt': False,
                'evidence_text': '没有公开出处的内部笔记', 'keys': {'url:https://example.org/paper/one'}}
    graph = ({'doc': material}, {}, {'doc': {'one': {}}})
    monkeypatch.setattr(research_subjects, 'catalog', lambda *a: subjects)
    monkeypatch.setattr(store, 'evidence_index', lambda path=None: (graph, cards))
    monkeypatch.setattr(store.ic_topics, 'get_topics', lambda: [])
    monkeypatch.setattr(store, 'contact_records', lambda *args: {'one': {'status': 'contacted', 'contact': '内部经办人'}})
    monkeypatch.setattr(team_local_rank, 'similarity', lambda qs, docs: [[.83]*len(docs) for _ in qs])
    monkeypatch.setattr(team_local_rank, 'rerank_pairs', lambda pairs: [.8]*len(pairs))
    model = {'base_url': 'https://example.test', 'model': 'test'}
    monkeypatch.setattr(service, 'status', lambda: {**model, 'key_configured': True})
    monkeypatch.setattr(service, 'credentials', lambda: (model.copy(), 'test-key'))
    return subjects, cards, model


def response(rows, **change):
    checks = {key: '逐次信号追踪' for key in rows}
    key = next(iter(checks))
    return {'checks': checks, 'visits': [{'source': key, 'fact': 1, 'indicator': '',
            'focus': '仿真工具追踪设置', 'reason': '能提供仿真环境的记录方法参考。',
            'ask': '怎样记录仿真器中的信号变化？', 'takeaway': '一份测试配置样例。', 'limit': '需要核对测试环境。', **change}]}


def fake_model(monkeypatch, replies):
    calls = []

    async def complete(prompt, **options):
        listed = json.loads(prompt.split('\n候选材料\n')[1])
        calls.append((prompt, listed))
        await asyncio.sleep(.01)
        assert options['connection'][1] == 'test-key'
        result = replies(len(calls), listed)
        return service.CompletionText(result if isinstance(result, str) else json.dumps(result), usage={
            'total_tokens': 100, 'prompt_tokens': 80, 'completion_tokens': 20}, elapsed_seconds=.01, policy={})

    monkeypatch.setattr(service, 'complete', complete)
    return calls


def ids(data):
    return {item['card']['id'] for item in data['candidates']}


def test_visit_form_options_skip_subject_ranking(corpus, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail('Loading form choices should not rank subjects or generate recommendations')

    monkeypatch.setattr(store, 'compare', unexpected)
    monkeypatch.setattr(store.ic_visits, 'qualify', unexpected)
    monkeypatch.setattr(service, 'complete', unexpected)
    monkeypatch.setattr(store, 'tasks', lambda *a: [{'id': 'rtl', 'title': TITLE}])
    monkeypatch.setattr(store, 'task_config', lambda *a: {})
    monkeypatch.setattr(store, '_task_indicators', lambda *a: [{'id': 'a', 'label': '重建输出一致'}])

    options = api.survey_options(api.SurveyOptions(organization='host', material='doc'))
    assert options['organization'] == '本地姓名host' and options['material'] == TITLE + ' one'
    assert options['tasks'][0]['indicators'][0]['label'] == '重建输出一致'
    assert not {'groups', 'recommendations', 'relax'} & options.keys()
    monkeypatch.setattr(store, 'evidence_index', unexpected)
    choices = api.survey_options(api.SurveyOptions())
    assert '上海' in choices['regions'] and choices['topics']
    assert choices['tasks'] == options['tasks']


def test_evidence_ownership_and_privacy(corpus):
    data = advice.prepare(QUERY)
    stats = data['retrieval']
    assert ids(data) == {'one', 'two', 'grant'}
    assert stats['projects'] == 1 and stats['embedding'] and stats['reranked']
    text = advice.prompt(data)
    assert '仿真缺陷定位' in text and '科学基金' in text and '主持' in text
    assert not any(value in text for value in ('私有材料', '弱线索', 'HOST_ONLY', '内部笔记', 'test-key',
                                                '本地姓名', '未核实作者', '内部经办人', 'example.org'))
    assert data['request']['indicators'] == {}
    assert ids(advice.prepare({**QUERY, 'organization': 'host'})) == {'one'}
    assert ids(advice.prepare({**QUERY, 'regions': ['北京']})) == {'two'}
    assert ids(advice.prepare({**QUERY, 'types': ['company']})) == set()
    assert ids(advice.prepare({**QUERY, 'scopes': ['team']})) == {'two'}
    assert ids(advice.prepare({**QUERY, 'subject': 'host'})) == set()
    assert ids(advice.prepare({**QUERY, 'capability': '流片验证'})) == set()


def test_topic_material_and_user_question(corpus, monkeypatch):
    monkeypatch.setattr(retrieval.ic_topic_scope, 'recommend', lambda *a: [])
    data = advice.prepare({'direction': 'rtl', 'question': '想了解调试配置'})
    assert '想了解调试配置' in advice.prompt(data)
    assert ids(data) == {'one', 'two'}
    assert ids(advice.prepare({'direction': 'hbm'})) == set()
    assert ids(advice.prepare({'material': 'doc'})) == {'one'}
    assert ids(advice.prepare({'material': 'doc', 'direction': 'hbm'})) == set()
    for filters in ({'direction': 'missing'}, {'material': 'missing'}, {'indicator': 'no-task'},
                    {'task': 'deleted'}, {'regions': ['上海']}):
        with pytest.raises(ValueError):
            advice.prepare(filters)


def test_partial_open_question_and_same_subject_grant_are_distinct(corpus):
    subjects, cards, _ = corpus
    subjects[0]['publicProfile'] = {'projects': [grant()]}
    subjects[3].pop('publicProfile')
    data = advice.prepare({**QUERY, 'subject': 'one'})
    assert ids(data) == {'one'}
    evidence = advice._sources(data)
    assert len(evidence) == 2
    source = next(k for k, (_, proof) in evidence.items() if proof['kind'] != 'project')
    rows = advice._rows(data, {'items': advice.validate(data, response(evidence, source=source))})
    assert rows[0]['sources'][1]['projectRole'] == '主持'
    assert not rows[0]['advice']['partial']
    sample = {'request': {'title': 'FPGA 仿真工具的缺陷定位'}, 'task': ''}
    platform = {'sources': [{'title': 'FPGA accelerator', 'facts': ['电路实测']}]}
    assert retrieval.partial_match(sample, platform)
    platform['sources'][0]['facts'].append('用于 FPGA simulation 回归')
    assert not retrieval.partial_match(sample, platform)


def test_matching_source_ownership_without_topic_or_affiliation_leakage(corpus):
    _, cards, _ = corpus
    cards['one']['results'][0]['sources'][0]['grade'] = 'C'
    cards['two']['results'][0]['sources'][0]['url'] = 'javascript:alert(1)'
    assert ids(advice.prepare(QUERY)) == {'grant'}
    assert not ids(advice.prepare({**QUERY, 'subject': 'one'}))
    assert not ids(advice.prepare({**QUERY, 'material': 'doc'}))


def test_selected_indicator_changes_local_query_and_model_scope(corpus, monkeypatch):
    monkeypatch.setattr(store, 'tasks', lambda: [{'id': 'rtl', 'title': TITLE, 'question': '核对日志'}])
    monkeypatch.setattr(store, 'task_config', lambda key: {})
    monkeypatch.setattr(store, '_task_indicators', lambda *args: [
        {'id': 'a', 'label': '重建输出一致'}, {'id': 'b', 'label': '保持周期基线'}])
    seen = []

    def similarity(qs, docs):
        seen.extend(qs)
        return None

    monkeypatch.setattr(team_local_rank, 'similarity', similarity)
    monkeypatch.setattr(team_local_rank, 'rerank_pairs', lambda pairs: None)
    data = advice.prepare({'task': 'rtl', 'indicator': 'a'})
    assert seen[0].startswith('重建输出一致')
    assert data['request']['indicators'] == {'a': '重建输出一致'}
    assert '保持周期基线' not in advice.prompt(data)
    assert ids(data) and not data['retrieval']['embedding'] and not data['retrieval']['reranked']
    with pytest.raises(ValueError):
        advice.prepare({'task': 'rtl', 'indicator': 'gone'})


def test_invalid_citations_and_unsupported_claims_are_not_saved(corpus):
    data = advice.prepare(QUERY)
    sources = advice._sources(data)
    for changes in ({'fact': 99}, {'fact': True}, {'source': '3x'}, {'indicator': 'I2'},
                    {'ask': 'https://example.org/phish'}, {'reason': '性能提升了80%'},
                    {'reason': '已经达标，可直接承担任务'}, {'ask': '没有问题'}):
        with pytest.raises(ValueError):
            advice.validate(data, response(sources, **changes))
    assert not advice.validate(data, {'checks': dict.fromkeys(sources, '0'), 'visits': []})
    with pytest.raises(ValueError):
        advice.validate(data, {'checks': {}, 'visits': []})
    record = response(sources)
    record['visits'] += [record['visits'][0], {'source': 'fake'}]
    record['checks'].pop(list(sources)[-1])
    clean = advice.validate(data, record)
    assert len(clean) == 1
    first = advice._rows(data, {'items': clean})[0]
    assert not first['matchedIndicators'] and not first['limitedIndicators']
    assert first['sources'][0]['url'].startswith('https://example.org/')

def test_limit_one_per_indicator_only_for_full_task(corpus):
    data = advice.prepare(QUERY)
    data['request']['indicators'] = {'a': '核对完整性', 'b': '性能开销'}
    sources = advice._sources(data)
    data['candidates'][1]['specific'] = ['a']
    record = response(sources, indicator='I1')
    record['visits'].append({**record['visits'][0], 'source': '2a', 'ask': '能否复现测试？'})
    assert [item['source'] for item in advice.validate(data, record)] == ['2a']
    record['visits'].reverse()
    del data['request']['indicators']['b']
    assert [item['source'] for item in advice.validate(data, record)] == ['2a', '1a']


@pytest.mark.parametrize('text', ['需核实输出是否一致。', '迁移时需核实输出是否一致。',
                                  '迁移时，需核实输出是否一致。', '如何核对输出。'])
def test_preserve_a_real_question_even_when_the_model_uses_an_indirect_form(text):
    question = advice._question(text)
    assert question.endswith('？') and '输出' in question and '需核实' not in question
    assert not advice._question('该平台可以直接完成任务。')


@pytest.mark.asyncio
async def test_browsing_never_charges_and_cache_coalesces(corpus, monkeypatch):
    _, cards, model = corpus
    calls = fake_model(monkeypatch, lambda i, listed: response(listed))
    with pytest.raises(HTTPException):
        await api.visit_advice(api.SurveyAdvice(analyze=True))
    only_area = await api.visit_advice(api.SurveyAdvice(regions=['上海'], analyze=True))
    assert not only_area['analyzed'] and not only_area['currentUsage'] and not calls
    assert any(only_area['screening']['groups'].values())
    assert all('上海' in row['regions'] for group in only_area['screening']['groups'].values() for row in group)
    body = api.SurveyAdvice(**QUERY)
    assert not (await api.visit_advice(body))['analyzed']
    assert not calls
    body.analyze = True
    first, second = await asyncio.gather(api.visit_advice(body), api.visit_advice(body))
    assert len(calls) == 1
    assert first['rows'] == second['rows']
    assert sum(x['currentUsage'].get('calls', 0) for x in (first, second)) == 1
    cached = await api.visit_advice(body)
    assert cached['cached'] and not cached['currentUsage']
    assert cached['usage']['total_tokens'] == 100 and len(calls) == 1
    model['model'] = 'new'
    assert not (await api.visit_advice(api.SurveyAdvice(**QUERY)))['analyzed']
    model['model'] = 'test'
    cards['one']['results'][0]['verifiedAbstract'] = '修改后的验证公开仿真数据。'
    assert not (await api.visit_advice(api.SurveyAdvice(**QUERY)))['analyzed']
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_one_bounded_recheck_and_usage(corpus, monkeypatch):
    def replies(i, listed):
        if i == 1:
            return {'checks': dict.fromkeys(listed, '0'), 'visits': []}
        return response(listed)

    calls = fake_model(monkeypatch, replies)
    result = await advice.recommend(QUERY, generate=True)
    assert len(calls) == 2 and '独立复核' in calls[1][0]
    assert 1 <= len(calls[1][1]) <= 4 and set(calls[1][1]) <= set(calls[0][1])
    assert len(result['rows']) == 1 and result['currentUsage']['total_tokens'] == 200
    assert result['usage']['calls'] == 2
    assert (await advice.recommend(QUERY))['cached']


@pytest.mark.asyncio
async def test_true_zero_is_allowed_and_other_sources_cannot_be_injected(corpus, monkeypatch):
    calls = fake_model(monkeypatch, lambda i, listed: {'checks': dict.fromkeys(listed, '0'), 'visits': []})
    result = await advice.recommend(QUERY, generate=True)
    assert result['analyzed'] and not result['rows'] and len(calls) == 2
    data = advice.prepare(QUERY)
    with pytest.raises(ValueError):
        advice.validate(data, response(advice._sources(data)), subset=['2a'])


@pytest.mark.asyncio
async def test_source_change_while_model_runs_never_commits(corpus, monkeypatch):
    _, cards, _ = corpus

    def changed(i, listed):
        cards['one']['results'].clear()
        return response(listed)

    calls = fake_model(monkeypatch, changed)
    old = advice.prepare(QUERY)
    result = await advice.recommend(QUERY, generate=True)
    assert result['error'] and not result['rows'] and len(calls) == 1
    assert result['currentUsage']['total_tokens'] == 100
    assert not advice._read(old['signature'])


@pytest.mark.asyncio
async def test_unavailable_and_invalid_outputs_do_not_fall_back_to_broad_recommendations(corpus, monkeypatch):
    calls = fake_model(monkeypatch, lambda i, listed: response(listed, source='other-id'))
    failed = await advice.recommend(QUERY, generate=True)
    assert failed['error'] and not failed['analyzed'] and failed['currentUsage']['calls'] == 1
    result = await advice.recommend({**QUERY, 'regions': ['不存在']}, generate=True)
    assert not result['rows'] and not result['currentUsage']
    monkeypatch.setattr(service, 'status', lambda: {**corpus[-1], 'key_configured': False})
    result = await advice.recommend(QUERY, generate=True)
    assert not result['available'] and not result['analyzed'] and len(calls) == 1


def test_decode_only_repairs_delimiters_and_preserves_text():
    original = {'checks': {'1a': '检查，：,} 和 "转义引号"'}, 'visits': [{'fact': 1, 'ask': '如何比较，P99 时延？'}]}
    text = json.dumps(original, ensure_ascii=False)
    assert advice._decode_reply(json.dumps(text)) == original
    assert advice._decode_reply('\ufeff  ```JSON\n' + text + '\n``` ') == original
    broken = text.replace('"checks":', '"checks"：').replace('}, "visits"', '}， "visits"')
    broken = broken.replace('？"}]}', '？", }, ], }')
    assert advice._decode_reply(broken) == original


@pytest.mark.parametrize('reply', [
    '{"checks":{},"visits":[', '{"checks":{},"visits":[,]}',
    '{"checks":{},"visits":[]}{"checks":{},"visits":[]}',
    '{"checks":{"1a":"核实重传","1a":"0"},"visits":[]}',
    '{"checks":{},"visits":[{"fact": 1 2}]}', '{"checks":{},"visits":null}',
])
def test_incomplete_or_ambiguous_reply_is_not_salvaged(reply):
    with pytest.raises(ValueError):
        advice._decode_reply(reply)


@pytest.mark.asyncio
async def test_local_repair_is_checked_and_cached_without_an_extra_request(corpus, monkeypatch):
    def wrapped(i, listed):
        return '```json\n' + json.dumps(response(listed))[:-1] + ',}\n```'

    calls = fake_model(monkeypatch, wrapped)
    result = await advice.recommend(QUERY, generate=True)
    assert len(result['rows']) == 1 and result['currentUsage']['calls'] == 1
    assert (await advice.recommend(QUERY))['cached'] and len(calls) == 1
    spoof = fake_model(monkeypatch, lambda i, listed: '```json\n' + json.dumps(response(listed, fact=99)) + '\n```')
    other = await advice.recommend({**QUERY, 'subject': 'one'}, generate=True)
    assert len(spoof) == 1 and other['error'] and not other['analyzed']


@pytest.mark.asyncio
async def test_broken_reply_has_one_shared_retry_with_same_sources(corpus, monkeypatch, caplog):
    broken = '{"private":"do-not-echo","checks":{'
    calls = fake_model(monkeypatch, lambda i, listed: broken if i == 1 else response(listed))
    a, b = await asyncio.gather(*(advice.recommend(QUERY, generate=True) for _ in range(2)))
    assert len(calls) == 2 and calls[0][1] == calls[1][1] and calls[0][0] != calls[1][0]
    assert 'do-not-echo' not in calls[1][0] + caplog.text
    assert a['rows'] == b['rows'] and len(a['rows']) == 1
    assert sum(x['currentUsage'].get('total_tokens', 0) for x in (a, b)) == 200
    cached = await advice.recommend(QUERY, generate=True)
    assert cached['cached'] and cached['usage']['calls'] == 2 and len(calls) == 2
    assert not cached['currentUsage']


@pytest.mark.asyncio
@pytest.mark.parametrize('first,second', [('bad', 'bad'), ('empty', 'bad'), ('bad', 'empty')])
async def test_format_retry_and_second_opinion_share_one_budget(corpus, monkeypatch, first, second):
    def replies(i, listed):
        if (first, second)[i-1] == 'bad':
            return '{"checks":{},"visits":['
        return {'checks': dict.fromkeys(listed, '0'), 'visits': []}

    calls = fake_model(monkeypatch, replies)
    result = await advice.recommend(QUERY, generate=True)
    assert len(calls) == 2 and result['currentUsage']['total_tokens'] == 200
    assert not result['rows']
    assert ('独立复核' in calls[1][0]) == (first == 'empty')
    assert bool(result['error']) == (second == 'bad')
    assert (await advice.recommend(QUERY))['cached'] == (second == 'empty')


@pytest.mark.asyncio
async def test_provider_errors_are_not_retried_as_bad_json(corpus, monkeypatch):
    def denied(i, listed):
        raise ValueError(service.INSUFFICIENT_BALANCE)

    calls = fake_model(monkeypatch, denied)
    result = await advice.recommend(QUERY, generate=True)
    assert result['error'] == service.INSUFFICIENT_BALANCE and len(calls) == 1
    assert not (await advice.recommend(QUERY))['cached']
