"""A task-level reading list must not attach evidence to the wrong team."""
from copy import deepcopy
from src.paper_store import Library
from src.work_references import collect_references

URL = 'https://faculty.example.edu/publications/instrument'


def record(group='science', **changes):
    return dict(dict(key='paper', subject=group, grade='A', name='仪器实验室', title='Optical test',
                     url=URL, document='', coverage='', attempts=[], credits=[], assets=[]), **changes)


def decision(key, *groups):
    return dict(id=key, label='光谱 ' + key,
                offers=[dict(id=g, name='测量组 ' + g, workUrl=URL,
                             source={'url': 'https://other.example.edu/x'}, limited=key != 'test') for g in groups])


def test_refers_to_offered_work_not_secondary_source_or_title():
    lib = Library()
    lib.collection = {'a': record('a'), 'b': record('b', key='b', document='pdf', coverage='full'),
                      'c': record('c', grade='profile', document='unreviewed', coverage='full')}
    choices = [decision('test', 'a', 'a', 'b'), decision('accuracy', 'b', 'a'), decision('other', 'c')]
    before = deepcopy((choices, lib.collection))
    result = collect_references(lib, choices)
    assert (choices, lib.collection) == before
    assert not result['unresolvedOffers']
    a, c, b = result['items']
    assert a['subject'] == 'a' and a['state'] == 'missing' and a['record']['key'] == 'paper'
    assert c['subject'] == 'c' and c['state'] == 'pending' and c['record'] is None
    assert b['subject'] == 'b' and b['state'] == 'full' and b['record']['document'] == 'pdf'
    assert [i['limited'] for i in a['indicators']] == [False, True]
    assert [i['id'] for i in b['indicators']] == ['test', 'accuracy']


def test_multiple_records_for_one_page_require_disambiguation():
    lib = Library()
    lib.collection = {'1': record(), '2': record(key='another', title='Another result', document='pdf', coverage='full')}
    item, = collect_references(lib, [decision('one', 'science')])['items']
    assert item['state'] == 'ambiguous' and item['record'] is None


def test_no_candidates_and_no_usable_urls_are_separate_from_missing_text():
    lib = Library()
    assert collect_references(lib, [decision('zero')]) == {'items': [], 'unresolvedOffers': 0}
    bad = decision('one', 'x', 'y')
    bad['offers'][0].pop('workUrl')
    bad['offers'][1]['workUrl'] = 'http://127.0.0.1/missing'
    assert collect_references(lib, [bad]) == {'items': [], 'unresolvedOffers': 2}


def test_withdrawn_and_partial_do_not_count_as_readable():
    lib = Library()
    lib.collection = {'a': record('x', withdrawn=True, document='a', coverage='full'),
                      'b': record('y', document='b', coverage='partial')}
    result = collect_references(lib, [decision('two', 'x', 'y')])
    assert {r['state'] for r in result['items']} == {'review', 'partial'}
