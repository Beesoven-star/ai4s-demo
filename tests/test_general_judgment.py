"""Cross-flow invariants. These records deliberately use no pilot topic or team."""
import json
import random
import re
import string

from fastapi import HTTPException
import pytest

from src import ic_decisions, ic_judgment, ic_feasibility, ic_planning_analysis as planning
from src import judgment_criteria as criteria, judgment_quantities as numbers, judgment_support as support
from src import judgment_team_fit as teams, judgment_visit_advice as visits, task_matching, team_metric_scope, visit_retrieval
from src.web import ic_judgment as api
from tests.test_ic_planning_insights import generate, library, prepared, suggestion


def _team_report(label, sentences, cited=None, *, group='priority', byline=False):
    facts = [{'kind': 'excerpt', 'text': s} for s in sentences]
    work = {'id': 'org', 'url': 'https://example.org/work', 'domestic': True, 'facts': facts, 'paperGroup': byline}
    data = {'request': {'indicators': {'any': label}}, 'sources': {'1': work}}
    team = {'id': 'org', 'name': '任意单位', 'group': group, 'source': {'url': work['url'], 'title': label},
            'facts': facts, 'links': [{'indicator': 'any', 'use': '拟测量' + label,
                                      'basis': [facts[i] for i in (cited if cited is not None else range(len(facts)))]}]}
    report = {'groups': {k: [team] if k == group else [] for k in teams.GROUPS}}
    result = teams._qualify(report, data)
    assert teams._qualify(result, data) == result
    return result['coverage'][0]


def _visit_gap(label, sentence, **kwargs):
    material = {'kind': 'record', 'facts': [sentence], 'title': label, **kwargs}
    row = {'fact': 1, 'indicator': 'any', 'takeaway': '复核用的测试脚本和读数'}
    return visits._gap({'request': {'indicators': {'any': label}}}, material, row)


@pytest.mark.parametrize('label, affirmative, inadequate', [
    ('弯曲刚度 ≥ 4 N/mm', '在恒温下测得弯曲刚度 3 N/mm。', '测得拉伸刚度 4 N/mm。'),
    ('峰位偏移 < 5 μm', '测得峰位偏移为 3 µm。', '测得峰位偏移为 3 mm。'),
    ('涂层均匀度', '已完成涂层均匀度测试。', '计划测量涂层均匀度。'),
    ('热循环残差', '三轮测得热循环残差。', '热循环残差是本次讨论的主题。'),
    ('Orion drift below 4 ms', 'We measured Orion drift at 2 ms.', 'Orion drift was not measured.'),
    ('Nova 沉降量', '已测定 NOVA 沉降量。', '测量了 Novax 沉降量。'),
    ('反照率或散射率', '实测散射率随角度变化。', '论文仅列出测试人员。'),
    ('校正曲线与原始曲线一致', '已比对校正曲线与原始曲线。', '已发布校正曲线。'),
])
def test_same_source_same_decision_for_unknown_fields(label, affirmative, inadequate):
    for sentence, expect in [(affirmative, True), (inadequate, False)]:
        record = _team_report(label, [sentence])
        gap = _visit_gap(label, sentence)
        assert bool(record['direct']) == (not gap) == expect
        assert record['reason'] == gap
        assert record['sources'][0]['quotes'][0] in sentence
        assert record['ask'] and record['ask'].endswith('？')
    assert not _team_report(label, [affirmative], group='potential')['direct']
    assert not _team_report(label, [affirmative], byline=True)['direct']
    assert _visit_gap(label, affirmative, kind='project')
    assert _visit_gap(label, affirmative, byline=True)


def test_one_fact_must_carry_both_the_observation_and_the_correct_object():
    label = '未知薄膜透光率'
    lead = '未知薄膜透光率是综述主题。'
    unrelated = '对石英管测得透光率为 3%。'
    assert not _team_report(label, [lead, unrelated])['direct']
    assert not _team_report(label, [lead + unrelated])['direct']
    assert not _team_report(label, ['讨论未知薄膜透光率，测得基板厚度 2 mm。'])['direct']
    assert not _team_report(label, [lead, '已测定未知薄膜透光率。'], cited=[0])['direct']
    assert _team_report(label, [lead, '已测定未知薄膜透光率。'], cited=[1])['direct']
    assert _team_report(label, ['已测定未知薄膜透光率。'], cited=[])['sources'] == []


def test_conjoined_measurements_keep_their_own_values_and_units():
    label = '形变幅度 ≤ 10 μm 且回落时间 < 3 ms'
    a, b = '实测形变幅度 5 μm。', '实测回落时间 2 ms。'
    result = _team_report(label, [a, b])
    assert result['direct'] and len(result['sources'][0]['quotes']) == 2
    assert _team_report(label, [a, b], cited=[0])['sources'][0]['missing'] == ['回落时间']
    assert _team_report(label, [a, b], cited=[1])['sources'][0]['missing'] == ['形变幅度']
    assert not _team_report(label, [a.replace('μm', 'ms'), b.replace('ms', 'μm')])['direct']
    correct = '实测形变幅度 5 μm 和回落时间 2 ms。'
    swapped = '实测形变幅度 5 ms 和回落时间 2 μm。'
    assert _team_report(label, [correct])['direct'] and not _visit_gap(label, correct)
    assert not _team_report(label, [swapped])['direct'] and _visit_gap(label, swapped)
    assert not _team_report('可接受', ['测量结果可接受。'])['direct']


def test_abstract_judgements_and_prefixed_labels_are_not_observations():
    for label in ('可接受', '显著改善', '明显提升', '合理范围'):
        assert not _team_report(label, ['实测结果' + label])['direct']
    label = '热循环残差 ≤ 5 mm'
    text = label + ' · 仅记录样品宽 4 mm'
    assert _visit_gap(label, text) == _team_report(label, [text])['reason']
    assert _visit_gap(label, text)
    assert not _team_report('第1轮透过率', ['实测第2轮透过率'])['direct']
    assert not _team_report('漂移角 < 2 mrad', ['实测漂移角 3 度。'])['direct']
    assert _team_report('漂移角 < 2 mrad', ['实测漂移角 3 mrad。'])['direct']
    assert not _team_report('厚度 ≤ 5 μm', ['厚度未达到 5 μm'])['direct']
    assert _team_report('厚度 ≤ 5 μm', ['实测厚度 6 μm，超过了阈值'])['direct']


def test_abbreviations_and_incomplete_observations_keep_the_relevant_source():
    label = '高湿环境的薄层角度偏移量'
    note = '实测不同露点下薄层角度的偏移'
    result = _team_report(label, ['对照样品使用同批基板。', note])
    assert not result['direct'] and result['partial']
    assert result['sources'][0]['related'] == ['薄层角度']
    assert result['sources'][0]['quotes'] == [note]
    assert _visit_gap(label, note) == result['reason']
    assert not _team_report(label, ['计划在不同露点下测得薄层角度'])['sources'][0]['related']


def test_only_validated_fact_ids_may_be_used_for_a_specific_role():
    facts = [{'kind': 'excerpt', 'text': '实测' + x} for x in ('热循环残差', '基板厚度')]
    work = dict(id='org', name='任意单位', domestic=True, title='材料测量', url='https://example.org/work',
                grade='B', date='2026', origin=False, facts=facts)
    data = {'request': {'title': '测试', 'goal': '检查样本', 'indicators': {'r': '热循环残差'}},
            'sources': {'1': work}}
    selected = {'1': {'assessment': {'facts': ['1'], 'indicators': ['r']}}}
    def parse(ids, cited=('1', '2')):
        item = dict(source='1', facts=list(cited), role='复核残差', group='priority', why='实测热循环残差',
                    check='核实批次信息', links=[{'indicator': 'r', 'use': '比对热循环残差', 'facts': ids}])
        return teams._team(item, data, selected, {'1'})
    assert parse([1])['links'][0]['basis'] == [facts[0]]
    for invalid in ([], [0], [2], [3], '1', ['1', '3'], None):
        assert parse(invalid) is None
    assert parse([1, 2], cited=['1']) is None


def test_editorial_summaries_can_locate_work_but_cannot_substantiate_it():
    work = {'role': '分析了基板的受力过程。', 'route': '实测热循环残差达到目标。',
            'reason': '实测热循环残差可用于评估。', 'evaluation': {'breadth': '实测热循环残差。'}}
    request = {'title': '研究薄层', 'goal': '检查批次', 'indicators': {'x': '热循环残差'}}
    facts = teams._facts(work, None, 'any', request['indicators'])
    row = {'id': 'org', 'title': '实测热循环残差', 'url': 'https://example.org', 'facts': facts,
           'domestic': True, 'origin': False, 'registered': False}
    assert len(facts) == 4 and not support.assess('热循环残差', facts)['supported']
    assert teams._document(row)['facts'] == {'1': work['role']}
    assert visit_retrieval._snippets(row, request) == [work['role']]
    old = [{**f, 'kind': 'record'} for f in facts]
    service = {'model': 'test', 'base_url': 'https://example.org'}
    assert teams._input_keys(service, request, '', {'1': row}) == teams._input_keys(
        service, request, '', {'1': {**row, 'facts': old}})
    stale = {'id': 'org', 'source': {'url': row['url']}, 'facts': [old[1]],
             'links': [{'indicator': 'x', 'basis': [old[1]]}]}
    result = teams._qualify({'groups': {'priority': [stale], 'reference': [], 'potential': []}},
                            {'sources': {'1': row}, 'request': request})
    assert not result['coverage'][0]['sources']


def test_reviewed_source_mapping_expires_outside_its_task_and_never_certifies_a_number():
    passage = '以甲、乙、丙三种样件完成了不同角度下的独立测量。'
    work = dict(grade='A', sources=[{'url': 'https://example.org'}], taskId='one', reviewedOn='2026-01-01',
                reason=passage, supports=['free'])
    def check(task_id, label, **changes):
        facts = teams._facts({**work, **changes}, None, task_id, {'free': label})
        result = support.assess(label, facts)
        card = dict(title='样品对照', url='https://example.org', grade='A', date='2026',
                    paperGroup=False, limit='', facts=facts)
        ref = visit_retrieval._paper(card, {'title': '材料', 'goal': '复查', 'indicators': {'free': label}})
        if changes.get('reviewedOn') == '':
            assert not ref['facts'] and not teams._citable(card)
        else:
            assert ref['facts'] == [passage]
            assert visits._evidence_gap(label, ref, passage) == result['reason']
        return result['supported']
    assert check('one', '多角度测量案例')
    assert not check('another', '多角度测量案例')
    assert not check('one', '多角度测量案例', supports=['different'])
    assert not check('one', '多角度测量案例', reviewedOn='')
    assert not check('one', '多角度测量误差 < 2 mrad')
    assert not check('one', '多角度测量误差 < 2')
    assert not check('one', '多角度测量与光强漂移')


def test_unknown_metrics_keep_working_without_discipline_profiles(monkeypatch):
    for profile in team_metric_scope._profiles():
        for k in ('match', 'requireFor', 'required'):
            if k in profile:
                re.compile(profile[k], re.I)
        assert profile['ask'].endswith('？')
        assert not set(profile).difference({'match', 'requireFor', 'required', 'ask', 'reason'})
    monkeypatch.setattr(team_metric_scope, '_profiles', lambda: [])
    label = '薄壁刚度 ≥ 4 N/mm'
    assert _team_report(label, ['测得薄壁刚度 3 N/mm'])['direct']
    assert _visit_gap(label, '计划测量薄壁刚度 4 N/mm')
    assert '临界值' in support.inquiry(label)


def test_generated_names_and_negative_controls_without_glossary_edits():
    rng = random.Random(6743)
    for _ in range(24):
        name = ''.join(rng.choices(string.ascii_uppercase, k=7))
        label = f'{name} 回弹率 ≥ 84%'
        original = f'测得 {name} 回弹率 80%。'
        variants = [original, original.replace(name, name + 'X'), original.replace('测得', '尚未测得'),
                    original.replace('%', 'mm'), original.replace('测得', '下一步测量')]
        assert [bool(_team_report(label, [v])['direct']) for v in variants] == [True, False, False, False, False]
        assert [not _visit_gap(label, v) for v in variants] == [True, False, False, False, False]


def test_numbers_cannot_be_relabelled_or_spliced_between_fragments():
    assert numbers.grounded('测得 2.5 微秒', ['measured 2.5 us'])
    assert not numbers.grounded('测得 2.5 微秒', ['measured 2.5', 'us'])
    assert not numbers.grounded('测得 2.5 微秒', ['measured 12.5 μs'])
    assert not numbers.grounded('2 GB/s', ['2 Gb/s'])
    assert not numbers.grounded('3.4 mW', ['3.4 W'])
    assert not numbers.grounded('1.3%', ['1.3'])
    assert not numbers.grounded('5%', ['-5%'])
    assert not numbers.grounded('5 m²', ['5 m'])
    assert not numbers.grounded('5 kg/m²', ['5 kg/m'])
    assert not numbers.grounded('2 mrad', ['2 rad'])


@pytest.mark.parametrize('op, value, expected', [
    ('<', 4, True), ('<', 5, False), ('>', 5, False), ('>', 6, True),
    ('≥', 5, True), ('≤', 5, True), ('=', 5, True), ('>=', 4, False), ('<=', 6, False),
])
def test_arbitrary_thresholds_and_conditions(op, value, expected):
    metric = {'id': 'novel', 'label': '沉降量 ' + op + ' 5 mm', 'unit': 'mm', 'threshold': 5,
              'conditions': {'试样批次': 'B', '深度': 0}}
    record = {'metricId': 'novel', 'label': '沉降量', 'value': value, 'unit': 'mm',
              'conditions': dict(metric['conditions'])}
    judge = task_matching.compare_measurement
    assert judge(metric, record)['status'] == ('同口径达标' if expected else '同口径未达标')
    assert judge(metric, {**record, 'conditions': {'试样批次': 'B'}})['status'] == '不可直接比较'
    assert judge(metric, {**record, 'unit': 'm'})['status'] == '不可直接比较'
    assert judge({**metric, 'label': '沉降量'}, record)['status'] == '不可直接比较'
    assert judge({**metric, 'label': '沉降量', 'operator': op}, record)['status'] == judge(metric, record)['status']
    assert judge(metric, {**record, 'value': float('nan')})['status'] == '不可直接比较'


def test_threshold_conflicts_do_not_silently_pass():
    metric = dict(id='x', label='角度偏差 ≤ 4 mm', unit='mm', threshold=4)
    sample = dict(metricId='x', value=4, unit='mm')
    judge = task_matching.compare_measurement
    assert judge(metric, sample)['status'] == '同口径达标'
    for change in [dict(operator='<'), dict(threshold=6), dict(label='角度偏差 ≤ 4 μm'),
                   dict(label='角度偏差 ≥ 2 mm 且 ≤ 4 mm')]:
        assert judge({**metric, **change}, sample)['status'] == '不可直接比较'
    assert judge(metric, {**sample, 'metricId': 'y'})['status'] == '不可直接比较'
    assert judge({**metric, 'label': '角度偏差不高于 4.00 mm'}, sample)['status'] == '同口径达标'


def test_symbolic_limits_can_guide_a_test_but_cannot_invent_a_reading():
    for label in ('输入幅度不超过仪器量程', '占用量 ≤ 可用预算', '回落时间小于 4 ms', 'peak below stated limit'):
        target = criteria.describe('k', label)
        assert target['type'] == '阈值核对' and '限值' in target['record'] and not target['warning']
    assert criteria.criterion_warning('湿度低于')
    assert not numbers.bounds('输入幅度不超过仪器量程')
    assert _team_report('回落时间小于 4 ms', ['实测回落时间为 6 ms。'])['direct']


def _form(review):
    return api.TaskFeasibilityReview(signature=review['signature'], revision=review['revision'], items={
        c['key']: {'state': 'confirmed', 'note': 'LOCAL_ONLY_' + c['key']} for c in review['checks']})


def test_manual_and_existing_tasks_use_the_same_review_with_no_analysis(library):
    pilot = task_matching.load_pilot()['tasks'][0]
    assert len(api.task_feasibility(pilot['id'])['checks']) == 6
    task = api.add_task(api.TaskInput(topic=pilot['topic'], title='独立材料研究', goal='校准多层样品',
        criteria=['折射率低于 1.8', '表面粗糙度', '内外测点偏差不超过 3 μm']))
    tid = task['id']
    initial = api.task_feasibility(tid)
    assert [r['id'] for r in initial['targets']] == [i['id'] for i in task['criteria']]
    assert initial['focus'] == 'decision' and '第 2 项' in initial['next']
    record = api.review_task_feasibility(tid, _form(initial))
    assert record['stage'] == 'ready' and record == api.task_feasibility(tid)
    assert 'LOCAL_ONLY' not in str(teams._scope(task, ic_judgment.task_config(tid)))
    assert 'LOCAL_ONLY' not in str(ic_judgment.tasks())
    scope = ic_judgment.task_config(tid)
    ic_judgment.save_task_config(tid, {**scope, 'indicators': list(reversed(scope['indicators']))})
    assert api.task_feasibility(tid) == record
    ic_judgment.save_task_config(tid, {**scope, 'goal': '改变样品方案'})
    assert not api.task_feasibility(tid)['confirmed']
    ic_judgment.save_task_config(tid, scope)
    back = api.task_feasibility(tid)
    assert back['signature'] != record['signature'] and not back['confirmed']
    assert 'LOCAL_ONLY' not in str(back)
    with pytest.raises(HTTPException, match='方案已更新'):
        api.review_task_feasibility(tid, _form(record))
    assert ic_judgment.delete_task(tid)
    with pytest.raises(HTTPException, match='已删除'):
        api.task_feasibility(tid)


def test_indicator_ids_do_not_transfer_example_questions():
    result = ic_decisions.outline([], [], [{'id': 'formal', 'label': '回弹系数小于 0.7'}], task_id='different-task')
    assert '指令' not in result[0]['question'] and '临界值' in result[0]['question']
    assert criteria.describe('testbench', '表面弯曲率 ≤ 6%')['ask'] == criteria.describe('k', '表面弯曲率 ≤ 6%')['ask']


def _sample():
    raw = suggestion()
    raw['criteria'] = ['温漂不增加', '失真幅度下降', '不同批次变化方向一致']
    raw['measurements'] = [
        {'index': 3, 'observable': '变化方向', 'method': '按批次比较变化方向', 'rule': '各批变化方向一致', 'record': '批次对照表'},
        {'index': 1, 'observable': '温漂', 'method': '用对照器件测温漂', 'rule': '温漂不高于对照值', 'record': '原始温度曲线'},
        {'index': 2, 'observable': '失真幅度', 'method': '用同一信号测失真幅度', 'rule': '失真幅度低于对照', 'record': '原始频谱'}]
    return raw


def test_generated_protocol_follows_indicator_identity_and_version(prepared):
    raw = _sample()
    row, = planning.validate(json.dumps({'rows': [raw]}), prepared)[0]
    review = ic_feasibility._assessment(row, 'initial')
    assert [t['record'] for t in review['targets']] == ['原始温度曲线', '原始频谱', '批次对照表']
    assert all(t['proposed'] for t in review['targets']) and not review['confirmed']
    stamp = ic_feasibility.signature(row, {})
    row['measurements'][1]['record'] = '另一份数据'
    assert stamp != ic_feasibility.signature(row, {})
    for fault in [{'index': 2}, {'index': True}, {'observable': '其他指标'},
                  {'rule': '温漂下降30%'}, {'rule': '失真幅度下降'}, {'method': '本团队已具备设备。'}]:
        invalid = _sample()
        invalid['measurements'][1].update(fault)
        with pytest.raises(ValueError):
            planning.validate(json.dumps({'rows': [invalid]}), prepared)


def test_generated_procedures_follow_promotion_and_stop_at_a_scope_change(prepared, monkeypatch):
    calls = []
    async def complete(prompt, **options):
        assert '"measurements"' in prompt
        calls.append(prompt)
        return json.dumps({'rows': [_sample()]}, ensure_ascii=False)
    monkeypatch.setattr(planning.analysis_connection, 'complete', complete)
    board = generate()
    key, review = next(iter(board['feasibility'].items()))
    assert [v['record'] for v in review['targets']] == ['原始温度曲线', '原始频谱', '批次对照表']
    body = api.InsightTask(days=7, version=board['version'], topic='independent', signature=review['signature'],
                           revision=review['revision'], **review['draft'])
    tid = api.create_insight_task(key, body)['id']
    assert api.task_feasibility(tid)['targets'] == review['targets']
    config = ic_judgment.task_config(tid)
    saved = api.review_task_feasibility(tid, _form(api.task_feasibility(tid)))
    ic_judgment.save_task_config(tid, {**config, 'indicators': list(reversed(config['indicators']))})
    assert api.task_feasibility(tid) == saved
    ic_judgment.save_task_config(tid, {**config, 'indicators': config['indicators'][1:]})
    changes = api.task_feasibility(tid)
    assert changes['scopeChanged'] and not changes['confirmed'] and len(changes['targets']) == 2
    assert all(not v['proposed'] for v in changes['targets']) and len(calls) == 1


def test_example_catalog_references_only_known_work_and_criteria():
    catalog = task_matching.review_catalog()
    pilot = task_matching.load_pilot()
    tasks = {item['id']: item for item in pilot['tasks']}
    for key, scope in catalog['tasks'].items():
        task = tasks[key]
        ids = {i['id'] for i in task['criteria'] + task['metrics']}
        assert set(scope.get('defaultIndicators', [])) <= ids
        assert set(scope.get('questions', {})) <= ids
    assert {v['id'] for v in pilot['evidence']} <= catalog['works'].keys()
    assert {v['work'] for v in pilot['collaborationSubjects']} <= catalog['works'].keys() | catalog['catalogWorks'].keys()
