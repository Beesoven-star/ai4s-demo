"""Metamorphic checks shared by task criteria, team reports and visits."""
import pytest

from src import judgment_criteria as criteria, judgment_support as support
from src import judgment_team_fit as fit, judgment_visit_advice as visits
from tests.test_judgment_selection import data, work, proposal


def check(label, sentence):
    evidence = [{'kind': 'excerpt', 'text': sentence}]
    result = support.assess(label, evidence)
    proof = {'kind': 'record', 'facts': [sentence], 'title': '实验材料'}
    assert visits._evidence_gap(label, proof, sentence) == result['reason']
    return result['supported']


@pytest.mark.parametrize('marker', ['1. ', '2、', '（三）', '4） ', '第 5 项：', '  • '])
def test_list_markers_are_layout_not_measurements(marker):
    plain = '阀芯位移 ≤ 2.5 μm'
    assert check(marker + plain, '实测阀芯位移为 2.9 μm。')
    assert not check(marker + plain, '实测阀芯位移为 2.9 mm。')
    assert not check('第1轮阀芯位移 ≤ 2.5 μm', '实测第2轮阀芯位移为 2 μm。')
    assert not check('2.5 GHz 时钟偏差', '测得 3.5 GHz 时钟偏差。')


@pytest.mark.parametrize('label,yes,no', [
    ('输入序列与输出序列逐位一致', '对输入序列与输出序列进行了逐位比对。', '记录了输入序列。记录了输出序列。'),
    ('输入序列与输出序列逐位一致', '比对了输入序列与输出序列，逐位一致。', '比对了输入序列与输出序列，另两组数据逐位一致。'),
    ('校正曲线与参照曲线吻合', '已比较校正曲线与参照曲线。', '已测量校正曲线与参照曲线。'),
    ('校正曲线与参照曲线吻合', '已比对校正曲线与参照曲线。', '已比对校正曲线与标记曲线。记录了参照曲线。'),
    ('发送数据与接收数据相符', '已比对发送数据和接收数据。', '已比对发送速度和接收速度。'),
    ('解码结果与参考结果相等', '已比对解码结果与参考结果。', '已比对解码时间和参考时间。'),
    ('逐块比对保存数据与读取数据', '逐块比对了保存数据与读取数据。', '比对了保存数据与读取数据。'),
    ('流量差值 ≤ 6 L/s', '测得流量差值为 4 L/s。', '测得流量为 4 L/s。'),
    ('读出次数和写入次数相对基线下降', '比较了读出次数和写入次数相对基线的变化。', '记录了读出次数和写入次数。'),
    ('采集时长与恢复时长相比基线降低', '与基线相比，测得采集时长与恢复时长下降了 5%。', '测量了采集时长和恢复时长，拟与基线比较。'),
    ('在满载下读出时延 ≤ 6 ms', '在满载下，实测读出时延为 4 ms。', '在空载下，实测读出时延为 4 ms。'),
    ('在满载下读出时延 ≤ 6 ms', '满载下实测读出时延为 4 ms。', '在满载下记录了电流，空载下实测读出时延为 4 ms。'),
    ('在室温下采样电流 ≤ 6 mA', '在室温下，实测采样电流为 4 mA。', '记录了室温下的电压。实测采样电流为 4 mA。'),
    ('在高温下热阻 ≤ 2 °C/W', '在高温下，测得热阻为 2 °C/W。', '在非高温下，测得热阻为 2 °C/W。'),
    ('峰值速度 ≤ 6 m/s', '测得峰值速度为 4 m/s。', '测得平均速度为 4 m/s。'),
    ('Response time below 5 ms', 'We measured response time at 3 ms.', 'We will measure response time at 3 ms.'),
])
def test_operations_conditions_and_statistics_cannot_be_dropped(label, yes, no):
    assert check(label, yes)
    assert not check(label, no)


def test_complex_condition_is_not_part_of_the_quantity_or_an_alternate_unit():
    label = '1. 姿态偏移：载荷 2 kg、持续时间 3 s，平均偏移量 ≤ 8 mm。'
    text = '载荷 2 kg、持续时间 3 s，实测平均偏移量为 7 mm。'
    assert check(label, text)
    assert not check(label, text.replace('2 kg', '5 kg'))
    assert not check(label, text.replace('持续时间 3 s', '采集周期 3 s'))
    assert not check(label, text.replace('平均', '峰值'))
    assert not check(label, '实测平均偏移量为 7 mm。')
    assert criteria.describe('any', label)['label'] == label


def test_qualitative_annotation_cannot_substitute_a_missing_comparison():
    label = '轨迹甲与轨迹乙逐点一致'
    summary = {'kind': 'summary', 'text': '记录了轨迹甲与轨迹乙。', 'reviewedFor': [label]}
    assert not support.assess(label, [summary])['supported']


def both_paths(label, evidence, claim, *, title='实验报告', expected):
    case = data({'x': label}, {'1': work('1', evidence, title=title)})
    entry = fit._team(proposal('1', 'x', claim), case, {'1': {}}, {'1'})
    proof = {'kind': 'record', 'facts': [evidence], 'title': title, 'byline': False}
    sample = {**case, 'task': 'test', 'candidates': [{'card': {'id': 'same'}, 'sources': [proof], 'specific': ['x']}]}
    payload = {'checks': {'1a': '可核对实验的配置'}, 'visits': [{
        'source': '1a', 'fact': 1, 'indicator': 'I1', 'focus': '核对原始读数', 'reason': claim,
        'ask': '能否提供每次读数的原始记录？', 'takeaway': '原始曲线与配置文件', 'limit': '还需核对原始实验的条件'}]}
    if expected:
        assert entry and visits.validate(sample, payload)
    else:
        assert entry is None
        with pytest.raises(ValueError, match='出处'):
            visits.validate(sample, payload)


@pytest.mark.parametrize('x,y,unit', [
    ('阀芯位移','滑台位移','μm'), ('塔顶风速','塔底风速','m/s'), ('负载电流','偏置电流','mA'),
    ('岸线长度','道路长度','km'), ('读出时延','写入时延','ms'), ('校准温度','加热温度','°C')])
def test_value_unit_must_remain_attached_to_its_subject(x, y, unit):
    evidence = f'实测{x}为 4 {unit}，实测{y}为 7 {unit}。'
    label = f'{x} ≤ 6 {unit}'
    both_paths(label, evidence, f'实测{x}为 4 {unit}。', expected=True)
    both_paths(label, evidence, f'实测{x}为 7 {unit}。', expected=False)
    both_paths(label, evidence, f'实测{x}为 9 {unit}。', title=f'{x} 9 {unit}', expected=False)
    both_paths(label, evidence, f'实测{x}为 7 {unit}，{y}为 4 {unit}。', expected=False)


def test_statistic_condition_polarity_and_source_stay_bound():
    label = '满载下噪声功率 ≤ 8 mW'
    text = '满载下测得噪声功率为 7 mW。空载下测得噪声功率为 3 mW。'
    both_paths(label, text, '满载下噪声功率为 3 mW。', expected=False)
    both_paths(label, text, '满载下噪声功率为 7 mW。', expected=True)
    both_paths(label, '计划测得噪声功率为 7 mW。', '测得噪声功率为 7 mW。', expected=False)
    both_paths('平均误差 ≤ 8 mm', '平均误差 4 mm，峰值误差 7 mm。', '测得平均误差为 7 mm。', expected=False)
    both_paths('Sensor lag < 9 ms', 'We measured sensor lag at 5 ms and clock lag at 7 ms.',
               '实测 Sensor lag 为 7 ms。', expected=False)
    both_paths('Sensor lag < 9 ms', 'We measured sensor lag at 5 ms and clock lag at 7 ms.',
               '实测 Sensor lag 为 5 ms。', expected=True)


@pytest.mark.parametrize('label,correct,wrong', [
    ('当转速增加时振幅下降', '在不同转速下测得振幅变化。', '在不同转速下测得箱体温度变化。'),
    ('随载荷升高，振幅不下降', '在不同载荷下，实测振幅变化。', '固定载荷后，在不同转速下实测振幅变化。'),
    ('位移随温度变化', '在不同温度下测得位移。', '记录了温度和位移。'),
    ('输出长度或参数数量增加时收益不反转', '实测不同参数数量下的收益变化。', '实测不同输出长度下的耗时。'),
    ('频率增加时输出幅度不反转', '在不同频率下，实测输出幅度。', '测量了频率。实测不同电压下的输出幅度。'),
    ('As speed increases, amplitude decreases', 'We measured amplitude as speed increased.',
     'We measured amplitude as load increased.'),
    ('相对湿度 ≤ 60%', '相对湿度测得为 59%。', '测得湿度为 48%。'),
    ('响应时间和回落时间 ≤ 5 ms', '测得响应时间为 3 ms 和回落时间为 2 ms。', '测得响应时间为 3 s 和回落时间为 2 ms。'),
    ('在 3 V 下噪声功率 ≤ 8 mW', '在 3 V 下实测噪声功率为 5 mW。', '在 6 V 下实测噪声功率为 5 mW。'),
])
def test_outcome_as_well_as_experimental_factor_must_match(label, correct, wrong):
    assert check(label, correct)
    assert not check(label, wrong)
    assert support.grounded_claim(correct, [{'text': correct}], [label])


@pytest.mark.parametrize('join', ['且', '；', '，'])
def test_distinct_conditions_on_the_same_quantity_are_not_interchangeable(join):
    label = '在高温下，热阻 ≤ 4 °C/W' + join + '在低温下，热阻 ≤ 2 °C/W'
    high, low = '高温下实测热阻为 6 °C/W。', '低温下实测热阻为 1 °C/W。'
    assert check(label, high + low)
    assert not check(label, low)
    assert not check(label, high + low.replace('°C/W', '°C'))
    assert support.grounded_claim(high + low, [{'text': high + low}], [label])
    assert not support.grounded_claim(low.replace('1', '6'), [{'text': high + low}], [label])
    assert not support.grounded_claim('热阻为 6 °C/W。', [{'text': high + low}], [label])


def test_reporting_verb_after_subject_does_not_erase_it():
    fact = [{'text': '回路电流测得为 3 mA。设定电流实测为 7 mA。'}]
    assert support.grounded_claim('测得回路电流为 3 mA。', fact)
    assert not support.grounded_claim('回路电流测得为 7 mA。', fact)
    assert not support.grounded_claim('实测为 7 mA。', fact)


@pytest.mark.parametrize('op,value,flag', [
    ('≤', 4, False), ('<', 4, True), ('≥', 3, True), ('>', 5, False), ('=', 4, False), ('Below', 6, True)])
def test_threshold_warning_is_independent_of_evidence_for_doing_the_measurement(op, value, flag):
    label = f'回落时间 {op} 4 ms'
    text = f'实测回落时间为 {value} ms。'
    result = support.assess(label, [{'text': text}])
    assert result['supported'] and bool(result['cautions']) is flag
    if flag:
        assert f'{value} ms' in result['cautions'][0] and '4 ms' in result['cautions'][0]
    assert support.assess(label, [{'text': text.replace('为', '约为')}])['cautions'] == []
    assert support.assess(label, [{'text': text.replace('ms', 's')}])['cautions'] == []


@pytest.mark.parametrize('label,correct,wrong', [
    ('漂移量 < 3 mm 或响应间隔 ≤ 4 s', '测得响应间隔为 3 s。', '测得响应间隔为 3 mm。'),
    ('漂移量 < 3 mm 或响应间隔 ≤ 4 s', '测得漂移量为 3 mm。', '测得漂移量为 3 s。'),
    ('入口到出口流量：平均流量 ≥ 2 L/s', '入口到出口，测得平均流量为 3 L/s。', '出口到入口，测得平均流量为 3 L/s。'),
    ('缺陷次数为零', '测得缺陷次数为 0。', '测量了缺陷次数，实测返工次数为 0。'),
    ('误差率 ≤ 0.05', '误差率为 0.04。', '误差率为 0.04%。'),
    ('观察支架变形，核对连接点位移', '测量了支架变形。已核对连接点位移。', '测量了支架变形。'),
])
def test_protocol_clauses_and_disjoint_limits(label, correct, wrong):
    assert check(label, correct)
    assert not check(label, wrong)


def test_unitless_values_still_belong_to_named_observations_not_indices():
    label = '1. 缺陷次数为 0'
    facts = [{'text': '实测缺陷次数为 1，实测返工次数为 0。'}]
    assert support.assess(label, facts)['cautions']
    assert support.grounded_claim('缺陷次数为 1。', facts, [label])
    assert not support.grounded_claim('缺陷次数为 0。', facts, [label])
    assert support.grounded_claim('第 1 轮已完成。', facts)


def test_unseen_definitions_follow_the_question_into_survey():
    question = support.inquiry('4. 支架转速升高时弹簧振幅下降')
    assert '支架转速' in question and '弹簧振幅' in question and '4.' not in question
    assert '在低温下支架变形量' in support.inquiry('在低温下支架变形量 ≤ 3 μm')


@pytest.mark.parametrize('label,needed', [
    ('（二）旋转角度和轴向偏移相对基线下降', ('旋转角度', '轴向偏移', '基线', '成对')),
    ('3. 编码输出和译码输出逐位一致', ('编码输出', '译码输出', '逐位比对')),
    ('第 3 项：照度增加时信号幅度不反转', ('照度', '信号幅度', '各档位'))])
def test_experimental_relationships_override_a_broad_topic_question(monkeypatch, label, needed):
    monkeypatch.setattr(support.team_metric_scope, 'inquiry', lambda _: '能提供实验材料吗？')
    question = support.inquiry(label)
    assert question == criteria.describe('any', label)['ask']
    assert all(t in question for t in needed) and question.endswith('？')
