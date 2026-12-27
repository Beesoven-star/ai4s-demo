"""Selection must be about the evidence, not a task ID or a position in the prompt."""
from collections import Counter
import json
from itertools import combinations
import random
import pytest

from src import judgment_selection as selection, judgment_team_fit as fit
from src.web import ic_judgment as api
from tests.test_judgment_team_fit import case, work as card_work


def work(key, text, *, owner=None, domestic=True, **kw):
    return dict({'id': owner or key, 'name': '单位' + (owner or key), 'origin': False, 'registered': False,
                 'title': '独立试验' + key, 'url': 'https://example.org/paper/' + key, 'grade': 'A', 'date': '2026',
                 'facts': [{'kind': 'excerpt', 'text': text}], 'paperGroup': False, 'domestic': domestic}, **kw)


def data(labels, records):
    return {'request': {'title': '多项独立测量', 'goal': '复核各项读数', 'indicators': labels},
            'sources': records, 'retrieval': {}}


def proposal(key, label, why):
    return {'source': key, 'group': 'priority', 'facts': ['1'], 'role': '核对原始记录', 'why': why,
            'check': '核实试验配置', 'links': [{'indicator': label, 'facts': ['1'], 'use': '核对原始测量读数'}]}


def review(sample, payload):
    keys = {item['source'] for item in payload}
    groups, omitted = fit.validate({'teams': payload}, sample, keys, keys)
    report = fit._qualify({'groups': groups, 'omitted': omitted}, sample)
    assert fit._qualify(report, sample) == report
    return report


def test_same_team_second_work_can_earn_a_place_at_the_first_screen():
    records = [work('0', '实测夹具残差为 8 μm。', owner='first', registered=True)]
    records += [work(str(i), '实测夹具残差为 7 μm。') for i in range(1, 25)]
    records += [work('25', '实测轨迹偏移为 4 mm。', owner='first'),
                work('26', '实测标尺厚度为 4 mm。', paperGroup=True)]
    req = data({'a': '夹具残差 < 6 μm', 'b': '轨迹偏移 < 6 mm', 'c': '标尺厚度 < 6 mm'}, {})['request']
    inventory = fit._inventory(records, req)
    sample = data(req['indicators'], {str(i): r for i, r in enumerate(inventory)})
    selected = [sample['sources'][k]['url'] for k in fit.reading_set(sample)]
    assert len(selected) == 10 and records[0]['url'] in selected and records[-2]['url'] in selected
    assert records[-1]['url'] not in selected


@pytest.mark.asyncio
async def test_equal_grades_choose_complementary_evidence_under_fixed_budget(monkeypatch):
    grades = {}

    async def classify(_data, chosen, _usage):
        return {k: grades[k] for k in chosen}

    monkeypatch.setattr(fit, '_assess_batch', classify)
    for b, c in combinations(range(8), 2):
        targets = ['a'] * 8
        targets[b], targets[c] = 'b', 'c'
        grades = {str(i): {'kind': 'D', 'indicators': [x], 'facts': ['1'], 'operation': '记录读数'}
                  for i, x in enumerate(targets)}
        rows = {k: work(k, '实测量' + v['indicators'][0] + '为 3 mm。') for k, v in grades.items()}
        sample = data({x: '量' + x + ' < 4 mm' for x in 'abc'}, rows)
        chosen = await fit.evaluate(sample, list(grades), Counter())
        top_four = [str(i) for i in range(8) if i not in (b, c)][:4]
        assert len(chosen) == 6 and set(chosen) == {str(b), str(c), *top_four}
        assert {code for x in chosen.values() for code in x['indicators']} == set('abc')


@pytest.mark.asyncio
async def test_grade_and_reference_budgets_are_separate(monkeypatch):
    entries = {str(i): work(str(i), '实测箱体温度。', domestic=i < 8) for i in range(11)}
    grades = {k: {'kind': 'M' if k in ('0','1') else 'D', 'facts': ['1'],
                  'indicators': ['y' if k in ('0','10') else 'x'], 'operation': '操作复查'} for k in entries}
    async def classify(_data, chosen, _usage):
        return {k: grades[k] for k in chosen}
    monkeypatch.setattr(fit, '_assess_batch', classify)
    sample = data({'x': '箱体温度', 'y': '环境温度'}, entries)
    result = await fit.evaluate(sample, list(entries), Counter())
    assert len(result) == 8 and not {'0', '1'}.intersection(result)
    assert {'8','10'} <= set(result)


@pytest.mark.parametrize('order', ['ab', 'ba'])
def test_one_card_keeps_each_distinct_work_and_its_own_proof(order):
    labels = {'a': '校准偏差 ≤ 4 μm', 'b': '冷却时长 < 9 ms'}
    proof = {'a': '实测校准偏差为 5 μm。', 'b': '测得冷却时长为 8 ms。'}
    case = data(labels, {k: work(k, proof[k], owner='same') for k in order})
    suggestions = [proposal(k, k, proof[k]) for k in order]
    report = review(case, suggestions)
    card, = report['groups']['priority']
    assert not report['omitted'] and not report['uncovered'] and not report['groups']['potential']
    assert len(card['contributions']) == 2
    combined, = report['portfolio']
    assert combined['id'] == 'same' and len(combined['steps']) == 2
    assert {step['source']['url'] for step in combined['steps']} == {r['url'] for r in case['sources'].values()}
    assert {link['indicator'] for link in card['links']} == set(labels)
    for entry in report['coverage']:
        source, = entry['sources']
        assert source['url'] == case['sources'][entry['indicator']]['url']
        assert entry['direct'] == ['单位same'] and not entry['partial']
        assert bool(source['cautions']) == (entry['indicator'] == 'a')
    # Losing one work in a cached report must not lend it the other's priority.
    case['sources']['b']['paperGroup'] = True
    downgraded = fit._qualify(report, case)
    assert downgraded['uncovered'] == [labels['b']]
    assert downgraded['coverage'][1]['partial'] == ['单位same']
    assert downgraded['coverage'][1]['sources'][0]['supportType'] == 'byline'
    assert [step['indicator'] for item in downgraded['portfolio'] for step in item['steps']] == ['a']
    del case['sources']['a']
    remaining = fit._qualify(downgraded, case)
    assert not remaining['groups']['priority'] and len(remaining['groups']['potential']) == 1
    assert not remaining['coverage'][0]['sources']
    assert not remaining['portfolio']


def test_final_portfolio_minimizes_contacts_after_quality_comparison_and_keeps_alternatives():
    labels = {'a': '定位残差 ≤ 6 μm', 'b': '回落时间 ≤ 9 ms', 'c': '复测周期 ≤ 4 s'}
    details = [('x', 'a', '实测定位残差为 5 μm。'), ('y', 'b', '实测回落时间为 8 ms。'),
               ('z', 'a', '实测定位残差为 6 μm。'), ('z', 'b', '实测回落时间为 7 ms。')]
    def report():
        sample = data(labels, {str(k): work(str(k), text, owner=owner)
                               for k, (owner, _, text) in enumerate(details)})
        return review(sample, [proposal(str(k), code, text) for k, (_, code, text) in enumerate(details)])
    first = report()
    assert [t['id'] for t in first['portfolio']] == ['z']
    assert len(first['groups']['priority']) == 3 and first['uncovered'] == [labels['c']]
    details[2] = ('z', 'a', '实测定位残差为 9 μm。')
    second = report()
    assert [t['id'] for t in second['portfolio']] == ['x', 'y']
    assert [s['indicator'] for t in second['portfolio'] for s in t['steps']] == ['a', 'b']
    assert len(second['coverage'][0]['sources']) == 2


@pytest.mark.parametrize('kind,target', [('M', 'observation'), ('B', 'environment'), ('D', 'direct')])
def test_partial_role_never_becomes_a_direct_assignment_on_reload(kind, target):
    proof = '测得夹具残差为 5 μm。'
    sample = data({'x': '夹具残差 ≤ 6 μm'}, {'k': work('k', proof)})
    chosen = {'k': {'assessment': fit._assessment(kind, {'x': ['1']}, '核对试验记录')}}
    record = fit._team(proposal('k', 'x', proof), sample, chosen, {'k'})
    groups = {'priority': [record], 'potential': [], 'reference': []}
    first = fit._qualify({'groups': groups}, sample)
    assert first == fit._qualify(first, sample)
    entry, = first['coverage']
    assert bool(entry['direct']) == (kind == 'D')
    assert entry['sources'][0]['supportType'] == target


def test_legacy_lists_have_to_resolve_to_indicator_specific_citations():
    row = work('1', '实测夹具残差为 3 μm。')
    row['facts'].append({'kind': 'excerpt', 'text': '实测回弹幅度为 5 mm。'})
    sample = data({'x': '夹具残差 < 4 μm', 'y': '回弹幅度 < 5 mm'}, {'1': row})
    answer = {'items': {'1': ['D', ['x','y'], ['1','2'], '逐项核验试验记录']}}
    grade = fit.assessments(answer, sample, ['1'])['1']
    assert grade['evidence'] == {'x':['1'], 'y':['2']}
    row['facts'][1]['text'] = '另一组试验的说明。'
    assert not fit.assessments(answer, sample, ['1'])


def test_same_url_not_counted_as_two_teams():
    label = '校准偏差 ≤ 4 μm'
    fact = '实测校准偏差为 5 μm。'
    first = work('a', fact)
    second = work('b', fact, url=first['url'])
    case = data({'k': label}, {'a': first, 'b': second})
    report = review(case, [proposal(k, 'k', fact) for k in 'ab'])
    assert len(report['groups']['priority']) == 1 and report['omitted'] == 1


def test_unrelated_multi_indicator_votes_cannot_lend_a_fact():
    def vote(codes, facts):
        return {'kind': 'D', 'facts': facts, 'indicators': codes, 'operation': '原始核验'}
    a = vote(['x'], ['1'])
    b = vote(['y'], ['2'])
    both = vote(['x','y'], ['1','2'])
    agreement = fit._agreement([a, b, both])
    row = work('x', '实测校准残差。')
    row['facts'].append({'kind': 'excerpt', 'text': '实测回弹幅度。'})
    case = data({'x': '校准残差', 'y': '回弹幅度'}, {'x': row})
    selected = {'x': {'assessment': agreement}}
    assert fit._team(proposal('x', 'x', '实测校准残差。'), case, selected, {'x'})
    assert not fit._team(proposal('x', 'y', '实测校准残差。'), case, selected, {'x'})


def test_role_evidence_maps_allow_multiple_indicators_without_mixing_facts():
    row = work('1', '实测校准残差。')
    row['facts'].append({'kind': 'excerpt', 'text': '实测回弹幅度。'})
    case = data({'x': '校准残差', 'y': '回弹幅度'}, {'1': row})
    answer = {'items': {'1': ['M', ['y', 'x'], {'x': ['1'], 'y': ['2']}, '两种读数的跟踪']}}
    vote = fit.assessments(answer, case, ['1'])['1']
    assert set(vote['indicators']) == {'x', 'y'}
    selected = {'1': {'assessment': fit._agreement([vote, vote])}}
    assert not fit._team(proposal('1', 'y', '实测校准残差。'), case, selected, set())
    mixed = proposal('1', 'x', '实测校准残差。')
    mixed['facts'] = mixed['links'][0]['facts'] = ['1', '2']
    assert not fit._team(mixed, case, selected, set())
    answer['items']['1'][2]['x'] = ['100']
    assert '1' not in fit.assessments(answer, case, ['1'])


def test_joint_choice_beats_picking_the_next_biggest_set():
    # Taking the first three-code work leaves one of d,e uncovered. The
    # other two works together cover every indicator, within the same budget.
    options = [selection.Option(str(i), str(i), frozenset(codes))
               for i, codes in enumerate(('abc', 'abd', 'ce'))]
    assert selection.select(options, 2) == options[1:]


def test_optimizer_agrees_with_exhaustive_search_including_fixed_work():
    rng = random.Random(1102)
    for _ in range(100):
        def option(index):
            proposed = frozenset(rng.sample('abcde', rng.randrange(1, 5)))
            verified = frozenset(c for c in sorted(proposed) if rng.randrange(2))
            return selection.Option(str(index), str(rng.randrange(4)), proposed, verified)
        prior = [option(-1)] if rng.randrange(2) else []
        options = [option(i) for i in range(rng.randrange(2, 10))]
        cap = rng.randrange(1, len(options) + 1)
        for reserve in (False, True):
            def objective(indexes):
                works = prior + [options[i] for i in indexes]
                return (-len({code for o in works for code in o.proven}),
                        -len({code for o in works for code in o.indicators}),
                        len(indexes) if reserve else -len(indexes),
                        -len({o.owner for o in works}), indexes)
            feasible = (ix for k in range(cap+1) for ix in combinations(range(len(options)), k))
            best = min(feasible, key=objective)
            actual = selection.select(options, cap, prior=prior, reserve_only=reserve)
            assert actual == [options[i] for i in best]


def test_new_owner_is_preferred_only_after_evidence_coverage():
    prior = [selection.Option('1', 'a', frozenset('x'), frozenset('x'))]
    repeat = selection.Option('2', 'a', frozenset('y'), frozenset('y'))
    weaker = selection.Option('3', 'b', frozenset('yz'))
    other = selection.Option('4', 'b', frozenset('y'), frozenset('y'))
    assert selection.select([repeat, weaker], 1, prior=prior) == [repeat]
    assert selection.select([repeat, weaker, other], 1, prior=prior) == [other]
    assert selection.select([repeat, other], 1, prior=prior, reserve_only=True) == [other]


def test_two_votes_for_a_role_cannot_replace_two_votes_for_a_fact():
    a = {'kind': 'M', 'indicators': ['z'], 'facts': ['1'], 'operation': '复核差异'}
    b = {**a, 'facts': ['2']}
    assert fit._agreement([a, b, None]) is None
    assert fit._agreement([a, b, a]) == a


def test_long_screen_reserves_a_whole_compound_witness_and_explicit_limits():
    row = work('1', '本研究仅限室温。')
    row['facts'] += [{'kind': 'excerpt', 'text': '实测夹具残差为 3 μm。' + '夹具残差测量方法' * 12 + str(i)}
                     for i in range(8)]
    row['facts'] += [{'kind': 'excerpt', 'text': t} for t in ('测得滑台位移为 5 mm。', '实测回落时间为 8 s。')]
    sample = data({'a': '夹具残差 ≤ 6 μm', 'b': '滑台位移 ≤ 8 mm 且回落时间 < 7 s'}, {'1': row})
    first = fit._screen_document(sample, '1')['facts']
    assert len(first) == 6 and {'1', '10', '11'} <= first.keys()
    assert '2' in first and '9' not in first
    response = {'items': {'1': ['D', ['a', 'b'], {'a': ['2'], 'b': ['10', '11']}, '测量试验台运动']}}
    grade = fit.assessments(response, sample, ['1'])['1']
    assert fit._review_option(sample, '1', grade).proven == {'a', 'b'}
    response['items']['1'][2]['a'] = ['9']
    assert not fit.assessments(response, sample, ['1'])


def test_sentence_budget_does_not_reward_partial_proofs():
    needs = [{'2', '3'}, {'4'}, {'4', '5'}, {'5', '6'}]
    assert set(selection.passages('123456', needs, 4, pinned='1')) == set('1456')
    assert selection.passages('123456', needs, 2, pinned='126') == list('12')


@pytest.mark.asyncio
async def test_one_team_two_sources_through_screen_cache_and_survey(case, monkeypatch):
    body, calls, cards, _ = case
    body = body.model_copy(update={'criteria': ['定位残差 ≤ 4 μm', '回落时间 < 9 ms', '采样周期 < 2 ms']})
    labels = {'校准记录': ('criterion-1', '测得定位残差为 5 μm。', '复核定位残差', '核对标尺精度'),
              '复位记录': ('criterion-2', '实测回落时间为 8 ms。', '复核回落时间', '核对触发配置')}
    cards.clear()
    cards['a'] = {'results': [card_work(title, 'https://example.test/' + code, role=quote)
                              for title, (code, quote, _, _) in labels.items()]}

    async def complete(prompt, *, policy_overrides):
        calls.append(policy_overrides['max_tokens'])
        packet = json.loads(prompt.splitlines()[-1])
        docs = packet.get('works') or packet['records']
        assert len(docs) == 2
        items, teams = {}, []
        for key, doc in docs.items():
            code, quote, role, check = labels[doc['title']]
            assert doc['facts']['1'] == quote
            items[key] = ['D', [code], {code: ['1']}, role]
            if calls[-1] != 1700:
                assert doc['evidence'] == {code: ['1']}
                teams.append({**proposal(key, code, quote), 'role': role, 'check': check})
        return json.dumps({'items': items} if calls[-1] == 1700 else {'teams': teams})

    monkeypatch.setattr(fit.analysis_connection, 'complete', complete)
    task = api.add_task(body)
    result = await api.recommend_teams(task['id'])
    assert result == await api.recommend_teams(task['id'])
    assert result['uncovered'] == [body.criteria[-1]] and result['reviewed'] == 2
    card, = result['groups']['priority']
    assert len(fit.contributions(card)) == 2
    catalog = {row['id']: row for row in fit.research_subjects.catalog()}
    for title, (code, quote, role, check) in labels.items():
        survey = fit.for_visit(task, fit.store.task_config(task['id']), catalog, cards,
                               fit.store.evidence_index()[0][0], code)
        source, = fit.contributions(survey['a'])
        assert (source['role'], source['check'], source['why']) == (role, check, quote)
        assert source['source']['title'] == title and source['source']['url'].endswith(code)
    assert calls == [1700, 1700, 4500, 4100]
