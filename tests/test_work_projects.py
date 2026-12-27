"""End-to-end, offline project cross-citation and inert archive exercises."""
from dataclasses import replace
import gzip
import hashlib
from io import BytesIO
import tarfile

import pytest

from src import (paper_store, paper_text, work_archive, work_artifacts, work_collection, work_evidence,
                 work_fetch, work_inventory, work_projects, work_registry, work_store, work_sync)
from tests.test_work_collection import Offline, DOI, TITLE, URL, LAB, RECORD, host_page

HOME = LAB + '/projects'
PUBLICATIONS = LAB + '/publications'
ARTICLE = 'https://journal.example.edu/doi/' + DOI
PDF = LAB + '/temperature.pdf'
PROJECT = 'ThermoHub 跨平台测温设备'
PRODUCT = replace(RECORD, title=PROJECT, url=HOME, urls=(HOME,))
ARCHIVE = 'https://zenodo.org/api/records/9000123'
NAME = 'calibration-2024.tar.gz'
BINARY = ARCHIVE + '/files/' + NAME + '/content'


def packed():
    data = BytesIO()
    with tarfile.open(fileobj=data, mode='w') as tar:
        info = tarfile.TarInfo('observations.tsv')
        raw = bytes(i % 251 for i in range(4500))
        info.size = len(raw)
        tar.addfile(info, BytesIO(raw))
    return gzip.compress(data.getvalue(), compresslevel=0)


def record(tmp, raw):
    return work_fetch.Read(BINARY, 'network', BINARY, checked=112)


def expected(raw):
    return len(raw), hashlib.md5(raw, usedforsecurity=False).hexdigest()


def fixtures():
    urls = work_registry.public_urls(DOI)
    return {
        HOME: '<h1>ThermoHub</h1><article><h1>ThermoHub</h1><a href="' + ARTICLE + '">Paper 1</a></article>'
              '<a href="/publications">Publications</a>',
        PUBLICATIONS: f'<h2>{TITLE}</h2><p><a href="{ARTICLE}">Published text</a>'
                      f'<a href="{PDF}">Paper PDF</a></p>',
        ARTICLE: host_page(),
        PDF: b'%PDF-1.5 Test',
        urls['crossref']: {'message': {'DOI': DOI, 'title': [TITLE], 'resource': {'primary': {'URL': ARTICLE}},
                                      'author': [{'family': 'Lin', 'given': 'Tao'}]}},
        urls['openalex']: {'doi': DOI, 'title': TITLE},
    }


def article_reader(monkeypatch, marker='ThermoHub', title=TITLE):
    pages = [paper_text.Page(1, title + '\nAbstract\n' + 'An example laboratory procedure. ' * 55),
             paper_text.Page(2, '2 Methods\nWe calibrated ' + marker + ' with a reference instrument. ' * 70),
             paper_text.Page(3, '3 Experimental results\nWe measured 23 °C on our testing bench. ' * 60)]
    def read(reader, receipt):
        return pages, len(pages), '', receipt.sha
    monkeypatch.setattr(work_projects, 'read_pdf', read)


def test_project_is_not_an_article_alias_and_has_a_reusable_source(tmp_path, monkeypatch):
    article_reader(monkeypatch)
    base = paper_store.Library()
    live = tmp_path / 'pub.sqlite'
    dest = work_store.path_for(live)
    f = Offline(tmp_path, fixtures())
    res = work_sync.run_batch([PRODUCT], base, {}, dest, f, limit=0)
    assert res['failures'] == 0
    lib = work_store.overlay(base, work_store.signature(live))
    r = lib.collection[PRODUCT.key]
    assert not r['document'] and not r['identifiers'] and not r['credits']
    assert not lib.work(dict(title=PROJECT, sources=[dict(url=HOME)]))
    assert work_evidence.tally([r])['projectTexts'] == 1
    assert work_evidence.tally([r])['full'] == 0
    study, = r['projectPapers']
    assert study['document'] in lib.docs and study['doi'] == DOI and study['pages'] == [2]
    assert study['source'] == HOME and study['catalogue'] == PUBLICATIONS
    assert lib.work(dict(title=TITLE, sources=[dict(url='https://doi.org/'+DOI)]))['id'] == study['document']
    assert work_evidence.search(lib, mode='project', query=DOI)['total'] == 1
    assert work_evidence.search(lib, mode='full')['total'] == 0
    assert not work_sync.run_batch([PRODUCT], base, {}, dest, f, limit=0)['processed']
    # A subsequent refresh removes a withdrawn study and its only copy.
    changed = fixtures()
    changed[work_registry.public_urls(DOI)['openalex']]['is_retracted'] = True
    work_sync.run_batch([PRODUCT], base, {}, dest, Offline(tmp_path, changed), limit=0, refresh=True)
    updated = work_store.overlay(base, work_store.signature(live))
    assert not updated.docs and not updated.collection[PRODUCT.key].get('projectPapers')


@pytest.mark.parametrize('case', ['reference', 'neighbor', 'slides', 'unknown', 'withdrawn', 'disagree', 'marker', 'wrong-title'])
def test_never_borrow_nearby_paper(tmp_path, monkeypatch, case):
    article_reader(monkeypatch, 'OtherDevice' if case == 'marker' else 'ThermoHub',
                   'Unrelated physical experiment on another instrument' if case == 'wrong-title' else TITLE)
    db = fixtures()
    if case == 'reference':
        db[HOME] = db[HOME].replace('<article>', '<article class="references">')
    if case == 'neighbor':
        db[PUBLICATIONS] = db[PUBLICATIONS].replace(f'<a href="{PDF}"', f'</p><h2>Other experiment</h2><p><a href="{PDF}"')
    if case == 'slides':
        db[PUBLICATIONS] = db[PUBLICATIONS].replace('Paper PDF', 'Presentation Slides')
    if case == 'unknown':
        db[HOME] = db[HOME].replace('ThermoHub', 'OtherDevice')
    if case == 'withdrawn':
        db[work_registry.public_urls(DOI)['openalex']]['is_retracted'] = True
    if case == 'disagree':
        db[work_registry.public_urls(DOI)['openalex']]['title'] = 'A different title'
    r, body = work_collection.Collector(Offline(tmp_path, db), paper_store.Library()).collect(PRODUCT)
    assert not body and not r['document'] and not any(p['document'] for p in r.get('projectPapers', ()))


def test_registration_by_identifier_and_citation_are_separate(tmp_path):
    db = fixtures()
    db[URL] = host_page()
    note = dict(kind='contribution_index', title=TITLE, doi=DOI, url=ARTICLE, source=URL,
                reviewedOn='2026-03-12', roles={'Tao Lin': ['software', 'validation']})
    def run(extra):
        return work_collection.Collector(Offline(tmp_path, db), paper_store.Library(),
                                         leads=[{**note, **extra}]).collect(RECORD)[0]
    r = run({})
    assert r['contributionIndex'][0]['people'] == [{'name': 'Tao Lin', 'roles': ['软件开发', '验证']}]
    assert not r['credits'] and work_evidence.summary(r)['roles'] == 0
    for extra in [dict(roles={'Fictional Lin': ['validation']}), dict(roles={'Tao Lin': ['not-a-role']}),
                  dict(title='Wrong record title'), dict(url=LAB+'/somewhere'), dict(reviewedOn='')]:
        assert not run(extra).get('contributionIndex')


def test_catalogue_without_independent_primary_publisher_link_is_rejected(tmp_path):
    db = fixtures()
    ref = 'https://ieeexplore.ieee.org/document/100123456/'
    db[HOME] = db[HOME].replace(ARTICLE, ref)
    db[PUBLICATIONS] = db[PUBLICATIONS].replace('Published text</a>', 'Published text</a><a href="'+ref+'">Journal</a>')
    r, _ = work_collection.Collector(Offline(tmp_path, db), paper_store.Library()).collect(PRODUCT)
    assert not r.get('projectPapers')


def test_archive_limits_checksum_and_resume_do_not_trust_external_file_names(tmp_path):
    f = work_fetch.Fetcher(tmp_path, offline=True)
    raw = packed()
    size, md5 = expected(raw)
    asset = work_artifacts.Asset(BINARY, 'bundle', 'zenodo', NAME, md5, size)
    assert not f.allow_archive(replace(asset, url=BINARY.replace('zenodo.org', 'example.edu')))
    assert not f.allow_archive(replace(asset, size=work_archive.MAX_BUNDLE+1))
    assert not f.allow_archive(replace(asset, name='../' + NAME))
    assert f.allow_archive(asset)
    rec = record(tmp_path, raw)
    prefix = work_archive._partial(f, BINARY, expected(raw))
    prefix.parent.mkdir(exist_ok=True)
    prefix.write_bytes(raw[:2048])
    assert work_archive.offset(f, BINARY, expected(raw)) == 2048
    r = work_archive.receive(f, rec, BytesIO(raw[2048:]), size-2048, expected(raw), 15, 2048)
    assert r.kind == 'bundle' and r.state == 'ok' and r.size == size
    assert r.sha == work_fetch.digest(raw) and not prefix.exists()
    assert work_archive.cached(f, r, expected(raw))
    assert not work_archive.cached(f, r, (size, 'a'*32))
    assert not list(tmp_path.rglob('observations.tsv'))
    with pytest.raises(ValueError):
        f.body(r)


@pytest.mark.parametrize('case', ['partial', 'wrong', 'replaced', 'html', 'non_tar', 'length'])
def test_corrupt_archives_are_not_published(tmp_path, case):
    reader = work_fetch.Fetcher(tmp_path)
    raw = packed()
    blob = {'partial': raw[:3000], 'wrong': raw[:-1] + b'\1', 'replaced': b'a'*len(raw),
            'html': b'<html>Sign in</html>', 'non_tar': gzip.compress(b'abc')}.get(case, raw)
    r = work_archive.receive(reader, record(tmp_path, blob), BytesIO(blob),
                             32 if case == 'length' else 0, expected(raw), 12)
    assert r.state != 'ok' and not r.sha
    assert not list(tmp_path.rglob('*.bin'))
