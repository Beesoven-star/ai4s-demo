"""Authorship regression checks for multi-affiliation and conservative fallback."""
import json

from scripts.backfill_paper_authorships import attach
from scripts.collect_discovery import parse_crossref
from src import discovery, paper_authorship


def reference(rows, label='Example source'):
    return paper_authorship.byline(rows, label, 'https://example.org/byline')


def test_crossref_keeps_source_assignments_and_explicit_roles():
    payload = {'status': 'ok', 'message': {'items': [{'DOI': '10.1234/example', 'title': ['A paper'],
        'author': [
            {'given': 'Lin', 'family': 'Chen', 'affiliation': [{'name': 'Unit B'}], 'corresponding': True},
            {'given': 'Jia', 'family': 'Zhou', 'sequence': 'first',
             'affiliation': [{'name': 'Unit C'}, {'name': 'Unit A'}]},
            {'given': 'Kai', 'family': 'Wu', 'affiliation': []},
        ]}]}}
    item = parse_crossref(json.dumps(payload), {'name': 'Crossref'}, '2026-12-11T12:00:00+08:00')[0]
    assert item['authorships'] == [
        {'name': 'Lin Chen', 'affiliations': ['Unit B'], 'corresponding': True},
        {'name': 'Jia Zhou', 'affiliations': ['Unit C', 'Unit A'], 'first': True},
        {'name': 'Kai Wu', 'affiliations': []},
    ]


def test_merge_matches_names_instead_of_position_and_stops_on_conflict():
    primary = reference([{'name': 'Lin Chen', 'affiliations': ['Lab A']},
                         {'name': 'Jia Zhou', 'affiliations': []}])
    alternative = reference([{'name': 'Zhou, Jia', 'affiliations': ['Lab B'], 'corresponding': True},
                             {'name': 'Chen, Lin', 'affiliations': ['Lab C']}], 'Alternate')
    a, b = paper_authorship.merge(primary, alternative)['authorships']
    assert a['affiliations'] == [] and a['affiliation_conflict']
    assert b['affiliations'] == ['Lab B'] and b['corresponding']
    ambiguous = reference([{'name': 'Lin Chen', 'affiliations': []}, {'name': 'Lin Chen', 'affiliations': []}])
    assert not any(row['affiliations'] for row in paper_authorship.merge(ambiguous, alternative)['authorships'])


def test_partial_public_index_leaves_other_authors_and_roles_unknown():
    item = {'authors': ['Alex Qiu', 'Lin Chen', 'Lin Chen', 'Jia Zhou'],
            'affiliations': ['Lab A', 'Lab B', 'Lab C']}
    partial = paper_authorship.byline([
        {'name': 'Jia Zhou', 'affiliations': ['Lab C'], 'affiliation_partial': True},
        {'name': 'Lin Chen', 'affiliations': ['Lab B'], 'affiliation_partial': True},
    ], 'Public index', 'https://example.org/index', complete=False)
    rows = attach(item, partial)['authorships']
    assert [r['affiliations'] for r in rows] == [[], [], [], ['Lab C']]
    assert all('first' not in row and 'corresponding' not in row for row in rows)
    assert attach(item, {}) == {}


def test_openalex_author_id_requires_agreeing_names_and_survives_merge():
    source = paper_authorship.openalex({'id': 'https://openalex.org/W123', 'authorships': [
        {'raw_author_name': 'Chen, Lin', 'author': {'display_name': 'Lin Chen', 'id': 'https://openalex.org/A123'}},
        {'raw_author_name': 'Kai Wu', 'author': {'display_name': 'Someone Else', 'id': 'https://openalex.org/A124'}},
    ]})
    assert source['authorships'][0]['openalex_author_id'] == 'A123'
    assert 'openalex_author_id' not in source['authorships'][1]
    publisher = reference([{'name': 'Lin Chen', 'affiliations': ['Lab A']}])
    merged = paper_authorship.merge(publisher, source)
    assert merged['authorships'][0]['openalex_author_id'] == 'A123'
    other = reference([{'name': 'Lin Chen', 'openalex_author_id': 'A125'}])
    conflict = paper_authorship.merge(merged, other)
    assert conflict['authorships'][0] == {'name': 'Lin Chen', 'affiliations': ['Lab A'], 'author_id_conflict': True}
    assert paper_authorship.merge(conflict, source) == conflict


def test_formal_upgrade_does_not_carry_across_preprint_authorship(tmp_path):
    path = tmp_path / 'items.sqlite'
    preprint = {'content_type': 'paper', 'title': 'A paper', 'url': 'https://arxiv.org/abs/2612.01234',
                'arxiv_id': '2612.01234', 'venue_type': 'preprint', 'publication_status': 'preprint_record',
                **reference([{'name': 'Alex Qiu', 'affiliations': ['Old Lab'], 'corresponding': True}])}
    journal = {'content_type': 'paper', 'title': 'A paper', 'url': 'https://doi.org/10.1234/example',
               'doi': '10.1234/example', 'arxiv_id': '2612.01234', 'publication_status': 'journal_metadata'}
    discovery.upsert_items([preprint, journal, preprint], db_path=path)
    contents = discovery.list_items(db_path=path)['items'][0]
    assert contents['url'] == journal['url']
    assert 'authorships' not in contents
def test_explicit_co_first_roles_are_preserved_with_indexed_first_author():
    a, b = {'name': 'Author A', 'affiliations': []}, {'name': 'Author B', 'affiliations': []}
    index = paper_authorship.byline([{**a, 'first': True}, b], 'Index', 'https://example.org/index')
    original = paper_authorship.byline(
        [{**a, 'co_first': True}, {**b, 'co_first': True}],
        'Original', 'https://example.org/original',
    )
    rows = paper_authorship.merge(index, original)['authorships']
    assert [row.get('co_first') for row in rows] == [True, True]
    assert rows[0]['first']
    assert not any(row.get('first_conflict') for row in rows)

