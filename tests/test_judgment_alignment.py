"""Generic source reuse and online/offline handoff, with no live provider."""
from copy import deepcopy
import json

import pytest

from src import ic_decisions as decisions, ic_judgment as store, ic_topic_scope as scope
from src import indicator_retrieval as ir, judgment_alignment as alignment
from src import judgment_team_fit as fit, judgment_evidence as audit, judgment_task_analysis as analysis
from src import task_matching, research_subjects
from src.web import ic_judgment as api


URL = 'https://example.test/optics'
TITLE = '微光成像标定'
GOAL = '核对微光成像装置的稳定性'


def task(key, label, *, title=TITLE, goal=GOAL, code='a', **fields):
    return dict(id=key, title=title, question=goal, topic='optics', relatedTopics=[],
                criteria=[dict(id=code, label=label, **fields)], metrics=[])


def paper(**fields):
    return {'id': 'publication', 'title': '微光成像装置在暗室中的标定', 'subjectId': 'lab',
            'grade': 'A', 'date': '2025', 'reviewedOn': '2025-10-01', 'formalTopics': ['optics'],
            'sources': [{'url': URL, 'title': '原始报告', 'grade': 'A'}], **fields}


def library(works, tasks=(), methods=()):
    return alignment.EvidenceCards({'lab': {'results': works, 'partners': []}}, tasks, methods)


def catalog(*, byline=False, country='CN', kind='team'):
    return {'lab': dict(id='lab', name='实验组', country=country, aliases=[],
                        collaborationScope=kind, paperGroup=byline)}


def resolve(t, cards, *, who=None, indexed=None):
    request = fit._scope(t, None)
    records = fit._records(t, request, who or catalog(), cards, indexed or {})
    return alignment.align(t['id'], request, records, cards), records


def test_new_goal_finds_standalone_experiment_even_if_scope_and_indicator_ids_change():
    work = paper(excerpt='微光成像装置测得偏移误差为 2 mm。', taskId='older',
                 values={'b': {'status': '优势', 'value': '上一轮专家评语'}})
    cards = library([work])
    original = deepcopy(work)
    other = task('new', '偏移误差 ≤ 3 mm', title='微光成像复测', goal='检查暗室中的光学稳定性', code='b')
    linked, records = resolve({**other, 'topic': 'new-area'}, cards)
    cell = linked['lab', URL]['b']
    assert cell['basisKind'] == 'record' and '2 mm' in cell['quote']
    assert cell['status'] not in decisions.POSITIVE
    assert '上一轮专家评语' not in str([linked, records])
    assert work == original
    assert not resolve(task('new', '表面张力', code='b'), cards)[0]
    assert not resolve(task('new', '偏移误差 ≤ 3 mm', title='USB 总线', goal='测量协议抖动'), cards)[0]


def test_reorder_retains_qualitative_review_but_not_its_verdict_when_scope_changes():
    label = '多角度测量案例'
    old = task('old', label, code='legacy')
    w = paper(taskId='old', supports=['legacy'], reason='以三种样品完成了不同角度下的独立测量。')
    cards = library([w], [old])
    fresh = task('local_new','2. '+label,code='different')
    cell = resolve(fresh, cards)[0]['lab', URL]['different']
    assert cell['basisKind']=='annotation' and cell['status']=='有成果依据'
    weaker = resolve({**fresh, 'question': '改用不同批次和温度'}, cards)[0]['lab', URL]['different']
    assert weaker['basisKind']=='review' and weaker['status'] not in decisions.DIRECT
    for changed in [task('local_new','功耗',code='legacy'),task('local_new',label,title='PCIe 卡',goal='PCIe 侧读写')]:
        assert not resolve(changed,cards)[0]
    assert not resolve(fresh,library([dict(w,reviewedOn='')],[old]))[0]
    assert not resolve(fresh,library([w]))[0]


def test_new_public_source_keeps_benchmark_separate_from_a_threshold_or_assignment():
    label = '偏移误差 ≤ 3 mm'
    old = task('old', label)
    benchmark = {'title':'实验附表','source':{'title':'附表','url':URL+'-appendix'},
                 'result':'常温下偏移误差为 4 mm。','boundary':'温度不同。',
                 'taskReferences':{'old':{'a':{'status':'同口径达标','value':'上个项目的结论'}}}}
    work = paper(benchmarks=[benchmark],role='微光成像装置的结构设计与公开测试方案。')
    cell = resolve(task('new', label, code='z'),library([work],[old]))[0]['lab', URL]['z']
    assert cell['basisKind']=='benchmark' and cell['evidence']['url']==URL+'-appendix'
    assert cell['workUrl']==URL and '4 mm' in cell['quote'] and '上个项目' not in str(cell)
    assert cell['status'] not in decisions.DIRECT
    unsafe = {**benchmark,'source':{'url':'javascript:alert(1)'}}
    assert not resolve(task('new',label),library([{**work,'benchmarks':[unsafe]}],[old]))[0]


@pytest.mark.parametrize('fields',[
    {'grade':'internal'}, {'grade':'C'}, {'grade':'D'}, {'sources':[{'url':'javascript:alert(0)'}]},
    {'sources':[{'url':URL,'grade':'C'}]}, {'sources':[]},
])
def test_fail_closed_on_invalid_source_or_private_notes(fields):
    work = paper(excerpt='微光成像装置测得偏移误差为 2 mm。',**fields)
    assert resolve(task('new','偏移误差 ≤ 3 mm'),library([work]))==({},[])


@pytest.mark.parametrize('owner', [catalog(kind='person'),catalog(kind='parent'),catalog(country='US'),catalog(byline=True)])
def test_no_direct_role_for_unqualified_subjects(owner):
    w = paper(excerpt='微光成像装置测得偏移误差为 2 mm。')
    links,_ = resolve(task('new','偏移误差 ≤ 3 mm'),library([w]),who=owner)
    assert all(c['status'] not in decisions.DIRECT for codes in links.values() for c in codes.values())


def test_publisher_url_joins_explicit_doi_but_never_a_title_or_unreviewed_summary():
    doi = '10.1234/foo.123'
    p = {'url':'https://doi.org/'+doi, 'keys':scope.source_keys('https://doi.org/'+doi),
         'title':paper()['title'],'kind':'paper','source_excerpt':True,'evidence_text':'微光成像装置测得偏移误差为 2 mm。'}
    fresh = task('new','偏移误差 ≤ 3 mm')
    assert resolve(fresh,library([paper(doi=doi)]),indexed={'p':p})[0]
    assert not resolve(fresh,library([paper()]),indexed={'p':p})[0]
    assert not resolve(fresh,library([paper(doi=doi)]),indexed={'p':dict(p,source_excerpt=False)})[0]
    assert not resolve(fresh,library([paper(doi=doi)]),indexed={'p':p,'q':dict(p)})[0]


@pytest.mark.parametrize('wanted,quote',[
    ('有效带宽 > 5 GB/s','图遍历性能 12.1 GTEPS'),
    ('码流带宽','帧率为 25 fps'),
    ('处理速度 40 tokens/s','总数据吞吐率为 600 MB/s'),
])
def test_unrelated_rate_families_do_not_reappear_in_cached_reviews(wanted,quote):
    assert not ir.compatible_metric(wanted,quote)
    checked=analysis.checked_review({'matches':[{'indicator':'k','quote':quote}]},[{'id':'k','label':wanted}])
    assert not checked['matches']
    assert ir.compatible_metric('带宽 > 1 TB/s','带宽为 33 GB/s')


def test_default_peers_optimise_complementary_coverage_without_filling_blanks():
    def team(k,*codes):
        return dict(id=k,scope='team',matrix={x:[{'status':'方法参考'}] for x in codes})
    peers=[team('empty'),team('first','a'),team('duplicate','a'),team('second','b')]
    assert decisions.default_peers(peers,[{'id':'a'},{'id':'b'}],2)==['first','second']
    assert decisions.default_peers([team('blank')],[{'id':'a'}])==[]


def test_model_handoff_keeps_citations_and_unconfirmed_links_out_of_verdict():
    fresh = task('new', '偏移误差 ≤ 3 mm')
    w = paper(excerpt='微光成像装置测得偏移误差为 2 mm。')
    links,records = resolve(fresh, library([w]))
    pool = {'links':links,'sources':{'1':records[0]},'request':fit._scope(fresh,None)}
    suggestion = dict(id='lab', group='potential', source={'url':URL},
                      links=[dict(indicator='a',basis=records[0]['facts'],supportType='unconfirmed',
                                  proof={'supported':False,'witnesses':[]})])
    original=deepcopy(pool)
    same, proposed = alignment.merge_recommendations(pool, [suggestion])
    assert same==links and proposed[('lab',URL)]=={'a':'potential'} and pool==original
    assert alignment.merge_recommendations({**pool,'links':{}},[suggestion])[0]=={}
    assert not alignment.merge_recommendations(pool,[dict(suggestion,group='reference')])[1]
    assert not alignment.merge_recommendations(pool,[dict(suggestion,source={'url':URL+'changed'})])[1]


def test_shared_local_pool_drives_comparison_recommendation_and_audit(tmp_path,monkeypatch):
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB',str(tmp_path/'lab.sqlite'))
    monkeypatch.setenv('DNEWS_DISCOVERY_DB',str(tmp_path/'idx.sqlite'))
    monkeypatch.setenv('DNEWS_TEAM_LOCAL_MODELS','0')
    monkeypatch.setattr(store.ic_topics,'get_topics',lambda:[])
    task_matching.install_subjects(task_matching.load_pilot())
    w = paper(excerpt='微光成像装置测得偏移误差为 2 mm。',reason='独立测量',
              date='2025-05-01',boundary='只测量一次',evaluation={})
    cards=library([w])
    monkeypatch.setattr(research_subjects,'catalog',lambda *args:list(catalog().values()))
    # Sources are intentionally outside the selected topic.
    monkeypatch.setattr(store,'evidence_index',lambda *a: (({},{},{}),cards))
    monkeypatch.setattr(store,'works',lambda *a,**k:[])
    service={'model':'fixture','base_url':'https://example.test','key_configured':False}
    monkeypatch.setattr(fit.analysis_connection,'status',lambda:service)
    original=fit.team_retrieval.retrieve
    calls=[]
    def retrieve(*args):
        calls.append(True)
        return original(*args)
    monkeypatch.setattr(fit.team_retrieval,'retrieve',retrieve)
    body=api.TaskInput(title=TITLE,goal=GOAL,topic='rtl',criteria=['偏移误差 ≤ 3 mm','热损耗','剩余形变'])
    created=api.add_task(body)
    key=created['id']
    snapshot=fit.prepare(key)
    compared=api.comparison(key)
    assert compared['defaultPeers']==['lab']
    assert compared['decisions'][0]['offers'][0]['limited']
    assert compared['peers'][0]['matrix']['criterion-1'][0]['workUrl']==snapshot['sources']['1']['url']==URL
    assert not api.comparison(key, False)['peers']
    assert audit.inspect(created)['rows'][0]['status']=='record'
    assert len(calls)==1
    record=snapshot['sources']['1']
    proposed=dict(id='lab',name='实验组',group='potential',source={k:record[k] for k in ('url','title','grade')},
                  facts=record['facts'],links=[{'indicator':'criterion-1','basis':record['facts']}])
    report={'groups':{'priority':[],'potential':[proposed],'reference':[]}}
    with store.connect(None) as db:
        db.execute('INSERT INTO judgment_team_reports VALUES(?,?,?)',(key,snapshot['signature'],json.dumps(report)))
        db.commit()
    after=api.comparison(key)['peers'][0]
    assert after['recommended']=={'criterion-1':'potential'}
    assert after['matrix']==compared['peers'][0]['matrix']
    service['model']='changed'
    assert not api.comparison(key)['peers'][0]['recommended']
    assert len(calls)==1
    scope_input=api.Scope(**store.task_config(key))
    api.scope(key,scope_input.model_copy(update={'goal':'另一个任务目标'}))
    api.comparison(key)
    assert len(calls)==2


@pytest.mark.parametrize('with_setup', [False, True])
def test_unbound_readings_use_their_own_measure_and_source(with_setup):
    conditions = {'setup': '台架参数，非室外实测'} if with_setup else {}
    record = {'label': '偏移误差', 'value': 2, 'unit': 'mm', 'conditions': conditions,
              'metricId': 'unused-old-id'}
    table = {'result': '微光成像装置测得偏移误差为 2 mm。', 'conditions': conditions,
             'source': {'url': URL + '-measurements', 'grade': 'B'}}
    fresh = task('new', '偏移误差 ≤ 3 mm')
    for work, url in [(paper(measurements=[record]), URL),
                      (paper(benchmarks=[table]), URL + '-measurements')]:
        cell = resolve(fresh, library([work]))[0]['lab', URL]['a']
        assert cell['basisKind'] == 'benchmark' and cell['evidence']['url'] == url
        assert cell['status'] == '不可直接比较' and '2 mm' in cell['quote']
        assert ('台架参数' in cell['value']) == with_setup
        assert not resolve(task('new', '振动频率 ≥ 5 Hz', code='unused-old-id'), library([work]))[0]
        assert not resolve(task('new', '偏移误差 ≤ 3 mm', title='无关系统', goal='测试 PCIe 接口'), library([work]))[0]
    assert not resolve(fresh, library([paper(benchmarks=[{**table, 'source': {'url': URL, 'grade': 'D'}}])]))[0]


def test_spare_review_slots_prefer_linked_second_work_before_unrelated_padding():
    request = fit._scope(task('new', '偏移误差 ≤ 3 mm'), None)
    row = dict(id='lab', name='实验组', domestic=True, registered=False, origin=False, paperGroup=False,
               facts=[{'kind': 'record', 'text': '微光成像装置的仪器测试。'}])
    candidates = [dict(row, id='lab' + str(i), url=URL + str(i), title='无关记录 ' + str(i)) for i in range(20)]
    second = dict(row, title='另一项试验', url=URL + '/second')
    first = dict(row, title='第一项试验', url=URL)
    records = [first, *candidates, second]
    links = {('lab', entry['url']): {'a': {}} for entry in [first, second]}
    selected = fit._inventory(records, request, links=links)
    assert {first['url'], second['url']} <= {r['url'] for r in selected[:fit.SCREEN_LIMITS[True]]}
    assert records[-1] is second


def test_old_manual_verdict_and_changed_dimension_cannot_follow_the_work():
    old = task('old', '端到端传输带宽 ≥ 3 GB/s')
    w = paper(taskId='old', reason='采用微光成像装置完成端到端传输试验。',
              values={'a': {'status': '优势', 'value': '旧任务的同口径优势'}})
    cards = library([w], [old])
    new = task('new', '端到端传输带宽 ≥ 3 GB/s', code='other')
    linked, records = resolve(new, cards)
    cell = linked['lab', URL]['other']
    assert '旧任务' not in str([linked, records]) and cell['status'] not in decisions.DIRECT
    assert not resolve(task('new', '端到端传输带宽 ≥ 3 fps'), cards)[0]
    assert not resolve(new, library([dict(w, grade='internal')], [old]))[0]


def test_adjacent_methods_exclude_background_claims_and_do_not_create_links():
    query = fit._scope(task('new', '试验复现', title='RTL 设计仿真'), None)
    intro = {'text': 'RTL simulation is key to validation.', 'kind': 'excerpt'}
    method = {'text': 'We propose a parallel RTL simulation framework.', 'kind': 'excerpt'}
    row = dict(id='test', name='研究组', paperGroup=True, domestic=True, title='Unrelated title', url=URL,
               topics=['hardware'], facts=[intro])
    pool = dict(request=query, sources={'1': row}, links={})
    assert alignment.related_methods(pool, [], None) == []
    row['facts'].append(method)
    assert alignment.related_methods(pool, [], None)[0]['text'] == method['text']
    assert alignment.related_methods(pool, ['test'], None) == []
    assert alignment.related_methods(pool, [], {'other'}) == []
    assert pool['links'] == {}


def test_recreation_keeps_only_an_unambiguous_protocol_and_drops_it_on_scope_edit():
    settings = {'method': '暗室测量', 'workload': '曝光 90 秒'}
    prior = task('t', '偏移误差 ≤ 3 mm', unit='mm', conditions=settings, threshold=3)
    prior['relatedTopics'] = ['calibration']
    prior['criteria'].append({'id': 'more', 'label': '图像存档'})
    fresh = task('new', '图像存档')
    fresh['criteria'].append({'id': 'x', 'label': '2. 偏移误差 ≤ 3 mm'})
    original = deepcopy(fresh)
    recreated = alignment.carry_protocol(fresh, [prior])
    assert recreated['relatedTopics'] == ['calibration']
    assert recreated['criteria'][1]['id'] == 'x' and recreated['criteria'][1]['unit'] == 'mm'
    assert fit._scope(recreated, None)['conditions']['x'] == list(settings.values())
    assert 'conditions' not in recreated['criteria'][0]
    assert fresh == original
    assert alignment.carry_protocol(fresh, [recreated]) == fresh
    for change in [{'title': '偏振测量'}, {'goal': '使用光照环境'}, {'topic': 'other'}]:
        assert not fit._scope(recreated, change).get('conditions')
        assert not alignment.current_protocol(recreated, change)['relatedTopics']
    variant = deepcopy(prior)
    variant['criteria'][0]['conditions'] = {'method': '室外测量'}
    variant['relatedTopics'] = []
    assert alignment.carry_protocol(fresh, [prior, variant]) == fresh
    assert alignment.carry_protocol({**fresh, 'question': '其他实验'}, [prior])['criteria'] == fresh['criteria']


@pytest.mark.parametrize('label, sentence', [
    ('接口带宽', '微光成像装置实测接口带宽为 12 GTEPS。'),
    ('系统能效 4 TOPS/W', '该装置系统能效测得 9 TOPS。'),
    ('系统能效 4 TOPS/W', '该装置系统能效测得 9 tokens/J。'),
])
def test_no_model_or_annotation_credit_for_incompatible_units(label, sentence):
    assert not ir.compatible_metric(label, sentence)
    facts = [{'kind': 'summary', 'reviewedFor': [label], 'text': sentence}]
    assert not alignment.support.assess(label, facts)['supported']
    assert not fit._citations(label, {'1': facts[0]})


def test_metadata_confirmation_does_not_replace_method_description():
    label = '图像存档与结果输出'
    old = task('t', label)
    w = paper(taskId='t', supports=['a'], role='实验室论文目录与正式 DOI 的题名和作者一致。成果研究显微图像的无损压缩与存储。',
              reason='降低数据传输开销。')
    links, _ = resolve(task('new', label, goal='核对微光成像装置在新平台的结果'), library([w], [old]))
    assert '无损压缩' in links['lab', URL]['a']['quote'] and 'DOI' not in links['lab', URL]['a']['quote']


def test_edited_title_retains_only_method_when_device_is_in_the_goal_not_the_source():
    old = task('source', '多角度测量案例', title='同轴微光成像标定 150 mm')
    w = paper(taskId='source', title='多角度器件研究', supports=['a'],
              reason='以三种样品完成了不同角度下的独立测量。')
    cards = library([w], [old])
    request = task('copy', '多角度测量案例', title='同轴微光成像标定 150 mm（更新）')
    cell = resolve(request, cards)[0]['lab', URL]['a']
    assert cell['basisKind'] == 'review' and cell['status'] not in decisions.DIRECT
    for change in [{'title': '同轴微光成像标定 170 mm'}, {'question': '改用太阳光标定'},
                   {'title': '同轴微光成像标定 150 mm FPGA'}, {'title': '其他设备'}]:
        assert not resolve({**request, **change}, cards)[0]


def test_multiple_registrations_of_one_public_report_retain_each_review_without_copying_verdicts(tmp_path, monkeypatch):
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(tmp_path / 'photometry.sqlite'))
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(tmp_path / 'discovery.sqlite'))
    monkeypatch.setenv('DNEWS_TEAM_LOCAL_MODELS', '0')
    monkeypatch.setattr(store.ic_topics, 'get_topics', lambda: [])
    task_matching.install_subjects(task_matching.load_pilot())
    labels = ['入射角复核', '环境照度记录', '光谱漂移校正']
    body = api.TaskInput(title=TITLE, goal=GOAL, topic='rtl', criteria=labels)
    group = ''
    for i in range(2):
        old_id = api.add_task(body)['id']
        report = api.Work(
            subjectId=group, name='校准实验组', city='上海', unitType='university', topic='rtl',
            title='微光成像装置标定报告', url=URL, date='2025-03-01', grade='B', level=2,
            relation='parallel', route='微光图像标定', reason=['公开微光成像装置的角度校准流程。', '公开暗室的光照测量方法。'][i],
            evaluation={'bottleneck':'标定', 'breadth':'一套仪器', 'enablement':'复测'},
            values={f'criterion-{i + 1}':{'value':'仅限旧任务的判断', 'status':'已核实同口径'}})
        group = api.add_work(old_id, report)['id']
    new_id = api.add_task(body.model_copy(update={'criteria': labels[::-1]}))['id']
    comparison = api.comparison(new_id)
    subject = next(row for row in comparison['peers'] if row['id'] == group)
    assert [bool(subject['matrix'][d['id']]) for d in comparison['decisions']] == [False, True, True]
    assert all(len(cells) <= 1 for cells in subject['matrix'].values())
    assert '仅限旧任务' not in str(subject)
    assert '已核实同口径' not in str(subject['matrix'])
    assert '角度校准' in subject['matrix']['criterion-3'][0]['quote']
    assert '光照测量' in subject['matrix']['criterion-2'][0]['quote']
    assert len([w for w in subject['works'] if w['url'] == URL]) == 1
