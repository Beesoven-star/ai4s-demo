from copy import deepcopy
import json

import pytest

from scripts.collect_ic_project_funding import references, save
from src import research_subjects as store, subject_enrichment as enrichment, subject_projects as grants
from src import team_retrieval


def award(**changes):
    row = {'grantId': '62112345', 'program': 'nsfc', 'title': '处理器芯片的逻辑验证',
           'pi': '张甲', 'org': '示例大学', 'sponsor': '国家自然科学基金',
           'basis': '正式立项清单', 'source': 'https://example.gov.cn/notice.pdf#page=4',
           'period': '2021 年批准', 'authority': 'official', 'scope': '集成电路验证',
           'decision': 'awarded', 'evidence': '62112345 处理器芯片的逻辑验证 张甲 示例大学'}
    row.update(changes)
    return row


def directory():
    return {
        'u': {'id': 'u', 'name': '示例大学', 'kind': 'institution', 'aliases': ['示大']},
        'lab': {'id': 'lab', 'name': '硬件实验室', 'kind': 'team', 'parentId': 'u'},
        'a': {'id': 'a', 'name': '张甲', 'kind': 'person', 'parentId': 'lab'},
        'b': {'id': 'b', 'name': '张甲', 'kind': 'person', 'affiliation': '另一大学'},
        'c': {'id': 'c', 'name': '张甲', 'kind': 'person', 'affiliation': '示例大学（深圳）芯片学院'},
        'd': {'id': 'd', 'name': '张乙', 'kind': 'person', 'parentId': 'lab'},
    }


def db_path(tmp_path):
    path = tmp_path / 'isolated.sqlite'
    with store.connect(path) as db, db:
        db.execute('DELETE FROM subjects')
        db.executemany('INSERT INTO subjects(id,payload) VALUES(?,?)',
                       [(k, store.encode(v)) for k, v in directory().items()])
    return path


def test_assignment_is_not_inherited_from_pi_university_or_coauthor():
    catalog = directory()
    hits, issues = grants.match([award(), award()], catalog)
    assert set(hits) == {'u', 'a'}
    assert len(hits['a']) == 1 and hits['a'][0][0] == '项目负责人'
    assert hits['u'][0][0] == '承担'
    assert 'b' in issues and 'c' in issues
    catalog['b']['affiliation'] = '示例大学计算机学院'
    hits, issues = grants.match([award()], catalog)
    assert set(hits) == {'u'}
    assert '同名' in issues['a'][0][1]


@pytest.mark.parametrize('missing', [
    {'decision': 'proposed'}, {'title': '器官芯片'}, {'grantId': 'no-number'},
    {'evidence': '论文仅鸣谢基金62112345'}, {'basis': '拟立项公示'},
    {'source': 'http://example.gov.cn/grants'}, {'authority': 'corroborated'},
    {'authority': 'official', 'source': 'https://example.gov.cn.other.example/grants'},
    {'authority': 'corroborated', 'other': ['https://example.gov.cn/second']},
    {'program': 'nkrd'}, {'authority': 'paper'}, {'scope': ''},
])
def test_rejects_unverified(missing):
    with pytest.raises(ValueError):
        grants.validate(award(**missing))


def test_distinct_sides_share_one_award(tmp_path):
    path = db_path(tmp_path)
    one = award(grantId='N_ABC123/24', program='joint', side='内地',
                evidence='N_ABC123/24 处理器芯片的逻辑验证 张甲 示例大学 张乙 另一个大学')
    two = {**one, 'org': '另一个大学', 'pi': '张乙', 'side': '香港'}
    grants.validate_list([one, two])
    with pytest.raises(ValueError):
        grants.validate_list([one, {**two, 'side': '内地'}])
    with store.connect(path) as db, db:
        db.execute('INSERT INTO subjects(id,payload) VALUES(?,?)',
                   ('h', store.encode({'id': 'h', 'name': '另一个大学', 'kind': 'institution'})))
    result = grants.campaign([one, two], [], 'joint', path=path)
    assert result['tallies']['awards'] == 1
    assert result['tallies']['added'] == 3
    with store.connect(path) as db:
        assert db.execute('SELECT count(*) FROM research_project_attributions').fetchone()[0] == 2


def test_snapshot_priority_idempotency_and_separation(tmp_path):
    path = db_path(tmp_path)
    mentions = [{'doi': '10.1234/x', 'title': 'RTL', 'program': 'nsfc', 'grantId': '62112345',
                 'subjects': ['b', 'd']}]
    order = [(2, 'u'), (0, 'd'), (0, 'a')]
    start = grants.campaign([award()], order, 'priority', path=path, mentions=mentions, last_phase=0)
    assert [r['id'] for r in start['cards']] == ['d', 'a']
    full = grants.campaign([award()], order, 'priority', path=path, mentions=mentions)
    assert full['tallies']['added'] == 1 and full['tallies']['unchanged'] == 1
    before = store.catalog(path)
    again = grants.campaign([award()], order, 'priority', path=path, mentions=mentions)
    assert store.catalog(path) == before
    assert again['tallies'].get('changed', 0) == 0
    with store.connect(path) as db:
        for table, total in [('mentions', 1), ('checks', 6), ('awards', 1), ('links', 2)]:
            assert db.execute('SELECT count(*) FROM research_project_' + table).fetchone()[0] == total
        raw = json.loads(db.execute("SELECT payload FROM subjects WHERE id='a'").fetchone()[0])
        assert 'collaborationScope' not in raw
    cards = {c['id']: c for c in before}
    assert 'publicProfile' not in cards['d'] and 'publicProfile' not in cards['lab']
    docs = team_retrieval.corpus([], [], cards, {})
    assert {d.project['id'] for d in docs} == {'a', 'u'}
    assert {d.project['grantId'] for d in docs} == {'62112345'}
    profile = deepcopy(cards['a']['publicProfile'])
    old = deepcopy(profile)
    assert enrichment._merge(profile, 'projects', [dict(title=award()['title'], role='主持',
                              source='https://example.edu.cn', period='2021–2024')], '2026-10-15') == 0
    assert profile == old


def test_old_paper_lock_is_not_released(tmp_path):
    path = db_path(tmp_path)
    with store.connect(path) as db, db:
        db.execute("INSERT INTO subject_leads VALUES ('unit','institution','Example')")
        db.execute('INSERT INTO subject_lead_reviews VALUES (?,?,?,?,?,?)',
                   ('unit', '2025-01-01', 'u', '单位待核', '旧论文', '{"locked":true,"works":[{}]}'))
    before = grants.campaign([award()], [], 'x', path=path)
    assert before['tallies']['added'] == 1
    check = dict(name='示例大学', alias='示大', source='https://example.edu.cn/charter')
    after = grants.campaign([award(hostVerification=check)], [], 'y', path=path)
    assert after['tallies']['added'] == 1
    with store.connect(path) as db:
        assert json.loads(db.execute('SELECT details FROM subject_lead_reviews').fetchone()[0])['locked']


def test_crossref_no_assignment_and_number_filter(tmp_path):
    import hashlib
    doi = '10.1234/test.1'
    plan = {'queue': [{'doi': doi, 'ids': ['a', 'u'], 'phase': 0}]}
    save(tmp_path / 'crossref' / (hashlib.sha256(doi.encode()).hexdigest() + '.json'),
         {'status': 200, 'doi': doi, 'title': 'Evidence',
          'funders': [{'name': 'NSFC', 'numbers': ['62112345', '62112345'], 'doi': ''},
                      {'name': 'Other', 'numbers': ['61512345'], 'doi': ''},
                      {'name': 'National Key R&D Program of China',
                       'numbers': ['X', '2020YFA0101400'], 'doi': ''}]})
    result = references(tmp_path, plan)
    assert result['stats']['distinctNumbers'] == 2
    assert not any('pi' in x or 'role' in x for x in result['mentions'])


def test_cross_language_bridge_requires_the_same_public_identifier_and_school():
    row = award(identityProof={'authorId': 'A569', 'byline': 'Jia Zhang', 'principal': '张甲',
                               'host': '示例大学', 'source': 'https://example.edu.cn/awards',
                               'basis': '同一项目和中英文署名'})
    catalog = directory()
    catalog['a'].update(externalId='A569', name='Jia Zhang')
    assert 'a' in grants.match([row], catalog)[0]
    catalog['a']['externalId'] = 'A567'
    assert 'a' not in grants.match([row], catalog)[0]
    catalog['a'].update(externalId='A569', parentId='b')
    assert 'a' not in grants.match([row], catalog)[0]
    with pytest.raises(ValueError):
        grants.validate({**row, 'identityProof': {**row['identityProof'], 'principal': '李甲'}})


def test_institution_without_pi_and_unconfirmed_roles(tmp_path):
    org = award(pi='', hostOnly=True, evidence='示例大学 62112345 处理器芯片的逻辑验证')
    assert set(grants.match([org], directory())[0]) == {'u'}
    with pytest.raises(ValueError):
        grants.validate({**org, 'pi': '张甲'})
    with pytest.raises(ValueError):
        grants.validate({**org, 'hostOnly': False})


def test_no_misassignment_across_two_universities(tmp_path):
    path = db_path(tmp_path)
    with store.connect(path) as db, db:
        db.execute("UPDATE subjects SET payload=? WHERE id='a'",
                   (store.encode(dict(directory()['a'], externalId='A900', affiliation='示例大学')),))
    proof = {'authorId': 'A900', 'currentUnit': '示例大学', 'byline': '张甲', 'principal': '张甲',
             'host': '', 'differentHost': True, 'source': 'https://current.edu.cn/pi',
             'basis': '两校同名同项目和时间，姓名及外部标识核实',
             'statements': [{'unit': unit, 'source': 'https://' + web + '.edu.cn/pi',
                             'quote': '张甲 处理器芯片的逻辑验证 主持 2021-2023'}
                            for unit, web in [('此前大学', 'prior'), ('示例大学', 'current')]]}
    row = award(grantId='', org='', personOnly=True, authority='host', period='2021-2023',
                evidence='张甲 处理器芯片的逻辑验证 主持', source='https://current.edu.cn/pi',
                other=['https://prior.edu.cn/pi'], identityProof=proof)
    result = grants.campaign([row], [], 'checked', path=path)
    assert [x['id'] for x in result['cards'] if x['links']] == ['a']
    with store.connect(path) as db:
        assert db.execute('SELECT grant_id FROM research_project_awards').fetchone()[0] is None
    with pytest.raises(ValueError):
        grants.validate(dict(row, period='2021-2024'))
    with pytest.raises(ValueError):
        grants.validate(dict(row, other=[]))


def test_project_is_scored_once_for_two_sides_and_distinct_awards_stay_distinct(monkeypatch):
    doc = team_retrieval.Document
    entries = [doc('同一项目', 'https://a.example', project={'id': sid, 'awardKey': key})
               for sid, key in [('a', 'nsfc:62112345'), ('u', 'nsfc:62112345'), ('b', 'nsfc:62112346')]]
    monkeypatch.setattr(team_retrieval, '_scores', lambda docs, query: list(range(len(docs))))
    all_scores, unique, votes = team_retrieval._score_once(entries, {})
    assert all_scores == [0, 0, 1] and votes == [0, 1] and len(unique) == 2


def test_project_needs_platform_and_method_not_one_of_the_two(monkeypatch):
    monkeypatch.setenv('DNEWS_TEAM_LOCAL_MODELS', '0')
    request = {'title': 'RISC-V RTL 功能验证', 'goal': '核对波形', 'indicators': {'a': '报告'}}
    entries = [team_retrieval.Document(title, 'https://sample.example/article',
                                      project={'role': '项目负责人', 'awardKey': 'id' + str(i)})
               for i, title in enumerate(['RISC-V 处理器验证', 'RISC-V 低功耗', '封装验证'])]
    scores = team_retrieval._scores(entries, request)
    assert [s['projectTitleMatch'] for s in scores] == [True, False, False]
    assert team_retrieval._eligible_project(entries[0], scores[0])
    entries[0].project['role'] = '主页列出，分工未说明'
    assert not team_retrieval._eligible_project(entries[0], scores[0])


def test_v1_registry_retains_old_identifiers(tmp_path):
    path = db_path(tmp_path)
    with store.connect(path) as db, db:
        db.execute('''CREATE TABLE research_project_awards(
                      award_key TEXT PRIMARY KEY, program TEXT NOT NULL, grant_id TEXT NOT NULL,
                      title TEXT NOT NULL, checked_on TEXT NOT NULL, UNIQUE(program,grant_id))''')
        db.execute("INSERT INTO research_project_awards VALUES ('nsfc:62199999','nsfc','62199999','存储器','2025-01-05')")
    grants.campaign([award()], [], 'migrate', path=path)
    with store.connect(path) as db:
        assert {row['grant_id'] for row in db.execute('SELECT * FROM research_project_awards')} == {
            '62199999', '62112345'}



def test_archived_project_needs_pi_and_corroborated_university_details():
    row = award(program='rgc', grantId='', title='Processor Verification', pi='Li Ming',
                org='香港中文大学', byline='MING, Li', period='2023.01–2025.12', sponsor='RGC',
                evidence='香港中文大学 Li Ming MING, Li (PI) 2023.01–2025.12 RGC Processor Verification',
                source='https://research.cuhk.edu.hk/en/projects/processor-verification/',
                other=['https://research.cuhk.edu.hk/en/persons/li-ming/'],
                authority='host', campusRecord='project')
    assert grants.validate(row).startswith('named:')
    for bad in [dict(row, other=[]), dict(row, byline='Li, Ming'),
                dict(row, evidence=row['evidence'].replace('(PI)', '(CoPI)')),
                dict(row, period='2026.01–2028.12'), dict(row, org='示例大学'),
                dict(row, source='https://research.cuhk.edu.hk/en/publications/paper/')]:
        with pytest.raises(ValueError):
            grants.validate(bad)


def test_specific_faculty_award_not_promoted_to_parent(tmp_path):
    proof = {'authorId': 'A901', 'byline': 'Jia Zhang', 'principal': '张甲',
             'host': '示例大学信息学院', 'parentInstitution': '示例大学',
             'source': 'https://s.example.edu.cn/pi', 'basis': '校方中英文姓名和院系'}
    row = award(grantId='', authority='host', org='示例大学信息学院', campusRecord='approval',
                period='2024.01–2026.12', identityProof=proof,
                evidence='张甲 项目负责人 示例大学信息学院 获批 国家自然科学基金 处理器芯片的逻辑验证 2024.01–2026.12',
                source='https://s.example.edu.cn/notice', other=['https://o.example.edu.cn/bulletin'])
    catalog = directory()
    catalog['a'].update(name='Jia Zhang', externalId='A901')
    catalog['dep'] = {'id': 'dep', 'name': row['org'], 'kind': 'institution', 'parentId': 'u'}
    hits, _ = grants.match([row], catalog)
    assert set(hits) == {'a', 'dep'}
    catalog['a']['externalId'] = 'A800'
    assert set(grants.match([row], catalog)[0]) == {'dep'}
    with pytest.raises(ValueError):
        grants.validate(dict(row, other=['https://school.other.edu.cn/check']))
    with pytest.raises(ValueError):
        grants.validate(dict(row, identityProof=dict(proof, parentInstitution='另一大学')))
