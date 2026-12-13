"""Check identity gates, idempotence and stale reports without network access."""
import json
import pytest

from src import ic_judgment as judgment, judgment_verification as verify


@pytest.fixture
def registries(monkeypatch):
    doi = '10.1234/demo'
    oid = '0000-0001-0002-1111'
    unit = 'School of Computing, Example University, Nanjing, China'
    source = {'url': 'https://doi.org/' + doi, 'title': 'A test paper', 'online': True}
    oa = {'title': source['title'], 'doi': source['url'], 'authorships': [{
        'author': {'display_name': 'Lin Example', 'orcid': 'https://orcid.org/' + oid},
        'countries': ['CN'], 'raw_affiliation_strings': [unit], 'author_position': 'first'}]}
    cr = {'message': {'title': [source['title']], 'DOI': doi, 'published': {'date-parts': [[2025, 2]]},
                      'author': [{'given': 'Lin', 'family': 'Example', 'affiliation': [{'name': unit}]}]}}
    record = {'orcid-identifier': {'path': oid},
              'person': {'name': {'given-names': {'value': 'Lin'}, 'family-name': {'value': 'Example'}}},
              'activities-summary': {
                  'works': {'group': [{'external-ids': {'external-id': [
                      {'external-id-type': 'doi', 'external-id-value': doi}]}}]},
                  'educations': {'affiliation-group': [{'summaries': [
                      {'education-summary': {'organization': {'name': 'Example University'}}}]}]}}}
    def get(url):
        return oa if 'openalex.org' in url else cr if 'crossref.org' in url else record
    monkeypatch.setattr(verify, '_get', get)
    return source, oa, cr, record


@pytest.mark.parametrize('missing', ['unit', 'doi', 'orcid', 'school', 'title'])
def test_withhold_conflicting_or_incomplete_entries(registries, missing):
    source, oa, cr, record = registries
    if missing == 'unit':
        oa['authorships'][0]['raw_affiliation_strings'] = ['Example University, China']
        cr['message']['author'][0]['affiliation'][0]['name'] = 'Example University, China'
    elif missing == 'doi':
        record['activities-summary']['works']['group'] = []
    elif missing == 'orcid':
        record['orcid-identifier']['path'] = 'another'
    elif missing == 'school':
        cr['message']['author'][0]['affiliation'][0]['name'] = 'Other College'
    else:
        cr['message']['title'] = ['Different work']
    report = verify.collect([source])[1][0]
    assert report.get('pending') or report['people'][0]['pending']


def test_recheck_is_idempotent_and_never_merges_names_alone(registries, tmp_path):
    source, oa, cr, record = registries
    with judgment.connect(tmp_path / 'test.sqlite') as db:
        def apply():
            review = {'matches': [{'source': source, 'subjects': []}]}
            verify.apply(db, review, verify.collect([source, source]), 'rtl', '2026-12-13')
            paper, = review['verification']['papers']
            return paper
        first = apply()
        assert first['updates'][0]['status'] == '新增'
        identity = first['updates'][0]['id']
        assert apply()['updates'][0]['status'] == '已有记录'
        assert len(json.loads(db.execute('SELECT payload FROM subjects WHERE id=?', (identity,)).fetchone()[0])['results']) == 1
        record['orcid-identifier']['path'] = '0000-0001-0002-2222'
        oa['authorships'][0]['author']['orcid'] = record['orcid-identifier']['path']
        assert '冲突' in apply()['people'][0]['pending']


def test_stale_review_cannot_write_cards(tmp_path):
    path = tmp_path / 'test.sqlite'
    task = judgment.create_task({'title': 'demo', 'goal': 'demo', 'criteria': ['a','b','c'],
                                 'topic': 'rtl', 'owners': []}, path)
    signature = judgment._review_input(task, judgment.task_config(task['id'], path))[3]
    judgment.save_task_review(task, signature, {'matches': []}, path)
    with pytest.raises(ValueError, match='更新'):
        judgment.save_task_review(task, signature, {}, path, verification=({}, []), expected='stale')
    assert judgment.task_review(task, path)['matches'] == []
