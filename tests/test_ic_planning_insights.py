"""The opportunity list must work without a preset direction or any network access."""
import asyncio
from datetime import date
import json

from fastapi import HTTPException
import pytest

from src import analysis_connection, ic_judgment, ic_planning_analysis as briefs, ic_problem_discovery as search
from src import discovery, ic_topic_scope, task_matching
from src.web import ic_judgment as api


@pytest.fixture
def library(tmp_path, monkeypatch):
    db = tmp_path / 'items.sqlite'
    monkeypatch.setenv('DNEWS_RESEARCH_DOMAIN', 'ic')
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(db))
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(tmp_path / 'private.sqlite'))
    monkeypatch.setenv('DNEWS_WORK_DIR', str(tmp_path / 'work'))
    monkeypatch.setattr(ic_judgment, 'today', lambda: date(2027, 2, 28))
    monkeypatch.setattr(analysis_connection, 'status', lambda: {
        'model': 'test-model', 'base_url': 'https://local.test/api', 'key_configured': True})
    return db


NEWS = 'We found spectral distortion in quartz resonators when the cryostat temperature changes.'
PAPER = 'Quartz resonators show spectral distortion. We report a controlled cryostat measurement protocol.'


def record(key, kind='news', text=NEWS, day='2027-02-26'):
    return {'id': key, 'date': day, 'title': 'Quartz resonators spectral distortion ' + key,
            'kind': kind, 'source': 'Public material', 'url': 'https://materials.test/' + key,
            'evidence_text': text, 'assignments': []}


def candidate():
    seed, paper = record('dispatch'), record('study', 'paper', PAPER)
    papers = search._paper_index([paper], '2027-02-28')
    return next(search._candidates({'dispatch': seed}, papers, '2027-02-22'))


def suggestion():
    return {
        'group': 'A', 'question': '温控能否减轻石英谐振器频谱失真？', 'status': 'test',
        'value': '判断是否要加温控环节。', 'why': '报道有失真，论文提供受控量测方案。',
        'fit': '需要确认测试环境。', 'hypothesis': '稳定温度可能减少失真。',
        'baseline': '同一器件，不加温控。', 'steps': ['确认环境', '逐步控温', '记录频谱'],
        'criteria': ['温漂', '失真幅度', '重复性'], 'stop': '温控无收益时暂停。', 'caveat': '应用场景有差异。',
        'citations': [{'ref': 'A1', 'passage': '1', 'quote': 'spectral distortion in quartz resonators', 'supports': '发现失真。'},
                      {'ref': 'A2', 'passage': '1', 'quote': 'controlled cryostat measurement protocol', 'supports': '量测方案。'}],
    }


@pytest.fixture
def prepared(library, monkeypatch):
    bundle = search._bundle(candidate(), {}, {})
    metrics = {'tasks': 0, 'current': {'from': '2027-02-22', 'to': '2027-02-28'}, 'previous': {}}
    data = {'days': 7, 'bundles': [bundle], 'tasks': [], 'reviews': {}, 'metrics': metrics}
    monkeypatch.setattr(search, 'prepare', lambda days: {**data, 'days': days})
    return data


@pytest.fixture
def model(monkeypatch):
    calls = []
    async def complete(prompt, **kwargs):
        calls.append((prompt, kwargs))
        return json.dumps({'rows': [suggestion()]}, ensure_ascii=False)
    monkeypatch.setattr(analysis_connection, 'complete', complete)
    return calls


def test_unknown_topic_enters_from_collected_news_and_an_older_paper(library, monkeypatch):
    def item(row):
        return dict(content_type=row['kind'], url=row['url'], source=row['source'], title=row['title'],
                    published_at=row['date'], abstract_text=row['evidence_text'], news_genre='署名报道')
    rows = [record('dispatch'), record('paper', 'paper', PAPER, '2025-01-01')]
    discovery.upsert_items([item(x) for x in rows], origin='collected', db_path=library)
    monkeypatch.setattr(search.ic_planning, 'PLANS', library.with_name('no-presets.json'))
    data = search.prepare(7)
    assert data['metrics']['unassigned'] == 1
    match = next(b for b in data['bundles'] if b['sources'][0]['title'] == rows[0]['title'])
    assert not match['topic'] and match['sources'][1]['title'] == rows[1]['title']
    assert match['current'] == 1 and match['previous'] == 0


def test_public_evidence_excludes_duplicates_titles_private_notes_and_future_dates():
    row = record('paper', 'paper', PAPER)
    title_only = {**record('title', 'paper'), 'evidence_text': 'Quartz resonators spectral distortion title'}
    papers = search._paper_index([row, {**row, 'id': 'duplicate'}, title_only,
                                  record('future', 'paper', PAPER, '2030-01-01'),
                                  {**record('local', 'paper'), 'url': 'http://127.0.0.1/report'},
                                  {**record('review', 'paper'), 'review': {'reason': '排除'}},
                                  {**record('manual', 'paper'), 'source_excerpt': False}], '2027-02-28')
    assert len(papers[0]) == 3
    results, _ = search._match(record('dispatch'), papers)
    assert len(results) == 1 and results[0][1]['url'] == row['url']
    assert not search._has_text(title_only)


def test_paper_first_needs_two_distinct_papers_and_cannot_claim_news(prepared):
    recent = record('paper-a', 'paper', NEWS)
    prior = record('paper-b', 'paper', PAPER, '2023-05-05')
    index = search._paper_index([recent, prior], '2027-02-28')
    candidates = list(search._candidates({}, index, '2027-02-22'))
    assert len(candidates) == 1
    bundle = search._bundle(candidates[0], {}, {})
    prepared['bundles'] = [bundle]
    rows, skipped = briefs.validate(json.dumps({'rows': [suggestion()]}), prepared)
    assert rows[0]['status'] == 'check' and not skipped
    assert all(c['kind'] == 'paper' for c in rows[0]['citations'])


def test_private_markers_do_not_leave_workbench(prepared):
    prepared['reviews'] = {'rtl': {'demand': 'PRIVATE_DEMAND', 'constraint': 'PRIVATE_BUDGET'}}
    prepared['bundles'][0]['profile'] = {
        'tasks': [{'assigned': True, 'title': 'PRIVATE_TITLE', 'owners': ['PRIVATE_NAME'], 'matches': ['quartz'],
                   'registered': 0, 'indicators': [{'label': 'PRIVATE_INDICATOR', 'publicLabel': '',
                   'basis': 'PRIVATE_RESULT', 'status': '未见公开', 'example': ''}]}],
        'documents': [{'kind': '以往研究方向', 'name': 'PRIVATE_NAME', 'line': 'PRIVATE_TEXT', 'terms': ['quartz']}]}
    prompt = briefs.prompt(prepared)
    assert 'PRIVATE_' not in prompt and 'https://materials.test/' not in prompt
    assert 'quartz' in prompt and '未见公开' in prompt and NEWS in prompt


def test_unrelated_task_with_same_topic_never_counts_as_a_research_basis(monkeypatch):
    from src import ic_problem_routing as routing
    task = {'id': 'a', 'topic': 'rtl', 'origin': '', 'lead': '', 'assigned': True,
            'title': 'Vega resonance prediction', '_query': 'Vega resonance prediction',
            'indicators': [{'id': 'v', 'label': 'Vega resonance prediction'}]}
    monkeypatch.setattr(routing.local, 'similarity', lambda queries, passages: [[.84]])
    monkeypatch.setattr(routing.local, 'rerank_pairs', lambda pairs: [2.4] * len(pairs))
    pair = {'seedText': 'memory', 'paperText': 'memory', 'topic': 'rtl'}
    assert not routing._links([pair], [task])
    pair = {'seedText': 'Vega resonance', 'paperText': 'Vega resonance response', 'topic': ''}
    _, matched = routing._links([pair], [task])[0]
    assert matched['assigned'] and not matched['sameTopic'] and matched['focusId'] == 'v'
    monkeypatch.setattr(routing.local, 'rerank_pairs', lambda pairs: [-7.0])
    assert not routing._links([pair], [task])


def test_verbatim_quote_is_retrieved_locally_by_source_and_span(prepared):
    row = suggestion()
    rows, skipped = briefs.validate(json.dumps({'rows': [row]}), prepared)
    assert not skipped
    assert [cite['quote'] for cite in rows[0]['citations']] == [NEWS, PAPER]
    for quote in briefs._passages(NEWS * 6 + ' … ' + PAPER * 4).values():
        assert ' … ' not in quote and len(quote) <= 190
        assert quote in NEWS * 6 or quote in PAPER * 4
    row['citations'][0]['passage'] = '99'
    exclusions = {}
    rows, skipped = briefs.validate(json.dumps({'rows': [row, suggestion()]}), prepared, exclusions)
    assert len(rows) == skipped == 1 and exclusions == {'引文与原文不符': 1}


def test_quote_context_recovers_clipped_words_and_excludes_feed_footer(prepared):
    text = 'First sentence. Verification engineers face a difficult tradeoff. » read more'
    restored = briefs._quote_context('ation engineers face a difficult tradeoff. » read more', text)
    assert restored == 'Verification engineers face a difficult tradeoff.' and restored in text
    more = record('extra', 'paper', PAPER)
    more['title'] = 'QuartzTool: A study'
    prepared['bundles'][0]['sources'].append(search._source(more, 500))
    raw = {**suggestion(), 'fit': '待核实 A3 的 QuartzTool 数据集。A1 与 A2。'}
    rows, _ = briefs.validate(json.dumps({'rows': [raw]}), prepared)
    shown = briefs._reading_copy(prepared, {'rows': rows})['rows'][0]
    assert shown['resources'][0]['url'] == more['url']
    assert shown['fit'] == '待核实补充论文的 QuartzTool 数据集。相关报道与所引论文。'
    assert len(shown['citations']) == 2


@pytest.mark.parametrize('fault', ['group', 'ref', 'quote', 'number', 'criteria', 'link', 'steps', 'name', 'wrong-group', 'missing-quote'])
def test_invalid_citations_and_incomplete_plans_are_rejected(prepared, fault):
    row = suggestion()
    if fault == 'ref':
        row['citations'][1]['ref'] = 'A1'
    elif fault == 'wrong-group':
        row['citations'][1]['ref'] = 'B2'
    elif fault == 'missing-quote':
        row['citations'][0].pop('quote')
    elif fault == 'name':
        row['why'] = '固件 printf 日志增加仿真开销。'
    elif fault == 'quote':
        row['citations'][1]['quote'] = 'invented quote never found in the paper'
    elif fault == 'number':
        row['why'] += '性能提升98.7%。'
    elif fault == 'link':
        row['value'] = 'https://untrusted.test/hallucination'
    else:
        row[fault] = None
    with pytest.raises(ValueError, match='未通过'):
        briefs.validate(json.dumps({'rows': [row]}), prepared)
    good = suggestion()
    good['url'] = 'https://untrusted.test/hallucination'
    rows, skipped = briefs.validate(json.dumps({'rows': [row, good, good]}), prepared)
    assert skipped == 2 and len(rows) == 1 and 'untrusted' not in str(rows)


def generate(days=7):
    return asyncio.run(api.generate_insights(api.InsightRequest(days=days, version=api.planning_insights(days)['version'])))


def test_reading_or_reusing_a_brief_does_not_spend_tokens(prepared, model):
    assert api.planning_insights(7)['report'] is None and not model
    result = generate()
    assert not result['stale'] and len(model) == 1
    assert len(ic_judgment.tasks()) == len(task_matching.load_pilot()['tasks'])
    assert generate()['report'] == result['report'] and len(model) == 1
    assert api.planning_insights(30)['report'] is None
    assert 'thinking' not in model[0][1]['policy_overrides']
    with briefs._LOCKS[7]:
        assert api.planning_insights(7)['running']
        with pytest.raises(HTTPException) as error:
            generate()
        assert error.value.status_code == 409
    assert len(model) == 1


def test_stale_or_failed_generation_does_not_replace_last_good_result(prepared, model, monkeypatch):
    previous = generate()['report']
    prepared['reviews']['rtl'] = {'version': 1}
    prepared['bundles'][0]['sources'][0]['title'] += ' corrected'
    assert api.planning_insights(7)['stale']
    with pytest.raises(briefs.AnalysisConflict):
        asyncio.run(briefs.generate(7, previous['version']))
    assert len(model) == 1

    async def expired(*args, **kwargs):
        prepared['reviews']['rtl']['version'] = 2
        prepared['bundles'][0]['sources'][0]['title'] += ' updated'
        return json.dumps({'rows': [suggestion()]})
    monkeypatch.setattr(analysis_connection, 'complete', expired)
    with pytest.raises(HTTPException) as error:
        generate()
    assert error.value.status_code == 409
    async def broken(*args, **kwargs):
        raise ValueError('连接超时')
    monkeypatch.setattr(analysis_connection, 'complete', broken)
    with pytest.raises(HTTPException, match='连接超时'):
        generate()
    assert api.planning_insights(7)['report'] == previous and not briefs._LOCKS[7].locked()


def test_missing_key_or_evidence_never_calls_service(prepared, model, monkeypatch):
    monkeypatch.setattr(analysis_connection, 'status', lambda: {'model': '', 'base_url': '', 'key_configured': False})
    with pytest.raises(HTTPException, match='模型服务'):
        generate()
    prepared['bundles'] = []
    with pytest.raises(HTTPException, match='缺少'):
        generate()
    assert not model


def test_confirm_standalone_task_then_archive_without_modifying_catalog(prepared, model):
    result = generate()
    row = result['report']['rows'][0]
    body = api.InsightTask(days=7, version=result['version'], topic='independent',
                           title=row['question'], goal=row['hypothesis'], criteria=row['criteria'])
    task = api.create_insight_task(row['id'], body)
    assert task['topic'] == 'insight-' + row['id'] and task['topic'] not in ic_topic_scope.names()
    assert task['planning']['baseline'] == row['baseline'] and task['planning']['steps'] == row['steps']
    assert task['planning']['papers'][0]['quote'] in PAPER
    context = ic_judgment.task_config(task['id'])
    assert context['owners'] == [] and context['indicators'] == ['criterion-1', 'criterion-2', 'criterion-3']
    prepared['tasks'].append({'id': task['id'], 'topic': task['topic'], 'lead': task['topic'],
                              'title': task['title'], 'assigned': False})
    prepared['metrics']['tasks'] += 1
    board = api.planning_insights(7)
    assert not board['stale'] and board['linked'][row['id']]['id'] == task['id']
    with pytest.raises(HTTPException, match='已转任务'):
        api.create_insight_task(row['id'], body.model_copy(update={'topic': 'rtl', 'title': '换名重复'}))
    assert ic_judgment.compare(task, True)['task']['topic'] == task['topic']
    with pytest.raises(ValueError):
        ic_judgment.save_task_config(task['id'], {**context, 'topic': 'insight-unrelated'})
    ic_judgment.save_task_config(task['id'], {**context, 'topic': 'rtl'})
    assert ic_judgment.task_config(task['id'])['topic'] == 'rtl'
    with pytest.raises(ValueError):
        ic_judgment.create_task({**body.model_dump(), 'topic': task['topic'], 'owners': []})


def test_confirm_requires_current_snapshot_and_respects_holds(prepared, model):
    prepared['bundles'][0]['topic'] = 'rtl'
    prepared['reviews']['rtl'] = {'hold': True}
    first = generate()
    row = first['report']['rows'][0]
    form = api.InsightTask(days=7, version=first['version'], topic='independent', title=row['question'],
                           goal=row['hypothesis'], criteria=row['criteria'])
    with pytest.raises(HTTPException, match='暂缓'):
        api.create_insight_task(row['id'], form)
    prepared['reviews'].clear()
    with pytest.raises(HTTPException, match='变更'):
        api.create_insight_task(row['id'], form)
    second = generate()
    task = api.create_insight_task(row['id'], form.model_copy(update={'version': second['version'], 'topic': 'rtl'}))
    assert task['topic'] == 'rtl'
    with pytest.raises(HTTPException, match='已有相同任务'):
        api.create_insight_task(row['id'], form.model_copy(update={'version': second['version'], 'title': '再次拟定'}))
