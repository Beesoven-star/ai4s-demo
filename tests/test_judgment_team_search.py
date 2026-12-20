"""Offline contract tests for task-driven literature and evidence discovery."""
from datetime import date
from contextlib import closing
import json
import sqlite3
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from src import discovery, ic_judgment as store, judgment_publications as publications
from src import judgment_team_fit as fit, judgment_team_search as search, judgment_team_terms as terms
from src import research_subjects as subjects


TODAY = date(2026, 12, 18)


def publication(index=1):
    title = 'RTL simulation with host logging and trace replay ' + str(index)
    abstract = ('A hardware tracing testbench detects the first difference in RTL simulation. '
                'A host captures logging transactions in a cycle accurate simulator.')
    doi = '10.1234/test-' + str(index)
    work = {'id': 'https://openalex.org/W7' + str(index), 'title': title, 'doi': 'https://doi.org/' + doi,
            'publication_date': '2025-05-10', 'is_retracted': False, 'authorships': [],
            'abstract_inverted_index': {}}
    for pos, word in enumerate(abstract.split()):
        work['abstract_inverted_index'].setdefault(word, []).append(pos)
    publisher = {'DOI': doi, 'title': [title], 'published': {'date-parts': [[2025, 5, 10]]},
                 'type': 'proceedings-article', 'container-title': ['Test proceedings'], 'author': []}
    for i, given in enumerate(['Ling', 'Lin']):
        name = given + ' Zhao'
        work['authorships'].append({
            'raw_author_name': name, 'author': {'id': 'https://openalex.org/A98' + str(i), 'display_name': name},
            'countries': ['CN'], 'author_position': 'first' if not i else 'last',
            'raw_affiliation_strings': ['School of A & B, Sample University, Beijing, China'],
            'institutions': [{'id': 'https://openalex.org/I32', 'display_name': 'Sample University',
                              'country_code': 'CN'}]})
        publisher['author'].append({'given': given, 'family': 'Zhao', 'sequence': 'first' if not i else 'additional',
                                    'affiliation': [{'name': 'School of A &#x0026; B, Sample University',
                                                     'place': ['Beijing, China']}]})
    return work, publisher


def test_verified_coauthors_are_not_identity_verified_people():
    work, publisher = publication()
    work['authorships'][0]['author']['observed_orcids'] = ['one', 'two']
    result, reason = publications.verify(work, publisher, TODAY)
    assert not reason and len(result['group']) == 2
    assert not result['group'][0]['external']
    assert result['group'][1]['external'] == 'A981'
    assert result['complete'] and 'host' in result['abstract']
    assert search._hops([result], [])[0] == ('作者追溯', 'authorships.author.id:A981')


@pytest.mark.parametrize('conflict', ['doi', 'date', 'unit', 'duplicate', 'retracted', 'foreign', 'orcid',
                                       'preprint', 'first', 'unpublished', 'org', 'abstract'])
def test_conflicting_evidence_does_not_pass(conflict):
    work, cross = publication()
    if conflict == 'doi':
        cross['DOI'] = '10.1234/different'
    elif conflict == 'date':
        work['publication_date'] = '2024-05-01'
    elif conflict == 'unit':
        cross['author'][1]['affiliation'][0]['name'] = 'Another School, Sample University'
    elif conflict == 'duplicate':
        cross['author'].append(cross['author'][1])
    elif conflict == 'retracted':
        work['is_retracted'] = True
    elif conflict == 'foreign':
        work['authorships'][0]['countries'] = ['CN', 'US']
    elif conflict == 'orcid':
        work['authorships'][1]['author']['orcid'] = 'https://orcid.org/one'
        cross['author'][1]['ORCID'] = 'https://orcid.org/two'
    elif conflict == 'preprint':
        cross['type'] = 'posted-content'
    elif conflict == 'first':
        cross['author'].reverse()
    elif conflict == 'unpublished':
        cross['published'] = {'date-parts': [[2034]]}
    elif conflict == 'org':
        work['authorships'][1]['institutions'][0]['id'] = 'https://openalex.org/I34'
    elif conflict == 'abstract':
        work['abstract_inverted_index'] = {}
    result, reason = publications.verify(work, cross, TODAY)
    assert result is None and reason


@pytest.fixture
def task_data(tmp_path, monkeypatch):
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(tmp_path / 'people.sqlite'))
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(tmp_path / 'papers.sqlite'))
    monkeypatch.setenv('DNEWS_TEAM_ONLINE', '1')
    monkeypatch.setattr(store, 'today', lambda: TODAY)
    request = {'title': '私有课题 ALPHA_924 全芯片 RTL 仿真', 'goal': '内部单位张某的主机侧日志重建',
               'indicators': {'criterion-1': '原始日志与重建日志逐位一致', 'criterion-2': 'MMIO 写事务减少'}}
    task = {'id': 'local-abc', 'title': request['title'], 'question': request['goal'], 'topic': 'rtl',
            'criteria': [{'id': i, 'label': label} for i, label in request['indicators'].items()], 'metrics': []}
    with store.connect(None) as db, db:
        store.prepare(db)
        db.execute('INSERT INTO judgment_tasks VALUES (?,?)', (task['id'], subjects.encode(task)))
    return {'request': request, 'task': task, 'topic': 'rtl', 'queries': terms.phrases(request)}


def fake_network(monkeypatch, calls):
    def fetch(url):
        calls.append(unquote(url))
        if 'api.crossref.org' in url:
            return {'message': publication(int(url[-1]))[1]}
        filters = parse_qs(urlparse(url).query)['filter'][0]
        extra = 'authorships.author.id:' in filters
        rows = [publication(1)[0]]
        if extra:
            rows.append(publication(2)[0])
        wrong = publication(3)[0]
        wrong['title'] = 'Thermal sensors in the ocean'
        return {'results': [*rows, wrong], 'meta': {'cost_usd': .001}}
    monkeypatch.setattr(search, '_fetch', fetch)


def test_live_workflow_uses_public_terms_one_hop_and_caches_both_libraries(task_data, monkeypatch):
    calls = []
    fake_network(monkeypatch, calls)
    before = len(subjects.catalog())
    info, changed = search.enrich(task_data, fit._guard)
    assert changed and info['found'] == 3 and info['checked'] == info['verified'] == 2
    assert info['groupsAdded'] == info['groupsUpdated'] == 1 and info['papersAdded'] == 2
    assert info['channels']['作者追溯'] == 1
    assert len(calls) <= 16 and info['requests'] == {'openalex': 7, 'crossref': 2}
    assert not any(x in ''.join(calls) for x in ['ALPHA', '924', '张某', '内部', 'Zhao', 'Sample University'])
    assert 'authorships.author.id:A980|A981' in ''.join(calls)
    cards = [s for s in subjects.catalog() if s.get('paperGroup')]
    assert len(subjects.catalog()) == before + 1 and len(cards) == 1 and len(cards[0]['results']) == 2
    assert all(w['verifiedByline'] and w['grade'] == 'B' for w in cards[0]['results'])
    assert not store.task_config('local-abc')
    calls.clear()
    assert search.enrich(task_data, fit._guard) == (info, False) and not calls
    with store.connect(None) as db, db:
        db.execute("UPDATE judgment_team_searches SET expires='2000-01-01'")
    again, changed = search.enrich(task_data, fit._guard)
    assert not changed and again['papersAdded'] == again['groupsAdded'] == 0
    assert len(subjects.catalog()) == before + 1
    with closing(discovery._connect()) as db:
        saved = [json.loads(row[0]) for row in db.execute('SELECT payload FROM discovery_items')]
        assert len(saved) == 2 and all(len(item['source_records']) == 1 for item in saved)
        assert all(item['authorships'][0]['openalex_author_id'] == 'A980' for item in saved)


def test_no_secret_search_terms_or_unsolicited_request(task_data, monkeypatch):
    monkeypatch.setattr(search, '_fetch', lambda url: pytest.fail('no external request expected'))
    monkeypatch.setenv('DNEWS_TEAM_ONLINE', '0')
    assert '仅使用本库' in search.enrich(task_data, fit._guard)[0]['warning']
    monkeypatch.setenv('DNEWS_TEAM_ONLINE', '1')
    private = {'title': '内部项目 WXHZZ_119', 'goal': '张某试验', 'indicators': {'1': '自定结果'}}
    assert not terms.phrases(private)
    assert not search.enrich({**task_data, 'queries': []}, fit._guard)[1]
    novel = {'title': 'XYZTECH 测试平台仿真', 'goal': '检查回归', 'indicators': {}}
    assert terms.phrases(novel, ['XYZTECH paper one', 'XYZTECH study two'])[0] == 'XYZTECH simulation'


def test_registry_failure_uses_short_cache_and_cannot_erase_existing_evidence(task_data, monkeypatch):
    before = subjects.catalog()
    calls = []
    def unavailable(url):
        calls.append(url)
        raise TimeoutError('private service error')
    monkeypatch.setattr(search, '_fetch', unavailable)
    info, changed = search.enrich(task_data, fit._guard)
    assert not changed and info['failed'] == {'OpenAlex': len(task_data['queries'])}
    assert 'private' not in info['warning'] and not info['verified'] and before == subjects.catalog()
    assert (search.datetime.fromisoformat(info['expires']) - search.datetime.fromisoformat(info['searchedAt'])
            <= search.timedelta(minutes=31))
    calls.clear()
    assert search.enrich(task_data, fit._guard)[0] == info and not calls


def test_subject_failure_rolls_back_article_and_does_not_cache_success(task_data, monkeypatch):
    fake_network(monkeypatch, [])
    before = subjects.catalog()
    def fail(*args, **kwargs):
        raise sqlite3.IntegrityError()
    monkeypatch.setattr(publications.judgment_verification, '_save', fail)
    info, changed = search.enrich(task_data, fit._guard)
    assert not changed and '写入失败' in info['warning']
    with closing(discovery._connect()) as db:
        assert not db.execute('SELECT 1 FROM discovery_items').fetchone()
    assert subjects.catalog() == before
    with store.connect(None) as db:
        assert not db.execute('SELECT 1 FROM judgment_team_searches').fetchone()


def test_change_during_search_does_not_import_stale_work(task_data, monkeypatch):
    fake_network(monkeypatch, [])
    with store.connect(None) as db, db:
        db.execute('INSERT INTO judgment_scopes VALUES (?, ?)', ('local-abc', subjects.encode({'goal': '任务变了'})))
    with pytest.raises(fit.Changed):
        search.enrich(task_data, fit._guard)
    with closing(discovery._connect()) as db:
        assert not db.execute('SELECT 1 FROM discovery_items').fetchone()


@pytest.mark.parametrize('same', [True, False])
def test_preprint_requires_complete_matching_byline(task_data, monkeypatch, same):
    fake_network(monkeypatch, [])
    work, _ = publication()
    names = ['Zhao, Ling', 'Zhao, Lin' if same else 'Other, Author']
    prior = {'title': work['title'], 'url': 'https://arxiv.org/abs/2501.01234', 'content_type': 'paper',
             'venue_type': 'preprint', 'authors': names, 'authorships': [{'name': n} for n in names],
             'authorship_complete': True, 'authorship_sources': [{'label': 'arXiv', 'url': 'https://arxiv.org/abs/2501.01234'}],
             'published_at': '2025-01-23'}
    discovery.upsert_items([prior], 'collected')
    with closing(discovery._connect()) as db:
        identity = db.execute('SELECT id FROM discovery_items').fetchone()[0]
    info, _ = search.enrich(task_data, fit._guard)
    updated = discovery.get_item(identity)
    if same:
        assert updated['doi'] == '10.1234/test-1' and updated['arxiv_id'] == '2501.01234'
        assert updated['preprint_first_submitted_at'] == '2025-01-23'
        assert any(r['linkedPreprint'] for r in info['works'])
    else:
        assert not updated['doi'] and info['excluded']['同题论文版本关系待核对'] == 1
    assert info['papersAdded'] == 1


def test_user_removed_paper_cannot_reenter_through_auto_match(task_data, monkeypatch):
    fake_network(monkeypatch, [])
    work, _ = publication()
    discovery.upsert_items([{'content_type': 'paper', 'title': work['title'], 'url': work['doi']}], 'collected')
    with closing(discovery._connect()) as db:
        identity = db.execute('SELECT id FROM discovery_items').fetchone()[0]
    discovery.remove_items([identity], 'removed by owner')
    info, _ = search.enrich(task_data, fit._guard)
    assert info['excluded']['保留原有移除决定'] == 1 and info['verified'] == 1
    assert not discovery.get_item(identity)
    assert all(w['url'] != work['doi'] for w in info['works'])
