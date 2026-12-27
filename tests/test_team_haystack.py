"""Use the optional production retriever on unrelated corpora, without downloads or providers."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import os

import pytest

from src import team_haystack as hs, team_retrieval as retrieval


@pytest.fixture
def collection(monkeypatch):
    monkeypatch.setenv('DNEWS_TEAM_HAYSTACK', '1')
    monkeypatch.setenv('DNEWS_TEAM_LOCAL_MODELS', '1')
    monkeypatch.setenv('HAYSTACK_TELEMETRY_ENABLED', 'False')
    docs, pairs = [], []
    for n, title in enumerate(('ocean tide', 'soil moisture', 'orchard calibration', 'leaf color',
                               '光纤应变传感 optical fiber calibration', 'quartz pressure')):
        pair = ('lab-' + str(n % 4), f'https://example.org/work/{n}')
        row = dict(id=pair[0], url=pair[1], facts=[])
        docs.append(retrieval.Document(title, pair[1], teams=[row]))
        pairs.append(pair)
    # A non-eligible library record can be retrieved but must never get a team vote.
    docs.append(retrieval.Document('光纤应变传感 optical fiber', 'https://example.org/note'))
    request = dict(title='光纤传感', goal='fiber strain', indicators={'a': 'calibration', 'b': '应变系数'},
                   conditions={'b': ['低温环境']})
    return docs, request, pairs


def test_real_fusion_does_not_enlarge_or_rewrite_pool(collection, monkeypatch):
    pytest.importorskip('haystack')
    docs, request, pairs = collection
    frozen = deepcopy(collection)
    calls = []

    def encode(questions, documents):
        calls.append((questions, documents))
        return [[.01, .2, .4, .1, .99, .26, .9]]

    monkeypatch.setattr(hs.local, 'similarity', encode)
    order, info = hs.supplement(docs, request, pairs, embedding=True)
    assert info['active'] and info['changed'] > 0 and info['documents'] == len(docs)
    assert info['lexicalMatches'] >= 2 and info['candidates'] == len(pairs)
    assert '低温环境' in calls[0][0][0]
    assert '光纤应变传感' in calls[0][1][4]
    assert sorted(order) == sorted(pairs) and order.index(pairs[4]) < pairs.index(pairs[4])
    assert frozen == collection and os.environ['HAYSTACK_TELEMETRY_ENABLED'] == 'False'
    assert hs.supplement(docs, request, pairs, embedding=True) == (order, info)


def test_cached_store_refreshes_and_parallel_tasks_are_isolated(collection, monkeypatch):
    pytest.importorskip('haystack')
    docs, request, pairs = collection
    monkeypatch.setattr(hs.local, 'similarity', lambda q, ts: [[i / 10 for i, _ in enumerate(ts)]])
    other = deepcopy(docs)
    other[4].title = '无关材料'
    def query(i):
        return hs.supplement((docs, other)[i % 2], request, pairs, embedding=True)
    expected = [query(0), query(1)]
    assert expected[0][1]['active'] and expected[1][1]['active']
    assert expected[0][1]['lexicalMatches'] == expected[1][1]['lexicalMatches'] + 1
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(query, range(6))) == expected * 3


@pytest.mark.parametrize('dense', [None, [], [[float('nan')] * 7], [[1., 2.]], [[float('inf')] * 7]])
def test_bad_vectors_preserve_original_order(dense, collection, monkeypatch):
    docs, request, pairs = collection
    monkeypatch.setattr(hs.local, 'similarity', lambda *a: dense)
    order, info = hs.supplement(docs, request, pairs, embedding=True)
    assert order == pairs and not info['active']


def test_lost_package_or_invalid_binding_never_drops_a_team(collection, monkeypatch, caplog):
    docs, request, pairs = collection
    monkeypatch.setattr(hs.local, 'similarity', lambda q, ts: [[i / 10 for i, _ in enumerate(ts)]])
    with monkeypatch.context() as patch:
        def missing():
            raise ImportError('do not log task contents')
        patch.setattr(hs, '_index', missing)
        order, info = hs.supplement(docs, request, pairs, embedding=True)
        assert order == pairs and not info['active']
        assert 'do not log' not in caplog.text
    pytest.importorskip('haystack')
    docs[-1].teams.append(docs[0].teams[0])
    order, info = hs.supplement(docs, request, pairs, embedding=True)
    assert order == pairs and not info['active']


def test_disabled_or_single_indicator_never_initializes(collection, monkeypatch):
    docs, request, pairs = collection
    monkeypatch.setattr(hs.local, 'similarity', lambda *a: pytest.fail('unnecessary model call'))
    for enabled, embedded, query in (
        ('0', True, request), ('1', False, request), ('1', True, {**request, 'indicators': {'k': 'calibration'}}),
    ):
        monkeypatch.setenv('DNEWS_TEAM_HAYSTACK', enabled)
        order, info = hs.supplement(docs, query, pairs, embedding=embedded)
        assert order is pairs and not info['active']


def test_generic_word_overlap_cannot_displace_platform_evidence():
    request = dict(title='高速相机标定', goal='检验高速相机成像误差',
                   indicators={'k': '长时间标定误差', 'm': '采样频率'})
    native = ['a', 'b', 'c', 'd']
    bindings = {k: ('高速相机标定', dict(title=title, facts=[])) for k, title in zip(native, (
        '高速相机成像误差', '水位记录仪', '基准电压', '高速相机标定与成像误差'))}
    order, attempts, supported = hs._guard_order(native, ['b', 'd', 'c', 'a'], bindings, request)
    assert attempts == 2 and supported == 1
    assert order == ['a', 'd', 'b', 'c']


def test_lexical_spans_are_edition_specific_and_removed_on_refresh(collection, monkeypatch):
    pytest.importorskip('haystack')
    docs, request, pairs = collection
    monkeypatch.setattr(hs.local, 'similarity', lambda q, ts: [[i / 10 for i, _ in enumerate(ts)]])
    extra = {pairs[1]: ('optical fiber calibration in the field',)}
    _, metadata = hs.supplement(docs, request, pairs, embedding=True, passages=extra)
    _, native = hs.supplement(docs, request, pairs, embedding=True)
    assert metadata['withPaperPassages'] == 1 and native['withPaperPassages'] == 0
    assert metadata['lexicalMatches'] == native['lexicalMatches'] + 1
    # Two bindings in the same retrieval bucket disagree about the paper version.
    docs[1].teams.append(docs[3].teams.pop())
    _, grouped = hs.supplement(docs, request, pairs, embedding=True, passages=extra)
    assert grouped['withPaperPassages'] == 0
