"""Experiment readiness must come from local, versioned evidence, never from a model flag."""
import json

from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from src import ic_feasibility as check, ic_planning_analysis as briefs, ic_problem_discovery as discovery
from src import ic_judgment, research_subjects
from src.web import ic_judgment as api
from tests.test_ic_planning_insights import generate, library, model, prepared, suggestion


def form(board, state='confirmed'):
    key, review = next(iter(board['feasibility'].items()))
    return key, api.FeasibilityReview(
        days=board['days'], version=board['version'], signature=review['signature'], revision=review['revision'],
        items={c['key']: {'state': state, 'note': 'PRIVATE_TEST_' + c['key']} for c in review['checks']})


def task(board):
    row, = board['report']['rows']
    assessment = board['feasibility'][row['id']]
    return api.InsightTask(days=board['days'], version=board['version'], signature=assessment['signature'],
                           revision=assessment['revision'], topic='independent', **assessment['draft'])


def test_model_cannot_authorize_and_only_exact_evidence_is_shared_across_windows(prepared, model):
    first = generate()
    key, body = form(first)
    initial = first['feasibility'][key]
    assert initial['stage'] == 'revise'
    assert first['report']['rows'][0]['status'] == 'check'
    assert initial['confirmed'] == 0 and len(initial['checks']) == 5
    assert all(c['state'] == 'unknown' for c in initial['checks'])
    assert {c['key'] for c in initial['checks'] if c['warning']} == {'control', 'decision', 'repeat'}
    with research_subjects.connect() as db:
        before = discovery.task_fingerprint(db)
    saved = api.review_feasibility(key, body)
    assert saved['stage'] == 'ready' and saved['revision'] == 1
    assert api.saved_insights(7)['feasibility'][key] == saved
    with research_subjects.connect() as db:
        assert discovery.task_fingerprint(db) == before
    assert generate()['report']['rows'][0]['status'] == 'test'
    assert generate(30)['feasibility'][key] == saved
    assert len(model) == 1 and 'PRIVATE_TEST' not in briefs.prompt(prepared)
    prepared['bundles'][0]['current'] += 1
    assert api.planning_insights(7)['feasibility'][key] == saved
    prepared['bundles'][0]['sources'][1]['title'] += ' revised'
    stale = api.planning_insights(7)
    assert stale['stale'] and stale['report']['rows'][0]['status'] == 'check'
    with pytest.raises(HTTPException, match='变更'):
        api.review_feasibility(key, body)
    current = generate()['feasibility'][key]
    assert current['confirmed'] == 0 and current['signature'] != saved['signature']
    assert all('PRIVATE_TEST' not in text for text, _ in model)


def test_conflicts_blocked_and_snapshot_privacy(prepared, model):
    board = generate()
    key, body = form(board)
    body.items['platform'].state = 'blocked'
    saved = api.review_feasibility(key, body)
    assert saved['stage'] == 'blocked' and saved['focus'] == 'platform'
    with pytest.raises(HTTPException, match='可行性记录已更新'):
        api.review_feasibility(key, body)
    with pytest.raises(HTTPException, match='可行性记录已更新'):
        api.create_insight_task(key, task(board))
    latest = api.planning_insights(7)
    created = api.create_insight_task(key, task(latest))
    assert created['planning']['status'] == '补证任务'
    snap = created['planning']['feasibility']
    assert snap['confirmed'] == 4 and snap['stage'] == 'blocked'
    assert 'PRIVATE_TEST' not in str(created) and 'note' not in str(snap)
    assert created['planning']['criteria'] == suggestion()['criteria']
    assert len(model) == 1


def test_only_confirmed_checks_produce_trial_snapshot(prepared, model):
    initial = generate()
    key, body = form(initial)
    api.review_feasibility(key, body)
    refreshed = api.planning_insights(7)
    created = api.create_insight_task(key, task(refreshed))
    assert created['planning']['status'] == '小范围验证'
    assert 'PRIVATE_TEST' not in str(created)


def test_review_continues_on_task_without_overwriting_the_original_or_spending_tokens(prepared, model):
    first = generate()
    key, review = form(first)
    review.items['inputs'].state = 'blocked'
    api.review_feasibility(key, review)
    created = api.create_insight_task(key, task(api.planning_insights(7)))
    tid = created['id']
    assert created['planning']['status'] == '补证任务'
    assert [i['label'] for i in created['criteria']] == suggestion()['criteria']
    with research_subjects.connect() as db, db:
        db.execute('DELETE FROM judgment_problem_briefs')
    local = api.task_feasibility(tid)
    assert local['stage'] == 'blocked' and local['confirmed'] == 4
    assert local['checks'][-1]['key'] == 'division' and local['checks'][-1]['state'] == 'unknown'
    body = api.TaskFeasibilityReview(signature=local['signature'], revision=0, items={
        c['key']: {'state': 'confirmed', 'note': 'PRIVATE_TEST_最新依据'} for c in local['checks']})
    updated = api.review_task_feasibility(tid, body)
    assert updated['stage'] == 'ready' and updated == api.task_feasibility(tid)
    with pytest.raises(HTTPException, match='记录已更新'):
        api.review_task_feasibility(tid, body)
    saved = next(t for t in ic_judgment.tasks() if t['id'] == tid)
    assert 'PRIVATE_TEST' not in str(saved) and saved['planning']['feasibility']['stage'] == 'blocked'
    config = ic_judgment.task_config(tid)
    ic_judgment.save_task_config(tid, {**config, 'goal': '新目标'})
    changed = api.task_feasibility(tid)
    assert changed['confirmed'] == 0 and changed['scopeChanged']
    assert 'PRIVATE_TEST' not in str(changed)
    with pytest.raises(HTTPException, match='方案已更新'):
        api.review_task_feasibility(tid, body)
    assert ic_judgment.delete_task(tid)
    with pytest.raises(HTTPException, match='不存在'):
        api.task_feasibility(tid)
    with research_subjects.connect() as db:
        assert not db.execute('SELECT 1 FROM judgment_feasibility WHERE signature LIKE ?', (tid + '/%',)).fetchone()
    assert len(model) == 1


def test_editing_trial_criteria_does_not_silently_approve_a_different_task(prepared, model):
    initial = generate()
    key, review = form(initial)
    api.review_feasibility(key, review)
    draft = task(api.planning_insights(7))
    draft.criteria[0] = '调整后的新目标'
    created = api.create_insight_task(key, draft)
    assert created['planning']['status'] == '补证任务'
    assert api.task_feasibility(created['id'])['confirmed'] == 0


def test_new_owners_need_their_own_confirmation(prepared, model):
    key, review = form(generate())
    api.review_feasibility(key, review)
    tid = api.create_insight_task(key, task(api.planning_insights(7)))['id']
    first = api.task_feasibility(tid)
    assert first['confirmed'] == 5 and 'PRIVATE_TEST' in str(first)
    config = ic_judgment.task_config(tid)
    teams = [s['id'] for s in research_subjects.catalog() if s['collaborationScope'] not in ('person', 'parent')]
    ic_judgment.save_task_config(tid, {**config, 'owners': [teams[0]]})
    second = api.task_feasibility(tid)
    assert second['signature'] != first['signature'] and second['scopeChanged']
    assert second['confirmed'] == 0 and 'PRIVATE_TEST' not in str(second)
    assert second['checks'][2]['proposal'] == first['checks'][2]['proposal']
    saved = api.review_task_feasibility(tid, api.TaskFeasibilityReview(
        signature=second['signature'], revision=0, items={
            c['key']: {'state': 'confirmed', 'note': 'TEAM_ONE_ONLY'} for c in second['checks']}))
    assert saved['stage'] == 'ready'
    ic_judgment.save_task_config(tid, {**config, 'owners': [teams[1]]})
    third = api.task_feasibility(tid)
    assert third['confirmed'] == 0 and 'TEAM_ONE_ONLY' not in str(third)
    assert len(model) == 1


def test_missing_evidence_items_mismatched_plan_and_holds_rejected(prepared, model):
    board = generate()
    key, body = form(board)
    for note in ('', '  ', '好', 'x' * 401):
        with pytest.raises(ValidationError):
            api.FeasibilityItem(state='confirmed', note=note)
    with pytest.raises(HTTPException, match='方案已更新'):
        api.review_feasibility(key, body.model_copy(update={'signature': '0' * 64}))
    body.items['division'] = body.items.pop('inputs')
    with pytest.raises(HTTPException, match='逐项'):
        api.review_feasibility(key, body)
    prepared['bundles'][0]['topic'] = 'rtl'
    prepared['reviews']['rtl'] = {'hold': True}
    with pytest.raises(HTTPException, match='暂缓'):
        api.review_feasibility(*form(generate()))


def test_protocol_checked_and_distinct_from_local_confirmation(prepared):
    raw = suggestion()
    raw['protocol'] = {'inputs': '同一批石英谐振器', 'platform': '核对低温恒温设备与温度计版本',
                       'control': '固定同一器件，只改变是否温控', 'decision': '失真幅度下降且温漂不增加',
                       'repeat': '多次测量并保存失败样例'}
    row, = briefs.validate(json.dumps({'rows': [raw]}), prepared)[0]
    assert '第 3 项「重复性」' in check._warnings(row)['decision']
    raw['protocol']['decision'] += '，重复性要求各次变化方向一致'
    row, = briefs.validate(json.dumps({'rows': [raw]}), prepared)[0]
    assert not check._warnings(row)
    unverified = check._assessment(row, 'key')
    assert unverified['stage'] == 'check'
    assert [c['proposal'] for c in unverified['checks']] == list(raw['protocol'].values())
    vague = check._warnings({**row, 'criteria': ['温漂不显著下降']})
    assert '显著' in vague['decision']
    row['profile'] = {'tasks': [{'focus': '测量温漂', 'indicators': [{'state': 'conflict'}]}]}
    assert check._assessment(row, 'key')['checks'][-1]['warning']
    del raw['protocol']['inputs']
    with pytest.raises(ValueError, match='未通过'):
        briefs.validate(json.dumps({'rows': [raw]}), prepared)


def test_cannot_borrow_number_or_term_from_unquoted_text(prepared):
    raw = suggestion()
    source = prepared['bundles'][0]['sources'][0]
    source['excerpt'] += ' … Another lab used the DeviceAlpha benchmark on a different circuit.'
    for claim in ['另有 DeviceAlpha 工具。', '尝试了 2027 种方案。']:
        raw['citations'][0]['supports'] = claim
        with pytest.raises(ValueError, match='未通过'):
            briefs.validate(json.dumps({'rows': [raw]}), prepared)
    prepared['bundles'][0]['sources'][1]['url'] = source['url']
    with pytest.raises(ValueError, match='未通过'):
        briefs.validate(json.dumps({'rows': [suggestion()]}), prepared)


def test_quantities_must_keep_units_and_plans_cannot_attest_local_access(prepared):
    source = [{'title': 'Times', 'excerpt': 'Measured 5 ms, 8 µs and 20%.', 'date': ''}]
    briefs._check_numbers('耗时 5ms、8 us，占比20％。', source)
    for claim in ['5ns', '5%', '20 ms', '0.5 ms']:
        with pytest.raises(ValueError, match='数字'):
            briefs._check_numbers(claim, source)
    row = suggestion()
    row['steps'][0] = '本团队已经具备全部设备，直接测试。'
    with pytest.raises(ValueError, match='未通过'):
        briefs.validate(json.dumps({'rows': [row]}), prepared)
