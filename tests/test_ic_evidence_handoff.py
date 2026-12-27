"""Do not treat a related result, a name or consultation as proof of completed work."""
import pytest

from src import judgment_team_fit as teams, judgment_visit_advice as visits, team_metric_scope as scope
from tests.test_visit_advice import corpus, response, QUERY


def facts(text):
    return [{'kind': 'record', 'text': text}]


def test_cached_team_rechecked_per_indicator_not_per_institution():
    labels = {'pim': '近存计算架构', 'workload': '推理负载评估', 'silicon': '样片板级实测'}
    record = {'id': 'A', 'url': 'https://example.org/A', 'domestic': True,
              'facts': facts('使用带 HBM 的 FPGA 开发板完成推理负载评估。') + facts('另一段提及近存计算架构。')}
    data = {'request': {'indicators': labels}, 'sources': {'1': record}}
    team = {'id': 'A', 'name': '实验室甲', 'group': 'priority', 'source': {'url': record['url']},
            'facts': record['facts'][:1], 'links': [{'indicator': k, 'use': '复核验证步骤'} for k in labels]}
    report = {'groups': {'priority': [team], 'potential': [], 'reference': []}}
    result = teams._qualify(report, data)
    assert result['uncovered'] == ['近存计算架构', '样片板级实测']
    assert result['coverage'][1]['direct'] == ['实验室甲']
    assert result['coverage'][0]['partial'] == ['实验室甲']
    assert '数据搬运记录' in result['coverage'][0]['ask']
    assert '原始测量记录' in result['coverage'][2]['ask']
    assert result == teams._qualify(result, data)
    record['paperGroup'] = True
    partial = teams._qualify(report, data)
    assert not partial['groups']['priority']
    assert partial['groups']['potential'][0]['name'] == '实验室甲'
    assert partial['uncovered'] == list(labels.values())
    record['facts'] = team['facts'] = facts('仅列共同作者与署名单位。')
    assert not teams._qualify(report, data)['groups']['potential']


@pytest.mark.parametrize('label, weak, strong', [
    ('端到端形式证明', '仿真覆盖率达到目标。', '对照规范用定理证明器核对。'),
    ('芯片样片板级实测', 'FPGA 原型的板级验证。', '样片上板后实测带宽。'),
    ('P99 时延', '实测平均耗时。', '99th percentile latency was measured.'),
    ('近存计算架构', 'HBM 开发板。', 'We prototyped a near-memory accelerator.'),
    ('形式化验证', '未开展形式化验证，仿真证明可以运行。', '通过模型检验确定是否出现死锁。'),
    ('芯片样片实测', '仅做了仿真，尚未做样片实测。', '在样片上测得有效带宽。'),
    ('芯片样片实测', '计划流片，板卡测得带宽。', 'We measured silicon performance.'),
    ('推理P99时延', '实测P99.9时延，未报告P99。', '测得P99时延为 1 ms。'),
    ('近存计算架构', 'We did not implement PIM.', '已实现PIM架构。'),
])
def test_evidence_scope(label, weak, strong):
    assert scope.gap(label, {'facts': facts(weak)})
    assert not scope.gap(label, {'facts': facts(strong)})


def test_unrelated_vote_cannot_supply_the_fact_for_a_different_indicator():
    wanted = {'kind': 'D', 'indicators': ['a'], 'facts': ['1'], 'operation': '测试甲'}
    stray = {'kind': 'D', 'indicators': ['b'], 'facts': ['2'], 'operation': '测试乙'}
    assert teams._agreement([stray, wanted, wanted]) == wanted


def test_generic_takeaway_or_unattributed_quantity_is_not_a_visit_plan(corpus):
    data = visits.prepare(QUERY)
    sources = visits._sources(data)
    for field in ({'takeaway': '了解相关技术资料'}, {'takeaway': '已同意提供数据。'},
                  {'reason': '开销下降了5%'}):
        sources['1a'][1]['facts'][0] = '报告开销下降了15%。'
        with pytest.raises(ValueError, match='出处'):
            visits.validate(data, response(sources, **field))


def test_visit_rechecks_the_cited_excerpt_instead_of_borrowing_other_results(corpus):
    data = visits.prepare(QUERY)
    data['request']['indicators'] = {'tail': 'P99 时延'}
    data['task'] = 'rtl'
    sources = visits._sources(data)
    proof = sources['1a'][1]
    proof.update(kind='record', title='仿真时延采集方案', facts=['实测平均值。', '实测 P99 时延。'])
    items = visits.validate(data, response(sources, source='1a', indicator='I1'))
    report = {'items': items, 'usage': {}, 'created': '2026-12-22'}
    fallback = visits.present(data, report, cached=True)
    assert fallback['rows'][0]['advice']['partial']
    assert fallback['uncovered'] == ['P99 时延']
    items[0]['fact'] = 2
    direct = visits.present(data, report)
    assert not direct['rows'][0]['advice']['partial'] and not direct['uncovered']
    proof.update(kind='project', role='主持')
    assert visits.present(data, report)['uncovered'] == ['P99 时延']


def test_local_source_preview_uses_public_excerpts_without_issuing_recommendations(corpus):
    data = visits.prepare(QUERY)
    data['request']['indicators'] = {'p99': 'P99 时延'}
    first = data['candidates'][0]
    first['sources'][0].update(kind='record', byline=False, facts=['公开材料只列出平均耗时。'])
    first['card']['contact'] = 'PRIVATE_CONTACT'
    local = visits.present(data)
    assert not local['analyzed'] and not local['rows'] and not local['usage']
    assert 1 <= len(local['examples']) <= 3
    assert local['examples'][0]['excerpt'] == '公开材料只列出平均耗时。'
    assert 'P99' in local['examples'][0]['boundary']
    assert 'PRIVATE_CONTACT' not in str(local)
    first['sources'][0]['byline'] = True
    assert '署名' in visits.present(data)['examples'][0]['boundary']
    assert 'examples' not in visits.present(data, {'items': [], 'usage': {}, 'created': '2026-12-22'})
