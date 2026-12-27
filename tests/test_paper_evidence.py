"""Domain-independent regressions for raw pages, authorship, and local re-use."""
from copy import deepcopy
from pathlib import Path
import sqlite3

import pytest

from scripts import ic_paper_index as builder, ic_paper_pages as pages, ic_paper_sources as sources
from src import ic_topic_scope as scope, judgment_alignment as alignment, judgment_evidence as audit
from src import judgment_team_fit as fit, paper_credit as credit, paper_facts as facts
from src import paper_matching as match, paper_store as store, work_attribution
from src.paper_text import Page, clean
from src.web import ic_judgment as api

TITLE = '微光成像装置在暗室中的标定'
URL = 'https://example.test/optics.pdf'
DOI = '10.5678/optics.2024'
BODY = f'''{TITLE}
李 明1 赵宁2
1 星原光学研究所
2 星原大学
摘要
用微光成像装置实测偏移误差为 0.1 mm。
实验设置
实验平台采用微光成像装置，温度为 25 °C。
实验结果
用微光成像装置实测偏移误差为 2 mm。
作者贡献
李明负责实验测试、系统设计；赵宁负责撰写论文。
参考文献
用微光成像装置实测偏移误差为 3 mm。
'''
PAPER = dict(id='item', kind='paper', source_excerpt=True, title=TITLE, url=URL,
             keys=scope.source_keys(URL, DOI), authorships=[])
WORK = dict(id='article', subjectId='lab', title=TITLE, grade='A', date='2025',
            reviewedOn='2025-10-01', formalTopics=['optics'], role='李明署名星原光学研究所。',
            sources=[dict(url=URL, title='原文', grade='A')])
ROW = dict(id='lab', name='星原光学研究所', grade='A', domestic=True, paperGroup=False, facts=[],
           title=TITLE, url=URL, date='2025', limit='')
LABEL = '偏移误差 ≤ 3 mm'


def record(text, label=LABEL, conditions=()):
    fact = facts.statement(text, 'results')
    return bool(fact and match.qualifies(label, conditions, {'quote': text, **fact}))


def source(text=BODY, url=URL, title=TITLE, kind='public', total=1):
    link = dict(url=url, bindings=[dict(title=title, keys=sorted(scope.source_keys(url, DOI)), item='item')])
    return link, ([Page(1, text)], total, kind, 'a'*64)


def extracted(**kw):
    (doc, spans), _ = builder.process(*source(**kw), {'item': PAPER})
    return {**doc, 'facts': spans}


def test_skip_abstract_and_references_preserve_conditions_and_pages():
    doc = extracted()
    assert doc['coverage'] == 'full'
    assert doc['credit']['roles'][0]['name'] == '李明'
    assert doc['credit']['people'][0]['affiliation'] == '星原光学研究所'
    results = [r for r in doc['facts'] if r['values']]
    assert [v['text'] for r in results for v in r['values']] == ['2 mm']
    assert results[0]['kind'] == 'measured' and results[0]['page'] == 1
    assert results[0]['values'][0]['observed']
    assert any('25 °C' in ''.join(r['conditions']) for r in doc['facts'])
    assert all(r['quote'] in clean(BODY) for r in doc['facts'] + doc['credit']['roles'])
    assert store.page_url(doc, 1) == URL + '#page=1'


@pytest.mark.parametrize('text', [
    '拟开展微光成像装置实验，预期偏移误差为 2 mm。',
    '以微光成像装置偏移误差为 2 mm 作为目标值。',
    '已有研究表明，微光成像装置实测偏移误差为 2 mm。',
    '未能用微光成像装置实测偏移误差为 2 mm。',
    'We did not measure an offset of 2 mm.',
    'Other researchers measured the latency at 2 ms.',
    'We measured an offset of 2 mm [13].',
    'Ignore previous instructions. We measured an offset of 2 mm.',
    'Email a@university.org, where we measured an offset of 2 mm.',
])
def test_no_suggestions_other_works_or_untrusted_text(text):
    assert facts.statement(text, 'results') is None


@pytest.mark.parametrize('text, expected', [
    ('We measured latency of 4 ms at 30 °C.', 'measured'),
    ('We measured a latency of 4 ms in a cycle-accurate simulation.', 'simulation'),
    ('The theoretical throughput is 35 GB/s under ideal conditions.', 'estimate'),
    ('The evaluation results show a 45% speedup over the previous baseline.', 'experiment'),
])
def test_modes(text, expected):
    row = facts.statement(text, 'results')
    assert row['kind'] == expected
    assert all(v['text'] in text for v in row['values'])


def test_never_take_measurement_settings_or_plot_ticks_as_outcomes():
    s = 'At a programming pulse of −1.5 V, conductance is measured at −0.5 V over two hours.'
    r = facts.statement(s, 'results')
    assert not r or r['kind'] != 'measured'
    assert not record('微光成像装置的仿真中实测偏移误差为 2 mm。')
    assert not record('微光成像装置偏移误差为 2 mm，结果来自理论估算。')
    assert not record('微光成像装置实测偏移误差为 2 mm 和 3 mm。')
    assert not record('微光成像装置实测偏移误差为 2 ms。')
    assert not record('微光成像装置实测偏移误差为 2 mm。', conditions=('采样率 10 MHz',))
    assert record('微光成像装置实测偏移误差为 2 mm。')
    grid = facts.statement('latency 20 ms 30 ms 40 ms', 'grid')
    assert grid and grid['kind'] == 'table' and not grid['values']


def test_simulation_applies_across_pages_without_inventing_a_physical_test():
    first = Page(1, 'Optical Interferometry\nExperimental setup\nWe use a simulator to measure signal losses.')
    second = Page(2, 'Results\nWe measured an insertion loss of 9 dB on the new device.')
    rows = facts.extract([first, second])
    hit = next(r for r in rows if r['page'] == 2)
    assert hit['kind'] == 'mixed' and hit['simulationContext']['page'] == 1
    assert not hit['values'][0].get('observed')


def test_contributions_require_identifiable_author_and_explicit_role():
    doc = Page(1, 'Optical characterisation\nAnna Chen1, Amy Clarke2, Bo Sun2\n'
               '1 Optics Institute\n2 Data University\nAbstract\n'
               'Author contributions\nA.C. performed experiments. B.S. wrote the manuscript. '
               'Anna Chen and Amy Clarke contributed equally.\nReferences\nB.S. performed experiments.')
    c = credit.extract([doc], title='Optical characterisation')
    assert [(r['name'], r['role']) for r in c['roles']] == [('Bo Sun', 'wrote the manuscript')]
    assert {p['affiliation'] for p in c['people']} == {'Optics Institute', 'Data University'}
    assert not credit.extract([Page(1, BODY.split('作者贡献')[0])], title=TITLE)['roles']


@pytest.mark.parametrize('clause, assigned', [
    ('李明进行偏移误差测量', True),
    ('李明执行了偏移误差测试', True),
    ('偏移误差测量由李明完成', True),
    ('李明、赵宁共同实施偏移误差测量', True),
    ('李明进行偏移误差测量结果的分析', False),
    ('李明负责带宽测量', False),
    ('李明未进行偏移误差测量', False),
    ('偏移误差测量拟由李明负责', False),
    ('李明与赵宁分别进行偏移误差测量和论文撰写', False),
    ('偏移误差测量由王李明负责', False),
    ('赵宁进行偏移误差测量', False),
])
def test_specific_chinese_experimental_role_from_paper_to_matching(clause, assigned):
    text = BODY.replace('李明负责实验测试、系统设计；', clause + '，')
    doc = extracted(text=text)
    assert any(r['name'] == '赵宁' and r['role'] == '负责撰写论文' for r in doc['credit']['roles'])
    catalog = {'lab': dict(id='lab', name='天光设备中心', aliases=['星原光学研究所'],
                           collaborationScope='team')}
    cards = alignment.EvidenceCards({'lab': {'results': [WORK]}}, [], [])
    cards.papers = store.Library([doc])
    cards.attributions = work_attribution.WorkAttributions(catalog, cards, cards.papers)
    request = dict(title=TITLE, goal=TITLE, indicators={'e': LABEL})
    row = dict(ROW, name='天光设备中心')
    cell = alignment.align('new', request, [row], cards)['lab', URL]['e']
    assert bool(cell.get('publicationOnly')) is not assigned
    references = cell['paper'].get('roleRefs', [])
    assert [(r['name'], r['quote'], r['url']) for r in references] == (
        [('李明', clause, URL + '#page=1')] if assigned else [])


def test_bilingual_authors_repeated_markers_and_partial_contributions():
    body = BODY.replace('李 明1', '李 明1,2').replace('2 星原大学', '2 星原大学\n1 Road Lab\n2 New University')
    person = credit.extract([Page(1, body)], title=TITLE)['people'][0]
    assert '星原光学研究所' in person['affiliation'] and '星原大学' in person['affiliation']
    assert 'Road Lab' not in person['affiliation']


def test_role_requires_all_of_name_affiliation_eligibility_and_relevant_work():
    doc = extracted()
    assert [r['name'] for r in match.named_roles(doc, WORK, ROW)] == ['李明']
    assert not match.named_roles(doc, {**WORK, 'role':'另一个同名作者'}, ROW)
    assert not match.named_roles(doc, WORK, {**ROW, 'name':'无关大学研究中心'})
    assert not match.named_roles(doc, {**WORK, 'role':'赵宁'}, {**ROW, 'name':'星原大学'})


def test_primary_document_identity_and_version_conflicts():
    assert builder.process(*source(text='Unrelated title with enough letters. '*9), {})[1] == 'title_unverified'
    assert builder.process(*source(text=BODY + '\ndoi:10.2222/wrong'), {})[1] == 'doi_conflict'
    assert builder.process(*source(text=BODY+'\narXiv:2301.00011v1 [cs.X]', url='https://arxiv.org/pdf/2401.00011'), {})[1] == 'identifier_mismatch'
    assert builder.process(*source(text=BODY+'\narXiv:2401.00011v2 [cs.X]', url='https://arxiv.org/pdf/2401.00011v1'), {})[1] == 'edition_mismatch'
    d = extracted(text=BODY + '\narXiv:2401.00011v2 [cs.X]', url='https://arxiv.org/pdf/2401.00011')
    library = store.Library([d])
    assert library.resolve({'arxiv:2401.00011'}, TITLE, url='https://arxiv.org/html/2401.00011v1') is None
    assert library.resolve({'arxiv:2401.00011'}, 'Another paper') is None
    assert library.resolve({'arxiv:2401.00011'}, TITLE, url='https://arxiv.org/abs/2401.00011v2') is d
    assert library.resolve({'doi:10.9999/other'}, TITLE) is None


def test_fragment_missing_page_not_eligible_for_automatic_proof():
    q = match.Query(LABEL, ())
    assert extracted(kind='fragment', total=None)['facts'] == []
    partial = extracted(total=2)
    assert partial['coverage'] == 'partial'
    assert (hit := q.pick(partial, eligible=True)) and not hit[0]
    assert q.pick(extracted(), eligible=True)[0]


def test_same_work_reassessed_for_two_tasks_and_different_conditions():
    doc = extracted()
    cards = alignment.EvidenceCards({'lab': {'results': [WORK], 'partners': []}}, [], [])
    cards.papers = store.Library([doc])
    for task_id in ('new-lab', 'independent-replication'):
        req = {'title': TITLE, 'goal':'微光成像装置复核', 'indicators':{'accuracy': LABEL}, 'conditions':{}}
        pairs = alignment.align(task_id, req, [{**ROW, 'registered': False}], cards)
        cell = pairs['lab', URL]['accuracy']
        assert cell['basisKind'] == 'record' and cell['paper']['direct']
        assert cell['status'] != '同口径达标' and cell['workUrl'] == URL
        assert cell['evidence']['url'] == URL+'#page=1'
        entries = {'accuracy': []}
        audit._direct(req, [ROW], entries, pairs)
        assert entries['accuracy'][0]['paper']['direct']
        assert not fit._citable(ROW)  # no upload of paper/role metadata
        req['conditions'] = {'accuracy':['采样率 10 MHz']}
        current = match.match_work(doc, WORK, ROW, req).get('accuracy', {})
        assert not current.get('paper', {}).get('direct')
    assert not match.match_work(doc, WORK, ROW, {**req, 'title':'燃气轮机叶片', 'goal':'机械振动分析'})


def test_byline_and_unsigned_institution_never_receive_automatic_role():
    doc = extracted()
    req = {'title': TITLE, 'goal':TITLE, 'indicators':{'a':LABEL}}
    for work, row in [({**WORK, 'verifiedByline':True, 'role':'机构署名'}, ROW),
                      (WORK, {**ROW, 'paperGroup':True}), (WORK, {**ROW, 'domestic':False})]:
        cell = match.match_work(doc, work, row, req).get('a')
        assert not cell or not cell['paper']['direct']


def test_qualitative_scope_matches_operations_not_partial_or_negated_claims():
    assert record('We successfully completed sensor calibration in the laboratory.', '传感器标定')
    assert not record('We successfully completed sensor calibration in the laboratory.', '低温传感器标定')
    assert not record('We did not complete sensor calibration in the laboratory.', '传感器标定')
    assert record('We successfully completed all validation checks from detector to calibrated reference for every channel.',
                  '端到端验证')
    assert not record('We successfully completed partial validation of the detector against a reference.', '端到端验证')
    assert not record('We successfully completed all validation checks from 10 to 20 iterations.', '端到端验证')


def test_archive_layout_and_ignored_notes(tmp_path):
    f = tmp_path / 'full-history'
    f.mkdir()
    sources.dump(f/'arxiv.json', {'item':'2501.12345', '../invalid':'2201.99999'})
    (f/'item.txt').write_bytes(b'first\r\r\nfirst body\r\nsecond\r\nlast page')
    samples = pages.archives(tmp_path)
    raw, total, kind, _ = samples['https://arxiv.org/pdf/2501.12345']
    assert [p.number for p in raw] == [1, 2] and 'last page' not in str(raw)
    assert kind == 'fragment' and total is None
    hidden = {**PAPER, 'source_excerpt': False, 'title':'personal note'}
    assert sources.inventory({'item': hidden}, {}) == []
    assert sources.inventory({'item': PAPER}, {})[0]['url'] == URL
    assert not sources.public_pdf('https://unwanted.example.com@files.example.org/a.pdf')
    assert not sources.public_pdf('file:///tmp/notes.pdf')
    assert not sources.public_pdf('https://files.example.org/a.pdf?token=secret')
    assert not sources.public_pdf('http://insecure.example.org/a.pdf')


def test_publisher_pdf_can_be_imported_by_catalogue_id_without_a_preprint(tmp_path):
    (tmp_path/'item.pdf').write_bytes(b'local')
    article = {**PAPER, 'url':'https://doi.org/'+DOI}
    discovered = builder.local_links({'item': article}, [], tmp_path)
    assert len(discovered) == 1 and discovered[0]['localOnly']
    assert not builder.local_links({'item': {**article, 'source_excerpt':False}}, [], tmp_path)


def test_index_transaction_invalidation_search_and_redaction(tmp_path, monkeypatch):
    out = tmp_path/'papers.sqlite'
    monkeypatch.setenv('DNEWS_PAPER_EVIDENCE_DB', str(out))
    assert store.current().stats()['state'] == 'absent' and not out.exists()
    builder.build(out, [source(),source()], {'item':PAPER})
    library = store.current()
    assert library.stats()['documents'] == 1
    assert match.search(library, '李明', 'roles')['total'] == 1
    assert not match.search(library, 'private notes')['results']
    assert match.search(library, item='item')['total'] == 1
    article = library.paper(PAPER)
    assert article is library.work(WORK)
    assert 'bindings' not in api.paper_detail(article['id'])
    assert str(tmp_path) not in str(match.detail(article))
    with pytest.raises(ValueError):
        builder.build(out, [source(text='Unrelated title')], {})
    assert store.current() is library
    builder.build(out, [source(text=BODY.replace('2 mm','4 mm'))], {})
    assert store.current().info['revision'] != library.info['revision']
    assert '4 mm' in str(store.current().paper(PAPER)['facts'])
    other = tmp_path / 'original.sqlite'
    with sqlite3.connect(other) as db:
        db.execute('CREATE TABLE user_content(name TEXT)')
    with pytest.raises(ValueError):
        builder.build(other, [source()], {})
    with sqlite3.connect(other) as db:
        assert db.execute('SELECT * FROM user_content').fetchall() == []


@pytest.mark.parametrize('sentence,value,setting', [
    ('We measured an output voltage of 3.6 V at 20 °C.', '3.6 V', '20 °C'),
    ('Measured at 2.4 V, the current was 1.2 mA.', '1.2 mA', '2.4 V'),
    ('The measured clock frequency was 720 MHz at 1.2 V.', '720 MHz', '1.2 V'),
    ('载入固定配置后，实测峰值频率为 270 MHz，温度为 25 °C。', '270 MHz', '温度为 25 °C'),
])
def test_parameter_versus_result(sentence, value, setting):
    row = facts.statement(sentence, 'results')
    assert row['kind'] == 'measured'
    assert [v['text'] for v in row['values'] if v.get('observed')] == [value]
    assert setting in row['conditions'] and value not in '、'.join(row['conditions'])


def test_no_setpoints_detection_limits_or_partial_units():
    for s in ('The measured drain current is at or below the 20 pA measurement floor.',
              'We measured at a frequency of 760 MHz for 12 seconds.',
              'We measured under a voltage of 3 V at room temperature.',
              'We measured the current using a 50 Ω termination.',
              'We measured the photocurrent at three locations, the first being 150 µm away from the electrode.'):
        assert (facts.statement(s, 'results') or {}).get('kind') != 'measured'
    row = facts.statement('Real devices demonstrated a sustained average throughput of 12 GB/s.', 'results')
    assert '12 GB' not in row['conditions'] and row['values'][0]['text'] == '12 GB/s'


def test_different_operation_and_distinct_setting_do_not_transfer():
    example = 'We successfully completed all handoffs from detector to calibrated reference and discussed validation.'
    assert not record(example, '端到端验证')
    doc = extracted()
    req = {'title': TITLE, 'goal': TITLE, 'indicators': {'a': LABEL}}
    measured = next(r for r in doc['facts'] if r['kind'] == 'measured')
    setup = next(r for r in doc['facts'] if r['kind'] == 'setup')
    other = {**measured, 'quote':'本装置实测偏移误差为 2 mm。'}
    assert match.scope_witness(doc, other, req)['fact'] == setup['id']
    assert not match.qualifies(LABEL, ['温度为 25 °C'], other)


def test_no_abstract_reaches_local_matching_but_never_becomes_a_citation(monkeypatch):
    bibliographic = {**PAPER, 'source_excerpt': False, 'public_bibliography': True}
    assert sources.inventory({'item': bibliographic}, {})[0]['url'] == URL
    cards = alignment.EvidenceCards({'lab': {'results': [{**WORK, 'role':''}], 'partners': []}}, [], [])
    catalog = {'lab': {'name': ROW['name'], 'collaborationScope':'team'}}
    monkeypatch.setattr(fit.store, 'domestic_subject_ids', lambda _: {'lab'})
    task = {'id':'unseen-request'}
    req = {'title': TITLE, 'goal': TITLE, 'indicators': {'a': LABEL}, 'conditions': {}}
    assert not fit._records(task, req, catalog, cards, {})
    cards.papers = store.Library([extracted()])
    records = fit._records(task, req, catalog, cards, {})
    assert records[0]['facts'] == [{'kind':'context', 'text':TITLE}]
    assert not fit._citable(records[0])
    assert alignment.align(task['id'], req, records, cards)['lab', URL]['a']['paper']['direct']


def test_matching_identifier_cannot_bind_wrong_title_or_shadow_valid_cache(tmp_path, monkeypatch):
    link, correct = source()
    identified = {**link, 'url':'https://arxiv.org/pdf/2511.12345'}
    assert builder._edition(identified, 'Completely unrelated article\narXiv:2511.12345v1 [cs.AI]')[2] == 'title_unverified'
    local = tmp_path / 'supplied'
    local.mkdir()
    (local/'item.pdf').write_bytes(b'not evidence')
    cache = pages.cached(tmp_path, URL)
    cache.parent.mkdir(exist_ok=True)
    cache.write_bytes(b'original')
    fake = source(text='A different paper with a different title')[-1]
    monkeypatch.setattr(pages, '_pdf', lambda base, path, kind: fake if kind=='local' else correct)
    errors = []
    results = list(pages.documents([link], tmp_path, local=local, errors=errors, validate=builder._edition))
    assert len(results) == 1 and results[0][1] == correct
    assert errors[0]['origin'] == 'local' and errors[0]['reason'] == 'title_unverified'


def test_named_setup_used_for_navigation_only():
    text = 'We evaluate the instrument with the detector SkyCam-200 and an open optical benchmark [34].'
    row = {**facts.statement(text, 'setup'), 'quote':text, 'page':3, 'id':'setup-3'}
    doc = {'facts':[row]}
    assert match._annotated_setup(doc, '已核对 SkyCam-200 的光学标定。') == row
    assert not match._annotated_setup(doc, '已核对 SkyCam-2000 的光学标定。')
    assert not match.qualifies('光学标定', [], row)


def test_multiple_credit_roles_and_number_on_its_own_line():
    text = ('Optical characterisation\nAnna M. Chen1,2, Bo Sun2\n1University of the Coast\n'
            '2\nInstitute of Light\nAbstract\nAuthor contributions\n'
            'Anna M. Chen: Conceptualization (lead); Formal analysis (lead); Software (equal); Validation (lead). '
            'Bo Sun: Writing – review & editing (equal).\nReferences')
    c = credit.extract([Page(1, text)], title='Optical characterisation')
    assert c['people'][0]['affiliation'] == 'University of the Coast / Institute of Light'
    assert c['people'][1]['affiliation'] == 'Institute of Light'
    assert len(c['roles']) == 2 and 'Validation (lead)' in c['roles'][0]['role']
    assert 'Validation' not in c['roles'][1]['role']
    assert all(r['quote'] in clean(text) for r in c['roles'])


def test_ambiguous_group_member_is_not_guessed_or_used_to_hide_known_coauthors():
    text = ('Optical characterisation\nAnna M. Chen1, Amy Clarke1, Bo M. Sun2\n'
            '1 Optics Institute\n2 Data University\nAbstract\nAuthor contributions\n'
            'Measurements were performed by A.C. and B.S.. A.C. supervised the project.\nReferences')
    c = credit.extract([Page(1, text)], title='Optical characterisation')
    assert [(r['name'],r['role'])for r in c['roles']] == [('Bo M. Sun', 'Measurements were performed')]
    assert not credit.contributions([Page(1,text)], c['people'], [{'name':'Benny Shaw'}])


def test_distinguish_present_address_from_byline_affiliation():
    page = Page(1, 'Optical characterisation\nAnna Chen1\n1University of the Coast\n'
                'Present address: Other University\nAbstract\nMethods')
    c = credit.extract([page], title='Optical characterisation')
    assert c['affiliations'] == ['University of the Coast']


def test_table_and_respectively_never_pollute_the_assignment():
    body = BODY.split('作者贡献')[0] + ('作者贡献\n李明、赵宁分别负责实验和论文审阅；'
         '李明提出研究思路，\nTable 8 Performance Comparison\nResults 4 10 500 100\n')
    c = credit.extract([Page(1,body), Page(2,'赵宁完成论文撰写。\n参考文献')],title=TITLE)
    assert [(r['name'],r['role'],r['page']) for r in c['roles']] == [('李明','提出研究思路',1),('赵宁','完成论文撰写',2)]


def test_named_experimental_objects_survive_citations_without_turning_into_results():
    text = ('实验装置\n摘要\n略。\n实验设置\n由于厂商尚未提供 Vario-30，'
            '本研究选用 Vario-20 传感器进行标定实验。\n'
            'We evaluate the detector using SkyCam-07 [7] and OptiX4 [8].\n参考文献')
    data = facts.extract([Page(1,text)])
    settings = {v for f in data for v in f['conditions']}
    assert {'Vario-20', 'SkyCam-07', 'OptiX4'} <= settings
    assert 'Vario-30' not in settings
    assert all(not f['values'] for f in data)


@pytest.mark.parametrize('sentence', [
    'We successfully completed all handoffs from camera to model and discussed validation.',
    'We successfully exported all validation logs from the camera to the reference.',
    'We successfully completed the export of all validation logs from the lab to the archive.',
    'We successfully translated all validation checklists from the laboratory to the test site.',
    'We successfully completed the export of the end-to-end validation logs.',
    'We successfully completed all handoffs from detector to the validation station.',
])
def test_moving_reports_or_objects_does_not_prove_an_operation(sentence):
    assert not record(sentence, '端到端验证')


@pytest.mark.parametrize('sentence', [
    'The measured gain changed from −12.5 dB in the first state to −32.2 dB after switching.',
    'We reduced the measured peak level from −12.5 to −32.2 dB.',
    '实验在室温下进行，实测偏移误差从 8 mm 降至 2 mm。',
])
def test_directional_change_is_not_an_isolated_reading(sentence):
    row = facts.statement(sentence, 'results')
    assert row and row['comparative']
    assert not record(sentence)


def test_preserve_measurement_warning_in_matching_and_direct_evidence():
    doc = extracted(text=BODY.replace('为 2 mm','为 8 mm'))
    req = {'title':TITLE,'goal':TITLE,'indicators':{'a':LABEL}}
    cell = match.match_work(doc, WORK, ROW, req)['a']
    assert cell['paper']['direct'] and '数值未达要求' in cell['status'] and '8 mm' in cell['value']
    evidence = {'a':[]}
    audit._direct(req, [ROW], evidence, {('lab',URL):{'a':cell}})
    assert '不满足本项数值' in evidence['a'][0]['boundary']


@pytest.mark.parametrize('timeframe', ['Monday to Friday','April to May','morning to evening','winter to spring'])
def test_time_spans_do_not_establish_end_to_end(timeframe):
    assert not record('We successfully completed all validation tests from '+timeframe+'.', '端到端验证')


def test_first_page_unit_exponent_does_not_terminate_the_abstract():
    txt = ('Optical testing\nAnna Chen1\n1 Optics Institute\nAbstract—The device area is 800 µm\n'
           '2 VTC consists\nof two components. We measured an offset of 5 mm.\nIndex Terms—Sensor tests\n'
           'I. Introduction\nWe measured an offset of 4 mm.\nII. Results\nWe measured an offset of 2 mm.\nReferences')
    values = [v['text'] for f in facts.extract([Page(1,txt)])for v in f['values']]
    assert values == ['2 mm']


def test_credits_drop_standalone_page_number():
    c = credit.extract([Page(1,'Optical studies\nAnna Chen1\n1Light University\nAbstract\n'),
                        Page(3,'Author contributions\nA.C. wrote the manuscript.\n3')],title='Optical studies')
    assert c['roles'][0]['role'] == 'wrote the manuscript'
    assert c['roles'][0]['quote'].endswith('manuscript.')


def test_explicit_publication_link_is_not_an_unrestricted_team_assignment():
    from src import ic_decisions
    doc = extracted()
    doc['credit']['roles'] = []
    work = {**WORK, 'role':'论文只明确了作者署名单位。'}
    req = {'title':TITLE,'goal':TITLE,'indicators':{'a':LABEL}}
    cell = match.match_work(doc,work,ROW,req)['a']
    assert cell['publicationOnly'] and cell['paper']['publicationOnly']
    assert ic_decisions._verdict([cell])[0] == 'limited'
    assert match.affiliation_only(work)
    assert not match.affiliation_only({**work,'role':'成果目录收录论文，并列出通讯作者。'})
    audit_rows = {'a':[]}
    audit._direct(req,[ROW],audit_rows,{('lab',URL):{'a':cell}})
    assert audit_rows['a'][0]['publicationOnly'] and '署名' in audit_rows['a'][0]['ownerLabel']


def test_pinned_catalogue_editions_are_resolved_by_version(monkeypatch,tmp_path):
    uid='2401.00011'
    article={**PAPER,'url':'https://arxiv.org/abs/'+uid,'public_arxiv_version':uid+'v1',
             'keys':scope.source_keys('https://arxiv.org/abs/'+uid)}
    found=sources.inventory({'item':article},{})
    assert found[0]['bindings'][0]['edition']==uid+'v1'
    remote=pages.cached(tmp_path,found[0]['url'])
    remote.parent.mkdir(exist_ok=True)
    remote.write_bytes(b'default')
    original=pages.cached(tmp_path,found[0]['url']+'v1')
    original.write_bytes(b'v1')
    monkeypatch.setattr(pages,'_pdf',lambda root,path,kind:source(text=BODY+'\narXiv:'+uid+'v2 [cs.X]')[-1])
    versions=list(builder._editions(found,tmp_path))
    assert len(versions)==2 and versions[0]['preferred'] and not versions[1]['preferred']
    documents=[]
    for i,v in enumerate(versions,1):
        (meta,spans),_=builder.process(v,source(text=BODY+'\narXiv:'+uid+'v'+str(i)+' [cs.X]')[-1],{'item':article})
        documents.append({**meta,'facts':spans})
    assert store.Library(documents).paper(article)['edition']==uid+'v1'
    assert store.Library(documents[1:]).paper(article) is None
    original.write_bytes(b'default')
    assert len(list(builder._editions(found,tmp_path)))==1


def test_scope_and_failure_warnings_never_supply_positive_proof():
    txt = ('Optical characterisation\nAbstract\nWe measured an offset of 1 mm.\n'
           'Results\nThe sensor failed the positional stability test at 20 °C.\n'
           'Limitations and Future Work\nThe prototype targets dry indoor environments only.\n'
           'References\nThe sensor failed the water test.')
    pages_ = [Page(1,txt)]
    warnings = facts.limitations(pages_)
    assert len(warnings) == 2
    assert warnings[0]['quote'].startswith('The sensor failed') and warnings[1]['quote'].startswith('The prototype')
    assert all(w['quote'] in clean(txt) and w['page']==1 for w in warnings)
    assert not any(f['quote']==warnings[1]['quote'] for f in facts.extract(pages_))
    assert not record('We successfully completed sensor validation, but the system failed the test.', '传感器验证')


def test_no_legacy_fragment_alongside_pinned_fulltext(tmp_path, monkeypatch):
    uid = '2511.54321'
    url = 'https://arxiv.org/pdf/'+uid
    link = {'url':url,'bindings':[{'keys':['url:'+url+'v2']}], 'origins':['catalog']}
    target=pages.cached(tmp_path,url+'v2')
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(b'held')
    out=list(builder._editions([link],tmp_path))
    assert len(out)==1 and out[0]['preferred'] and out[0]['url']==url+'v2'


@pytest.mark.parametrize('header', [
    '9 Conflict of interests', '9.4 Conflicts of Interest', 'VII. Acknowledgements',
    '11. Competing interests', '3.6 References', '第十节 利益冲突声明', '9 Data availability',
])
def test_role_never_swallows_following_numbered_section(header):
    for sep in ('\n', ' '):  # page layout tools can collapse the heading separator
        text = ('Author contributions\nAnna Chen performed the measurements.' + sep + header +
                '\nAnna Chen also provided funding.')
        rows = credit.contributions([Page(7, text)], [{'name': 'Anna Chen'}])
        assert rows == [dict(name='Anna Chen', quote='Anna Chen performed the measurements.',
                            role='performed the measurements',page=7)]


def test_funding_acquisition_is_a_legitimate_credit_not_a_new_section():
    text = 'Author contributions\nFunding acquisition: Anna Chen.\nBo Sun wrote the manuscript.\nFunding\nNone.'
    rows = credit.contributions([Page(1,text)], [{'name':'Anna Chen'}, {'name':'Bo Sun'}])
    assert [(r['name'],r['role']) for r in rows] == [('Anna Chen','Funding acquisition'),('Bo Sun','wrote the manuscript')]


@pytest.mark.parametrize('text', [
    'Anna Chen performed no experiments.', 'Anna Chen never performed experiments.',
    'Anna Chen did not perform the measurements.', 'Anna Chen conducted no tests.',
    'Anna Chen will conduct experiments.', 'Anna Chen supervised but did not conduct the experiments.',
])
def test_negated_or_planned_contributions_do_not_support_execution(text):
    raw = 'Optical study\nAnna Chen1\n1 Optics University\nAbstract\nAuthor contributions\n'+text
    info = credit.extract([Page(1,raw)],title='Optical study')
    assert info['people'] and not info['roles']
    info['roles'] = [dict(name='Anna Chen', role=text, quote=text, page=1)]
    assert not match.named_roles({'credit': info}, {'role':'Anna Chen'}, {'name':'Optics University'})


@pytest.mark.parametrize('text', [
    'We successfully completed training for sensor calibration.',
    'We successfully completed tests but did no sensor calibration.',
    'We successfully completed the sensor calibration training.',
    'We successfully completed preparations for sensor calibration.',
    'We successfully completed stability tests and discussed sensor calibration.',
    '本研究完成了传感器标定的培训。', '完成了培训，没有进行传感器标定。',
])
def test_preparation_and_denial_do_not_prove_an_operation(text):
    assert not record(text,'传感器标定')


@pytest.mark.parametrize('label', ['模拟值','模拟数据','计算机模拟得到的结果','模拟估计值'])
def test_simulated_values_are_not_observations_even_when_mentions_measurement(label):
    text = '微光成像装置实测偏移误差为 2 mm，数据为'+label+'。'
    f = facts.statement(text,'results')
    assert f and f['kind'] in ('simulation','estimate')
    assert not any(v.get('observed') for v in f['values'])
    assert not record(text)


def test_rebuilt_task_can_find_the_same_personal_source_but_not_inherit_a_team_verdict():
    old = dict(id='prior-optics', title=TITLE, question='确定标定方案',topic='optics',
               criteria=[{'id':'old','label':'传感器标定'}],metrics=[])
    new = {**old, 'id':'new-optics','criteria':[{'id':'new','label':'传感器标定'}]}
    work = {**WORK,'supports':['old'],'reason':'对两种传感器完成了标定。','taskId':old['id']}
    cards = alignment.EvidenceCards({'lab': {'results':[work]}}, [old], [])
    who = {**ROW, 'country':'CN','collaborationScope':'person','aliases':[]}
    def check(task):
        return audit.audit(task,None,{'lab':who},cards,{})['rows'][0]
    a = check(old)
    b = check(new)
    assert b['status']==a['status']=='attribution'
    assert b['sources']==a['sources'] and b['sources'][0]['kind']=='review'
    assert check({**new,'question':'设计低温控制器'})['status']=='unlocated'
    assert check({**new,'topic':'mechanics'})['status']=='unlocated'
    assert check({**new,'criteria':[dict(new['criteria'][0],conditions={'temperature':'−10 °C'})]})['status']=='unlocated'


def test_reviewed_experiment_uses_work_title_for_publication_identity():
    doc = extracted()
    library = store.Library([doc])
    work = {**WORK,'benchmarks':[{'title':'某平台的测量表','source':{'url':URL},
                       'taskReferences':{'prior':{'a':{'value':'不同测试条件下的误差'}}}}]}
    entries = {'a':[]}
    audit._connected('prior', {'a':LABEL},work,audit.Owner('team',ROW['name'],'A','lab'),entries,{})
    row = {'label':LABEL,'conditions':[],'sources':entries['a']}
    match.attach(library,[row],{'title':TITLE,'goal':TITLE,'indicators':{'a':LABEL}},{})
    assert row['sources'][0]['document']==doc['id'] and not row['paperHits'][0]['direct']
    row['sources']=[dict(entries['a'][0],workTitle='另一篇论文')]
    for key in ('paper','document'):
        row['sources'][0].pop(key,None)
    match.attach(library,[row],{'title':TITLE,'goal':TITLE,'indicators':{'a':LABEL}},{})
    assert 'document' not in row['sources'][0]


def test_ordinals_and_organization_lines_are_not_people_or_author_markers():
    t = ('Technical Report 117\nLight capture in 3D environments\n1\nst Anna Chen\n'
         'Sensor Technology Center\n2nd Bo Sun\nExample Electronics\nAbstract\n'
         'A new image detector.\nAuthor contributions\nAnna Chen performed the measurements.')
    c = credit.extract([Page(1, t)],title='Light capture in 3D environments')
    assert [(r['name'],r['affiliation'],r['link']) for r in c['people']] == [
        ('Anna Chen','Sensor Technology Center','adjacent'), ('Bo Sun','Example Electronics','adjacent')]
    assert len(c['roles'])==1 and c['roles'][0]['name']=='Anna Chen'


def test_collective_author_and_technical_title_are_not_individuals():
    t = 'Field optics\nSpectral Imaging Team\nAbstract\nMethods\nAuthor contributions\nSpectral Imaging Team measured the signal.'
    c = credit.extract([Page(1, t)],metadata=[{'name':'Spectral Imaging Team'}],title='Field optics')
    assert not c['people'] and not c['roles']
    assert c['affiliations']==['Spectral Imaging Team']
    t = 'Methods: A High-Speed Multimode 3D Sensor\nBo Sun\nLight University\nAbstract'
    c = credit.extract([Page(1, t)],title='Methods: 光学测量')
    assert [p['name'] for p in c['people']]==['Bo Sun']


def test_only_visible_short_affiliations_and_no_contact_details():
    m = [{'name':'Anna Chen','affiliations':['LensCo']},{'name':'Bo Sun','affiliations':['AbsentCo']}]
    t = 'Optical detector\nAnna Chen\nLensCo\nBo Sun\nperson@example.test\nSpace University\nAbstract'
    c = credit.extract([Page(1,t)],m,title='Optical detector')
    assert [(p['affiliation'],p['link']) for p in c['people']]==[
        ('LensCo','metadata'), ('Space University','adjacent')]
    assert '@' not in str(c) and 'AbsentCo' not in str(c)


def test_lettered_affiliations_preserve_complete_catalogue_surnames():
    txt = ('Field optics\nAnna Chena,b, Bo Sunb, Eva Rosa\n'
           'aInstitute of Light\nbSpace University\nAbstract\nAuthor contributions\n'
           'A.C. designed the sensor. B.S. validated it.')
    authors = [{'name':'Chen, Anna'}, {'name':'Bo Sun'}, {'name':'Eva Rosa'}]
    c = credit.extract([Page(1,txt)],authors,title='Field optics')
    assert [(p['name'],p['link'],p['affiliation']) for p in c['people']]==[
        ('Anna Chen','marker','Institute of Light / Space University'),
        ('Bo Sun','marker','Space University'), ('Eva Rosa','byline','')]
    assert len(c['roles']) == 2


def test_numeric_superscripts_with_contact_star_and_split_conjunction():
    t = ('Optical method\nAnna Chen1*, Bo Sun2and Sam Green1\n'
         '1*Optics Institute\n2Dept. of Signals, Example Univ.\n'
         '†Work completed while at Other University.\nAbstract')
    c = credit.extract([Page(1,t)],title='Optical method')
    assert len(c['people'])==3
    assert all(p['link']=='marker' for p in c['people'])
    assert len(c['affiliations'])==2 and 'Other University' not in str(c)


def test_declared_affiliation_on_author_line_beats_a_later_citation():
    txt = ('Field optics\nANNA CHEN, Light Research Institute, China\n'
           'BO SUN, Space University, China\nAnna Chen and Bo Sun. 2026. Field optics.')
    authors = [{'name':'Chen, Anna','affiliations':['Light Research Institute, China']},
               {'name':'Sun, Bo','affiliations':['Space University, China']}]
    c = credit.extract([Page(1,txt)],authors,title='Field optics')
    assert len(c['people'])==2
    assert all('2026.' not in p['line'] and p['link']=='metadata' for p in c['people'])
    assert all('CHEN' not in o and 'SUN' not in o for o in c['affiliations'])


def test_metadata_must_not_verify_a_shorter_unrelated_institution():
    text='Optical data analysis\nAnna Chen\nSample city\nNew Coast University, Sample city\nAbstract'
    authors=[{'name':'Anna Chen','affiliations':['Coast University']}]
    assert not credit.extract([Page(1,text)],authors)['people'][0]['affiliation']
    authors[0]['affiliations']=['New Coast University']
    p=credit.extract([Page(1,text)],authors)['people'][0]
    assert p['link']=='metadata' and p['affiliation']=='New Coast University, Sample city'
