"""Dataset-independent contracts for offline retrieval experiments."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from scripts.matching_compare import common, expertise, integration_report, metrics, prepare, ranks, run, workbench


def sample():
    return {
        'docs': [dict(id=i, title='传感器 ' + i, abstract='振动谱与温升曲线')
                 for i in ['calibration', 'vibration', 'joint', 'foreign', 'individual']],
        'pairs': {
            'a1': dict(team='alpha', doc='calibration', domestic=True),
            'a2': dict(team='alpha', doc='vibration', domestic=True),
            'b1': dict(team='beta', doc='joint', domestic=True),
            'c1': dict(team='gamma', doc='joint', domestic=True),
            'z1': dict(team='other', doc='foreign', domestic=False)
        }
    }


def test_independent_criterion_keeps_its_context_without_other_labels_or_private_inputs():
    request = dict(title='惯性测量', goal='复测频率漂移', indicators={'v': '振动', 't': '温升'},
                   conditions={'v': ['湿度 45%', '频率 10 Hz'], 't': ['温度 70°C']},
                   owner='private assignee', support='private conclusion')
    original = deepcopy(request)
    scoped = common.scope_for(request, 't')
    assert common.query_content(scoped) == ('惯性测量', '复测频率漂移\n温升\n温度 70°C')
    assert common.scope_for(request, None) == original == request
    assert '湿度 45%' in common.query_content(request)[1]
    assert 'private' not in common.query_content(request)[1]
    with pytest.raises(KeyError):
        common.scope_for(request, 'missing')


def test_openreview_uses_only_explicit_bindings_and_never_ranks_an_unbound_profile():
    view = sample()
    profiles, dummy = expertise.archives(view)
    assert [p['id'] for p in profiles[dummy]] == ['individual']
    assert [p['id'] for p in profiles['alpha']] == ['calibration', 'vibration']
    assert profiles['beta'] == profiles['gamma']
    scores = dict(individual=1., calibration=.45, joint=.6, vibration=.5, foreign=.8)
    teams = dict(alpha=.9, gamma=.7, beta=.7, other=.6)
    assert ranks.structural_order(view, scores, teams) == ['a2','a1','b1','c1','z1']
    assert ranks.structural_order(view, scores) == ['z1','b1','c1','a2','a1']
    with pytest.raises(ValueError, match='Team set mismatch'):
        ranks.structural_order(view, scores, {**teams, dummy: .99})
    with pytest.raises(ValueError, match='Invalid document score'):
        ranks.structural_order(view, {**scores, 'joint': float('nan')})
    with pytest.raises(ValueError, match='score universe'):
        ranks.structural_order(view, {k:v for k,v in scores.items() if k != 'individual'})


def test_right_team_with_different_work_does_not_count_as_evidence():
    rows = {k:{'id': v['team'], 'domestic':v['domestic']} for k,v in sample()['pairs'].items()}
    order = ['z1','a1','a2','b1','c1']
    unique = metrics.domestic(order, rows)
    works = metrics.domestic(order, rows, distinct=False)
    assert unique == ['a1','b1','c1'] and works == ['a1','a2','b1','c1']
    ref = dict(offer_pairs=['a2','c1'], direct=['a2'], peer=[], linked=['a2'], offer_teams=['alpha'])
    first = metrics.first_match(unique, ref, rows)
    assert first == dict(offer_pairs=3, direct=None, peer=None, linked=None, offer_teams=1)
    assert metrics.first_match(works, ref, rows)['direct'] == 2
    for k in [1, 3, 5]:
        summary = metrics.profile([{'raw':first}], 'raw', k)
        assert summary['direct'] == 0 and summary['offer_pairs'] == int(k >= 3)
    assert metrics.profile([{'raw':first}], 'raw')['peer'] == 0


def test_document_and_team_identity_are_both_required():
    key = prepare.rid(dict(id='alpha', url='https://example.test/a'))
    assert key != prepare.rid(dict(id='beta', url='https://example.test/a'))
    assert key != prepare.rid(dict(id='alpha', url='https://example.test/b'))
    docs = [SimpleNamespace(project=x) for x in
            [None, {'awardKey':'xyz'}, {'awardKey':'xyz'}, None, {'awardKey':'else'}]]
    assert list(prepare.unique_docs(docs)) == [docs[i] for i in [0,1,3,4]]


def test_integration_report_checks_original_tasks_by_subject_work_and_scope():
    row = dict(label='振动幅值', conditions=['暗室'], status='partial', publicationOnly=False,
               direct=[], peers=[], contacts=[], offers=[dict(id=k, workUrl=k, limited=True) for k in ('a', 'b')])
    task = dict(id='new', original='orig', scope={'title': '光学测量'}, rows=[row],
                reading=[dict(registered=False, origin=False)])
    current = dict(data=[task], existing=False, inputs={}, snapshot='version', scopes='criteria')
    previous = deepcopy(current)
    previous.update(existing=True)
    old = previous['data'][0]
    old['id'] = 'orig'
    old['reading'][0]['registered'] = True
    old['rows'][0]['offers'].reverse()
    check = integration_report.existing_check
    assert check(current, previous) == dict(checked=1, equal=1, pinned=1)
    old['rows'][0]['offers'][0]['workUrl'] = 'different'
    assert check(current, previous)['equal'] == 0
    old['rows'][0]['conditions'] = ['室外']
    with pytest.raises(ValueError, match='conditions changed'):
        check(current, previous)


def test_single_metric_fallback_is_verified_and_cannot_disguise_retrieval_failure():
    def arm(reason):
        meta = dict(haystack=dict(active=False, reason=reason))
        return dict(scope={}, owners=[], rows=[dict(label='定位偏差')], reading=[], available=2,
                    retrieval=meta, matching=meta)
    check = integration_report.check_channel
    single, disabled, broken = arm('not-applicable'), arm('disabled'), arm('unavailable')
    assert not check(single, disabled, single)['active']
    with pytest.raises(ValueError, match='Supplement failed'):
        check(broken, disabled, broken)
    disabled['rows'][0]['status'] = 'record'
    with pytest.raises(ValueError, match='Fallback changed'):
        check(single, disabled, single)


def test_history_priority_is_a_separate_stable_step():
    rows = {i:dict(registered=i in 'bc', origin=i in 'ac') for i in 'abcde'}
    order = list('aebcd')
    assert workbench.apply_priority(order, rows) == list('cbaed')
    assert order == list('aebcd')


def test_data_drift_or_repeated_candidate_stops_the_experiment(tmp_path):
    common.write(tmp_path/'queries.json', {'k':{'view':'v'}})
    common.write(tmp_path/'corpus.json', {'v':sample()})
    manifest = dict(dataset='trial', version=common.API_VERSION, files={
        n:common.sha(tmp_path/n) for n in ['queries.json','corpus.json']})
    common.write(tmp_path/'manifest.json', manifest)
    m, views, queries = common.retrieval_input(tmp_path)
    with pytest.raises(ValueError, match='Incomplete ranking'):
        ranks.save(tmp_path, 'trial', m, views, queries, {'k':{'rank':list(sample()['pairs']) + ['a2']}})
    common.write(tmp_path/'queries.json', {'k':{'view':'changed'}})
    with pytest.raises(ValueError, match='Dataset changed'):
        common.retrieval_input(tmp_path)


def test_run_is_scoped_and_fails_closed_on_ambiguous_inputs():
    assert run.options(['scratch', '--task','one', '--task','two']).task == ['one','two']
    for flags in [['--source','x','--snapshot','y'], ['--cold','--seed-cache','x'],
                  ['--check-only','--task','x'], ['--controls','-1']]:
        with pytest.raises(SystemExit):
            run.options(['scratch', *flags])
    with pytest.raises(ValueError):
        common.artifact_root(common.ROOT/'news-data')
    with pytest.raises(ValueError):
        common.artifact_root(common.ROOT/'.runtime'/'..'/'src')
