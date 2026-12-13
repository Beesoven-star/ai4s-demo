"""Regression checks for evidence boundaries and private judgment records."""
from datetime import date
import json
import os

import pytest
from fastapi import HTTPException

from src import discovery, ic_judgment, research_subjects, task_matching
from src import judgment_task_analysis
from src.web import ic_judgment as api


def test_fresh_install_without_optional_review_batches(tmp_path, monkeypatch):
    from src import ic_topic_scope

    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(tmp_path / 'fresh.sqlite'))
    pilot = task_matching.load_pilot()
    task_matching.install_subjects(pilot)
    research_subjects.install_bibliography()
    task_matching.install_collaboration_subjects(pilot)
    ic_topic_scope.install_reviewed_evidence()
    initial = research_subjects.catalog()
    ic_topic_scope.install_reviewed_evidence()
    assert initial == research_subjects.catalog()
    for task in pilot['tasks']:
        assert ic_judgment.compare(task, True, topics=[])['peers']


@pytest.fixture
def local(tmp_path, monkeypatch):
    path = tmp_path / 'subjects.sqlite'
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(path))
    monkeypatch.setattr(ic_judgment, 'today', lambda: date(2026, 12, 11))
    topics = [
        {'id': key, 'name': key, 'status': 'active', 'events': [], 'overview': '', 'follow_up': ''}
        for key in ('rtl', 'hbm', 'pim', 'chiplet')
    ]
    monkeypatch.setattr(ic_judgment.ic_topics, 'get_topics', lambda: topics)
    task_matching.install_subjects(task_matching.load_pilot())
    task_matching.install_collaboration_subjects(task_matching.load_pilot())
    return path, topics


def form(**overrides):
    return {
        'name': '试验队伍', 'city': '上海', 'unitType': 'university', 'topic': 'rtl', 'title': '核对用研究报告',
        'url': 'https://example.test/public-report', 'date': '2026-11-15', 'grade': 'B', 'level': 3,
        'relation': 'complementary', 'reason': '此条为测试数据。', 'route': 'RTL 验证',
        'values': {'testbench': {'value': '公开运行记录', 'status': '已公开'}},
        'evaluation': {'bottleneck': '验证回归', 'breadth': '覆盖一组案例', 'enablement': '供设计参考'},
        **overrides,
    }


def test_comparison_stages_unknown_metrics_and_weak_leads(local):
    hbm = api.comparison('hbm')
    assert len(hbm['indicators']) == 5
    north = next(row for row in hbm['peers'] if row['id'] == 'task-pku-guangyu-sun')
    cells = north['matrix']['bandwidth']
    assert cells and all(cell['status'] == '不可直接比较' for cell in cells)
    assert not hbm['owners']
    assert all(row['scope'] != 'parent' for row in hbm['peers'])
    manual = api.Work(**form(grade='C', values={}))
    identity = api.add_work('rtl', manual)['id']
    assert api.add_work('rtl', manual)['id'] == identity
    result = api.comparison('rtl')
    assert identity not in {row['id'] for row in result['peers']}
    assert identity in {row['id'] for row in result['leads']}
    with pytest.raises(HTTPException, match='422'):
        api.scope('rtl', api.Scope(topic='rtl', owners=[], indicators=['bad'] * 3))


def test_internal_evidence_and_contacts_stay_out_of_public_cards_and_progress(local):
    path, topics = local
    owner = 'ict-processors-lab'
    api.scope('rtl', api.Scope(topic='rtl', owners=[owner], indicators=['riscv', 'formal', 'testbench']))
    api.add_work('rtl', api.Work(**form(
        subjectId=owner, grade='internal', url='https://example.test/internal-report',
        values={'testbench': {'value': '内部材料示例', 'status': '缺口'}},
    )))
    comparison = api.comparison('rtl')
    assert any(cell['evidence']['grade'] == 'internal' for cell in comparison['owners'][0]['matrix']['testbench'])
    saved = api.update_contact(owner, api.Contact(status='contacted', date=date(2026, 12, 1), contact='测试经办人'))
    assert saved['contact'] == '测试经办人'
    assert 'internal-report' not in str(api.card(owner))
    assert '测试经办人' not in str(research_subjects.catalog(path))
    assert 'internal-report' not in str(ic_judgment.topic_progress(topics[0], path))


def test_local_task_uses_public_topic_evidence_without_borrowing_other_task_metrics(local, monkeypatch):
    path, _ = local
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(path.with_name('empty-discovery.sqlite')))
    owner = 'ict-processors-lab'
    first = api.add_task(api.TaskInput(title='任务甲', goal='RTL 验证', topic='rtl',
                                      criteria=['覆盖率', '可重放', '运行时间'], owners=[owner]))['id']
    second = api.add_task(api.TaskInput(title='任务乙', goal='RTL 验证', topic='rtl',
                                       criteria=['逻辑等价', '反例数量', '复现环境'], owners=[owner]))['id']
    api.add_work(first, api.Work(**form(subjectId=owner, grade='internal', level=6, url='https://example.test/task-a-internal',
                                       values={'criterion-1': {'value': '内部 93%', 'status': '缺口'}})))
    api.add_work(first, api.Work(**form(subjectId=owner, url='https://example.test/task-a-public',
                                       values={'criterion-1': {'value': '公开 95%', 'status': '优势'}})))
    source = 'https://doi.org/10.1234/rtl-lab-evidence'
    research_subjects.register_reviewed_subjects([{
        'id': 'rtl-public-lab', 'kind': 'team', 'name': '验证实验室', 'aliases': [], 'city': '上海', 'topics': ['rtl'],
        'reviewedOn': '2026-12-11', 'sources': {'paper': {'title': '原始论文', 'url': source}},
        'results': [{'title': 'RTL verification experiment', 'year': 2026, 'grade': 'B',
                     'sources': ['paper'], 'topics': ['rtl'], 'role': '论文公开了模块级验证方法。'}],
    }], [], path)

    origin = api.comparison(first)['owners'][0]
    assert origin['level'] == 6
    assert {cell['value'] for cell in origin['matrix']['criterion-1']} == {'内部 93%', '公开 95%'}
    comparison = api.comparison(second)
    owner_in_second = comparison['owners'][0]
    assert not owner_in_second['matrix']['criterion-1']
    assert 'task-a-internal' not in str(comparison)
    peer = next(row for row in comparison['peers'] if row['id'] == 'rtl-public-lab')
    assert peer['level'] == 0 and not peer['stageEvidence']
    assert peer['works'][0]['url'] == source and peer['works'][0]['evidenceOnly']
    assert not peer['matrix']['criterion-1']
    survey = api.survey(api.Survey(task=second, subject=owner))
    row = next(row for group in survey['groups'].values() for row in group)
    assert '逻辑等价' not in row['matchedIndicators']
    assert first not in {issue.get('taskId') for issue in row['issues']}


def test_survey_hardware_stage_excludes_future_work_and_scope_limitations(local):
    rows = [
        ('板级实测', '论文 · GPU 板级推理与功耗实测', 'B', True),
        ('板级实测', '仿真评估', 'B', False),
        ('板级实测', '计划补板级测试', 'B', False),
        ('板级实测', '厂商报道 · 板级实测', 'C', False),
        ('流片验证', '预印本 · 硅光调制器样片实测', 'B', True),
        ('流片验证', 'HBM2-PIM 样片和 GPU／FPGA 系统实测', 'B', True),
        ('流片验证', '预计第一季度流片', 'B', False),
    ]
    for query, stage, grade, expected in rows:
        work = {'grade': grade, 'stage': stage}
        assert ic_judgment.matches_capability(query, work, '当前备注：板级实测、流片验证待核对') == expected


@pytest.mark.asyncio
async def test_new_task_analysis_checks_quotes_and_reuses_evidence_for_survey(local, monkeypatch):
    new_task = api.add_task(api.TaskInput(title='链路异常恢复验证', goal='核查复位恢复',
                                         topic='rtl', criteria=['链路启动', '复位恢复', '数据完整性'], owners=[]))
    task_id = new_task['id']
    identity = api.add_work(task_id, api.Work(**form(url='https://example.test/link-recovery', values={})))['id']
    quote = '实验结果显示，仿真环境下单侧复位后完成了链路重建。'
    document = {'title': '链路复位实验', 'url': 'https://example.test/link-recovery', 'date': '2026-11-15',
                'kind': 'paper', 'text': quote, 'subjects': [identity]}
    monkeypatch.setattr(judgment_task_analysis, 'collect', lambda *args: {'1': document})
    calls = []

    async def complete(prompt, **kwargs):
        calls.append(prompt)
        return json.dumps({'matches': [
            {'source': '1', 'indicator': 'criterion-2', 'fit': 'result', 'quote': quote, 'relevance': '公开了仿真恢复结果。'},
            {'source': '1', 'indicator': 'criterion-1', 'quote': '编造一个实测的启动成功率百分比。', 'relevance': '无效'},
        ]})

    monkeypatch.setattr(judgment_task_analysis.analysis_connection, 'complete', complete)
    report = await api.analyze_task(task_id)
    assert report['sources'] == [{'title': document['title'], 'url': document['url']}]
    assert len(report['matches']) == 1
    assert await api.analyze_task(task_id) == report and len(calls) == 1
    peer = next(row for row in api.comparison(task_id)['peers'] if row['id'] == identity)
    assert peer['matrix']['criterion-2'][0]['quote'] == quote
    assert not peer['matrix']['criterion-1']
    result = api.survey(api.Survey(task=task_id))
    matches = [row for group in result['groups'].values() for row in group]
    assert matches and {row['id'] for row in matches} == {identity}
    assert matches[0]['limitedIndicators'] == ['复位恢复']
    ic_judgment.save_task_review(new_task, ic_judgment._review_input(new_task, ic_judgment.task_config(task_id))[3],
                                {'materials': 1, 'matches': [{**report['matches'][0], 'fit': 'method'}]})
    comparison = api.comparison(task_id)
    peer = next(row for row in comparison['peers'] if row['id'] == identity)
    assert not peer['matrix']['criterion-2']


@pytest.mark.skipif(os.getenv('AI4S_LIVE_SYNTHETIC') != '1', reason='仅手动执行，会调用一次已配置模型')
@pytest.mark.asyncio
async def test_live_synthetic_judgment(local, monkeypatch):
    """Exercise the configured provider using only a synthetic report and isolated task."""
    task = api.add_task(api.TaskInput(title='虚构样例：FPGA 灰度图像缩放',
        goal='核查 FPGA 缩放模块的帧率、功耗和输出质量。',
        topic='rtl', criteria=['每秒处理至少 50 帧', '板卡功耗低于 8 W', '峰值信噪比超过 30 dB'], owners=[]))
    title = '虚构 FPGA 缩放实验'
    url = 'https://example.test/resize'
    quote = 'FPGA 灰度缩放实验结果显示，每秒处理 56 帧。'
    identity = api.add_work(task['id'], api.Work(**form(title=title, url=url, values={})))['id']
    doc = {'id': 'synthetic', 'title': title, 'url': url, 'kind': 'paper',
           'assignments': [{'id': 'rtl'}], 'evidence_text': quote}
    index = ic_judgment.ic_topic_scope.material_subject_index
    monkeypatch.setattr(ic_judgment.ic_topic_scope, 'material_subject_index',
                        lambda **kwargs: ({'synthetic': doc}, {}, {'synthetic': {identity: {}}}))
    collect = judgment_task_analysis.collect

    def isolated(task, indicators, primary, catalog, domestic, works):
        return collect(task, indicators, primary, catalog, domestic, [])

    monkeypatch.setattr(judgment_task_analysis, 'collect', isolated)
    connection = judgment_task_analysis.analysis_connection
    complete = connection.complete
    calls = []

    async def checked(prompt, **kwargs):
        inputs = json.loads(prompt.splitlines()[-1])
        assert inputs == {'任务': {'名称': task['title'], '目标': task['question'], '指标': task['criteria']},
                          '材料': {'1': {'title': title, 'kind': 'paper', 'text': quote}}}
        assert not calls
        calls.append(True)
        return await complete(prompt, **kwargs)

    monkeypatch.setattr(connection, 'complete', checked)
    report = await api.analyze_task(task['id'])
    assert calls and report == await api.analyze_task(task['id'])
    assert report['sources'] == [{'title': title, 'url': url}]
    assert [(m['indicator'], m['fit']) for m in report['matches']] == [('criterion-1', 'result')]
    assert report['matches'][0]['quote'] in quote
    monkeypatch.setattr(ic_judgment.ic_topic_scope, 'material_subject_index', index)
    peer, = api.comparison(task['id'])['peers']
    assert peer['id'] == identity and peer['matrix']['criterion-1'][0]['quote'] in quote
    assert not peer['matrix']['criterion-2'] and not peer['matrix']['criterion-3']
    groups = api.survey(api.Survey(task=task['id']))['groups']
    assert {row['id'] for rows in groups.values() for row in rows} == {identity}
    assert ic_judgment.cards()[identity]['results']


def test_platform_in_goal_and_directional_evidence():
    task = {'title': '数据传输', 'question': '使用 PCIe Gen4 ×8 FPGA DMA'}
    quote = 'H2C 方向的最大带宽为6.91 GBps'
    document = {'title': 'FPGA DMA', 'url': 'https://example.test/result', 'date': '',
                'text': quote, 'context': '使用 PCIe Gen3 ×8', 'subjects': []}
    indicators = [{'id': '1', 'label': '主机到板卡'}, {'id': '2', 'label': '板卡到主机'}]
    response = json.dumps({'matches': [{'source': '1', 'indicator': item['id'], 'quote': quote,
                                        'fit': 'result', 'relevance': '峰值'} for item in indicators]})
    hits = judgment_task_analysis.read_matches(response, {'1': document}, indicators, task)
    assert [hit['fit'] for hit in hits] == ['result', 'method']
    assert hits[0]['differentGeneration']
    document['title'] = 'NIC'
    assert judgment_task_analysis.read_matches(response, {'1': document}, indicators, task)[0]['fit'] == 'method'


def test_online_search_budget_dedup_and_failure(monkeypatch):
    from src import judgment_search as search
    task = {'title': 'PCIe FPGA DMA', 'question': '内部代号 confidential'}
    rows = [{'title': f'FPGA PCIe DMA {i}', 'doi': f'https://doi.org/10.1000/{i}',
             'abstract_inverted_index': {'FPGA': [0, 2], 'PCIe': [1], 'DMA': [3], 'transfer': list(range(4, 16))},
             'authorships': [{'author': {'display_name': 'Example'}, 'institutions': [{'country_code': 'CN'}],
                              'raw_affiliation_strings': ['Example Lab']}]} for i in range(12)]
    docs = {'1': {'title': 'Local', 'url': rows[0]['doi']}}
    monkeypatch.setattr(search, '_lookup', lambda q: rows)
    info = search.enrich(task, [], docs)
    assert info == {'query': 'PCIE FPGA DMA', 'found': 12, 'added': 6}
    assert len(set(row['url'] for row in docs.values())) == 7
    assert docs['2']['text'].startswith('FPGA PCIe FPGA DMA') and not docs['2']['subjects']
    def offline(query):
        raise TimeoutError()
    monkeypatch.setattr(search, '_lookup', offline)
    assert search.enrich(task, [], docs)['warning'] and len(docs) == 7


def test_quote_must_address_requested_metric():
    from src.judgment_task_analysis import checked_review
    indicators = [{'id': 'i', 'label': '数据完整性：双向比对'}, {'id': 't', 'label': '吞吐量'}]
    matches = [{'indicator': 'i', 'quote': 'transmission efficiency was 78%'},
               {'indicator': 't', 'quote': 'DMA implemented on a board'},
               {'indicator': 'i', 'quote': 'CRC checksum validation'},
               {'indicator': 't', 'quote': '实测带宽 3 GB/s'}]
    checked = checked_review({'matches': matches}, indicators)
    assert checked['matches'] == matches[2:] and checked['excluded'] == 2
    assert checked_review(checked, indicators) == checked


def test_three_review_tiers():
    task = {'id': 'local-abc', 'title': 'FPGA', 'question': ''}
    work = {'title': 'FPGA', 'url': 'https://example.test/work', 'reason': '实验', 'taskId': 'local-abc',
            'values': {'k': {'status': '已核实同口径'}}}
    assert ic_judgment._task_tier(task, [work], [], {'k'})[0] == 'priority'
    assert ic_judgment._task_tier(task, [work], [], {'other'})[0] == 'other'
    hit = {'indicator': 'k', 'fit': 'method', 'source': {'url': work['url']}, 'relevance': '调试方法'}
    work.update(taskId='elsewhere', excerpt='实测带宽 5 GB/s')
    assert ic_judgment._task_tier(task, [work], [hit], {'k'})[0] == 'potential'
    work.pop('excerpt')
    assert ic_judgment._task_tier(task, [work], [hit], {'k'})[0] == 'other'


def test_unrelated_platform_cannot_be_promoted_to_measurement():
    quote = 'NIC tracing measured a completion latency of 4 μs in a PCIe transaction test.'
    documents = {'1': {'title': 'PCIe tracing for NICs', 'url': 'https://example.test/nic',
                       'date': '', 'text': quote, 'subjects': ['example-subject']}}
    task = {'title': 'PCIe Gen4 ×8 FPGA DMA 性能验证'}
    indicators = [{'id': 'latency', 'label': '小块 DMA 时延'}]
    raw = json.dumps({'matches': [{'source': '1', 'indicator': 'latency', 'fit': 'result',
                                   'quote': quote, 'relevance': '可作时延测量参考。'}]})
    result = judgment_task_analysis.read_matches(raw, documents, indicators, task)
    assert result[0]['fit'] == 'method'


def test_delete_local_task_cleans_task_records_and_preserves_subjects(local, monkeypatch):
    path, _ = local
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(path.with_name('empty-discovery.sqlite')))
    task = api.add_task(api.TaskInput(title='待删除测试任务', goal='回归验证', topic='rtl',
                                      criteria=['覆盖率', '可重放', '运行时间'], owners=[]))
    key = task['id']
    subject = api.add_work(key, api.Work(**form(values={})))['id']
    _, _, signature, _ = ic_judgment.task_review_sources(task)
    ic_judgment.save_task_review(task, signature, {'matches': [], 'materials': 0})

    api.delete_task(key)
    assert key not in {entry['id'] for entry in api.list_tasks()['tasks']}
    assert ic_judgment.task_config(key) is None
    assert ic_judgment.task_review(task) is None
    assert not any(work.get('taskId') == key for work in ic_judgment.works())
    assert subject in {row['id'] for row in research_subjects.catalog()}
    with pytest.raises(ValueError, match='已删除'):
        ic_judgment.save_task_review(task, signature, {'matches': [], 'materials': 0})
    with pytest.raises(HTTPException, match='404'):
        api.delete_task(key)
    with pytest.raises(HTTPException, match='422'):
        api.delete_task('rtl')


def test_in_progress_is_derived_from_current_assignments_and_task_work(local):
    owners = ['ict-processors-lab', 'ict-cas']
    task = api.add_task(api.TaskInput(title='待分配任务', goal='验证回归机制', topic='rtl',
                                      criteria=['覆盖率', '可重放', '运行时间'], owners=[]))
    key = task['id']
    assert key not in {row['id'] for row in api.in_progress()['tasks']}
    scope = api.Scope(topic='rtl', title='回归验证任务', goal='核对覆盖率', owners=owners,
                      indicators=['criterion-1', 'criterion-2', 'criterion-3'])
    api.scope(key, scope)
    api.add_work(key, api.Work(**form(subjectId=owners[0], grade='internal',
                                      values={'criterion-1': {'value': '95%', 'status': '已公开'}})))
    api.add_work('rtl', api.Work(**form(subjectId=owners[1], url='https://example.test/other-task')))
    entry = next(row for row in api.in_progress()['tasks'] if row['id'] == key)
    assert entry['title'] == '回归验证任务' and entry['goal'] == '核对覆盖率'
    assert [owner['id'] for owner in entry['owners']] == owners
    assert entry['owners'][0]['stage'] == '实验验证' and entry['owners'][0]['indicatorCount'] == 1
    assert entry['owners'][1]['workCount'] == 0
    api.scope(key, scope.model_copy(update={'owners': []}))
    assert key not in {row['id'] for row in api.in_progress()['tasks']}


def test_benchmark_conditions_follow_the_publication_and_do_not_assert_a_task_metric():
    subject = {
        'id': 'flightllm-conditions-test',
        'results': [{'title': 'FlightLLM', 'year': 2024, 'role': '板级验证', 'grade': 'B',
                     'sources': ['paper'], 'topics': ['hbm']}],
        'sources': {'paper': {'title': 'FlightLLM DOI', 'url': 'https://doi.org/10.1145/3626202.3637562'}},
    }
    result = ic_judgment.capability_evidence(subject, [], {})[0]
    benchmark = result['benchmarks'][0]
    assert benchmark['conditions']['模型与批大小'] == 'OPT-6.7B，batch 1'
    assert '65.9%' in benchmark['result']
    assert '1024 输入／128 输出' in benchmark['boundary']
    assert not result.get('measurements') and not result.get('values')


def test_survey_grouping_source_requirements_and_name_confirmation(local):
    subject = api.add_work('rtl', api.Work(**form(science='national-project')))['id']
    other = api.add_work('rtl', api.Work(**form(
        name='合作团队', title='已核对联合项目', partnerId=subject, cooperation='project',
    )))['id']
    groups = api.survey(api.Survey(direction='rtl', regions=['上海']))['groups']
    assert {item['id'] for item in groups['priority']} == {subject, other}
    with pytest.raises(ValueError, match='A/B'):
        api.Work(**form(name='仅意向队伍', grade='C', partnerId=subject, cooperation='project'))
    empty = api.survey(api.Survey(direction='rtl', regions=['不存在']))
    assert empty['relax'] == ['regions']
    api.choose_name(api.NameChoice(context='material:one', name='计算所', subjectId='ict-cas'))
    assert api.find_name_choice('material:one', '计算所')['id'] == 'ict-cas'
    assert api.find_name_choice('material:two', '计算所')['id'] is None


def test_flightllm_shows_board_reference_without_matching_hbm_targets(local, monkeypatch):
    original = ic_judgment.works
    url = 'https://doi.org/10.1145/3626202.3637562'

    def works(*args, **kwargs):
        rows = original(*args, **kwargs)
        source = next(row for row in rows if row['subjectId'] == 'task-pku-guangyu-sun')
        return [*rows, {**source, 'id': 'flight-reference-test', 'url': url, 'supports': ['llm'],
                        'measurements': [], 'values': {}, 'benchmarks': ic_judgment._benchmarks([url])}]

    monkeypatch.setattr(ic_judgment, 'works', works)
    peer = next(row for row in api.comparison('hbm')['peers'] if row['id'] == 'task-pku-guangyu-sun')
    assert peer['matrix']['silicon'][0]['status'] == '相关板级实测'
    for key in ('bandwidth', 'efficiency'):
        reference = next(cell for cell in peer['matrix'][key] if cell['evidence']['url'].endswith('#S6'))
        assert reference['status'] == '不可直接比较'


def test_survey_keeps_direction_keyword_after_confirming_its_recommended_topic(local):
    subject = api.add_work('rtl', api.Work(**form(title='SystemVerilog testbench and regression')))['id']
    filters = {'keyword': 'RTLLM 回归验证怎么做', 'regions': ['上海'], 'types': ['university']}
    for direction in ('', 'rtl'):
        result = api.survey(api.Survey(direction=direction, **filters))
        assert 'rtl' in {row['id'] for row in result['recommendations']}
        assert subject in {row['id'] for group in result['groups'].values() for row in group}
    unrelated = api.survey(api.Survey(direction='rtl', keyword='不存在的检索词', capability='SystemVerilog'))
    assert not any(unrelated['groups'].values())


def test_survey_requires_domestic_affiliation_but_not_a_city(local):
    team = {
        'kind': 'team', 'aliases': [],
        'topics': ['rtl'], 'unitType': 'university',
        'sources': {'paper': {'title': 'Research paper', 'url': 'https://example.test/rtl-study'}},
        'results': [{'title': 'A SystemVerilog testbench', 'year': 2026, 'stage': '实验',
                     'role': 'RTL 验证', 'grade': 'B', 'topics': ['rtl'], 'sources': ['paper']}],
    }
    research_subjects.register_reviewed_subjects([
        {**team, 'id': 'unknown-location', 'name': 'RTL test team'},
        {**team, 'id': 'domestic-location', 'name': '国内验证团队', 'country': '中国'},
        {**team, 'id': 'overseas-location', 'name': 'Overseas RTL team', 'country': '美国', 'city': '圣克拉拉'},
    ], [])
    assert api.survey(api.Survey())['options']['regions']
    result = api.survey(api.Survey(direction='rtl'))
    matches = {row['id']: row for group in result['groups'].values() for row in group}
    assert matches['domestic-location']['city'] == ''
    assert not {'overseas-location', 'unknown-location'} & matches.keys()
    assert '圣克拉拉' not in result['options']['regions']
    filtered = api.survey(api.Survey(direction='rtl', regions=['上海']))
    assert all(row['id'] != 'domestic-location' for group in filtered['groups'].values() for row in group)


def test_comparison_excludes_overseas_public_evidence_and_leads(local):
    overseas = api.add_work('rtl', api.Work(**form(name='海外验证组', city='首尔')))['id']
    overseas_lead = api.add_work('rtl', api.Work(**form(
        name='海外验证线索', city='首尔', url='https://example.test/overseas-lead', grade='C', values={},
    )))['id']
    result = api.comparison('rtl')
    assert overseas not in {row['id'] for row in result['peers']}
    assert overseas_lead not in {row['id'] for row in result['leads']}
    assert ic_judgment.cards()[overseas]['results']


def test_survey_restricts_candidates_and_evidence_to_chosen_material(local, tmp_path, monkeypatch):
    db = tmp_path / 'discover.sqlite'
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(db))
    papers = {
        'https://doi.org/10.1234/a': 'An RTL testbench on board A',
        'https://doi.org/10.1234/b': 'An RTL testbench on board B',
    }
    discovery.upsert_items([{'title': title, 'url': url, 'content_type': 'paper'}
                            for url, title in papers.items()])
    identities = {row['url']: identity for identity, row in ic_judgment.ic_topic_scope.indexed_materials().items()}
    for subject, urls in [('company-a', list(papers)), ('company-b', [list(papers)[1]])]:
        research_subjects.register_reviewed_subjects([{
            'id': subject, 'name': subject, 'kind': 'team', 'aliases': [], 'unitType': 'enterprise',
            'city': '上海', 'topics': ['rtl'],
            'sources': {url: {'title': 'Original paper', 'url': url} for url in urls},
            'results': [{'title': papers[url], 'year': 2026, 'stage': '板级实测', 'role': '实验',
                         'grade': 'A', 'topics': ['rtl'], 'sources': [url]} for url in urls],
        }], [])
    material = identities['https://doi.org/10.1234/a']
    result = api.survey(api.Survey(material=material, direction='rtl', types=['company']))
    candidates = [row for group in result['groups'].values() for row in group]
    assert [(row['id'], row['unitType']) for row in candidates] == [('company-a', 'company')]
    assert [work['materialId'] for work in candidates[0]['matchedWorks']] == [material]
    assert not any(api.survey(api.Survey(material='missing', direction='rtl'))['groups'].values())


def test_survey_filters_roundup_subjects_by_cited_paper_topic(local, tmp_path, monkeypatch):
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(tmp_path / 'discover.sqlite'))
    scope = ic_judgment.ic_topic_scope
    news_url = 'https://example.org/roundup'
    papers = [
        ('rtl-team', 'rtl', 'RTL testbench', 'https://doi.org/10.1234/rtl'),
        ('hbm-team', 'hbm', 'HBM memory pooling', 'https://doi.org/10.1234/hbm'),
    ]
    discovery.upsert_items([{'title': 'Research roundup', 'url': news_url, 'content_type': 'news'}])
    news = next(item['id'] for item in scope.indexed_materials().values() if item['url'] == news_url)
    scope.save_material_review(news, ['rtl', 'hbm'], 'The roundup cites both papers.')
    discovery.upsert_items([{'title': title, 'url': url, 'content_type': 'paper'}
                            for _, _, title, url in papers])
    subject_cards = [{
        'id': subject, 'name': subject, 'kind': 'team', 'aliases': [], 'unitType': 'company',
        'city': '上海', 'topics': [topic], 'sources': {topic: {'title': title, 'url': url}},
        'results': [{'title': title, 'year': 2026, 'role': 'Coauthor', 'grade': 'B',
                     'topics': [topic], 'sources': [topic]}],
    } for subject, topic, title, url in papers]
    research_subjects.register_reviewed_subjects([*subject_cards, {
        **subject_cards[0], 'id': 'shared-lab', 'name': 'Shared lab',
        'topics': ['rtl', 'hbm'], 'sources': {**subject_cards[0]['sources'], **subject_cards[1]['sources']},
        'results': [*subject_cards[0]['results'], *subject_cards[1]['results']],
    }], [])
    evidence = scope.subject_evidence()
    citations = {**evidence['publication_citations'], news: ['doi:10.1234/rtl', 'doi:10.1234/hbm']}
    monkeypatch.setattr(scope, 'subject_evidence', lambda: {**evidence, 'publication_citations': citations})

    _, _, links = scope.material_subject_index()
    assert {p['url'] for p in links[news]['shared-lab']['citedPapers']} == {p[3] for p in papers}
    for subject, topic, title, _ in papers:
        groups = api.survey(api.Survey(material=news, direction=topic))['groups']
        candidates = {row['id']: row for rows in groups.values() for row in rows}
        assert candidates.keys() == {subject, 'shared-lab'}
        assert [work['title'] for work in candidates['shared-lab']['matchedWorks']] == [title]


def test_contact_expires_after_six_calendar_months():
    record = {'status': 'contacted', 'date': '2026-08-31', 'contact': '', 'updated': '2026-08-31'}
    assert ic_judgment.contact_status(record, date(2027, 2, 27))['status'] == 'contacted'
    assert ic_judgment.contact_status(record, date(2027, 2, 28))['status'] == 'unknown'


def test_bibliography_keeps_manual_cards_and_promotes_in_place(local):
    import json

    path, _ = local
    manifest = path.with_name('bibliography.json')
    work = {'id': 'W950000001', 'title': 'RTL research publication', 'date': '2026-11-01',
            'venue': 'TCAD', 'doi': 'https://doi.org/10.1109/tcad.2026.9500001'}
    manifest.write_text(json.dumps({'asOf': '2026-12-11', 'publications': {work['id']: work}, 'subjects': [
        {'id': 'I950000001', 'kind': 'institution', 'name': '计算所', 'aliases': [], 'city': '北京',
         'works': [{'work': work['id'], 'affiliations': ['计算所'], 'topics': ['rtl']}]},
        {'id': 'A950000001', 'kind': 'person', 'name': 'Test Author', 'aliases': [],
         'publicationInstitution': 'I950000001',
         'works': [{'work': work['id'], 'affiliations': ['计算所'], 'topics': ['rtl']}]},
    ]}), encoding='utf-8')
    original = {row['id']: row for row in research_subjects.catalog(path)}
    indexed_work = {**work, 'affiliations': ['计算所']}
    research_subjects.import_leads([('A950000001', 'person', 'Test Author', [], indexed_work)], path=path)
    assert research_subjects.install_bibliography(path, bibliography=manifest) == 1
    assert research_subjects.install_bibliography(path, bibliography=manifest) == 0
    cards = {row['id']: row for row in research_subjects.catalog(path)}
    assert all(cards[key] == value for key, value in original.items())
    provisional = cards['biblio-A950000001']
    assert provisional['recordBasis'] == 'bibliographic'
    assert provisional['publicationInstitutionId'] == 'ict-cas'
    assert 'parentId' not in provisional
    assert ic_judgment.resolve_name('paper:name', 'Author, Test', provisional['id'], path) == provisional['id']
    assert research_subjects.search_leads('Test Author', path=path)
    assert research_subjects.search_leads('Author, Test', path=path)[0]['id'] == 'A950000001'
    reviewed = research_subjects.confirm('A950000001', indexed_work, 'Test Author', '', path=path)
    assert reviewed['id'] == provisional['id']
    assert 'recordBasis' not in reviewed
    assert not research_subjects.search_leads('Test Author', path=path)
    assert research_subjects.install_bibliography(path, bibliography=manifest) == 0


def test_task_survey_matches_specific_authors_and_task_evidence(local):
    result = api.survey(api.Survey(task='hbm', scopes=['person']))
    matches = [row for group in result['groups'].values() for row in group]
    assert {'孙广宇', '杨建磊', '翟建旺'} <= {row['name'] for row in matches}
    assert all(row['scope'] == 'person' and row['matchedWorks'] for row in matches)
    assert '北京大学' not in {row['name'] for row in matches}
    sun = next(row for row in matches if row['name'] == '孙广宇')
    assert not any('带宽' in label for label in sun['matchedIndicators'])
    assert any('带宽' in label for label in sun['limitedIndicators'])
    assert not any(api.survey(api.Survey(task='hbm', capability='流片验证'))['groups'].values())
    in_school = api.survey(api.Survey(organization='trial-pku'))['groups']
    assert '孙广宇' in {row['name'] for group in in_school.values() for row in group}
    assert '北京大学' not in {row['name'] for group in in_school.values() for row in group}
    with pytest.raises(HTTPException, match='422'):
        api.scope('hbm', api.Scope(topic='hbm', owners=['trial-pku'], indicators=['hbm-pim', 'llm', 'stack']))


def test_institution_granularity_treats_academy_affiliated_institute_as_specific():
    scope = research_subjects.collaboration_scope
    assert scope({'name': '中国科学院', 'kind': 'institution'}) == 'parent'
    assert scope({'name': '中国科学院微电子研究所', 'kind': 'institution'}) == 'institution'
    assert scope({'name': '电子科技大学信息与软件工程学院', 'kind': 'institution'}) == 'unit'
