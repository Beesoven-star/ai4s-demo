"""Offline exercises for public material collection, attribution and incremental refresh."""
from dataclasses import replace
from hashlib import md5
from io import BytesIO
import json
import socket
from urllib.parse import quote
from zipfile import ZipFile

import pytest

from src import (paper_credit, paper_facts, paper_matching, paper_store, paper_text, work_artifacts,
                 work_collection, work_documents, work_evidence, work_fetch, work_html, work_inventory,
                 work_pages, work_registry, work_store, work_sync)
from src.work_fetch import Fetcher, Read, clean_url, digest
from src.work_inventory import Work

# Outside the demonstration tasks: exercise an unrelated instrument and project.
TITLE = 'Optical Calibration of a Portable Temperature Measurement Instrument'
DOI = '10.12345/instr-38.2026.117'
LAB = 'https://optics.example.edu'
URL = LAB + '/research/thermometer'
PROJECT = '高精度便携式测温仪器研制'
RECORD = Work('optics', '精密测温课题组', 'team', True, TITLE, URL, (URL,), 'B')


def package(entries):
    stream = BytesIO()
    with ZipFile(stream, 'w') as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return stream.getvalue()


def docx(lines):
    paragraphs = ''.join(f'<w:p><w:r><w:t>{line}</w:t></w:r></w:p>' for line in lines)
    return package({'[Content_Types].xml': '<Types/>',
                    'word/document.xml': '<w:document xmlns:w="urn:w">' + paragraphs + '</w:document>'})


class Offline(Fetcher):
    """Fixture responses use real cache serialization. A network attempt is a test error."""
    def __init__(self, root, fixtures):
        super().__init__(root, offline=True)
        self.visited = []
        for u, data in fixtures.items():
            store(self, u, data)

    def get(self, url, *, hosts=()):
        self.visited.append(clean_url(url))
        return super().get(url, hosts=hosts)

    def _read(self, *args):
        raise AssertionError('network disabled')


def store(reader, url, data):
    url = clean_url(url)
    assert url
    if isinstance(data, dict):
        kind, body = 'json', json.dumps(data).encode()
    elif isinstance(data, str):
        kind, body = 'html', data.encode()
    else:
        kind, body = ('archive' if data.startswith(b'PK') else 'pdf'), data
    receipt = Read(url, 'ok', url, kind, digest(body), len(body), 1234567, 'utf8')
    work_fetch.atomic(reader.path(receipt), body)
    work_fetch.save_json(reader.root / 'reads' / (digest(url) + '.json'), vars(receipt))


def host_page(body='', title=TITLE, doi=DOI):
    return (f'<html><title>{title}</title><meta name="citation_title" content="{title}">'
            f'<meta name="citation_doi" content="{doi}"><article>{body}</article></html>')


def article(flat=False):
    paras = [
        ('Introduction', 'We describe a compact instrument with an independent calibrated reference sensor. '),
        ('Methods', 'We used a sampling rate of 80 Hz with a calibrated temperature sensor on our test bench. '),
        ('Experimental results', 'We measured the temperature to be 38 °C using a calibrated thermometer. '),
        ('Conclusion', 'This work demonstrates a portable device for temperature measurement and monitoring. ')]
    def section(i, label, sentence):
        text = '<p>' + sentence * 19 + '</p>'
        if flat:
            return f'<div><h3 class="level_1" id="s{i}">{label}</h3></div>' + text
        return f'<section id="s{i}"><h2>{label}</h2>' + text + '</section>'
    return host_page(''.join(section(i, *v) for i, v in enumerate(paras, 1)))


def collect(tmp, fixtures, work=RECORD, **opts):
    reader = Offline(tmp, fixtures)
    service = work_collection.Collector(reader, paper_store.Library(), **opts)
    return service.collect(work)


@pytest.mark.parametrize('url', [
    'http://127.0.0.1/abc', 'file:///tmp/file', 'http://localhost/a', LAB + '/delete?id=5',
    'https://person:password@example.edu/a', LAB + '/x?token=contact', LAB + '/portal/login',
    LAB + '/x?next=http://someone.edu/dir', LAB + '/x%2F..%2Fz', LAB + '/%2E%2E/x',
    LAB + '/x?file=123&session=unsafe', LAB + '/%250a', LAB + '/data.js', LAB + '/foo.docm',
])
def test_public_gate(url):
    assert not clean_url(url)


def test_private_resolution_and_redirect_checks(tmp_path, monkeypatch):
    def resolver(*a, **kw):
        return [(None, None, None, None, (ip, 443)) for ip in ('8.8.8.8', '192.168.0.3')]
    monkeypatch.setattr(socket, 'getaddrinfo', resolver)
    assert not work_fetch._addresses('download.example.edu')
    assert Fetcher(tmp_path).get(URL).state == 'restricted'
    assert Fetcher(tmp_path, offline=True).get('https://unlisted.example.com/abc').state == 'restricted'
    assert clean_url('http://science.example.edu/温度#click') == 'https://science.example.edu/' + quote('温度')
    assert clean_url(URL + '?viewType=HTML')
    assert not work_fetch._figshare_download(URL, 'https://example.org/files/123456')
    u = 'https://journal.hep.com.cn/public/download'
    dest = 'https://jf2.hep.com.cn/' + 'a' * 32 + '.pdf?response-content-disposition=attachment; filename="Reading.pdf"'
    assert '%20' in work_fetch._publisher_download(u, dest)
    assert not work_fetch._publisher_download(u, dest + '&authorization=bad')
    assert not work_fetch._publisher_download(u, dest.replace('Reading', 'Text%0A'))
    assert not work_fetch._publisher_download(URL, dest)


def test_mismatched_cache_and_changed_bytes_are_not_reused(tmp_path):
    f = Offline(tmp_path, {URL: '<p>first</p>'})
    r = f.get(URL)
    assert r.state == 'ok'
    f.path(r).write_bytes(b'<p>other</p>')
    with pytest.raises(ValueError, match='digest'):
        f.body(r)
    assert Fetcher(tmp_path, offline=True).get(URL).state == 'uncached'
    store(f, URL, '<p>first</p>')
    work_fetch.save_json(tmp_path / 'reads' / (digest(URL) + '.json'),
                         vars(replace(r, final='https://example.com/private')))
    assert Fetcher(tmp_path, offline=True).get(URL).state == 'uncached'


def test_registry_associations_and_explicit_relation_direction():
    link = 'https://zenodo.org/records/123456'
    def entry(rel):
        return {'id': '10.5281/zenodo.123456', 'attributes': {'url': link, 'relatedIdentifiers': [
            {'relatedIdentifierType': 'DOI', 'relatedIdentifier': DOI, 'relationType': rel}]}}
    data = {'data': [entry('Cites'), entry('References'), entry('IsSupplementedBy')]}
    assert not work_registry.record(DOI, 'datacite', data)['links']
    data['data'].append(entry('IsSupplementTo'))
    assert work_registry.record(DOI, 'datacite', data)['links'] == [(link, 'supplement', 'datacite')]
    assert not work_registry.record(DOI, 'openalex', {'doi': '10.1234/not-mine'})
    assert not work_registry.record(DOI, 'crossref', {'message': {'DOI': '10.1234/not-mine'}})
    assert not work_registry.preprints(TITLE, {'results': [{'title': 'Another item', 'locations': [
        {'pdf_url': 'https://arxiv.org/pdf/2301.01234', 'is_oa': True}]}]})


def test_orcid_requires_two_registries_and_visible_academic_pages():
    ident = 'https://orcid.org/0000-0000-1234-987X'
    cr = {'message': {'DOI': DOI, 'author': [{'ORCID': ident}]}}
    oa = {'doi': DOI, 'authorships': [{'author': {'orcid': ident}}]}
    assert not work_registry.researcher_urls(cr, {}, DOI)
    assert len(work_registry.researcher_urls(cr, oa, DOI)) == 1
    data = {'researcher-url': [
        {'url': {'value': URL}, 'visibility': 'PUBLIC'},
        {'url': {'value': LAB + '/members'}, 'visibility': 'LIMITED'},
        {'url': {'value': 'https://outside.example.com/'}, 'visibility': 'PUBLIC'}]}
    assert work_registry.public_profiles(data) == [URL]


def test_news_and_publication_lists_do_not_join_different_papers(tmp_path):
    body = (f'<title>Recent publications</title><ul><li>{TITLE} '
            '<a href="/right.pdf">PDF</a></li><li>different study <a href="/wrong.pdf">PDF</a>'
            '</li></ul><div id="references"><a href="/ignored.pdf">PDF</a></div>')
    s = work_pages.scan(body.encode(), LAB, [TITLE], primary=True)
    assert s.collective and s.links == [(LAB + '/right.pdf', 'paper', 'row')]
    assert work_pages.scan('<title>安全验证</title>'.encode(), URL).state == 'challenge'
    assert work_pages.scan(host_page(doi='10.56565/wrong').encode(), URL, [TITLE], [DOI]).state == 'doi_conflict'
    assert not work_pages.linked_repository('https://github.com/acme/random', [TITLE])


def test_metadata_is_not_a_full_text(tmp_path):
    row, doc = collect(tmp_path, {URL: host_page('<h2>Abstract</h2><p>We measured the voltage to be 6 V.</p>')})
    assert not doc and not row['coverage'] and not row['assets']
    assert not work_html.published_html(article().replace('Methods', 'Methods: subscribe to read').replace(
        'We used', 'Subscribe to read').encode(), 'utf8', TITLE, DOI)
    assert not work_html.published_html(article().encode(), 'utf8', TITLE, '10.1234/other-article')


@pytest.mark.parametrize('flat', [False, True])
def test_verified_full_page_is_sectioned_not_paginated(tmp_path, flat):
    row, doc = collect(tmp_path, {URL: article(flat)})
    assert row['method'] == 'structured' and row['coverage'] == 'full'
    assert doc['facts'] and doc['locations']['3']['heading'] == 'Experimental results'
    fact = next(r for r in paper_matching.detail(doc)['facts'] if r['page'] == 3)
    assert 'Experimental results' in fact['location'] and fact['url'].endswith('#s3')
    assert '#page=' not in fact['url'] and not doc['credit']['people']


def test_retraction_stops_html_and_related_claims(tmp_path):
    urls = work_registry.public_urls(DOI)
    row, doc = collect(tmp_path, {URL: article(), urls['openalex']: {'doi': DOI, 'is_retracted': True}})
    assert not doc and row['withdrawn'] and not row['credits']
    assert work_evidence.status(row)[0] == 'hold'


def test_canonical_header_cannot_use_the_first_number_or_a_recommended_paper():
    printed = 'doi: ' + DOI.replace('-', ' ') + '\nRelated articles\nhttps://doi.org/10.1234/other'
    assert work_documents._printed_ids(printed, DOI, confirmed=True) == {DOI}
    assert DOI not in work_documents._printed_ids(printed.replace('38.', '39.'), DOI, confirmed=True)
    assert DOI not in work_documents._printed_ids(printed, DOI, confirmed=False)
    assert DOI not in work_documents._printed_ids(printed.replace('.117', '.1170'), DOI, confirmed=True)
    assert not work_documents._byline(['One Person'], 'One Person')
    assert work_documents._byline(['One Person', 'Another Author'], 'One Person, Another Author')


def test_recommended_citation_cannot_create_a_spurious_author():
    p = paper_text.Page(1, f'仪器测量与标定技术\n引用格式:张宁,吴清.无关论文[J].传感器研究,2026,11(7).\n'
                         f'{PROJECT}\n张宁,吴清\n(海洋仪器研究所)\n摘要:正文内容')
    authors = paper_credit.extract([p], title=PROJECT)['people']
    assert {v['name'] for v in authors} == {'张宁', '吴清'}
    assert all(v['line'] == '张宁,吴清' for v in authors)


def test_experiment_repetition_and_simulation_are_preserved_without_claiming_measurement():
    r = paper_facts.statement('仿真结果显示，在连续200次的重复检查中，所有试件均通过了全项测试。', 'results')
    assert r['kind'] == 'simulation' and '连续200次' in r['conditions']
    assert not paper_matching.qualifies('实测温度', (), {**r, 'quote': '仿真结果显示连续200次试验均通过。'})


@pytest.mark.parametrize('negative', [
    '草案', '验收通知', '尚未通过', '待验收', '验收公示', '模板', '仅拟同意', '未能通过', '验收不合格', '有条件通过',
])
def test_acceptance_requires_a_confirmed_final_conclusion(negative):
    text = f'验收报告 {PROJECT}。\n验收结论：通过。'
    assert work_pages.acceptance(PROJECT, text)
    assert not work_pages.acceptance(PROJECT, text + negative)
    assert not work_pages.acceptance('另一种完全不同的仪器项目', text)
    assert not work_pages.acceptance(PROJECT, f'{PROJECT}已通过验收。')


def test_project_documents_can_carry_explicit_roles_without_a_paper_byline(tmp_path):
    roles = ['项目成员分工', '周航：负责测试台搭建。', '张宁：完成标定实验。', '李明：拟负责数据整理。',
             '试验组：负责全部评估。', '陈方：未负责人员安排。', '课题组：承担整体设计。']
    report = docx(['项目验收报告', PROJECT, '验收结论：通过。', *roles])
    sheet = docx([PROJECT, *roles[:2]])
    links = '<p>已通过验收。</p><a href="/result.docx">验收报告</a><a href="/roles.docx">人员分工</a>'
    row, doc = collect(tmp_path, {URL: f'<title>{PROJECT}</title>{links}', LAB + '/result.docx': report,
                                 LAB + '/roles.docx': sheet}, replace(RECORD, title=PROJECT))
    assert not doc and len(work_evidence.assets(row, 'acceptance')) == 1
    assert len(work_evidence.assets(row, 'roles')) == 1
    assert {r['name'] for r in row['credits']} == {'周航', '张宁'}
    assert all(r['page'] is None for r in row['credits'])
    assert work_evidence.tally([row])['acceptance'] == 1
    assert not work_pages.project_roles('项目成员分工计划\n周航：负责测试台搭建。')
    assert not work_pages.project_roles('致谢\n周航：负责测试台搭建。')


def test_single_registered_document_and_notice_only(tmp_path):
    confirm = docx(['项目验收证书', PROJECT, '专家组同意通过项目验收。'])
    file_url = URL + '.docx'
    work = replace(RECORD, title=PROJECT, url=file_url, urls=(file_url,))
    rec, _ = collect(tmp_path, {file_url: confirm}, work)
    assert len(work_evidence.assets(rec, 'acceptance')) == 1
    rec, _ = collect(tmp_path, {URL: f'<title>{PROJECT}验收报道</title><article>{PROJECT}通过验收。</article>'},
                     replace(RECORD, title=PROJECT))
    assert rec['assets'][0]['state'] == 'lead' and not work_evidence.assets(rec, 'acceptance')


def test_archive_integrity_and_experimental_content(tmp_path):
    details = package({'calibration/temperature.csv': 'mass,deg\n1,32', 'runs/log.txt': 'sample records'})
    result = work_artifacts.package(details)
    assert result['files'] == 2 and result['dataFiles'] == 2
    for name in ('/absolute.txt', '../outside.csv', 'C:/file.pdf', 'data\\..\\abc', 'code.exe', 'vbaProject.bin'):
        assert not work_artifacts.package(package({name: 'arbitrary'}))
    a = work_artifacts.Asset(URL, 'supplement', 'deposit', size=len(details),
                             checksum=md5(details, usedforsecurity=False).hexdigest())
    assert a.valid(details) and not a.valid(details + b' ') and not a.valid(b'')
    assert not work_artifacts.package(b'broken zip')
    assert not work_pages.experimental_attachment('Peer review file\nExperimental results. ' * 10)
    supplied = docx(['Supplementary Material', TITLE, 'Figure S2. Results of the calibration experiment at 100 Hz.'])
    row, _ = collect(tmp_path, {URL: host_page('<a href="/notes.docx">Supplementary information</a>'),
                                LAB + '/notes.docx': supplied})
    item, = work_evidence.assets(row, 'supplement')
    assert item['format'] == 'archive' and item['characters'] > 100 and item['package'] == 'docx'
    assert item['excerpts'] and all(x['page'] is None for x in item['excerpts'])
    empty, _ = collect(tmp_path, {URL: host_page('<a href="/notes.docx">附件</a>'),
                                  LAB + '/notes.docx': docx(['Directory of local organizations ' * 10])})
    assert not work_evidence.assets(empty, 'supplement')


def test_manifest_does_not_admit_a_different_edition_or_unlisted_file():
    filename = 'raw.csv'
    body = b'temperature\n21.8'
    check = md5(body, usedforsecurity=False).hexdigest()
    link = work_artifacts.manifest_link('https://figshare.com/articles/dataset/label/99901/2')
    obj = {'id': 99901, 'version': 2, 'files': [{'name': filename, 'size': len(body), 'computed_md5': check,
                                                  'download_url': 'https://ndownloader.figshare.com/files/115678'}]}
    assert not work_artifacts.manifest(link, dict(obj, version=3), DOI)
    asset, = work_artifacts.manifest(link, obj, DOI)
    assert asset.valid(body) and not asset.valid(b'temperature\n21.9')
    obj['files'][0]['download_url'] = LAB + '/not-listed.csv'
    assert not work_artifacts.manifest(link, obj, DOI)
    pmc = 'https://pmc-oa-opendata.s3.amazonaws.com/metadata/PMC1254321.1.json'
    record = {'doi': DOI, 'is_pmc_openaccess': True,
              'media_urls': ['s3://pmc-oa-opendata/PMC1254321.1/raw.csv?md5=' + check,
                             's3://pmc-oa-opendata/PMC1254321.2/another.csv?md5=' + check]}
    assert len(work_artifacts.manifest(pmc, record, DOI)) == 1
    assert not work_artifacts.manifest(pmc, dict(record, is_retracted=True), DOI)
    assert not work_artifacts.manifest(pmc, record, '10.8888/other')


def test_only_named_affirmative_roles_and_edition_bound_xml():
    data = (f'<article><front><article-meta><article-id pub-id-type="doi">{DOI}</article-id>'
            f'<title-group><article-title>{TITLE}</article-title></title-group><contrib-group>'
            '<contrib contrib-type="author"><name><given-names>Ada</given-names><surname>West</surname></name>'
            '<role>Validation</role><role>Did not perform experiments</role></contrib>'
            '<contrib contrib-type="author"><name><given-names>Lee</given-names><surname>East</surname></name>'
            '</contrib></contrib-group></article-meta></front></article>').encode()
    result = work_pages.jats(data, DOI)
    assert result['authors'] == ['Ada West', 'Lee East']
    assert [(p['name'], p['role']) for p in result['roles']] == [('Ada West', 'Validation')]
    assert not work_pages.jats(data, '10.4444/wrong')
    assert not work_pages.jats(b'<!DOCTYPE article [<!ENTITY name "a">]>' + data, DOI)
    role = dict(name='Ada West', role='Validation', quote='Validation', url=URL, via='xml', page=None)
    doc = {'credit': {'people': [dict(name='Ada West', link='marker', affiliation='Optics Laboratory')],
                      'roles': []}, 'declarations': [role]}
    assert not paper_matching.named_roles(doc, {'role': 'author byline only'}, {'name': 'Optics Laboratory'})
    work = {'role': 'Ada West'}
    assert paper_matching.named_roles(doc, work, {'name': 'Optics Laboratory'}) == [role]
    assert not paper_matching.named_roles(doc, work, {'name': 'Other Laboratory'})
    doc['credit']['roles'] = [{**role, 'via': 'pdf', 'page': 3, 'role': 'VALIDATION.'}]
    assert len(paper_matching.all_roles(doc)) == 1


def test_team_home_page_with_link_only_doi_is_a_lead_not_a_claim(tmp_path):
    home = replace(RECORD, grade='profile', title=RECORD.name)
    publications = LAB + '/works'
    ids = work_registry.public_urls(DOI)
    fixtures = {URL: '<a href="/works">代表论文</a><a href="https://other.example.edu/">论文</a>',
                publications: f'<title>Publications</title><li>{TITLE} <a href="{ids["publisher"]}">DOI</a></li>',
                ids['openalex']: {'title': TITLE, 'doi': DOI}}
    row, doc = collect(tmp_path, fixtures, home)
    assert not doc and row['assets'][0]['title'] == TITLE and row['assets'][0]['state'] == 'lead'
    assert all(a['url'] != 'https://other.example.edu/' for a in row['attempts'])
    assert not row['document'] and not row['credits'] and work_evidence.tally([row])['full'] == 0
    fixtures[publications] = f'<li>Another article <a href="{ids["publisher"]}">DOI</a></li>'
    wrong, _ = collect(tmp_path, fixtures, home)
    assert not wrong['assets']


def test_new_inventory_deduplicates_per_team_and_rejects_private_sources():
    base = paper_store.Library()
    team = {'name': RECORD.name, 'collaborationScope': 'team', 'sources': {}, 'identitySources': []}
    sources = [{'url': URL}, {'url': URL + '/internal-note', 'grade': 'internal'}, {'url': URL + '/file.pdf'}]
    result = {'title': TITLE, 'grade': 'B', 'sources': sources}
    card = {'results': [result, result, {**result, 'grade': 'internal'}, {**result, 'grade': 'C'}]}
    registered = list(work_inventory.inventory({'lab': team, 'lab2': team}, {'lab': card, 'lab2': card},
                                               {'lab'}, base))
    assert len(registered) == 2 and registered[0].key != registered[1].key
    assert all(w.urls == (URL, URL + '/file.pdf') for w in registered)
    assert not list(work_inventory.inventory({'lab': team}, {'lab': {'results': [
        {**result, 'grade': 'internal'}, {**result, 'grade': 'C'}]}}, {'lab'}, base))


def test_backoff_and_fresh_work_priority():
    other = replace(RECORD, subject='other')
    prior = {RECORD.key: {'next': 299, 'version': RECORD.version, 'checked': 28}}
    assert work_inventory.due([RECORD, other], prior, 200) == [other]
    assert work_inventory.due([RECORD, other], prior, 300) == [other, RECORD]
    changes = replace(RECORD, urls=(*RECORD.urls, URL + '/new.pdf'))
    assert changes.key == RECORD.key and changes.version != RECORD.version
    assert work_inventory.due([changes], prior, 200) == [changes]
    row = dict(RECORD.public(), attempts=[dict(state='timeout')])
    work_inventory.reschedule(row, None, 1000)
    assert row['next'] == 4600
    work_inventory.reschedule(row, dict(row), 4600)
    assert row['next'] == 11800


def test_atomic_overlay_reuse_refresh_and_removed_source(tmp_path):
    base = paper_store.Library(info={'state': 'absent'})
    path = tmp_path / 'papers.sqlite'
    target = work_store.path_for(path)
    reader = Offline(tmp_path, {URL: article()})
    records = [RECORD, replace(RECORD, subject='second', name='第二实验室')]
    def run(**kw):
        return work_sync.run_batch(records, base, {}, target, reader, limit=0, now=100, **kw)
    batch = run()
    assert batch['processed'] == 2 and not batch['failures']
    version = work_store.signature(path)
    enhanced = work_store.overlay(base, version)
    assert len(enhanced.collection) == 2 and len(enhanced.docs) == 1 and not base.docs
    assert len(reader.seen) == 1 and reader.usage['cached'] == 1
    assert work_evidence.search(enhanced, query='第二实验室 ' + DOI, mode='added')['total'] == 1
    assert run()['processed'] == 0 and work_store.signature(path) == version
    with work_store.writer(target):
        with pytest.raises(BlockingIOError):
            run(refresh=True)
    with pytest.raises(ValueError):
        work_store.write(target, {'a': {}}, {}, {})
    assert work_store.signature(path) == version
    old, articles, _ = work_store.read(target)
    assert len(articles) == 1 and len(old) == 2
    with pytest.raises(ValueError):
        work_sync.run_batch([], base, {}, target, reader)
    records.pop()
    run()
    assert len(work_store.read(target)[0]) == 1
    target.write_bytes(b'not sqlite')
    assert work_store.overlay(base, work_store.signature(path)).collection_info['state'] == 'unreadable'


def test_temporary_failure_can_retain_a_verified_copy_but_never_after_conflict(tmp_path):
    previous, _ = collect(tmp_path, {URL: article()})
    previous['checked'] = 100
    base = paper_store.Library()
    def missing(cause, **fields):
        row = {**previous, 'document': '', 'coverage': '', 'credits': [], 'assets': [],
               'attempts': [{'via': 'source', 'state': 'ok', 'issue': cause}], **fields}
        work_sync._retain(row, previous, base)
        return row
    assert missing('timeout')['retained'] == 100
    for opts in ({'withdrawn': True}, {'ambiguous': True}, {'version': 'changed'}):
        assert not missing('timeout', **opts)['document']
    for cause in ('doi_conflict', 'title_conflict', 'title_unverified', 'digest_mismatch'):
        assert not missing(cause)['document']


def test_local_byline_is_not_an_application_or_an_external_query(tmp_path):
    ident = 'https://openalex.org/W8765491'
    paper = {'title': TITLE, 'grade': 'C', 'sources': ['open', 'doi']}
    team = dict(name='研究组', collaborationScope='team', identitySources=['open'],
                sources={'open': {'url': ident}, 'doi': {'url': 'https://doi.org/' + DOI}},
                results=[paper])
    w, = work_inventory.inventory({'id': team}, {'id': {'results': []}}, {'id'}, paper_store.Library())
    reader = Offline(tmp_path, {})
    row, doc = work_collection.Collector(reader, paper_store.Library()).collect(w)
    assert w.grade == 'profile' and row['assets'][0]['via'] == 'local' and not doc and not reader.visited
    assert row['assets'][0]['state'] == 'lead' and not row['bindings']


def test_incremental_worker_follows_actual_new_team_and_public_work(tmp_path, monkeypatch):
    """Register via the real workbench API. Only the external sites are simulated."""
    from src import task_matching, ic_judgment, discovery, research_subjects
    from src.web import ic_judgment as api
    path = tmp_path / 'subjects.sqlite'
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(path))
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(tmp_path / 'library.sqlite'))
    monkeypatch.setenv('DNEWS_PAPER_EVIDENCE_DB', str(tmp_path / 'added.sqlite'))
    monkeypatch.setenv('DNEWS_WORK_EVIDENCE_CACHE', str(tmp_path / 'public'))
    monkeypatch.setattr(ic_judgment.ic_topics, 'get_topics', lambda: [
        dict(id='rtl', name='test', status='active', events=[], overview='', follow_up='')])
    assert research_subjects.database_path() == path and discovery._path().parent == tmp_path
    pilot = task_matching.load_pilot()
    task_matching.install_subjects(pilot)
    task_matching.install_collaboration_subjects(pilot)
    original = work_sync.snapshot
    # Restrict *test* execution to the delta. All workbench inventory, stamp,
    # library paths, scheduling, document checks, and persistence are real.
    existing, _, _ = original()
    prior = {w.key for w in existing}
    def delta():
        works, mats, base = original()
        return [w for w in works if w.key not in prior], mats, base
    monkeypatch.setattr(work_sync, 'snapshot', delta)
    reader = Offline(tmp_path / 'public', {URL: article()})
    monkeypatch.setattr(work_sync, 'Fetcher', lambda *args, **kwargs: reader)
    worker = work_sync.AcquisitionWorker()
    assert worker.tick()['processed'] == 0 and worker.tick() is None
    def add(url, **updates):
        values = dict(name=RECORD.name, city='上海', unitType='university', topic='rtl', title=TITLE,
                      url=url, date='2025-11-10', grade='B', level=3, relation='complementary',
                      reason='测试记录切勿外发', route='仪器标定和试验', values={},
                      evaluation=dict(bottleneck='测试成本', breadth='公开仪器对照', enablement='实验可追溯'))
        return api.add_work('rtl', api.Work(**{**values, **updates}))['id']
    identity = add(URL)
    result = worker.tick()
    assert result and result['processed'] == 1 and not result['failures']
    lib = paper_store.current()
    row, = lib.collection.values()
    assert row['name'] == RECORD.name and row['subject'] == identity and row['coverage'] == 'full'
    assert '测试记录切勿外发' not in json.dumps(row, ensure_ascii=False)
    assert worker.tick() is None
    updated = URL + '-two'
    store(reader, updated, host_page('<p>Abstract</p>', title=TITLE + ' II', doi='10.87654/measurement02'))
    assert add(updated, subjectId=identity, title=TITLE + ' II') == identity
    result = worker.tick()
    assert result and result['processed'] == 1
    assert len(paper_store.current().collection) == 2
    assert not any('测试记录切勿外发' in u for u in reader.visited)


def test_related_source_navigation_preserves_scope_without_promoting_incomplete_proof():
    label = '测试平台与稳定性回归'
    q = paper_matching.Query(label, ())
    text = '结果显示在连续120次的回归测试中，AcmeCal 与 OptiLight 所有测试用例均正确通过。'
    action = '本文基于 AcmeCal 和 OptiLight 构建了完整的光谱检测平台。'
    doc = dict(id='d', edition='', coverage='full', url=URL, facts=[
        {**paper_facts.statement(action, 'body'), 'quote': action, 'page': 2, 'id': 'setup'},
        {**paper_facts.statement(text, 'results'), 'quote': text, 'page': 3, 'id': 'observation'}])
    ref = paper_matching.review_locator(doc, q, '通过 AcmeCal 与 OptiLight 设计了测温仪的稳定性回归测试。')
    assert not ref['direct'] and ref['page'] == 3 and ref['scope']['page'] == 2 and ref['reviewNote']
    assert not paper_matching.review_locator(doc, q, '另一项 AcmeCal 回归测试并未提供相同平台。')
    assert not paper_matching.review_locator(doc, paper_matching.Query('输出波长 > 390 nm', ()), action)


def test_new_bibliographic_entrance_reschedules_only_its_own_work():
    different = replace(RECORD, subject='another', url=LAB + '/weather', urls=(LAB + '/weather',),
                        title='Wind turbine control under stochastic perturbations')
    incoming = [dict(source=URL, title=TITLE, url=LAB + '/original.pdf')]
    original = [RECORD, different]
    changed = list(work_inventory.include_leads(original, incoming))
    current = {w.key: {'version': w.version, 'next': 100} for w in original}
    assert [w.key for w in work_inventory.due(changed, current, 50)] == [RECORD.key]
    assert list(work_inventory.include_leads(original, incoming * 2)) == changed


def test_marked_primary_edition_and_ordinary_metadata_are_not_interchangeable():
    registered = replace(RECORD, url='https://arxiv.org/abs/2907.01234v1')
    p = paper_text.Page
    source = ([p(1, f'{TITLE}\nAuthors\narXiv:2907.01234v2\nAbstract\n' + 'Observed experiment. ' * 80),
               p(2, 'Methods\nWe measured the temperature to be 34 °C. ' * 20)], 2, 'public', 'a' * 64)
    doc, error = work_documents.Documents(paper_store.Library(), {}, {}).check(
        registered, 'https://arxiv.org/pdf/2907.01234v2', source)
    assert not doc and error == 'edition_mismatch'


def test_announcement_with_technical_units_and_same_title_different_venues(tmp_path):
    citation = 'A Portable Radiometer with <5×10 -6 Signal Detection Error'
    body = f'<title>光学年会进展</title><article>课题组在IEEEX上以“光学进展（{citation}）”为题报道。</article>'
    printed = work_pages.announced(work_pages.Scan(text=body), PROJECT)
    assert len(printed) == 1 and '5x10 -6' in printed[0]
    first = {'DOI': DOI, 'title': ['8.1 ' + printed[0]], 'container-title': ['Conference Assessment (IEEEX)']}
    second = {'DOI': '10.56345/elsewhere', 'title': [printed[0]], 'container-title': ['Related Journal']}
    response = {'message': {'items': [first, second]}}
    assert len(work_registry.journal_candidates(response, printed[0])) == 2
    assert list(work_registry.journal_candidates(response, printed[0], venue_context=body)) == [DOI]
    assert not work_registry.journal_candidates(response, printed[0].replace('5x', '9x'))
    fixture = {URL: body, work_registry.crossref_title(printed[0]): response,
               work_registry.public_urls(DOI)['crossref']: {'message': first}}
    row, doc = collect(tmp_path, fixture, replace(RECORD, title=PROJECT))
    assert row['identifiers'] == [DOI] and not doc
    shared = work_pages.Scan(text='光学论文 “' + TITLE + '”。 另一项目 “' + printed[0] + '”。', collective=True)
    assert not work_pages.announced(shared, PROJECT)


def test_public_title_and_same_host_subdirectory_only(tmp_path):
    assert not work_pages.public_title(work_pages.Scan(text='Private information'), TITLE)
    assert work_pages.public_title(work_pages.Scan(text='J. Doe, ' + TITLE + ', Instrumentation.'), TITLE) == TITLE
    homepage = LAB + '/lab/'
    menu = ('<a href="papers">Publications</a><a href="https://outside.example.edu/papers">Papers</a>'
            '<a href="members">Members</a>')
    registered = replace(RECORD, team_pages=(homepage,))
    index = f'<title>Publications</title><ol><li>{TITLE}<a href="/notes.pdf">Paper</a></li></ol>'
    row, doc = collect(tmp_path, {URL: '<title>Lab project</title>', homepage: menu, homepage+'papers': index}, registered)
    reads = {a['url'] for a in row['attempts']}
    assert LAB + '/notes.pdf' in reads and work_registry.crossref_title(TITLE) in reads
    assert not doc and not any('outside' in u or 'members' in u for u in reads)


def test_partial_name_and_journal_need_reviewed_cross_reference(tmp_path):
    text = ('<title>Journal of Optical Instruments 研究进展</title><article>成果发表在 Journal of Optical Instruments。'
            '公开仪器（Portable Temperature Measurement Instrument, PTMI）完成标定。</article>')
    key = work_registry.crossref_title('Portable Temperature Measurement Instrument')
    metadata = {'DOI': DOI, 'type': 'journal-article', 'title': [TITLE],
                'container-title': ['Journal of Optical Instruments']}
    fixtures = {URL: text, key: {'message': {'items': [metadata]}},
                work_registry.public_urls(DOI)['crossref']: {'message': metadata}}
    project = replace(RECORD, title=PROJECT)
    lead = dict(url=LAB+'/file.pdf', doi=DOI, source=URL, title=PROJECT, citedTitle=TITLE)
    for extra in ([], [lead], [{**lead, 'reviewedOn': '2025-01-01', 'citedTitle': 'Some unrelated article'}]):
        row, _ = collect(tmp_path, fixtures, project, leads=extra)
        assert not row['identifiers'] and row['assets'][0]['kind'] == 'candidate'
    row, doc = collect(tmp_path, fixtures, project, leads=[dict(lead, reviewedOn='2025-01-01')])
    assert not doc and row['identifiers'] == [DOI] and row['citations'][0]['title'] == TITLE


def test_standalone_opaque_attachment_and_editorial_notice(tmp_path):
    file = docx([PROJECT, '项目成员分工', '周航：负责测试台搭建。'])
    row, doc = collect(tmp_path, {URL: file}, replace(RECORD, title=PROJECT))
    assert not doc and len(row['credits']) == 1 and row['assets'][0]['kind'] == 'roles'
    for notice in ('新闻稿', '验收工作会议', '验收公示', '会议纪要'):
        assert not work_pages.acceptance(PROJECT, f'{PROJECT} 项目验收报告 {notice}。验收结论：通过。')


def test_retraction_applies_to_the_exact_identifier_across_aliases(tmp_path):
    urls = work_registry.public_urls(DOI)
    mismatch = {'doi': '10.35412/wrong', 'is_retracted': True}
    rec, doc = collect(tmp_path, {URL: article(), urls['openalex']: mismatch})
    assert not rec['withdrawn'] and doc and rec['identifiers'] == [DOI]
    base = paper_store.Library([doc])
    b = replace(RECORD, base=doc['id'])
    row, _ = collect(tmp_path, {URL: article(), urls['openalex']: dict(mismatch, doi=DOI)}, b)
    assert row['withdrawn'] and not row['document'] and row['withdrawnIds'] == [DOI]
    alias = replace(RECORD, subject='second')
    other = {**rec, **alias.public()}
    path = tmp_path / 'papers.sqlite'
    target = work_store.path_for(path)
    work_store.write(target, {b.key: row, alias.key: other}, {}, {'state': 'ready'})
    enhanced = work_store.overlay(base, work_store.signature(path))
    assert base.docs and not enhanced.docs
    assert all(r['withdrawn'] and not r['document'] for r in enhanced.collection.values())


def test_collection_generation_rejects_tampered_record(tmp_path):
    import sqlite3
    from contextlib import closing
    path = tmp_path / 'papers.sqlite'
    side = work_store.path_for(path)
    base = paper_store.Library()
    work_sync.run_batch([RECORD], base, {}, side, Offline(tmp_path, {URL: article()}))
    with closing(sqlite3.connect(side)) as db, db:
        db.execute("UPDATE records SET payload=payload||' '")
    with pytest.raises(ValueError, match='发布批次'):
        work_store.read(side)
    assert work_store.overlay(base, work_store.signature(path)).collection_info['state'] == 'unreadable'


def test_unlabelled_pages_remain_review_only_without_abstract_or_citations():
    p = paper_text.Page
    line = 'We measured the sensor temperature to be 36 °C using a calibrated handheld instrument.'
    many = ' '.join([line] * 6)
    samples = [p(1, TITLE), p(2, 'Background in prose.'), p(3, many), p(4, 'References\n' + many)]
    facts = paper_facts.extract(samples)
    assert len(facts) == 1 and facts[0]['page'] == 3 and facts[0]['kind'] == 'unsectioned'
    assert facts[0]['values'] and not any(v.get('observed') for v in facts[0]['values'])
    assert not paper_matching.qualifies('sensor temperature', [], facts[0])
    for heading in ('Introduction', 'Abstract', 'Related work', 'References'):
        assert not paper_facts.extract([p(3, heading + '\n' + many)])
    assert not paper_facts.extract([p(3, many.replace('instrument.', 'instrument [23].'))])
    assert paper_facts.statement('The experimental results show an accuracy of 95.7% in silico.', 'results')['kind'] == 'simulation'
    setting = paper_facts.statement('We measured the temperature in silico to be 41 °C.', 'results')
    assert not setting or setting['kind'] == 'simulation'


def test_archive_directory_distinguishes_table_ranges_from_evidence(tmp_path):
    book = package({'[Content_Types].xml': '<Types/>', 'xl/workbook.xml': '<workbook/>',
                    'xl/worksheets/sheet1.xml': '<worksheet><dimension ref="A1:C32"/></worksheet>'})
    bundle = package({'readme.txt': 'instructions', 'cal/results.xlsx': book, 'cal/16.csv': 'x,t\n1,2',
                      'cal/empty.csv': '', 'license.txt': 'metadata'})
    assert work_artifacts.package(book)['sheets'] == 1
    index = work_artifacts.package(bundle)
    assert index['files'] == 5 and index['dataFiles'] == 2
    assert [a['name'] for a in index['entries']] == ['cal/results.xlsx', 'cal/16.csv']
    assert index['entries'][0]['range'] == 'A1:C32'
    metadata_only = work_artifacts.package(package({'readme.txt': 'results', 'empty.csv': ''}))
    assert not work_pages.experimental_attachment('', metadata_only)
    url = LAB + '/experiment.zip'
    row, _ = collect(tmp_path, {URL: host_page('<a href="/experiment.zip">Source Data</a>'), url: bundle})
    assert len(work_evidence.assets(row, 'supplement')) == 1
    assert work_evidence.detail(row)['assets'][0]['entries'] == index['entries']
    assert not row['document'] and not row['credits']
    lib = paper_store.Library()
    lib.collection = {row['key']: row}
    assert work_evidence.search(lib, query='results.xlsx', mode='files')['total'] == 1


def test_new_candidate_beside_existing_work_is_discoverable_but_never_lends_credit(tmp_path):
    index = 'https://api.crossref.org/works/' + DOI
    old = '10.10101/older.2025'
    public = 'https://doi.org/' + DOI
    former = 'https://doi.org/' + old
    paper = dict(title=TITLE, grade='C', sources=['doi', 'index'])
    team = dict(name=RECORD.name, collaborationScope='team', identitySources=[],
                sources={'doi': {'url': public}, 'index': {'url': index},
                         'old': {'url': former}, 'oa': {'url': 'https://openalex.org/W5789300'},
                         'private': {'url': 'https://doi.org/10.12345/private', 'grade': 'private'}},
                results=[paper, paper, {**paper, 'sources': ['old', 'oa']},
                         {**paper, 'sources': ['private', 'oa']}])
    library = paper_store.Library([dict(id='new', url=URL, title=TITLE, coverage='full',
        bindings=[{'keys': ['doi:' + DOI], 'title': TITLE}])])
    card = {'results': [dict(grade='A', title='Established work', sources=[{'url': former}])]}
    work, profile = work_inventory.inventory({'id': team}, {'id': card}, {'id'}, library)
    assert profile.key != work.key and profile.profile_entries == ((index, TITLE, DOI),)
    fetcher = Offline(tmp_path, {})
    row, doc = work_collection.Collector(fetcher, library).collect(profile)
    assert not doc and not row['document'] and not row['bindings'] and not row['credits'] and not fetcher.visited
    assert work_evidence.detail(row)['assets'][0]['publicationUrl'] == URL
    library.collection[profile.key] = row
    search = work_evidence.search(library, DOI, area='profiles')
    assert search['total'] == search['stats']['withLeads'] == search['stats']['leads'] == 1
    assert search['stats']['full'] == work_evidence.search(library)['total'] == 0
    assert work_evidence.tally([dict(row, identifiers=[DOI])])['missingWithId'] == 1
    library.docs['new']['title'] = 'Unrelated title'
    mismatch, _ = work_collection.Collector(fetcher, library).collect(profile)
    assert not work_evidence.detail(mismatch)['assets'][0].get('publicationUrl')


def test_new_publications_on_existing_laboratory_homepage_are_checked_and_deduplicated(tmp_path):
    ids = work_registry.public_urls(DOI)
    old = '10.10101/older.2025'
    former = 'https://doi.org/' + old
    home = LAB + '/home'
    card = {'results': [dict(grade='A', title='Established work', sources=[{'url': former}])]}
    team = dict(name=RECORD.name, collaborationScope='team', identitySources=['homepage'],
                sources={'homepage': {'url': home, 'grade': 'A'}})
    _, profile = work_inventory.inventory({'id': team}, {'id': card}, {'id'}, paper_store.Library())
    reader = Offline(tmp_path, {home: f'<p>Established work {former}</p><li>{TITLE} {DOI}</li>',
                                ids['openalex']: {'title': TITLE, 'doi': DOI}})
    row, _ = work_collection.Collector(reader, paper_store.Library()).collect(profile)
    assert reader.visited == [home, ids['openalex']]
    assert len(row['assets']) == 1 and row['assets'][0]['source'] == ids['publisher']
    assert not row['document'] and not row.get('credits')


def test_project_without_doi_needs_public_title_and_independent_identifier_check(tmp_path):
    page = f'<title>Project</title><p>Published as {TITLE}</p>'
    ids = work_registry.public_urls(DOI)
    alternate = '10.98765/unrelated'
    citation = dict(title=TITLE, source=URL, url=ids['publisher'], kind='citation', doi=DOI)

    def run(results, leads, *, title=TITLE, public=page):
        reader = Offline(tmp_path, {URL: public, ids['openalex']: {'doi': DOI, 'title': title},
                         work_registry.lookup_title(TITLE): {'results': results}})
        row, doc = work_collection.Collector(reader, paper_store.Library(), leads=leads).collect(RECORD)
        assert not doc and not row['document'] and not row['credits']
        return row['identifiers'], reader.visited

    record = {'doi': DOI, 'title': TITLE}
    assert run([record], [])[0] == [DOI]
    assert run([], [citation])[0] == [DOI]
    assert not run([], [citation], title='Portable instruments with mismatched results')[0]
    conflict = dict(citation, doi=alternate, url='https://doi.org/' + alternate)
    assert not run([record, {**record, 'doi': alternate}], [citation])[0]
    assert not run([], [citation, conflict])[0]
    assert not run([], [{**citation, 'source': LAB}])[0]
    assert run([], [citation], public='<p>Generic project</p>') == ([], [URL])


def test_missing_identifiers_are_filterable_without_mixing_profiles(tmp_path):
    lib = paper_store.Library()
    first = replace(RECORD, title=TITLE + ' V2')
    profile = replace(RECORD, title=RECORD.name, grade='profile')
    second = replace(RECORD, title=TITLE + ' V3')
    rows = []
    for work in (RECORD, first, second, profile):
        row, _ = work_collection.Collector(Offline(tmp_path, {}), lib).collect(work)
        rows.append(row)
        lib.collection[work.key] = row
    rows[1]['identifiers'] = [DOI]
    rows[2].update(document='existing', coverage='full', identifiers=[DOI])
    rows[3]['assets'] = [dict(kind='candidate', title=TITLE, source='https://doi.org/' + DOI)]
    numbered = work_evidence.search(lib, mode='numbered')
    assert numbered['total'] == numbered['stats']['missingWithId'] == 1
    assert numbered['results'][0]['identifiers'] == [DOI]
    assert work_evidence.search(lib, mode='missing')['total'] == 2
    assert work_evidence.search(lib, mode='unresolved')['results'][0]['key'] == RECORD.key
    assert work_evidence.search(lib, area='profiles', mode='leads')['total'] == 1
    assert not work_evidence.search(lib, mode='leads')['total']
