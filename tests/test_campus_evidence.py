from src import campus_evidence as campus
from src import judgment_verification as verify, ic_judgment
import pytest


def example():
    title = 'Measurements of peripheral hardware transfer time using FPGA'
    person = {'name': 'Example Lin', 'unit': 'Example University, China', 'first': True, 'external': '', 'pending': '缺少院系'}
    paper = {'title': title, 'doi': '10.1234/test', 'url': 'https://doi.org/10.1234/test', 'people': [person],
             'abstract': 'Example', 'venue': 'Example', 'date': '2025', 'updates': []}
    page = {'url': 'https://faculty.example.edu.cn/examplelin/en/', 'title': 'Lin Example Home',
            'text': 'Lin Example Department: School of Engineering | Publications Lin Example ' + title + ' 10.1234/test',
            'links': [], 'search': ''}
    return person, paper, page


def test_campus_only_proof_can_add_once(monkeypatch, tmp_path):
    row, paper, page = example()
    monkeypatch.setattr(campus, '_read', lambda url, domain: page if url == page['url'] else None)
    campus._crawl('example.edu.cn', [(paper, row)])
    assert row['profile']['affiliation'] == 'School of Engineering'
    assert row['campusId'] == page['url']
    with ic_judgment.connect(tmp_path / 'subjects.db') as db:
        for expected in ('新增', '已有记录'):
            verify.apply(db, {'matches': []}, ({'papers': {}, 'units': []}, [dict(paper, updates=(updates := []))]),
                         'rtl', '2026-12-13')
            assert updates[0]['status'] == expected
        assert db.execute("SELECT count(*) FROM subjects WHERE id LIKE 'campus-%'").fetchone()[0] == 1


@pytest.mark.parametrize('missing', ['10.1234/test', 'School of Engineering', 'Measurements', 'Publications'])
def test_same_name_cannot_replace_missing_evidence(missing):
    row, paper, page = example()
    page['text'] = page['text'].replace(missing, '')
    assert not campus._inspect(page, row, paper)['confirmed']


def test_lab_needs_explicit_membership():
    row, paper, page = example()
    page['title'] = 'Computing Laboratory'
    assert not campus._inspect(page, row, paper)['confirmed']
    page['text'] = 'Member name: ' + page['text']
    assert campus._inspect(page, row, paper)['confirmed']


def test_campus_only_follows_same_school():
    assert campus._local('https://faculty.example.edu.cn/lin', 'example.edu.cn')
    for url in ('http://example.edu.cn', 'https://evil-example.edu.cn', 'https://example.edu.cn@localhost',
                'https://example.edu.cn.example.org/', 'https://127.0.0.1/'):
        assert not campus._local(url, 'example.edu.cn')


def test_search_uses_interface_name_not_medical_pci(monkeypatch):
    row, paper, page = example()
    paper['title'] = 'XDMA transfer based on PCI Express and FPGA'
    root = 'https://faculty.example.edu.cn/'
    def read(url, domain):
        if url == root:
            return {**page, 'url': root, 'search': root + 'query', 'links': [
                ('PCI术后护理', root + 'care'), ('PCI-E总线传输', root + 'transfer')]}
        return {**page, 'url': url}
    monkeypatch.setattr(campus, '_read', read)
    campus._crawl('example.edu.cn', [(paper, row)])
    urls = {item['url'] for item in row['campus']['pages']}
    assert root + 'transfer' in urls and root + 'care' not in urls
