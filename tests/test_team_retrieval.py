"""Local ranking, evidence scope, confidentiality, traceability and cache behaviour."""
from pathlib import Path
import sqlite3

import pytest

from src import judgment_team_fit as fit
from src import team_local_rank as local, team_metric_scope as scope, team_retrieval as ret


def request(title='双环微腔漂移补偿', indicator='双环漂移读数一致'):
    return {'title': title, 'goal': '同一激励下复测', 'indicators': {'new': indicator}}


def card(key, kind='team'):
    return {'id': key, 'name': '卡片' + key, 'country': '中国', 'collaborationScope': kind, 'aliases': []}


def work(key, title='双环微腔漂移补偿', url='https://doi.org/10.1234/alpha', **kw):
    return {'id': key, 'name': '卡片' + key, 'url': url, 'grade': 'B', 'title': title,
            'domestic': True, 'origin': False, 'registered': False, 'topics': [], 'paperGroup': False,
            'facts': [{'kind': 'excerpt', 'text': '已搭建双环微腔测试台并测量漂移。'}], **kw}


def project(title='双环微腔调试与漂移补偿', role='主持'):
    return {'source': 'https://lab.example.edu/people/1', 'role': role, 'title': title, 'proof': '立项公示'}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv('DNEWS_TEAM_LOCAL_MODELS', '0')


def test_bm25_works_without_models_and_without_a_preset():
    cards = {k: card(k) for k in ('a', 'z')}
    a = work('a', '异构计算', 'https://example.org/a', facts=[{'kind': 'record', 'text': '用于推理的架构'}])
    z = work('z')
    ranked, meta, _ = ret.retrieve([a, z], [], cards, {}, request(), '')
    assert ranked == [z, a]
    assert not meta['embedding'] and not meta['reranked']
    assert ret.retrieve([z, a], [], cards, {}, request(), '')[0] == [z, a]
    # No preset topic or technology vocabulary in either language is required.
    assert ret._bm25([ret.Document('dualring', 'u')], ['dualring'], request('dualring'))[0][0] > 0


def test_vector_semantics_and_cross_encoder_both_influence_selection(monkeypatch):
    cards = {str(i): card(str(i)) for i in range(24)}
    rows = [work(k, 'Novel component ' + k, 'https://example.org/' + k,
                 facts=[{'kind': 'record', 'text': 'device readout'}]) for k in cards]
    seen = []
    def vectors(queries, texts):
        assert '双环' in queries[0]
        return [[1. if 'component 23\n' in s else .4 for s in texts] for _ in queries]
    def cross(pairs):
        seen.extend(pairs)
        return [4. if 'component 23\n' in text else -7. for _, text in pairs]
    monkeypatch.setattr(local, 'similarity', vectors)
    monkeypatch.setattr(local, 'rerank_pairs', cross)
    order, stats, _ = ret.retrieve(rows, [], cards, {}, request(), '')
    assert order[0]['id'] == '23'
    assert stats['embedding'] and stats['reranked'] == len(seen) == 21
    assert all('卡片' not in text for pair in seen for text in pair)


def test_evidence_identity_link_and_project_never_make_individual_a_team():
    person, team, other = card('a', 'person'), card('b'), card('c')
    person.update(parentId='c', publicProfile={'projects': [project()]})
    catalog = {r['id']: r for r in (person, team, other)}
    # The individual and team b cite the exact same DOI. Team c merely shares a parent link.
    rows = [work('b'), work('c', url='https://example.org/b')]
    papers = {'p': {'title': '双环微腔漂移补偿', 'kind': 'paper', 'url': 'https://doi.org/10.1234/ALPHA',
                    'source_excerpt': True, 'evidence_text': '已搭建双环微腔测试台并测量漂移。'}}
    ranked, stats, background = ret.retrieve(rows, [work('a', attributed=True)], catalog, papers, request(), '')
    assert {r['id'] for r in ranked} == {'b', 'c'}
    assert stats['projects'] == stats['people'] == stats['papers'] == 1
    assert stats['documents'] == 3  # one paper, one independent result, one project
    assert list(background) == [('b', rows[0]['url'])]
    assert background['b', rows[0]['url']][0]['kind'] == 'authorProject'
    assert 'a' not in {r['id'] for r in ranked}
    person['publicProfile']['projects'] = [project(role='主页列出，分工未说明')]
    assert ret.retrieve(rows, [work('a', attributed=True)], catalog, papers, request(), '')[2] == {}


def test_rare_part_of_compound_measurement_is_a_lead_only():
    who = card('one', 'person')
    row = work('one', 'Peripheral tracking', attributed=True, facts=[
        {'text': 'Tracing of MMIO transactions on a PCIe board.', 'kind': 'excerpt'}])
    req = request('周期级仿真', '总仿真周期和 MMIO 事务数')
    ranked, info, _ = ret.retrieve([], [row], {'one': who}, {}, req, '')
    assert ranked == []
    assert info['leads'][0]['term'] == 'MMIO' and info['leads'][0]['indicator'] == 'new'
    row['attributed'] = False
    assert not ret.retrieve([], [row], {'one': who}, {}, req, '')[1]['leads']


def test_private_notes_invalid_urls_and_weak_records_are_excluded():
    catalog = {'a': {**card('a'), 'privateNote': 'PERSONAL', 'publicProfile': {'projects': [
        {**project('PRIVATE'), 'source': 'javascript:void(0)'},
        {**project('PRIVATE'), 'proof': ''}, {**project('PRIVATE'), 'source': 'https://x:secret@example.org'}]}}}
    papers = {'p': {'kind': 'paper', 'source_excerpt': False, 'title': '公开题录',
                    'url': 'https://example.org/pub', 'evidence_text': 'PRIVATE'},
              'n': {'kind': 'news', 'title': 'PRIVATE', 'url': 'https://example.org/news'}}
    rows = [work('a', 'PRIVATE', grade='C'), work('a', 'PRIVATE', grade='internal')]
    docs = ret.corpus(rows, [], catalog, papers)
    assert len(docs) == 1 and docs[0].text() == '公开题录'


def test_offline_feature_cache_skips_repeated_inference_and_does_not_store_text(tmp_path, monkeypatch):
    np = pytest.importorskip('numpy')
    monkeypatch.setenv('DNEWS_TEAM_LOCAL_MODELS', '1')
    monkeypatch.setenv('DNEWS_TEAM_INDEX', str(tmp_path))
    monkeypatch.setattr(local, '_assets', lambda key: ())
    calls = []
    def infer(key, assets, item):
        calls.append(item)
        return np.full(384 if key == 'embedding' else 1, .25, dtype='<f4')
    monkeypatch.setattr(local, '_infer', infer)
    for _ in range(2):
        assert local.similarity(['SENSITIVE'], ['public title']) == [[24.]]
        assert local.rerank_pairs([('SENSITIVE', 'public title')]) == [.25]
    assert len(calls) == 3 and calls[:2] == [('query: SENSITIVE',), ('passage: public title',)]
    local.similarity(['SENSITIVE'], ['changed passage'])
    assert len(calls) == 4
    assert b'SENSITIVE' not in (tmp_path / 'features.sqlite').read_bytes()


def test_models_missing_and_inference_failure_remain_local(monkeypatch, tmp_path):
    monkeypatch.setenv('DNEWS_TEAM_LOCAL_MODELS', '1')
    monkeypatch.setenv('DNEWS_TEAM_MODEL_DIR', str(tmp_path))
    assert local.similarity(['test'], ['doc']) is None
    assert local.rerank_pairs([('test', 'doc')]) is None
    monkeypatch.setattr(local, '_predict', lambda *a: (_ for _ in ()).throw(RuntimeError('failure')))
    assert local.similarity(['test'], ['doc']) is None
    assert not list(tmp_path.iterdir())


def test_short_screen_cannot_cite_unseen_facts_or_disclose_leads():
    facts = [{'kind': 'excerpt', 'text': '论文共同署名。' + 'a' * 97 + str(i)} for i in range(10)]
    facts += [{'kind': 'record', 'text': '仅限同一测试场景。'}, {'kind': 'experiment', 'text': '搭建测试台定位双环漂移。'}]
    data = {'sources': {'9': work('z', facts=facts)}, 'request': request(),
            'retrieval': {'leads': [{'name': 'PRIVATE'}]}}
    doc = fit._screen_document(data, '9')
    assert len(doc['facts']) == 6 and {'11', '12'} <= set(doc['facts'])
    assert 'PRIVATE' not in fit.screen_prompt(data, ['9'])
    missing = next(k for k in fit._document(data['sources']['9'])['facts'] if k not in doc['facts'])
    proposal = {'items': {'9': ['M', ['new'], [missing], '构建双环测试台']}}
    assert fit.assessments(proposal, data, ['9']) == {}
    proposal['items']['9'][2] = ['12']
    assert fit.assessments(proposal, data, ['9'])['9']['facts'] == ['12']


def test_totals_and_sweeps_require_corresponding_evidence():
    row = work('z', facts=[{'kind': 'excerpt', 'text': 'Reduced total on-core logging cycles and CPU time.'}])
    assert scope.gap('总仿真周期和 MMIO 写事务数', row)
    assert scope.gap('输出长度增加时收益不反转', row)
    assert not scope.gap('重建日志与原始日志一致', row)
    row['facts'][0]['text'] = 'Total simulation cycles measured across different message lengths.'
    assert not scope.gap('总仿真周期和 MMIO 写事务数', row)
    assert not scope.gap('输出长度增加时收益不反转', row)
    assert scope.gap('端到端有效带宽', row)
    row['facts'][0]['text'] = 'Measured end-to-end effective bandwidth.'
    assert not scope.gap('端到端有效带宽', row)


def test_reference_does_not_gain_unsupported_direct_measures():
    req = request()
    req['indicators'].update(energy='整机能耗', series='参数数量增加时收益不反转')
    data = {'request': req, 'retrieval': {}, 'sources': {'1': work('a', domestic=False)}}
    answer = {'items': {'1': ['D', ['new', 'energy', 'series'], ['1'], '复测双环微腔']}}
    assert fit.assessments(answer, data, ['1'])['1']['indicators'] == ['new']
    answer['items']['1'][1] = ['energy']
    assert fit.assessments(answer, data, ['1']) == {'1': None}
