"""Evidence lineage on new tasks. No subject database, search or model required."""
from copy import deepcopy

import pytest

from src import ic_judgment as store, ic_topic_scope as scope, judgment_criteria as criteria
from src import judgment_evidence as evidence, judgment_support as support, judgment_team_fit as fit
from src import judgment_visit_advice as visits, team_retrieval


def task(label='校准残差 ≤ 3 mm', *, name='校准过程核查', **kw):
    return dict(id='local-test', topic='measure', title=name, question='按量规校准',
                criteria=[{'id': 'a', 'label': label}], metrics=[], **kw)


def work(text, key='alpha', **kw):
    return dict(id=key, subjectId='subject', title='示例记录' + key, grade='B',
                sources=[{'url': 'https://example.org/works/' + key}], excerpt=text, **kw)


def subject(level='team', country='CN', byline=False):
    return {'id': 'subject', 'name': '测量组', 'collaborationScope': level, 'aliases': [],
            'country': country, 'paperGroup': byline}


def audit(t, rows, who=None, papers=None, review=None):
    return evidence.audit(t, None, {'subject': who or subject()}, {'subject': {'results': rows}}, papers or {}, review)


def paper(url, body, **kw):
    return dict(title='公开的测量记录', url=url, keys=scope.source_keys(url),
                kind='paper', evidence_text=body, source_excerpt=True, **kw)


def test_original_catalogue_scope_needs_unique_task_id_topic_and_label():
    legacy = work('', reason='搭建了独立装置并完成原型试验。', reviewedOn='2026-01-11',
                  supports=['a'], topic='measure')
    t = task('独立装置试验案例')
    bindings = store._review_bindings({'tasks': [t]}, legacy)
    assert bindings == {t['id']: {'a': t['criteria'][0]['label']}}
    legacy['reviewBindings'] = bindings
    assert audit(t, [legacy])['rows'][0]['status'] == 'annotation'
    assert audit({**t, 'id': 'different'}, [legacy])['rows'][0]['status'] == 'unlocated'
    assert audit(task('校准残差'), [legacy])['rows'][0]['status'] == 'unlocated'
    assert not store._review_bindings({'tasks': [t, {**t, 'id': 'two'}]}, legacy)
    assert not store._review_bindings({'tasks': [t]}, dict(legacy, taskId='other'))
    assert not store._review_bindings({'tasks': [t]}, dict(legacy, topic='other'))
    assert not store._review_bindings({'tasks': [t]}, dict(legacy, supports=['a', 'unknown']))
    assert not fit.reviewed_indicators(dict(legacy, taskId='other'), t['id'], bindings[t['id']])
    assert not fit.reviewed_indicators(dict(legacy, reviewedOn=''), t['id'], bindings[t['id']])


@pytest.mark.parametrize('kind,country,byline,status', [
    ('person', 'CN', False, 'person'), ('parent', 'CN', False, 'parent'),
    ('team', 'CN', True, 'byline'), ('unit', 'US', False, 'external'),
])
def test_person_byline_and_external_work_are_not_domestic_proofs(kind, country, byline, status):
    t = task()
    w = work('已测得校准残差为 2 mm。', taskId=t['id'], reviewedOn='2025-10-01',
             supports=['a'], reason='检查过不同工作点的偏差。')
    row = audit(t, [w], subject(kind, country, byline))['rows'][0]
    assert row['status'] == ('reference' if status == 'external' else 'attribution')
    assert row['sources'][0]['owner'] == status


def test_current_protocol_follows_quotation_into_screen_and_survey():
    t = task()
    t['metrics'] = [{**t['criteria'].pop(), 'unit': 'mm', 'conditions': {'platform': '二号平台', 'setting': '转速 20 rpm'}}]
    req = fit._scope(t, None)
    assert req['conditions']['a'] == ['二号平台', '转速 20 rpm']
    for text, good in [
        ('二号平台，转速 20 rpm，测得校准残差为 2 mm。', True),
        ('二号平台，转速 30 rpm，测得校准残差为 2 mm。', False),
        ('一号平台，转速 20 rpm，测得校准残差为 2 mm。', False),
        ('转速 20 rpm，二号平台记录了电压。测得校准残差为 2 mm。', False),
        ('二号平台，转速 20 rpm，测得校准残差为 2 ms。', False),
    ]:
        row = {'facts': [{'text': text, 'kind': 'excerpt'}]}
        assert bool(fit._passages(row, req)) == good
        assert (audit(t, [work(text)])['rows'][0]['status'] == 'record') == good
        assert bool(visits._evidence_gap(req['indicators']['a'], {'kind': 'record'}, text,
                                          req['conditions']['a'])) != good


@pytest.mark.parametrize('text,good', [
    ('对照标准件完成了全链路误差测量。', True),
    ('对照参考模型完成了全链路误差测量。', True),
    ('验证了标准件。', False),
    ('对照参考模型完成了局部误差测量。', False),
    ('完成了全链路误差测量。', False),
    ('对照标准件完成了其他测量。测得全链路误差为 2 mm。', False),
])
def test_reference_alternative_cannot_replace_the_operation(text, good):
    label = '对照标准件或参考模型的全链路误差测量'
    assert criteria.parse(label).requirements[0].alternatives == ('全链路误差',)
    assert support.assess(label, [{'kind': 'record', 'text': text}])['supported'] == good
    assert not support.assess(label, [{'kind': 'summary', 'text': text, 'reviewedFor': [label]}])['supported']


@pytest.mark.parametrize('phrase', ['需进一步讨论测试的间隔。', '提高传感器的辨识能力。', '提供工装的相关信息。', '未在装置上开展验证。'])
def test_linked_claim_without_experiment_is_for_follow_up_only(phrase):
    t = task('装置验证案例')
    w = work('', taskId=t['id'], reviewedOn='2026-01-01', reason=phrase, supports=['a'])
    row = audit(t, [w])['rows'][0]
    assert row['status'] == 'partial'
    assert row['sources'][0]['kind'] == 'review'


def test_result_after_preview_and_document_cutoffs_survives_both_budgets():
    t = task()
    text = ' '.join('The motivation for evaluating this system is described in part %s.' % i for i in range(32))
    result = '在台架上测得校准残差为 2 mm。'
    limit = '仅在密闭环境下进行了标定。'
    full = text + ' ' + result + limit
    w = work('', materialId='item', verifiedAbstract=full[:1500])
    p = paper(w['sources'][0]['url'], full[:1500], source_abstract=full)
    doc = audit(t, [w], papers={'item': p})
    assert doc['rows'][0]['status'] == 'record'
    request = fit._scope(t, None)
    facts = fit._facts(w, p, t['id'], request['indicators'])
    assert len(facts) <= 12
    assert all(f['text'] in full for f in facts)
    visible = fit._screen_facts(dict(facts=facts, title='记录', origin=False, registered=False), request)
    assert len(visible) <= 6
    assert {result, limit} <= set(visible.values())
    assert all(f['text'].endswith(('。', '.')) for f in facts)
    assert scope.public_abstract(dict(p, source_excerpt=False)) == ''
    assert scope.public_abstract(dict(p, kind='news')) == ''
    assert not fit._facts(work(''), dict(p, source_excerpt=False), t['id'], request['indicators'])


def test_legacy_reviewed_experiment_is_reserved_without_overriding_a_verified_result(monkeypatch):
    t = task('对照标尺或样品的全程比对测量')
    t['criteria'].append({'id': 'b', 'label': '静态误差 ≤ 5 mm'})
    request = fit._scope(t, None)
    rows = [work('只有研究方向，没有原始记录。', str(i)) for i in range(19)]
    related = work('', 'y', taskId=t['id'], supports=['a'], reviewedOn='2026-01-01',
                   reason='团队完成了对照样品的局部校准实验。')
    direct = work('测得静态误差为 4 mm。', 'z')
    records = fit._records(t, request, {'subject': subject()}, {'subject': {'results': rows + [related, direct]}}, {})
    for row in records:
        row['registered'] = False
    monkeypatch.setattr(fit, 'SCREEN_LIMITS', {True: 1})
    assert fit._reserve(records, request) == {direct['sources'][0]['url']}
    monkeypatch.setattr(fit, 'SCREEN_LIMITS', {True: 2})
    assert fit._reserve(records, request) == {direct['sources'][0]['url'], related['sources'][0]['url']}
    assert not fit._passages(next(r for r in records if r['url'].endswith('/y')), request)
    assert not fit._reserve([dict(r, paperGroup=True) for r in records], request)


@pytest.mark.parametrize('label,english,proxy', [
    ('平均电压 ≥ 3 V', 'mean voltage', 'peak voltage'),
    ('输入电压 ≥ 3 V', 'input voltage', 'output voltage'),
    ('P95 响应时间 ≤ 6 ms', '95th-percentile response time', '99th-percentile response time'),
    ('P99 时延 ≤ 8 ms', 'p99 latency', 'p99.9 latency'),
    ('端到端有效带宽 ≥ 1 TB/s', 'end-to-end effective bandwidth', 'end-to-end bandwidth'),
    ('系统能效 ≥ 9 TOPS/W', 'system energy efficiency', 'processor energy efficiency'),
    ('平均功耗 ≤ 6 W', 'average power consumption', 'total power consumption'),
    ('峰值压力 ≤ 7 Pa', 'peak pressure', 'mean pressure'),
])
def test_only_complete_bilingual_measurement_names_match(label, english, proxy):
    reading = '4 ' + label.split()[-1]
    for subject, good in ((english, True), (proxy, False)):
        sentence = 'We measured ' + subject + ' at ' + reading + '.'
        source = [{'kind': 'excerpt', 'text': sentence}]
        assert support.assess(label, source)['supported'] == good
        claim = '测得' + criteria.parse(label).requirements[0].alternatives[0] + '为 ' + reading + '。'
        assert support.grounded_claim(claim, source, [label]) == good
        assert not support.assess(label, [dict(text='We did not measure ' + subject + ' at ' + reading + '.')])['supported']


def test_grouped_counts_and_inherited_settings_are_local_to_the_original_neighbour():
    t = task('观测 A：间距 40 mm、样本数 10,000，连续记录 12 秒，平均电流 ≤ 2 mA。')
    second = '观测 B：采用同样的间距、样本数和记录时长，平均电压 ≤ 4 V。'
    t['criteria'].append({'id': 'b', 'label': second})
    request = fit._scope(t, {'indicators': ['b']})
    settings = request['conditions']['b']
    assert settings == ['间距 40 mm', '样本数 10,000', '连续记录 12 秒']
    text = '间距40mm，样本数10000，连续记录12秒，实测平均电压为3 V。'
    assert support.assess(second, [dict(text=text)], conditions=settings)['supported']
    for other in ('10001', '1000', '10, 000', '10，001'):
        assert not support.assess(second, [dict(text=text.replace('10000', other))], conditions=settings)['supported']
    assert not support.assess(second, [dict(text='采用同样的间距、样本数和记录时长，实测平均电压为 3 V。')])['supported']
    t['criteria'].insert(1, {'id': 'c', 'label': '校准件尺寸 ≥ 3 mm'})
    assert not fit._scope(t, {'indicators': ['b']}).get('conditions')


def test_origin_links_are_by_identifier_not_title_and_are_never_roles():
    urls = ['https://doi.org/10.5555/demo', 'https://example.org/another']
    t = task(planning={'papers': [{'url': urls[0], 'title': '同名文章'}]})
    original = paper(urls[0], '完成校准流程，测得校准残差为 2 mm。')
    other = paper(urls[1], '完成校准流程，测得校准残差为 1 mm。')
    result = audit(t, [], papers={'a':original,'b':other})
    assert len(result['origins']) == 1 and result['origins'][0]['url'] == urls[0]
    assert result['rows'][0]['status'] == 'reference'
    assert {s['url'] for s in result['rows'][0]['sources']} == set(urls)
    assert result['origins'][0]['owner'] == 'none'
    w = work('', materialId='a')
    w['sources'][0]['url'] = urls[0] + '#test'
    result = audit(t, [dict(w, grade='C')], papers={'a':original})
    assert result['rows'][0]['status'] == 'attribution' and result['origins'][0]['owner'] == 'weak'
    assert audit(t, [w], papers={'a':original})['rows'][0]['status'] == 'record'
    assert audit(t, [w], papers={'a':other})['rows'][0]['status'] != 'record'


def test_review_and_benchmark_have_their_own_scope_and_url():
    t = task()
    w = work('测得校准残差为 4 μm。')
    url = w['sources'][0]['url']
    ref = {'title': '独立测量', 'source': {'url': 'https://example.org/test'},
           'taskReferences': {t['id']: {'a': {'value':'测试环境与原始任务不同'}}}}
    w['benchmarks'] = [ref]
    match = {'indicator': 'a', 'source': {'url': url, 'title': w['title']}, 'fit':'result',
             'quote':w['excerpt'], 'conditionGaps':['口径待核']}
    review = {'matches':[match], 'sources':[match['source']]}
    prior = deepcopy((w, t, review))
    row = audit(t,[w],review=review)['rows'][0]
    assert {s['kind'] for s in row['sources']} == {'quote', 'benchmark'}
    assert row['status'] == 'partial' and {s['url'] for s in row['sources']} == {url, ref['source']['url']}
    assert prior == (w, t, review)
    assert not audit({**t, 'id': 'other'}, [dict(w, excerpt='')])['rows'][0]['sources']
    assert audit(t, [], review=review)['rows'][0]['sources'][0]['kind'] == 'archive'
    match['quote'] = '被修改的测量值'
    assert 'quote' not in {s['kind'] for s in audit(t, [w], review=review)['rows'][0]['sources']}


def test_cannot_admit_unpublished_private_or_unsafe_material():
    private = '本地实测校准残差为 2 mm。'
    bad = work(private)
    bad['sources'] = [{'url':'javascript:alert(1)'}]
    doc = paper('https://example.org/abstract', private, source_abstract=private)
    doc['source_excerpt'] = False
    result = audit(task(), [bad, dict(work(private), grade='internal')], papers={'x':doc})
    assert result['rows'][0]['status'] == 'unlocated' and not result['rows'][0]['sources']
    assert not result['abstracts'] and not result['records']
    assert not team_retrieval.corpus([], [], {}, {'x':doc})[0].abstract


@pytest.mark.parametrize('label,good,bad', [
    ('红外或 UV 光源与波形记录', '测试了红外光源。完成波形记录。', '测试了红外探测器。完成波形记录。'),
    ('USB 采集器或传感器', '测试了 USB 传感器。', '测试了 CAN 传感器。'),
    ('处理器或 RTL 测试台与功能回归', '已搭建处理器测试台。完成了功能回归。', '测得处理器温度为30度。完成了功能回归。'),
    ('HBM 近存或存内计算架构', '验证了 HBM 存内计算架构。', '验证了 SRAM 存内计算架构。'),
])
def test_short_alternatives_preserve_named_equipment_and_platform(label, good, bad):
    assert support.assess(label, [{'text': good}])['supported']
    assert not support.assess(label, [{'text': bad}])['supported']
    assert not support.assess(label, [{'text': bad, 'kind': 'summary', 'reviewedFor': [label]}])['supported']


def test_separate_sources_and_labels_cannot_complete_one_compound_role():
    t = task('安装校准装置与复测报告')
    sample = work('完成安装校准装置。', 'one')
    other = work('完成复测报告。', 'two')
    result = audit(t, [sample, other])['rows'][0]
    assert result['status'] == 'partial'
    assert len(result['sources']) == 2
    assert audit(t, [work(sample['excerpt'] + other['excerpt'])])['rows'][0]['status'] == 'record'


def test_focal_person_paper_without_review_is_found_but_not_credited_to_a_team():
    t = task('平均温度 ≤ 5 °C')
    w = work('The mean temperature was 3 °C.')
    row = audit(t, [w], subject('person'))['rows'][0]
    assert row['status'] == 'attribution'
    assert row['sources'][0]['text'] == w['excerpt']
    assert row['sources'][0]['kind'] == 'passage'
    assert audit(t, [w], subject('team'))['rows'][0]['status'] == 'record'


def test_result_outside_bound_remains_an_observation_with_a_visible_caution():
    row = audit(task(), [work('实测校准残差为 7 mm。')])['rows'][0]
    assert row['status'] == 'record'
    assert '不满足' in row['sources'][0]['boundary']


def test_unrelated_platform_mean_and_peak_cannot_surface_as_directional_or_percentile_clues():
    t = task('P95 响应时间 ≤ 4 ms', name='FPGA PCIe 传输复测')
    p = paper('https://example.org/one', 'PCIe FPGA platform. We measured average response time at 2 ms.')
    other = paper('https://example.org/two', 'A GPU scheduler. We measured 95th percentile response time at 2 ms.')
    assert audit(t, [], papers={'p':p, 'q':other})['rows'][0]['status'] == 'unlocated'
    t['criteria'][0]['label'] = '主机到板卡吞吐量'
    p['evidence_text'] = 'PCIe FPGA platform. The measured C2H throughput was 5 GB/s.'
    assert audit(t, [], papers={'p':p})['rows'][0]['status'] == 'unlocated'


def test_quantified_experiment_in_another_language_is_reviewable_but_not_a_complete_role():
    t = task('GPU 训练负载评估', name='GPU 训练性能')
    quote = 'Evaluation results show a 35% reduction in execution time for GPU training.'
    w = work(quote)
    request = fit._scope(t, None)
    record, = fit._records(t, request, {'subject':subject()}, {'subject':{'results':[w]}}, {})
    assert not fit._passages(record, request)
    assert fit._reserve([record], request) == {w['sources'][0]['url']}
    row = audit(t, [w])['rows'][0]
    assert row['status'] == 'partial'
    assert row['sources'][0]['text'] == quote and row['sources'][0]['kind'] == 'evaluation'
    for bad in (quote.replace('reduction', 'planned reduction').replace('show', 'will show'),
                quote.replace('training', 'decoding'), quote.replace('GPU', 'CPU'),
                'Experiments show a 35% improvement on GPU. We support training.'):
        row = audit(t, [work(bad)])['rows'][0]
        assert row['status'] == 'unlocated'


def test_supplementary_result_keeps_separate_provenance_and_does_not_create_proof():
    t = task('材料筛选试验案例')
    quote = 'Evaluations show a 12% improvement against baseline.'
    w = work(quote, reason='兼顾环境与测量对象的需求。', taskId=t['id'], reviewedOn='2026-01-11', supports=['a'])
    source, = audit(t, [w])['rows'][0]['sources']
    assert source['text'] == w['reason'] and source['relatedResult'] == quote and source['kind'] == 'review'
    other = audit(t, [dict(w, excerpt=''), work(quote, 'separate')])['rows'][0]
    assert 'relatedResult' not in other['sources'][0]
