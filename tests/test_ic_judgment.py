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


def test_survey_accepts_limits_on_their_own_and_lists_task_indicators(local):
    api.scope('rtl', api.Scope(topic='rtl', owners=['ict-processors-lab'],
                              indicators=['riscv', 'testbench', 'reproduction']))
    result = api.survey(api.Survey(keyword='  '))
    assert result['groups'] == {} and not result['recommendations']
    example = api.add_work('rtl', api.Work(**form(name='地区筛选测试组')))['id']
    for extra in ({'regions': ['上海']}, {'types': ['university']},
                  {'types': ['university'], 'regions': ['上海']}, {'scopes': ['team'], 'keyword': '  '}):
        result = api.survey(api.Survey(**extra))
        rows = [item for group in result['groups'].values() for item in group]
        assert example in {item['id'] for item in rows}
        for row in rows:
            assert not extra.get('regions') or '上海' in row['regions']
            assert not extra.get('types') or row['unitType'] == 'university'
            assert not extra.get('scopes') or row['scope'] == 'team'
    for task in result['options']['tasks']:
        expected = api.comparison(task['id'])['indicators']
        assert task['indicators'] == [{'id': item['id'], 'label': item['label']} for item in expected]


def test_survey_research_keyword_must_describe_work_not_just_a_name(local):
    name = '珊瑚联合研究室'
    identity = api.add_work('rtl', api.Work(**form(name=name)))['id']
    by_name = api.survey(api.Survey(keyword=name))
    assert not any(row['id'] == identity for rows in by_name['groups'].values() for row in rows)
    by_work = api.survey(api.Survey(keyword='核对用研究报告'))
    assert any(row['id'] == identity for rows in by_work['groups'].values() for row in rows)


@pytest.mark.parametrize('mask', range(1, 16))
def test_any_combination_scopes_the_same_work(local, mask):
    lab = api.add_work('rtl', api.Work(**form(
        title='Optical interconnect scheduling benchmark', science='award',
        url='https://example.test/scheduling')))['id']
    filters = [('direction', 'rtl'), ('regions', ['上海']), ('types', ['university']), ('capability', '互连 调度')]
    chosen = {key: value for i, (key, value) in enumerate(filters) if mask & (1 << i)}
    data = api.survey(api.Survey(**chosen))
    rows = [row for group in data['groups'].values() for row in group if row['id'] == lab]
    assert len(rows) == 1 and rows[0]['group'] == 'potential'
    assert 2 <= len(rows[0]['issues']) <= 3
    assert all(issue.get('url') for issue in rows[0]['issues'])


def test_survey_no_synthetic_cross_work_match_or_loose_acronyms(local):
    lab = api.add_work('rtl', api.Work(**form(title='Zircon platform', url='https://example.test/one')))['id']
    api.add_work('rtl', api.Work(**form(subjectId=lab, title='Pattern classification', url='https://example.test/two')))
    result = api.survey(api.Survey(subject=lab, keyword='Zircon', capability='classification'))
    assert not any(result['groups'].values())
    assert result['relaxCounts']['keyword'] == result['relaxCounts']['capability'] == 1
    assert not ic_judgment.matches_term('PIM', 'spimote')
    assert not ic_judgment.matches_term('存内计算', 'spimote')
    assert ic_judgment.matches_term('PIM 功耗', 'power and performance of 存内计算')
    assert not ic_judgment.matches_term('存内计算 功耗', 'PIM throughput')
    assert ic_judgment.matches_term('RTL 仿真日志', 'SystemVerilog simulations with logging')
    assert not ic_judgment.matches_term('RTL 仿真日志', 'RTL simulation')
    assert ic_judgment.matches_term('ＫＶ 缓存', 'KV cache')


def test_survey_separates_relevant_science_from_unrelated_cooperation(local):
    owner = api.add_work('rtl', api.Work(**form(name='共建单位', url='https://example.test/partner')))['id']
    lab = api.add_work('rtl', api.Work(**form(name='合作团队', title='Alpha 联合项目',
        partnerId=owner, cooperation='project', cooperationIsAI=True, url='https://example.test/joint')))['id']
    api.add_work('rtl', api.Work(**form(subjectId=lab, title='Beta 实测结果', science='national-project',
        url='https://example.test/science')))
    query = lambda word: api.survey(api.Survey(keyword=word, subject=lab))['groups']
    assert query('alpha')['priority'][0]['sources'][0]['url'].endswith('/joint')
    beta = query('beta')
    assert not beta['priority'] and beta['potential'][0]['sources'][0]['url'].endswith('/science')
    assert all(i['url'].endswith('/science') for i in beta['potential'][0]['issues'])
    for claim in ('意向合作', 'Plans to build', '合作签约', '撤稿说明', 'Retracted publication'):
        with pytest.raises(ValueError):
            api.Work(**form(title=claim, partnerId=owner, cooperation='project', cooperationIsAI=True))


def test_partner_is_specific_to_the_current_owner_and_separate_from_ai(local):
    first, second = [api.add_work('rtl', api.Work(**form(name='承担' + code, url='https://example.test/' + code)))['id']
                     for code in ('one', 'two')]
    def assign(owner):
        api.scope('rtl', api.Scope(topic='rtl', owners=[owner], indicators=['riscv', 'formal', 'testbench']))
    def peer_work():
        return next(r for r in api.comparison('rtl')['peers'] if r['id'] == lab)['works'][0]
    assign(first)
    lab = api.add_work('rtl', api.Work(**form(name='共同研究单位', title='联合试验',
        partnerId=first, relation='partner', cooperation='platform', cooperationIsAI=False)))['id']
    assert peer_work()['relation'] == 'partner' and peer_work()['partnerName'] == '承担one'
    assert not api.survey(api.Survey(subject=lab))['groups']['priority']
    assign(second)
    assert peer_work()['relation'] != 'partner' and not peer_work().get('partnerName')
    with pytest.raises(HTTPException):
        api.add_work('rtl', api.Work(**form(subjectId=lab, relation='partner', partnerId=first, cooperation='paper')))


def test_legacy_topics_resolve_transitively_and_never_force_ambiguous_names(local):
    from src import ic_visits
    _, topics = local
    history = [*topics, {'id': 'old-a', 'status': 'merged', 'name': '旧标识', 'merged_into': 'old-b'},
               {'id': 'old-b', 'status': 'merged', 'name': '前身', 'merged_into': 'rtl'},
               {'id': 'old-c', 'status': 'merged', 'name': '前身', 'merged_into': 'hbm'},
               {'id': 'cycle1', 'status': 'merged', 'merged_into': 'cycle2'},
               {'id': 'cycle2', 'status': 'merged', 'merged_into': 'cycle1'}]
    aliases = ic_visits.direction_routes(history)
    assert aliases['旧标识'] == aliases['old-a'] == 'rtl'
    assert not {'前身', 'cycle1', 'cycle2'}.intersection(aliases)
    api.add_work('rtl', api.Work(**form()))
    data = ic_judgment.survey({'direction': 'old-a', 'regions': ['上海市']}, topics=history)
    current = ic_judgment.survey({'direction': 'rtl', 'regions': ['上海']}, topics=history)
    assert data['groups'] == current['groups'] and any(data['groups'].values())


def test_topic_only_cannot_qualify_for_unrelated_task_or_raise_stage(local):
    topic = 'rtl'
    task = api.add_task(api.TaskInput(title='材料寿命复测', goal='评估长期工作负载的退化情况', topic=topic,
                                    criteria=['寿命边界', '独立测试记录', '环境漂移']))['id']
    original = api.add_work('rtl', api.Work(**form(science='award')))['id']
    row = api.survey(api.Survey(task=task, subject=original))['groups']['other'][0]
    assert row['topicOnly'] and not row['matchedIndicators'] and not row['limitedIndicators']
    assert '专题' in row['reason']
    assert not any(api.survey(api.Survey(task=task, indicator='criterion-1', subject=original))['groups'].values())


def test_subject_updates_and_public_anchors_use_source_identity(local):
    path, topics = local
    identity = api.add_work('rtl', api.Work(**form()))['id']
    api.add_work('rtl', api.Work(**form(subjectId=identity, title='同源勘订', url='https://example.test/public-report#part')))
    card = api.card(identity)
    updates = api.subject_updates([identity, 'missing', identity])
    assert list(updates) == [identity] and len(updates[identity]) == 1
    assert updates[identity] == card['progress']
    event = updates[identity][0]
    assert set(event) == {'key', 'title', 'url', 'date', 'grade', 'level'}
    api.scope('rtl', api.Scope(topic='rtl', owners=[identity], indicators=['riscv', 'formal', 'testbench']))
    api.add_work('rtl', api.Work(**form(subjectId=identity, grade='internal', title='私有测试资料',
        url='https://example.test/internal-report')))
    api.update_contact(identity, api.Contact(status='contacted', date=date(2026, 12, 1), contact='私有联系人'))
    assert api.subject_updates([identity]) == updates
    api.add_work('rtl', api.Work(**form(subjectId=identity, level=4)))
    upgraded = api.subject_updates([identity])[identity][0]
    assert upgraded['key'] == event['key'] and upgraded['level'] > event['level']
    assert '私有' not in str(ic_judgment.topic_progress({**topics[0], 'events': []}, path))


def test_public_result_link_and_unreviewed_assessment_do_not_leak_across_topics(local, monkeypatch):
    from src import ic_result_evidence

    source = {'title': '公开实验记录', 'url': 'https://example.test/material', 'grade': 'B'}
    work = {'title': '独立工作', 'date': '2026', 'grade': 'B', 'formalTopics': ['rtl'],
            'reason': '摘要', 'sources': [source], 'evaluation': {},
            'verifiedAbstract': 'Cost is a critical bottleneck. The benchmarks use two systems. The code is publicly available.'}
    cards = {'unit': {'results': [work], 'partners': []}}
    monkeypatch.setattr(ic_judgment, 'evidence_index', lambda *a: (None, cards))
    rows = list(ic_judgment._local_comparison_evidence({'rtl'}, {'unit': {'collaborationScope': 'unit'}}, [], cards))
    anchor = rows[0]['progress']
    assert anchor.startswith('evidence-') and 'https' not in anchor
    def events(topic, link):
        record = ic_judgment.topic_progress({'id': topic, 'events': []}, focus=link)
        return [e for e in record['events'] if e['id'] == anchor]
    assert not events('hbm', anchor) and not events('rtl', '')
    assert events('rtl', anchor)[0]['sources'][0]['url'] == source['url']
    assert not rows[0]['level'] and not rows[0]['evaluation']
    result = ic_result_evidence.annotated(work)
    assert len(result['readingAids']) == 3 and not result['evaluation']
    assert all(r['text'] in work['verifiedAbstract'] for r in result['readingAids'].values())
    assert not ic_result_evidence.reading_aids({**work, 'grade': 'C'})
    assert not ic_result_evidence.reading_aids({**work, 'verifiedAbstract': '', 'title': 'A public bottleneck'})


def test_handoff_keeps_the_attributed_work_when_a_measurement_has_a_different_url(local, monkeypatch):
    original = ic_judgment.works
    report = 'https://example.test/paper'
    citation = 'https://example.test/supplement/measurements#table-1'
    team = api.add_work('rtl', api.Work(**form(title='实验报告', url=report, values={})))['id']
    api.add_work('rtl', api.Work(**form(title='另一项不相干工作', subjectId=team, url=citation, values={})))
    def with_table(*args, **kwargs):
        rows = original(*args, **kwargs)
        for work in rows:
            if work['url'] == report:
                work['benchmarks'] = [{'source': {'title': '测量附表', 'url': citation, 'grade': 'B'},
                    'taskReferences': {'rtl': {'testbench': {'status':'不可直接比较','value':'仅可复用测量方法'}}}}]
        return rows
    monkeypatch.setattr(ic_judgment, 'works', with_table)
    comparison = api.comparison('rtl')
    item = next(d for d in comparison['decisions'] if d['id'] == 'testbench')
    offer = next(o for o in item['offers'] if o['id'] == team)
    assert offer['limited'] and offer['source']['url'] == citation and offer['workUrl'] == report
    survey = api.survey(api.Survey(task='rtl', indicator='testbench', subject=team))
    hit = next(row for group in survey['groups'].values() for row in group)
    assert not hit['matchedIndicators'] and hit['limitedIndicators'] == [item['label']]
    assert hit['issues'][0]['source']['url'] == citation
    assert [work['title'] for work in hit['matchedWorks']] == ['实验报告']
    by_task = api.survey(api.Survey(task='rtl', subject=team))
    default_hit = next(r for group in by_task['groups'].values() for r in group)
    assert default_hit['issues'][0]['indicator'] == 'testbench'
    assert default_hit['issues'][0]['origin'] == '任务指标' and '缺口' not in default_hit['issues'][0]['text']


def test_visit_audit_catches_wrong_team_work_citation_and_promotion():
    from copy import deepcopy
    from scripts.audit_judgment_visits import check_indicator

    article = {'url': 'https://example.test/article', 'grade': 'B'}
    table = {'url': 'https://example.test/appendix', 'grade': 'B'}
    offer = {'id': 'peer', 'status': '不可直接比较', 'limited': True, 'workUrl': article['url'], 'source': table}
    item = {'id': 'criterion', 'label': '待确认条件', 'offers': [offer]}
    summary = {'visitCount': 1, 'limitedVisits': 1}
    row = {'id': 'peer', 'group': 'other', 'topicOnly': False, 'sources': [article],
           'matchedWorks': [{'sources': [article]}], 'matchedIndicators': [], 'limitedIndicators': [item['label']],
           'issues': [{'text': '条件如何设置？', 'origin': '任务指标', 'taskId': 'sample',
                       'indicator': item['id'], 'source': table, 'url': table['url']},
                      {'text': '如何复现？', 'origin': '代表成果', 'url': article['url']}]}
    assert not check_indicator('sample', item, summary, {'other': [row]})
    assert not check_indicator('sample', {**item, 'offers': []}, {'visitCount': 0, 'limitedVisits': 0}, {})
    assert check_indicator('sample', item, summary, {}) == ['missing_subject']
    invalid = deepcopy(row)
    invalid['issues'][0]['taskId'] = 'other-task'
    invalid['matchedWorks'] = [{'sources': [table]}]
    invalid['matchedIndicators'] = [item['label']]
    problems = check_indicator('sample', item, summary, {'other': [invalid, {**row, 'id': 'another'}]})
    assert set(problems) == {'unexpected_subject', 'wrong_work', 'wrong_indicator_citation', 'reference_promoted'}


def test_visit_citations_follow_the_exact_paper_and_not_a_similar_title():
    from src import ic_visits

    def ref(code):
        return {'title': '同方向研究', 'url': 'https://doi.org/10.1111/' + code, 'grade': 'B'}
    def paper(code):
        return {'grade': 'B', 'venue': 'JSSC', 'sources': [ref(code)]}
    t = {'id': 'emerging', 'status': 'active', 'events': [{'sources': [{**ref('first'), 'id': 'new'}]}]}
    events = ic_visits.topic_sources([t], {})
    assert ic_visits.cited_topics(paper('first#fig2'), events) == {'emerging'}
    assert not ic_visits.cited_topics(paper('other'), events)
    people = [{'id': k, 'name': '同名作者'} for k in ('a', 'b', 'c')]
    evidence = {'a': {'results': [paper('other')]}, 'b': {'results': [paper('first')]},
                'c': {'results': [{**paper('first'), 'grade': 'internal'}]}}
    keys = ic_judgment.ic_topic_scope.source_keys(ref('first')['url'])
    assert [p['id'] for p in ic_visits.authors_for(keys, people, evidence, '', {})] == ['b']
    assert not ic_visits.authors_for(keys, people, evidence, 'material', {'a'})
    indexed = {'new': {'assignments': [{'id':'general'}]}}
    empty = ic_visits.empty_topic(t, {'general':'大方向'}, indexed, {}, {}, set(), set())
    assert '未关联' in empty['reason'] and empty['alternatives'][0]['id'] == 'general'
    assert '国内' in ic_visits.empty_topic(t, {}, indexed, {}, {'new': {'a'}}, set(), set())['reason']


def test_science_project_requires_attribution_role_and_a_known_start():
    from src import ic_visits
    project = {'title': '多层封装平台', 'source': 'https://example.test/funds', 'authority': 'official',
               'role': '项目负责人', 'proof': '可核验的资助记录', 'period': '2024年3月至2027年9月', 'sponsor': '国家自然科学基金'}
    def works(**options):
        return list(ic_visits.project_works({'publicProfile': {'projects': [{**project, **options}]}}))
    for key in ({'role':'校友'}, {'proof':''}, {'source':'file:///local'}, {'authority':'unknown'}):
        assert not works(**key)
    assert works()[0]['date'] == '2024-03'
    def tier(**kw):
        return ic_visits.qualify({}, [], works(**kw), set(), date(2026, 12, 24), False)[0]
    assert tier() == 'potential'
    assert tier(sponsor='省级科研基金') == tier(authority='corroborated') == tier(period='截至 2026') == 'other'
    assert tier(period='2021-03 至 2026-03') == tier(period='2028-01') == 'other'
    assert ic_visits.recent({'date':'2023-12-24'}, date(2026,12,24))
    assert not ic_visits.recent({'date':'2023-12-23'}, date(2026,12,24))


def test_preprint_is_a_lead_until_an_independent_publication_or_project_is_confirmed():
    from src import ic_visits
    url = 'https://arxiv.org/abs/2501.12345'
    proof = {'title': 'Joint research', 'url': url, 'grade': 'B', 'date': '2025-04-01',
             'studyId': 'arxiv:2501.12345', 'topics': ['scope']}
    work = {'title': proof['title'], 'grade': 'B', 'sources': [proof], 'date': proof['date'], 'visitStudy': proof['studyId']}
    partner = {'form':'联合公开预印本', 'topic':'scope','ai':True,'sources':[proof], 'name':'联合团队'}
    def qualify(partners, works):
        return ic_visits.qualify({}, partners, works, {'scope'}, date(2026,12,24), True)
    assert qualify([partner], [work])[0] == 'other'
    assert qualify([{**partner, 'form':'联合发表论文'}], [work])[0] == 'other'
    project = {'title':'共同项目记录', 'url':'https://example.test/grant', 'grade':'A', 'date':'2025-05-01'}
    published = {**partner, 'form':'联合承担项目', 'sources':[project]}
    tier, _, sources = qualify([partner, published], [work, {**project, 'sources':[project]}])
    assert tier == 'priority' and sources == [project]


def test_visit_order_prefers_source_quality_then_source_date():
    from src import ic_visits
    def key(grade, when, latest=''):
        return ic_visits.visit_order({'latest':latest, 'sources':[{'grade':grade, 'date':when}]}, 'potential')
    assert key('A','2025') > key('B','2026') > key('C','2026')
    assert key('B','2025-05') > key('B','2025-04', '2026')
    assert ic_visits.agenda([{'text':'确定吗？','url':'https://example.test/one'},
                             {'text':'确定吗?','url':'https://example.test/duplicate'},
                             {'text':'虚构出处','url':'javascript:alert(1)'}]) == [
                                {'text':'确定吗？','url':'https://example.test/one'}]


def test_survey_grouping_source_requirements_and_name_confirmation(local):
    subject = api.add_work('rtl', api.Work(**form(science='national-project')))['id']
    other = api.add_work('rtl', api.Work(**form(
        name='合作团队', title='已核对联合项目', partnerId=subject, cooperation='project', cooperationIsAI=True,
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
    active = {item['label'] for item in result['options']['indicators']}
    assert result['options']['taskGoal'] == api.comparison('hbm')['task']['question']
    for group in result['groups'].values():
        for row in group:
            assert set(row['matchedIndicators'] + row['limitedIndicators']) <= active
        order = [ic_judgment.ic_visits.visit_order(row, row['group']) for row in group]
        assert order == sorted(order, reverse=True)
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


def test_no_missing_or_internal_only_gap_is_promoted_to_a_visit_issue(local):
    owner = 'ict-processors-lab'
    api.scope('rtl', api.Scope(topic='rtl', owners=[owner], indicators=['riscv', 'testbench', 'reproduction']))
    api.add_work('rtl', api.Work(**form(subjectId=owner, grade='internal', level=5,
        title='内部复核记录', url='https://example.test/internal',
        values={'reproduction': {'value': '待核对日志', 'status': '缺口'}})))
    result = api.comparison('rtl')
    decision = result['decisions'][-1]
    assert decision['owners'][0]['label'] == '未见公开'
    assert decision['owners'][0]['internal'] == '缺口'
    assert result['owners'][0]['publicLevel'] == 3 and result['owners'][0]['internalLevel'] == 5
    assert all(s['grade'] == 'internal' for s in result['owners'][0]['stageEvidence'])
    assert '内部复核记录' not in str(api.survey(api.Survey(task='rtl')))
    assert len(result['decisions']) == 3
    assert not any('person' == team['scope'] for team in result['peers'] if team.get('stageSignature'))


def test_gap_has_two_traceable_sources_and_is_bound_to_one_metric(local):
    owner = 'ict-processors-lab'
    api.scope('rtl', api.Scope(topic='rtl', owners=[owner], indicators=['riscv', 'testbench', 'reproduction']))
    api.add_work('rtl', api.Work(**form(subjectId=owner, url='https://example.test/owner',
        values={'reproduction': {'value': '独立复现未通过', 'status': '缺口'}})))
    peer = api.add_work('rtl', api.Work(**form(name='复现实验室', url='https://example.test/replay',
        values={'reproduction': {'value': '提供脚本、日志与版本清单', 'status': '已公开'}})))['id']
    unrelated = api.add_work('rtl', api.Work(**form(name='只测回归的团队')))['id']
    item = api.comparison('rtl')['decisions'][-1]
    assert item['owners'][0]['state'] == 'gap'
    assert not item['owners'][0]['conflict']
    assert peer in {offer['id'] for offer in item['offers']}
    found = api.survey(api.Survey(task='rtl', indicator='reproduction'))
    visits = {row['id']:row for rows in found['groups'].values() for row in rows}
    assert unrelated not in visits and owner not in visits
    visit = visits[peer]
    issue = visit['issues'][0]
    assert issue['url'].endswith('/owner') and issue['source']['url'].endswith('/replay')
    assert '独立复现未通过' in issue['text'] and issue['grade'] in ('A', 'B')
    assert visit['taskTitle'] == api.comparison('rtl')['task']['title']
    assert issue['indicator'] == 'reproduction' and issue['origin'] == '同向队伍对照'
    assert 2 <= len(visit['issues']) <= 3
    direction = api.survey(api.Survey(direction='rtl', subject=peer))
    candidates = [row for rows in direction['groups'].values() for row in rows]
    assert candidates and not any(i.get('taskId') for row in candidates for i in row['issues'])
    assert '独立复现未通过' not in str(direction['groups'])
    assert '缺口' not in str(api.survey(api.Survey(task='rtl', subject=unrelated))['groups'])
    api.add_work('rtl', api.Work(**form(subjectId=owner, url='https://example.test/pass',
        values={'reproduction': {'value': '完成复现', 'status': '优势'}})))
    item = api.comparison('rtl')['decisions'][-1]
    assert item['owners'][0]['state'] == 'conflict' and len(item['owners'][0]['basis']) == 2
    visits = api.survey(api.Survey(task='rtl', indicator='reproduction'))
    assert '有已核实缺口' not in str(visits['groups'])
    assert not any(api.survey(api.Survey(task='rtl', indicator='unrelated'))['groups'].values())
    with pytest.raises(HTTPException, match='422'):
        api.survey(api.Survey(indicator='riscv'))


def test_expert_review_does_not_relabel_evidence_or_survive_a_changed_stage(local):
    team = api.comparison('rtl')['peers'][0]
    assert team['level'] > 0 and team.get('stageSignature')
    assert api.comparison('rtl')['audit']['percent'] is None
    rating = dict(subjectId=team['id'], related=True, signature=team['stageSignature'])
    api.stage_check('rtl', api.StageCheck(**rating, level=team['level']))
    before = api.comparison('rtl')['audit']
    assert (before['checked'], before['percent']) == (1, 100)
    api.stage_check('rtl', api.StageCheck(**rating, level=1))
    fresh = api.comparison('rtl')
    assert fresh['audit']['checked'] == 1 and fresh['audit']['percent'] == 0
    assert fresh['peers'][0]['level'] == team['level']
    api.stage_check('rtl', api.StageCheck(**rating, level=None))
    assert api.comparison('rtl')['audit']['checked'] == 0
    api.stage_check('rtl', api.StageCheck(**rating, level=team['level']))
    api.add_work('rtl', api.Work(**form(subjectId=team['id'], level=5)))
    updated = api.comparison('rtl')['audit']
    assert updated['checked'] == 0 and updated['outdated'] == 1
    with pytest.raises(HTTPException, match='409'):
        api.stage_check('rtl', api.StageCheck(**rating, level=3))
    assert 'stageSignature' not in str(api.card(team['id']))


def test_strict_visit_groups_and_rolling_dates(local):
    from src import ic_visits

    today = date(2026, 12, 11)
    assert ic_visits.recent({'date':'2023-12-11'}, today)
    assert not ic_visits.recent({'date':'2023-12-10'}, today)
    assert not ic_visits.recent({'date':'2023'}, today)
    assert not ic_visits.recent({'date':'2027-01-01'}, today)
    peer = api.add_work('rtl', api.Work(**form(name='普通团队')))['id']
    project = api.add_work('rtl', api.Work(**form(name='项目团队', science='national-project')))['id']
    old = api.add_work('rtl', api.Work(**form(name='较早团队', science='award', date='2022-10-02')))['id']
    groups = api.survey(api.Survey(direction='rtl', regions=['上海']))['groups']
    assert {peer, old} <= {row['id'] for row in groups['other']}
    assert project in {row['id'] for row in groups['potential']}
    with pytest.raises(ValueError, match='意向'):
        api.Work(**form(title='人工智能合作签约仪式', partnerId=peer, cooperation='project'))
    for record, expected in [({'venue':'ISSCC', 'grade':'B'}, 'potential'),
                             ({'venue':'Engineering', 'grade':'B'}, 'potential'),
                             ({'venue':'Journal of Electrical Engineering', 'grade':'A'}, 'other'),
                             ({'venue':'DAC', 'grade':'C'}, 'other'),
                             ({'venue':'DAC Workshop', 'grade':'A'}, 'other')]:
        work = {**record, 'title':'验证', 'year':2025, 'sources':[{'url':'https://example.test', 'grade':record['grade']}]}
        assert ic_visits.qualify({}, [], [work], set(), today, False)[0] == expected


def test_task_fit_does_not_override_ai_visit_evidence(local, monkeypatch):
    entry = api.add_task(api.TaskInput(title='同口径任务', goal='测试', topic='rtl',
                                      criteria=['复核日志','测试平台','指标单位']))
    identity = api.add_work(entry['id'], api.Work(**form(name='技术匹配团队',
        values={'criterion-1':{'value':'日志核验通过', 'status':'已核实同口径'}})))['id']
    monkeypatch.setattr(ic_judgment, 'task_review', lambda *args: {'matches':[], 'materials':1})
    result = api.survey(api.Survey(task=entry['id']))
    assert not result['groups']['priority']
    row = next(row for row in result['groups']['other'] if row['id'] == identity)
    assert '同口径' in row['taskFit']


def test_dynamic_topics_require_an_actual_source_match(local, monkeypatch):
    _, topics = local
    person = 'ict-processors-lab'
    entry = api.card(person)['results'][0]
    topical = {**entry, 'materialLinks':[{'id':'m-one', 'title':'shared', 'kind':'paper'}]}
    graph, evidence = ic_judgment.evidence_index()
    monkeypatch.setattr(ic_judgment, 'evidence_index', lambda *args:(graph,
        {**evidence, person:{'results':[topical], 'partners':[]}}))
    for code, status, source in [('first','active','m-one'), ('second','active','m-two'), ('old','merged','m-one')]:
        topics.append({'id':code,'name':code,'status':status,'follow_up':'核对版本',
                       'events':[{'id':'e', 'sources':[{'id':source}]}]})
    options = {t['id'] for t in api.survey(api.Survey())['options']['topics']}
    assert {'first','second'} <= options and 'old' not in options
    rows = api.survey(api.Survey(direction='first', subject=person))['groups']
    hit = next(row for group in rows.values() for row in group)
    assert hit['issues'][0]['topic'] == 'first'
    assert hit['issues'][0]['progress'] == 'e'
    assert not any(api.survey(api.Survey(direction='second', subject=person))['groups'].values())


def test_same_topic_does_not_transfer_another_papers_questions():
    from src import ic_visits, ic_topic_scope
    record = {'id': 'analog', 'name': '模拟电路', 'follow_up': '该框架如何复现？',
              'events': [{'id': 'p1', 'sources': [{'url': 'https://example.test/framework'}]}]}
    works = [{'title': '读出集成电路', 'grade': 'B'}]
    unrelated = ic_topic_scope.source_keys('https://example.test/circuit')
    assert not ic_visits.follow_up_for(['analog'], {'analog': record}, works, unrelated)
    assert '测试条件' in ic_visits.question_for_work(works[0])
    keys = ic_topic_scope.source_keys('https://example.test/framework')
    issue = ic_visits.follow_up_for(['analog'], {'analog': record}, works, keys)
    assert issue['progress'] == 'p1' and issue['url'] == 'https://example.test/framework'


def test_venue_evidence_is_tied_to_subject_and_work_even_with_shared_page():
    j = ic_judgment
    venues = j._reviewed_venues(j.CAMPUS_REVIEW.stat().st_mtime_ns)
    zju = [(name, title, url) for name, title, url in venues if 'ic.zju.edu.cn' in url]
    assert len(zju) >= 2
    name, title, url = zju[0]
    item = {'title': title, 'year': 2026, 'grade': 'B', 'role': '验证', 'sources': ['u']}
    subj = {'id': 'one', 'name': name, 'results': [item], 'sources': {'u': {'url': url, 'title': '官网'}}}
    def read():
        return j.capability_evidence(subj, [], {}, venues=venues)[0]
    assert read()['venue'] == 'ISSCC'
    subj['name'] = zju[1][0]
    assert not read().get('venue')
    item['title'] = zju[1][1]
    assert read()['venue'] == 'ISSCC'
    item['grade'] = 'C'
    assert not read().get('venue')


def test_batch_classification_keeps_independent_records_and_refreshes():
    from src import ic_topic_scope as scope
    original = scope.classify('RISC-V RTL testbench')
    assert original
    with scope.classification_batch():
        result = scope.classify('RISC-V RTL testbench')
        assert result == original
        result[0]['terms'].clear()
        assert scope.classify('RISC-V RTL testbench') == original
    assert scope._batch.get() is None
