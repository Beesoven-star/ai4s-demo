"""The review queue is a byline check, independent of visit recommendations."""
from contextlib import closing
import sqlite3

import pytest

from scripts import audit_subject_leads as audit
from scripts import fetch_subject_lead_metadata as metadata
from src import research_subjects as store
from src.web import research_subjects as web


def publication(i):
    return {'id': f'W{i}', 'doi': f'https://doi.org/10.1109/jssc.2026.{i}', 'date': f'2026-01-{i:02}',
            'title': f'Example circuit {i}', 'venue': 'JSSC', 'affiliations': ['Example University']}


def result(i, *, issue='', sid=None, bad=False):
    detail = {'id': f'W{i}', 'name': 'Test Author', 'affiliations': ['Example University'],
              'issue': '署名单位不一致' if bad else '', 'risk': ''}
    return {'subject': sid, 'detail': [detail], 'note': issue or '核对完成', 'issue': issue, 'candidates': []}


@pytest.fixture
def local(monkeypatch, tmp_path):
    path = tmp_path / 'subjects.sqlite'
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(path))
    store.import_leads([('A1', 'person', 'Test Author', ['Test A'], publication(1)),
                        ('I2', 'institution', 'Test Institution', [], publication(2)),
                        ('A3', 'person', 'Other Author', [], publication(3))])
    return path


def test_upgrade_is_additive(tmp_path):
    file = tmp_path / 'previous.sqlite'
    with closing(sqlite3.connect(file)) as db, db:
        db.executescript(store.SCHEMA + store.CONFLICT_SCHEMA + ';PRAGMA user_version=2;')
        db.execute("INSERT INTO subject_leads VALUES('A1','person','Example Author')")
        db.execute("INSERT INTO subjects VALUES('original',NULL,'{}')")
    assert store.browse_leads('', '', 1, path=file)['issues'] == {'未核对': 1}
    with store.connect(file) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] >= 3
        assert db.execute("SELECT payload FROM subjects WHERE id='original'").fetchone()[0] == '{}'


def test_status_search_and_repeat_do_not_duplicate(local):
    original = store.catalog()
    sid = original[0]['id']
    results = {'A1': result(1), 'I2': result(2, sid=sid), 'A3': result(3, issue='署名冲突')}
    with store.connect() as db, db:
        audit.save(db, '2026-01-15', results, {})
        changes = db.total_changes
        audit.save(db, '2026-01-15', results, {})
        assert changes == db.total_changes
    page = store.browse_leads('', '', 8)
    assert page['counts'] == {'pending': 1, 'linked': 1, 'verified': 1, 'all': 3}
    assert page['page'] == 1 and page['items'][0]['id'] == 'A3'
    assert store.browse_leads('', 'person', 1, issue='署名冲突')['total'] == 1
    assert store.browse_leads('', 'institution', 1, status='linked')['items'][0]['subjectId'] == sid
    assert store.search_leads('Author, Test')[0]['status'] == 'verified'
    assert store.search_leads('a1')[0]['name'] == 'Test Author'
    assert not store.search_leads('Test Institution')
    assert store.search_leads('')[0]['id'] == 'A3'
    assert store.browse_leads('Test A', '', 1, status='all')['total'] == 1
    assert web.catalog(basic=True)[0]['leadReview']['name'] == 'Test Institution'
    assert store.catalog() == original
    with pytest.raises(store.SubjectLeadConflict):
        store.confirm('A3', publication(3), 'Other Author', '')
    with pytest.raises(store.SubjectLeadConflict):
        store.confirm('I2', publication(2), 'Test Institution', '')
    card = store.confirm('A1', publication(1), 'Test Author', '')
    assert card['externalId'] == 'A1'
    assert not store.search_leads('Test Author')
    assert store.browse_leads('', '', 1, status='all')['total'] == 2


def test_unchanged_import_stays_reviewed_and_new_paper_reopens_only_that_author(local):
    with store.connect() as db, db:
        audit.save(db, '2026-01-15', {'A1': result(1), 'A3': result(3)}, {})
    record = ('A1', 'person', 'Test Author', [], publication(1))
    store.import_leads([record])
    assert store.browse_leads('', '', 1, status='verified')['total'] == 2
    store.import_leads([(*record[:4], publication(4))])
    assert store.browse_leads('', '', 1, status='verified')['total'] == 1
    assert store.search_leads('Test Author')[0]['issue'] == '未核对'
    store.import_leads([('A3', 'person', 'Other Author', [], dict(publication(3), title='Corrected title'))])
    assert store.browse_leads('', '', 1)['issues'] == {'未核对': 3}


def test_disputed_paper_is_visible_and_cannot_confirm(local):
    store.import_leads([('A1', 'person', 'Test Author', [], publication(i)) for i in range(4, 12)])
    checked = result(1, issue='单位待核', bad=True)
    checked['detail'].extend(result(i)['detail'][0] for i in range(4, 12))
    with store.connect() as db, db:
        audit.save(db, '2026-01-15', {'A1': checked}, {})
    row = store.search_leads('Test Author')[0]
    assert row['review']['checked'] == 9 and row['review']['matched'] == 8
    assert len(row['evidence']) == 6 and row['evidence'][0]['id'] == 'W1'
    with pytest.raises(store.SubjectLeadConflict):
        store.confirm('A1', publication(1), 'Test Author', '')


def test_cannot_use_a_coauthors_affiliation_or_another_doi():
    work = publication(8)
    org = {'active': True, 'name': 'Example University', 'aliases': {'exampleuniversity'},
           'ror': 'https://ror.org/04abcdefgh'}
    orgs = {'I1': org}
    def entry(i, name):
        return {'raw_author_name': name, 'author': {'id': f'https://openalex.org/A{i}', 'display_name': name},
                'institutions': [{'id': 'https://openalex.org/I1', 'ror': org['ror'], 'country_code': 'CN'}],
                'affiliations': [{'institution_ids': ['https://openalex.org/I1'],
                                  'raw_affiliation_string': 'Example University'}]}
    oa = {'id': 'https://openalex.org/W8', 'display_name': work['title'], 'doi': work['doi'],
          'primary_location': {'source': {'id': audit.VENUES['JSSC']}},
          'authorships': [entry(1, 'First Author'), entry(2, 'Second Author')]}
    cr = {'DOI': audit.doi(work['doi']), 'title': [work['title']], 'container-title': [audit.JOURNALS['JSSC']],
          'author': [{'name': 'First Author', 'affiliation': [{'name': 'Another University'}]},
                     {'name': 'Second Author', 'affiliation': [{'name': 'Example University'}]}]}
    def check(i):
        idx = audit.compare_work(work, oa, cr, orgs)
        lead = {'id': 'A' + str(i), 'name': oa['authorships'][i-1]['raw_author_name'], 'kind': 'person'}
        return audit.check_pair(lead, work, idx, orgs, {'exampleuniversity': 'I1'})
    assert '单位' in check(1)['issue']
    assert not check(2)['issue']
    cr['DOI'] = '10.1109/jssc.2026.89'
    assert 'DOI' in check(2)['issue']
    assert not audit.literal_affiliation(org, 'Example University (Guangzhou), China')


def test_shared_name_and_doi_are_insufficient_without_author_evidence():
    work = publication(5)
    card = {'name': 'Test Author', 'aliases': [], 'kind': 'person', 'sources': {'doi': {'url': work['doi']}}}
    row = {**result(5), 'name': 'Test Author', 'namesake': False}
    assert not audit.same_author(card, row, {'works': [work]})
    row['detail'][0].update(orcidMatch=True, orcid='0000-0002-1825-0097')
    assert audit.same_author(card, row, {'works': [work]})
    assert not audit.same_author(card, row, {'works': [publication(6)]})
    assert not audit.same_author(card, dict(row, namesake=True), {'works': [work]})
    assert not audit.orcid('0000-0002-1825-0098')
    assert audit.orcid('https://orcid.org/0000-0002-1825-0097') == '0000-0002-1825-0097'


@pytest.mark.parametrize('same_unit,listed,shared', [(True, True, True), (True, False, False), (False, True, False)])
def test_repeated_author_ids_require_every_doi_name_and_a_shared_unit(local, same_unit, listed, shared):
    oid = '0000-0002-1825-0097'
    results, records = {}, {}
    for n in (1, 3):
        rec = result(n, issue='疑似重复')
        rec.update(name='Test Author', kind='person', related=['A' + str(4-n)])
        rec['detail'][0].update(orcid=oid, orcidMatch=True, listed=listed or n == 1,
                                units=['I1' if same_unit else 'I' + str(n)])
        results['A' + str(n)] = rec
        records['A' + str(n)] = {'works': [publication(n)], 'conflict': None}
    checks = {'personal-details': {oid: {'status': 'ok', 'names': ['Author Test']}}}
    audit.resolve_bylines(results, records, {}, checks)
    assert all((row['issue'] == '') == shared for row in results.values())
    if shared:
        assert all(r['locked'] and not r['subject'] for r in results.values())
        with store.connect() as db, db:
            audit.save(db, '2026-01-15', results, {})
        assert store.search_leads('A1')[0]['review']['related'] == ['A3']
        with pytest.raises(store.SubjectLeadConflict):
            store.confirm('A1', publication(1), 'Test Author', '')


@pytest.mark.parametrize('other_works,clear', [([], True), (['W1'], False), (None, False)])
def test_multiple_identifiers_are_not_cleared_on_missing_or_contradictory_evidence(other_works, clear):
    oid = '0000-0002-1825-0097'
    rec = result(1, issue='作者编号冲突')
    rec.update(name='Test Author', kind='person')
    rec['detail'][0].update(orcid=oid, orcidMatch=True, listed=True, units=['I1'],
                            risk='同一作者档案关联多个 ORCID', observed=[oid, 'other'])
    checks = {'personal-details': {oid: {'status': 'ok', 'names': ['Test Author']}},
              'works': {'other': {'status': 'ok', 'works': other_works}} if other_works is not None else {}}
    audit.resolve_bylines({'A1': rec}, {'A1': {'works': [publication(1)], 'conflict': None}}, {}, checks)
    assert (rec['issue'] == '') == clear
    assert bool(rec.get('locked')) == clear
    assert bool(rec['detail'][0]['risk']) != clear


def test_public_profile_limits_work_ids_to_the_same_doi(monkeypatch):
    oid = '0000-0002-1825-0097'
    local = {'10.1109/jssc.2026.1': 'W1', '10.1109/jssc.2026.2': 'W2'}
    raw = {'group': [{'external-ids': {'external-id': [
        {'external-id-type': 'doi', 'external-id-value': 'https://doi.org/10.1109/JSSC.2026.1'},
        {'external-id-type': 'doi', 'external-id-relationship': 'part-of', 'external-id-value': '10.1109/jssc.2026.2'},
        {'external-id-type': 'doi', 'external-id-value': '10.1109/jssc.2026.3'}]}}]}
    monkeypatch.setattr(metadata, 'request', lambda url: raw)
    assert metadata.public_profile(oid, local)[oid]['works'] == ['W1']
    with pytest.raises(ValueError):
        metadata.public_profile('not-an-orcid', local)


def test_offline_snapshot_requires_complete_identifiers_and_does_not_fetch(tmp_path):
    def reject(ids):
        pytest.fail('A cached lookup must not contact the network')
    with pytest.raises(RuntimeError):
        metadata.fill(tmp_path, 'orcid', ['one'], reject, True)
    assert not list(tmp_path.iterdir())
    metadata.fill(tmp_path, 'orcid', ['one'], lambda keys: {'one': {'works': []}}, False)
    assert metadata.fill(tmp_path, 'orcid', ['one'], reject, True) == {'one': {'works': []}}
    assert metadata.fill(tmp_path, 'orcid', ['one'], reject, False) == {'one': {'works': []}}
