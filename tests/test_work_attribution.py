"""No benchmark topic, task ID, organization or filename is part of these rules."""
from copy import deepcopy

import pytest

from src import ic_topic_scope, ic_visits, judgment_alignment, paper_matching, paper_store
from src import work_attribution as wa
from src.web import ic_judgment as api


TITLE = 'Long-term field calibration of low-light cameras'
URL = 'https://public.example.org/optics/article'
PROFILE = 'https://campus.example.org/staff/lan'
UNIT = 'Seaview Optics Laboratory'


class Cards(dict):
    pass


def scene():
    catalog = {
        'p': dict(id='p', name='许兰', aliases=['Lan Xu'], collaborationScope='person',
                  affiliation='望海光学实验室', parentId='u', reviewedOn='2025-07-13',
                  identitySources=['site'], sources={'site': dict(title='教师主页', url=PROFILE)}),
        'u': dict(id='u', name='望海光学实验室', aliases=[UNIT], collaborationScope='team'),
    }
    doc = dict(id='new', url=URL, title=TITLE, edition='', pages={'1': '', '4': ''},
               bindings=[dict(keys=sorted(ic_topic_scope.source_keys(URL)), title=TITLE)],
               credit=dict(people=[dict(name='Lan Xu', page=1, link='marker',
                                        affiliation='Seaview Optics Lab., Northshore University, Tokyo')],
                           roles=[dict(name='Lan Xu', role='performed the measurements', page=4,
                                       quote='Lan Xu performed the measurements.')]))
    work = dict(grade='A', title=TITLE, reviewedOn='2025-07-13',
                sources=[dict(url=URL, grade='A')])
    person = dict(**work, subjectId='p', role='论文共同作者，具体分工待核')
    team = dict(**work, subjectId='u', role='Lan Xu 署名望海光学实验室')
    cards = Cards(u={'results': [deepcopy(team)]}, p={'results': [deepcopy(person)]})
    library = paper_store.Library([doc])
    return catalog, cards, library, doc


def test_role_chain_binds_to_one_edition_and_one_subject_only():
    catalog, cards, lib, doc = scene()
    index = cards.attributions = wa.WorkAttributions(catalog, cards, lib)
    proof = index.for_work('u', URL)
    role, = proof['roles']
    assert (role['teamId'], role['personId'], role['url']) == ('u', 'p', URL+'#page=4')
    assert role['execution'] and role['affiliationUrl'] == URL+'#page=1'
    assert proof['people'][0]['contact']['url'] == PROFILE
    assert index.authored_teams('p', URL) == {('u', URL)}
    assert index.stats()['teamExecutors'] == index.stats()['personWorks'] == 1
    assert index.for_work('p', URL)['roles'][0].get('teamId') is None
    assert not index.for_work('u', URL+'/other')
    assert not index.for_work('v', URL)
    assert paper_matching.named_roles(doc, {}, {'id': 'u'}, attribution=proof) == [role]
    assert not paper_matching.named_roles(doc, {}, {'id': 'v'}, attribution=proof)
    assert not paper_matching.named_roles(dict(doc, id='earlier'), {}, {'id': 'u'}, attribution=proof)
    assert not paper_matching.named_roles(doc, {}, {'id': 'u'}, attribution={})
    output = dict(document='new')
    wa.attach(cards, output, 'u', URL)
    output['attribution']['people'][0]['name'] = 'edited'
    assert proof['people'][0]['name'] == '许兰'
    other = dict(document='different')
    wa.attach(cards, other, 'u', URL)
    assert 'attribution' not in other


@pytest.mark.parametrize('mode', ['wrong-page', 'negated', 'invalid-url', 'project', 'duplicate-person'])
def test_doubtful_source_never_assigns_an_experiment(mode):
    catalog, cards, lib, doc = scene()
    row = doc['credit']['roles'][0]
    if mode == 'wrong-page':
        row['page'] = 7
    if mode == 'negated':
        row['quote'] = 'Lan Xu did not perform the measurements.'
    if mode == 'invalid-url':
        row.update(via='xml', url='javascript:bad')
    if mode == 'project':
        row.update(via='project', url='https://example.org/project')
    if mode == 'duplicate-person':
        doc['credit']['people'].append(deepcopy(doc['credit']['people'][0]))
    index = wa.WorkAttributions(catalog, cards, lib)
    assert not index.stats()['sourceRoles'] and not index.stats()['teamExecutors']


@pytest.mark.parametrize('role', ['funding acquisition', 'writing and editing', '监督实验',
                                  'Validation', '仅提供实验条件', 'proofreading',
                                  'designed the experiments', '负责实验设计', 'prepared testing scripts'])
def test_specific_measurement_needs_more_than_generic_credit(role):
    catalog, cards, lib, doc = scene()
    doc['credit']['roles'][0].update(role=role, quote='Lan Xu: '+role)
    proof = wa.WorkAttributions(catalog, cards, lib).for_work('u', URL)
    assert proof['roles'] and not wa.experimenters(proof)
    assert not paper_matching.named_roles(doc, {}, {'id': 'u'}, attribution=proof)


@pytest.mark.parametrize('mode', ['same-acronym', 'two-units', 'parent', 'all-authors', 'different-lab',
                                  'byline-group', 'just-profile', 'no-team-review'])
def test_affiliation_cannot_replace_precise_team_assignment(mode):
    catalog, cards, lib, doc = scene()
    p = doc['credit']['people'][0]
    if mode == 'same-acronym':
        catalog['u']['aliases'].append('SOL')
        p['affiliation'] = 'SOL'
    if mode == 'two-units':
        catalog['ambiguous'] = dict(catalog['u'], id='ambiguous')
    if mode == 'parent':
        catalog['u']['collaborationScope'] = 'parent'
    if mode == 'all-authors':
        p['link'] = 'adjacent'
    if mode == 'different-lab':
        p['affiliation'] = 'Another ' + UNIT
    if mode == 'byline-group':
        catalog['u']['paperGroup'] = True
    if mode == 'just-profile':
        cards['u']['results'][0]['role'] = '多个作者署名'
    if mode == 'no-team-review':
        cards['u']['results'][0].pop('reviewedOn')
    assert not wa.WorkAttributions(catalog, cards, lib).stats()['teamExecutors']


@pytest.mark.parametrize('mode', ['homonym', 'unreviewed', 'same-source', 'unlinked-address', 'withdrawn',
                                  'disputed', 'competing-profile', 'author-denial', 'valid'])
def test_optional_full_name_and_profile_path_does_not_create_an_extra_card(mode):
    catalog, cards, lib, doc = scene()
    cards['p']['results'] = []
    if mode == 'homonym':
        catalog['other'] = dict(catalog['p'], id='other')
    if mode == 'unreviewed':
        catalog['p'].pop('reviewedOn')
    if mode == 'same-source':
        catalog['p']['sources']['site']['url'] = URL + '#authors'
    if mode == 'unlinked-address':
        doc['credit']['people'][0]['link'] = 'byline'
    if mode in ('withdrawn', 'disputed'):
        lib.collection['conflict'] = dict(subject='p', url=URL+'#download',
                                          withdrawn=mode == 'withdrawn', ambiguous=mode == 'disputed')
    if mode == 'competing-profile':
        catalog['v'] = dict(name='望海材料学院', collaborationScope='unit')
        catalog['p']['affiliation'] = catalog['v']['name']
    if mode == 'author-denial':
        cards['p']['results'] = [dict(cards['u']['results'][0], subjectId='p', verifiedByline=False)]
    before = deepcopy(cards)
    index = wa.WorkAttributions(catalog, cards, lib)
    people = index.for_work('u', URL)['people']
    assert bool(people) == (mode == 'valid')
    if people:
        assert people[0]['via'] == 'byline'
    assert cards == before and not index.for_work('p', URL)


@pytest.mark.parametrize('mode', ['same', 'wrong-id', 'different-title', 'later-version', 'secondary-url'])
def test_missing_persistent_id_only_bridges_identical_urls_titles_and_versions(mode):
    catalog, cards, _, _ = scene()
    person, team = (cards[k]['results'][0] for k in ('p', 'u'))
    team['doi'] = '10.9876/photons.1'
    if mode == 'wrong-id':
        person['doi'] = '10.9876/photons.2'
    if mode == 'different-title':
        person['title'] = 'A different work'
    if mode == 'later-version':
        team['sources'][0]['url'] = 'https://arxiv.org/pdf/2501.12345v1'
        person['sources'][0]['url'] = 'https://arxiv.org/pdf/2501.12345v2'
        person['doi'] = team['doi']
    if mode == 'secondary-url':
        person['sources'].insert(0, dict(url=PROFILE, grade='A'))
    index = wa.WorkAttributions(catalog, cards, paper_store.Library())
    proof = index.for_work('u', team['sources'][0]['url'])
    assert bool(proof and proof['people']) == (mode == 'same')


def test_chinese_credit_uses_whole_name():
    assert wa._mentioned('许兰署名望海光学实验室', '许兰')
    assert wa._mentioned('张强、许兰负责设备测试', '许兰')
    assert not wa._mentioned('李许兰负责测试', '许兰')
    assert not wa._mentioned('许兰婷负责测试', '许兰')


def test_experimental_role_needs_the_right_measurement():
    bandwidth = dict(execution=True, role='performed bandwidth measurements')
    assert paper_matching.role_covers(bandwidth, paper_matching.Query('带宽 > 3 GB/s', ()))
    assert not paper_matching.role_covers(bandwidth, paper_matching.Query('时延 <= 9 ms', ()))
    assert not paper_matching.role_covers(bandwidth, paper_matching.Query('C2H 带宽 > 5 GB/s', ()))
    assert not paper_matching.role_covers(dict(bandwidth, execution=False), paper_matching.Query('带宽', ()))


def test_contact_scope_and_questions_do_not_promote_byline(monkeypatch):
    catalog, cards, lib, _ = scene()
    cards.attributions = wa.WorkAttributions(catalog, cards, lib)
    profiles = [dict(id='p', url=URL, attributed=True, domestic=True)]
    ref = dict(quote='calibrated sensor', evidence=dict(url=URL, title=TITLE, grade='A'))
    def align(tid, request, selected, evidence):
        if not selected:
            return {}
        return {('p', URL): {'k': dict(**ref, basisKind='record'), 'm': dict(**ref, basisKind='passage')}}
    monkeypatch.setattr(judgment_alignment, 'align', align)
    assert not wa.contact_candidates('t', {}, profiles, cards, {'p'})
    contacts = wa.contact_candidates('t', {}, profiles, cards, {'p', 'u'})
    assert list(contacts) == ['k']
    d = dict(id='k', label='偏移误差', offers=[], owners=[], question='可以复测吗？')
    wa.connect_decisions(cards, [d], contacts, ())
    assert d['contacts'][0]['limited'] and not d['offers']
    comparison = dict(task=dict(id='t'), decisions=[d])
    assert not ic_visits.task_questions(comparison, 'm')
    issue, = ic_visits.task_questions(comparison, 'k')['p']
    assert issue['workUrl'] == URL and '负责' in issue['text']
    d2 = dict(id='k', offers=[dict(id='u', workUrl=URL)])
    wa.connect_decisions(cards, [d2], contacts, ())
    assert 'contacts' not in d2 and d2['offers'][0]['attribution']['document'] == 'new'


@pytest.mark.parametrize('second, expected', [(URL, True), (URL + '/different', False)])
def test_same_team_other_paper_cannot_count_as_independent_peer(monkeypatch, second, expected):
    from src import paper_store as store, work_references
    report = {'rows': [dict(id='k', sources=[
        dict(kind='record', subjectId='u', workUrl=URL, url=URL+'#page=4')])]}
    decisions = [dict(id='k', offers=[dict(id='u', limited=False, workUrl=second)])]
    monkeypatch.setattr(api, 'task', lambda _: {})
    monkeypatch.setattr(api.judgment_evidence, 'inspect', lambda _: deepcopy(report))
    monkeypatch.setattr(api.store, 'compare', lambda *a: dict(decisions=decisions, owners=[]))
    monkeypatch.setattr(store, 'current', lambda: None)
    monkeypatch.setattr(work_references, 'collect_references', lambda *a: [])
    assert api.task_evidence('new')['rows'][0]['peerDirect'] is expected


def test_explicit_linked_paper_is_scoped_to_the_operation_and_kept_out_of_proof(monkeypatch):
    catalog, cards, lib, doc = scene()
    article = 'https://public.example.org/optics/calibration.pdf'
    paper = dict(doc, id='method', url=article, title='Camera calibration', coverage='full',
                 bindings=[dict(title='Camera calibration', keys=['doi:10.1234/novel'])])
    lib = paper_store.Library([paper])
    citation = dict(document='method', title=paper['title'], articleUrl=article, marker='RainScope',
                    source=URL, catalogue=URL+'/publications', doi='10.1234/novel', pages=[4])
    lib.collection['p'] = dict(subject='u', title=TITLE, grade='A', url=URL, projectPapers=[citation])
    request = dict(title='optical sensor', goal='field calibration', indicators={'k': 'calibration'})
    offer = dict(id='u', workUrl=URL, limited=True)
    monkeypatch.setattr(paper_matching, '_context', lambda *a: True)
    fact = dict(quote='The RainScope camera was calibrated in the field.', page=4)
    monkeypatch.setattr(paper_matching.Query, 'pick', lambda *a: (False, 5, fact))
    cards.attributions = wa.WorkAttributions(catalog, cards, lib)
    wa.connect_decisions(cards, [dict(id='k', offers=[offer])], {}, (), request)
    assert offer['limited'] and not offer['attribution']['roles']
    assert offer['attribution']['projectEvidence']['url'] == article + '#page=4'
    assert ('u', URL) not in cards.attributions.passages
    for key, value in [('doi', '10.1234/other'), ('document', 'bad-id'), ('marker', 'Another Camera'),
                       ('pages', [1]), ('articleUrl', URL), ('title', 'A previous work')]:
        lib.collection['p']['projectPapers'] = [{**citation, key: value}]
        index = wa.WorkAttributions(catalog, cards, lib)
        assert not index.supporting_paper(('u', URL), request, 'k')


def test_cached_and_multi_work_reports_are_enriched_locally_only(monkeypatch):
    from src import judgment_team_fit as fit
    catalog, cards, lib, _ = scene()
    cards.attributions = wa.WorkAttributions(catalog, cards, lib)
    monkeypatch.setattr(fit.store, 'evidence_index', lambda: (None, cards))
    current = dict(id='u', source=dict(url=URL))
    old = dict(id='u', source=dict(url=URL+'/different'), attribution={'stale': True})
    response = dict(groups={'priority': [dict(contributions=[current, old])], 'potential': [current]})
    original = deepcopy(response)
    result = fit.public_credits(response)
    a, b = result['groups']['priority'][0]['contributions']
    assert 'attribution' in a and 'attribution' not in b
    assert result['groups']['potential'][0]['attribution']['document'] == 'new'
    assert original == response
