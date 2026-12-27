"""Cross-domain checks for source-local numbers and reusable experiment plans."""
from copy import deepcopy

import pytest
from fastapi import HTTPException

from src import experiment_readings as reader, experiment_review as review
from src.web import ic_judgment as api


def values(text, unit=''):
    return [v for rec in reader.extract(text, unit) for v in rec['values']]


@pytest.mark.parametrize(('raw', 'unit', 'expected'), [
    ('12.83 Gbps', 'GB/s', '1.60375 GB/s'),
    ('12.83 GBps', 'GB/s', '12.83 GB/s'),
    ('784 MB/s', 'GB/s', '0.784 GB/s'),
    ('1,024 ns', 'μs', '1.024 μs'),
    ('3.4 us', 'ns', '3400 ns'),
    ('50 μW', 'W', '0.00005 W'),
    ('3.0 pJ/bit', 'ns', ''),
    ('1.4 GB/s/mm2', 'GB/s', ''),
    ('101.3 TOPS/W', 'W', ''),
    ('95%', 'TB/s', ''),
    ('3.1×', 'W', ''),
])
def test_units_are_case_sensitive_and_must_have_same_dimension(raw, unit, expected):
    v, = values('We measured ' + raw + ' on the platform.', unit)
    assert v['text'] == raw and v.get('converted', '') == expected


@pytest.mark.parametrize('text', [
    '下轮计划提升 30%。', '未测得平均功耗为 4 W。', '尚未验证 5 ms 的时延。', '参考目标为 30%。',
    'We did not observe 5.5 W.', 'We will measure 15 GB/s.', 'No evidence of a measured 21% improvement.',
    'The model is implemented with a 12-nm process at 200 MHz.',
    'We evaluated a 4 × 8 array.', r'We measured a 2 \times 10^{-9} failure rate.',
    'We ran the test 4 times.', 'The total is 57%.', 'We reported 12 GB/s/lane.',
    'We measured 18.2 in the first run. GB/s was the unit for a second run.',
    '功耗预计提高了 30%。', 'We achieved a goal of 5% in the next trial.',
])
def test_unverified_unsupported_or_context_only_values_stay_out(text):
    assert not reader.extract(text)


@pytest.mark.parametrize('raw', ['12%--24%', '2.3 to 3.8 ms', '10～30 毫秒', '0.2±0.1 W', r'4\times$--$5\times'])
def test_ranges_uncertainty_and_changes_are_not_point_values(raw):
    v, = values('实验测得数值为 ' + raw + '。', 'ns')
    assert v == {'kind':'range','unit':v['unit'],'text':raw}


@pytest.mark.parametrize('text,expected', [
    ('Measured power reached 23.3–23.9-dBm.', ['23.3–23.9-dBm']),
    ('We measured ±12 ps accuracy.', ['±12 ps']),
    (r'We measured $\pm 2.5 ns$.', [r'\pm 2.5 ns']),
    ('We achieved 9%–22%/10%–19% across two modes.', ['9%–22%', '10%–19%']),
    ('We measured 12.1%/56.7% overhead.', ['12.1%', '56.7%']),
    (r'We observed $2.34\times /2.2\times$ acceleration.', [r'2.34\times', r'2.2\times']),
    ('We measured 100 dBc/Hz at 200 MHz.', ['100 dBc/Hz']),
    ('Measured 3-dB bandwidth of 9 GHz at 25 GHz.', ['9 GHz']),
    ('We observed power ranging from 250 nW to 2.8 μW.', ['250 nW to 2.8 μW']),
    ('Under 1 Gbps and 22 ps, we measured 2% crosstalk.', ['2%']),
    ('We measured 3.8 fJ per bit for this channel.', ['3.8 fJ per bit']),
    ('Measured under 3 femtojoules per pulse at 150°C.', ['3 femtojoules per pulse']),
    ('We reported 100 200 fps and 9.7 pJ per synaptic operation.', ['100 200 fps', '9.7 pJ per synaptic operation']),
    ('We measured 2 500 ns.', ['2 500 ns']),
])
def test_adjacent_results_preserve_both_endpoints_and_uncertainty(text, expected):
    observations = [v for v in values(text, 'μs') if v['kind'] != 'context']
    assert [v['text'] for v in observations] == expected
    assert all(v['text'] in text and 'converted' not in v for v in observations)


def test_multiple_results_remain_attached_to_their_actual_sentence():
    text = ('Average bandwidth was 6.75 GB/s. The next plan will target 20 GB/s. '
            'Across 380 matched test pairs, we observed 99.5% accuracy and up to 3.25x speedup over CPU baselines.')
    first, second = reader.extract(text)
    assert first['quote'] == 'Average bandwidth was 6.75 GB/s.'
    assert [v['text'] for v in second['values']] == ['99.5%', '3.25x']
    assert second['values'][1]['qualifier'] == 'up to'
    assert second['baselines'] == ['over CPU baselines']
    assert second['samples'] == ['380 matched test pairs']
    assert all(x['quote'] in text for x in (first,second))


def test_decimal_reference_is_not_chopped_mid_number():
    text = 'We measured 36.1 ms compared with 46.5 ms for the original tool.'
    assert reader.extract(text)[0]['baselines'] == ['compared with 46.5 ms for the original tool']


def test_source_nouns_are_local_and_do_not_imply_a_one_to_one_mapping():
    first, second = reader.extract('We improved latency and energy by 2.0x and 1.25x on this run.'
                                   'The throughput was measured at 8 GB/s.')
    assert first['metrics'] == ['latency', 'energy']
    assert second['metrics'] == ['throughput']
    assert [v['text'] for v in first['values']] == ['2.0x', '1.25x']
    assert not any('metric' in v for v in first['values'])


def test_polling_rates_buffer_ranges_and_process_nodes_stay_context():
    v = values('We measured 0.3–2.1% CPU overhead with 40 ms polling and 2–5 MB buffers.', 'μs')
    assert [n['kind'] for n in v] == ['range', 'context', 'context']
    assert not any('converted' in n for n in v)
    assert not reader.extract('We measured a device in a 0.18 µm process.')
    assert not reader.extract('We measured the gain over 26–31 GHz.')
    assert values('We measured −2.5 dBm at 25 GHz.')[0]['text'] == '−2.5 dBm'


def test_counts_are_preserved_not_reinterpreted_as_pass_rates():
    text = 'Of 520 collected cases, 122 were usable, with deviations for 6 of 12 test families.'
    assert [x['text'] for x in values(text)] == ['Of 520 collected cases, 122 were usable','6 of 12 test families']
    assert not values('Of 15 new cases, 19 were usable.')


def test_variable_groups_and_repeated_conditions_remain_explicit():
    p = review.plan('t','温度或湿度增加时收益不反转')
    assert p['factors'] == ['温度','湿度']
    assert p['observations'] == ['收益']
    p = review.plan('t','总能耗和误差相对基线下降')
    assert p['observations'] == ['总能耗','误差']
    assert p['relation'] == 'baseline'
    p = review.plan('t','平均时延 ≤ 10 ms', ['工况 A','工况 A'])
    assert p['settings'] == ['工况 A'] and p['unit']=='ms'


def test_implicit_benefit_can_suggest_preceding_outcomes_without_changing_the_requirement():
    prior = review.plan('q', '功耗和误差相对基线下降')
    label = '温度或湿度增加时收益不反转'
    p = review.plan('s', label, previous=prior)
    assert p['observations'] == ['功耗', '误差'] and p['suggestedFrom'] == prior['label']
    assert p['label'] == label
    assert 'suggestedFrom' not in review.plan('t', label, previous=p)
    assert 'suggestedFrom' not in review.plan('q', '负载增加时延迟不反转', previous=prior)
    assert 'suggestedFrom' not in review.plan('q', label, ['独立环境'], previous=prior)


URL='https://doi.org/10.1000/example'
QUOTED='We measured 3.2 ms relative to the original configuration.'


def source():
    return {'text': '仅核实了论文和机构的关系。', 'basis':'复核线索', 'kind':'review',
            'owner':'byline','url':URL, 'title':'A study'}


def paper(text=QUOTED):
    return {'source_excerpt':True, 'kind':'paper', 'title':'A study', 'url':URL, 'evidence_text':text}


def item():
    return {'id':'one','label':'平均时延 ≤ 5 ms','conditions':['温度 25 °C'],'ask':'请提供原始数据。',
            'status':'attribution','sources':[source()]}


def test_secondary_result_keeps_provenance_and_never_qualifies_its_owner():
    row=item()
    review.enrich([row], {'m':paper()})
    s,=row['sources']
    x,=s['readings']
    assert x['url']==URL and x['quote']==QUOTED and x['missing']==row['conditions']
    assert s['owner']=='byline' and row['status']=='attribution'
    assert '资料' not in x['quote'] and '分工' in s['followUp']
    assert row['ask'] in s['followUp']


@pytest.mark.parametrize('override', [
    {'source_excerpt':False}, {'kind':'news'}, {'url':'https://example.org/unrelated'},
    {'url':'javascript:alert(1)'}, {'url':'https://user:pass@example.org/f'},
])
def test_no_unsupported_publication_or_generated_note_is_imported(override):
    row=item()
    row['sources'][0]['text']='We achieved 400 ms latency.'
    review.enrich([row], {'m':{**paper(),**override}})
    assert row['sources'][0]['readings']==[]


def test_direction_percentile_and_missing_protocol_are_local_to_each_reading():
    row=item()
    row['label']='主机到板卡 P99 时延 ≤ 50 μs'
    row['sources'][0].update(kind='quote',text='Measured mean latency was 1.03 ms on C2H.')
    review.enrich([row], {})
    x=row['sources'][0]['readings'][0]
    assert x['values'][0]['converted']=='1030 μs'
    assert x['missing']==row['conditions']
    assert 'P99' in str(x['checks']) and 'H2C' in str(x['checks'])


def proposal():
    return {'id':'plan','question':'提高精度？','baseline':'固定输入，只更改采样器。',
            'criteria':['误差减少'], 'citations':[{'id':'p','kind':'paper','title':'A study','url':URL,
            'quote': 'We measured 3.2 ms','supports':'提升 900%'}]}


def test_plan_inspects_full_public_text_and_has_no_side_effects():
    p=proposal()
    src=paper('We measured 3.2 ms with the first device.')
    src['source_abstract']=('Background information. '*76)+src['evidence_text']+' The second device achieved 94% accuracy.'
    prior=deepcopy((src,p))
    data=review.proposal(p,{'p':src})
    assert len(data['papers'][0]['readings'])==2 and '900%' not in str(data)
    assert prior==(src,p)
    assert review.proposal({**p,'baseline':'另一基线'}, {'p':src})['key'] != data['key']
    assert review.proposal(p,{'p':paper('We measured 1.3 W for a different design.')})['papers'][0]['state']=='unverified'
    assert review.proposal(p,{'other':src})['papers'][0]['state']=='unverified'


def test_report_version_and_item_id_prevent_stale_cross_task_reads(monkeypatch):
    req={'title':'共用标题','goal':'固定条件','indicators':{'a':'延迟'}}
    assert review.task_key('a',req)!=review.task_key('b',req)
    assert review.task_key('a',req)!=review.task_key('a',{**req,'conditions':{'a':['40 ms']}})
    monkeypatch.setattr(api.ic_planning_analysis,'_load',lambda _: {'version':'v','rows':[proposal()]})
    monkeypatch.setattr(api.ic_topic_scope,'indexed_materials',lambda: {'p':paper()})
    assert api.proposal_experiment('plan',30,'v')['papers'][0]['state']=='figures'
    for args,status in [(('plan',7,'old'),409),(('bad',30,'v'),404),(('plan',6,'v'),422)]:
        with pytest.raises(HTTPException) as err:
            api.proposal_experiment(*args)
        assert err.value.status_code==status


def test_publication_and_visit_are_locked_to_the_selected_source(monkeypatch):
    index = {'p': {**paper(), 'id': 'p'}}
    monkeypatch.setattr(api.ic_topic_scope, 'indexed_materials', lambda: index)
    assert api.publication_experiment('p')['paper']['readings'][0]['quote'] == QUOTED
    assert api.publication_experiment('unknown')['paper'] is None
    source_ref = {'title': 'A study', 'url': URL}
    result = {'rows': [{'advice': {'kind': kind}, 'sources': [source_ref]} for kind in ['record', 'project']],
              'examples': [source_ref, {**source_ref, 'title': 'Different'}, {**source_ref, 'url': URL + 'a'}]}
    linked = review.visit_links(result, index)
    assert [x.get('paperId') for x in linked['rows']] == ['p', None]
    assert [x.get('paperId') for x in linked['examples']] == ['p', None, None]
    assert 'paperId' not in str(result)
    for override in [{'source_excerpt': False}, {'kind': 'news'}, {'url': 'https://user:pass@local.net/a'}]:
        index['p'] = {**paper(), 'id': 'p', **override}
        assert api.publication_experiment('p')['paper'] is None
        assert review.visit_links(result, index) == result
