"""Network-free regression tests for subject identity, project credit, export and idempotence."""
import asyncio
from contextlib import closing
from datetime import date
import json
import sqlite3
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from src import analysis_connection, discovery, judgment_publications, research_subjects as subjects
from src import subject_enrichment as flow, subject_network as network
from src import subject_publications as bib, subject_sites as web
from src.web import research_subjects as api


def publication():
    doi = '10.1234/trace-2025'
    title = 'A Verified RTL Simulation Framework for Accurate Processor Trace Collection'
    abstract = 'A public testbench compares processor results across simulation frameworks and validates the trace of a full chip.'
    unit = 'Department of Engineering, Sample University, Shanghai, China'
    work = {'id': 'https://openalex.org/W71', 'doi': 'https://doi.org/' + doi, 'title': title,
            'publication_date': '2025-08-07', 'is_retracted': False, 'authorships': [],
            'abstract_inverted_index': {w: [i] for i, w in enumerate(abstract.split())}}
    cross = {'DOI': doi, 'title': [title], 'published': {'date-parts': [[2025, 8, 7]]},
             'type': 'journal-article', 'author': []}
    for idx, given in enumerate(['Jin', 'Jing']):
        work['authorships'].append({'author': {'id': 'https://openalex.org/A7' + str(idx),
            'display_name': given + ' Zhang'}, 'raw_author_name': given + ' Zhang', 'countries': ['CN'],
            'institutions': [{'id': 'https://openalex.org/I55', 'country_code': 'CN', 'display_name': 'Sample University'}],
            'raw_affiliation_strings': [unit], 'author_position': 'first' if not idx else 'last'})
        cross['author'].append({'given': given, 'family': 'Zhang', 'sequence': 'first' if not idx else 'additional',
                                'affiliation': [{'name': unit}]})
    return work, cross


PROFILE = 'https://ee.example.edu.cn/faculty/zj'
LAB = 'https://samplelab.github.io/'
INDEX = 'https://www.example.edu.cn/'
TOPIC = 'Automatic Tracing Methods for High Throughput RTL Simulation'
HOMEPAGE = ('<html><title>Jing Zhang - Sample University</title><main>Jing Zhang 教授 研究方向 处理器设计'
            '联系地址 abc@example.edu.cn 个人网站:' + LAB + ' 代表论文 ' + TOPIC +
            ' 科研项目 2025.01-2027.12：面向芯片的代码测试工具开发，国家自然科学基金，主持 '
            '2025.01-2027.12：xxx未披露项目，国家自然科学基金，主持 '
            '2025.01-2027.12：在研项目申报通知，国家自然科学基金，主持 '
            '教学项目 2025.01-2027.12：课程思政的教学教改，国家教学项目，主持</main></html>')
PROJECT = {'title': '项目结题验收', 'url': LAB, 'text': '“指令流水线评测框架”(批准号:1234567)为重点课题,该项目由示例大学承担,执行期为:2021年1月-2025年12月。'}


@pytest.fixture
def case(monkeypatch, tmp_path):
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(tmp_path / 'p.sqlite'))
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(tmp_path / 'd.sqlite'))
    monkeypatch.setenv('DNEWS_SUBJECT_ONLINE', '1')
    monkeypatch.setattr(flow.ic_topic_scope, 'names', lambda: {'rtl': 'RTL 验证'})
    monkeypatch.setattr(flow.ic_topic_scope, 'work_topics', lambda work: ['rtl'])
    monkeypatch.setattr(bib.ic_judgment, 'today', lambda: date(2026, 12, 19))
    cfg = {'model': 'fixture', 'base_url': 'https://api.deepseek.com', 'key_configured': True}
    monkeypatch.setattr(analysis_connection, 'status', lambda: cfg.copy())
    blank = {'aliases': [], 'identitySources': [], 'sources': {}, 'topics': ['rtl'], 'results': [], 'summary': ''}
    university = {**blank, 'id': 'school', 'name': '示例大学', 'kind': 'institution', 'externalId': 'I55',
                  'aliases': ['Sample University']}
    person = {**blank, 'id': 'sample', 'name': 'Jing Zhang', 'kind': 'person', 'externalId': 'A71',
              'privateNotes': 'SECRET', 'publicationInstitutionId': 'school', 'identitySources': ['faculty'],
              'sources': {'faculty': {'url': PROFILE, 'title': '教师主页'}},
              'results': [{'title': TOPIC, 'role': '署名', 'year': 2023, 'sources': []}]}
    with subjects.connect() as db, db:
        for card in [person, university]:
            db.execute('INSERT INTO subjects VALUES (?,NULL,?)', (card['id'], subjects.encode(card)))
    configuration = {'model': cfg, 'person': person, 'school': university, 'calls': [], 'prompts': [],
                     'webpage': HOMEPAGE, 'publication': publication()}

    def read(self, url, service):
        configuration['calls'].append(url)
        self.requests[service] += 1
        if service == '网站':
            if url == PROFILE:
                return configuration['webpage'].encode()
            if url == LAB:
                return b'<title>Example Lab</title><p>Jing Zhang, Sample University. Example Lab.</p>'
        if '/authors/A71' in url:
            return {'id': 'https://openalex.org/A71', 'display_name': 'Jing Zhang',
                    'ids': {'observed_orcids': configuration.get('orcids', [])}}
        if '/institutions/I55' in url:
            return {'id': 'https://openalex.org/I55', 'display_name': 'Sample University', 'homepage_url': INDEX}
        if 'openalex.org/works?' in url:
            assert 'authorships.author.id:A71' in parse_qs(urlsplit(url).query)['filter'][0]
            return {'results': [configuration['publication'][0]]}
        if 'api.crossref.org/works/' in url:
            return {'message': configuration['publication'][1]}
        return None

    async def review(prompt, **options):
        configuration['prompts'].append(prompt)
        assert 'SECRET' not in prompt and 'abc@' not in prompt
        assert options['policy_overrides']['temperature'] == 0
        payload = json.loads(prompt.split('\n', 1)[1])
        result = {k: [0] if payload[v] else [] for k, v in [('papers', '论文'), ('projects', '项目'), ('notices', '公告')]}
        return analysis_connection.CompletionText(json.dumps(result), usage={'total_tokens': 45}, elapsed_seconds=1, policy={})
    monkeypatch.setattr(network.Reader, '_read', read)
    monkeypatch.setattr(analysis_connection, 'complete', review)
    return configuration


def get_card():
    return next(c for c in subjects.catalog() if c['id'] == 'sample')


@pytest.mark.asyncio
async def test_rate_limited_retry_preserves_prior_sites_and_rejects_stale_receipts(case):
    from scripts import commit_subject_retries as retry
    from scripts import commit_subject_corpus as publish
    from scripts import audit_subject_imports as audit
    from scripts.extend_subject_evidence import byline

    ctx = flow._context('sample')
    original = flow._search(ctx)
    original['publications'] = []
    original['stats'].update(found=0, matched=0, checked=0)
    original['network']['limit'] = ['OpenAlex']
    original['warnings'].append('OpenAlex 请求受限，已停止该来源')
    original['campaignId'] = 'initial'
    await flow._review(ctx, original)
    report = flow._apply(ctx, original)['report']
    assert report['stats']['sites'] == 2 and report['stats']['projects'] == 1
    with subjects.connect() as db:
        ctx = flow._state(db, 'sample')
    raw = byline(ctx, network.Reader())
    rec = {'id': 'sample', 'signature': ctx['signature'], 'prior': 'initial', 'search': raw, 'network': raw['network']}
    old = {'id': 'sample', 'campaignId': 'initial', 'report': report}
    work, = raw['publications']
    key = audit.identifier(work)
    receipt = {'checked': '2026-12-19', 'hash': publish.digest(rec), 'decisions': {key: 'include'}}
    reviews = {key: {'accepted': True, 'field': audit.LABELS[1], 'sentence': 0}}
    for bad in (None, {**receipt, 'decisions': {}}, {**receipt, 'hash': 'stale'}):
        with pytest.raises(ValueError):
            retry.prepare(ctx['card'], old, rec, bad, reviews, {}, [])
    batch, labels, _ = retry.prepare(ctx['card'], old, rec, receipt, reviews, {}, [])
    assert work['doi'] in labels
    assert flow._apply(ctx, batch)['cached']
    with pytest.raises(flow.Changed):
        flow._apply(ctx, batch, previous={**report, 'campaignId': 'wrong'})
    applied = flow._apply(ctx, batch, previous=report)['report']
    assert applied['retryOf'] == 'initial' and applied['reviewedOffline']
    assert applied['stats']['papers'] == applied['stats']['projects'] == 1
    assert applied['stats']['newSites'] == report['stats']['newSites']
    assert applied['stats']['sites'] == 2 and not applied['network']['limit']
    assert len(get_card()['publicProfile']['sites']) == 2
    assert get_card()['privateNotes'] == 'SECRET'
    assert len(get_card()['publicProfile']['papers']) == 1
    assert len(case['prompts']) == 1
    with pytest.raises(flow.Changed):
        flow._apply(ctx, batch, previous=report)


@pytest.mark.asyncio
async def test_live_public_check_coalesces_and_caches_both_libraries(case):
    body = api.PublicCheck(subject_id='sample')
    a, b = await asyncio.gather(api.check_public_profile(body), api.check_public_profile(body))
    assert a == b and not a['cached']
    assert a['report']['stats']['inserted'] == 1
    before = len(case['calls'])
    assert (await flow.enrich('sample'))['cached']
    assert len(case['calls']) == before and len(case['prompts']) == 1
    assert a['report']['usage'] == {'calls': 1, 'total_tokens': 45}
    current = get_card()
    assert len(current['results']) == 2 and current['results'][-1]['verifiedByline']
    assert current['results'][0]['title'] == TOPIC and current['privateNotes'] == 'SECRET'
    assert current['results'][-1]['role'].startswith('Jing Zhang')
    assert {site['url'] for site in current['publicProfile']['sites']} == {LAB, PROFILE}
    assert [w['title'] for w in current['publicProfile']['projects']] == ['面向芯片的代码测试工具开发']
    assert len([c for c in subjects.catalog() if c.get('publicProfile')]) == 1
    assert next(c for c in api.catalog(basic=True) if c['id'] == 'sample')['publicCheck'] == a['report']
    with closing(discovery._connect()) as db:
        row = db.execute('SELECT payload FROM discovery_items').fetchone()
        assert json.loads(row[0])['doi'] == '10.1234/trace-2025'


@pytest.mark.asyncio
async def test_campaign_records_only_the_actual_paper_once(case):
    ctx = flow._context('sample')
    batch = flow._search(ctx)
    await flow._review(ctx, batch)
    batch['campaignId'] = 'verified-run'
    report = flow._apply(ctx, batch)['report']
    with closing(discovery._connect()) as db:
        item_id = db.execute("SELECT item_id FROM discovery_aliases WHERE identity_key=?",
                             ('paper:doi:10.1234/trace-2025',)).fetchone()[0]
    assert report['linkedWorks'] == [{'id': item_id, 'doi':'10.1234/trace-2025',
                                      'new':True, 'linkedPreprint':False}]
    assert flow.latest()['sample']['campaignId'] == 'verified-run'
    assert flow._context('sample')['cached'] == report
    with pytest.raises(flow.Changed):
        flow._apply(ctx, batch)
    assert len(get_card()['results']) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('risk', ['conflict', 'orcid', 'duplicate'])
async def test_conflict_blocks_all_writes_and_skips_model(case, risk):
    with subjects.connect() as db, db:
        if risk == 'orcid':
            case['orcids'] = ['oid1', 'oid2']
        elif risk == 'duplicate':
            db.execute("INSERT INTO subjects VALUES ('duplicate',NULL,?)", (subjects.encode({**case['person'], 'id': 'duplicate'}),))
        else:
            db.execute("INSERT INTO subject_leads VALUES ('A71','person','Jing Zhang')")
            db.execute("INSERT INTO subject_lead_reviews VALUES ('A71','2026-01-01','sample','作者编号冲突','','{}')")
    r = await flow.enrich('sample')
    assert r['report']['blocked'] and 'publicProfile' not in get_card()
    assert not case['prompts']
    if risk != 'orcid':
        assert not case['calls']


@pytest.mark.asyncio
async def test_unverified_same_name_site_and_empty_claims_do_not_establish_identity(case):
    case['webpage'] = HOMEPAGE.replace(TOPIC, 'a different paper')
    case['person']['recordBasis'] = 'bibliographic'
    with subjects.connect() as db, db:
        db.execute("UPDATE subjects SET payload=? WHERE id='sample'", (subjects.encode(case['person']),))
    await flow.enrich('sample')
    p = get_card()['publicProfile']
    assert not p['sites'] and not p['projects'] and p['papers']


@pytest.mark.asyncio
async def test_model_cannot_supply_urls_or_override_missing_authorship(case, monkeypatch):
    case['publication'][1]['author'][1]['affiliation'][0]['name'] = 'Wrong University'

    async def invent(*args, **kwargs):
        return json.dumps({'papers': [0], 'projects': [88], 'notices': [], 'link': 'https://foreign.example.org/'})
    monkeypatch.setattr(analysis_connection, 'complete', invent)
    result = await flow.enrich('sample')
    profile = get_card()['publicProfile']
    assert not profile['papers'] and not profile['projects'] and profile['sites']
    assert 'foreign.example.org' not in str(profile) and result['report']['warnings']


@pytest.mark.asyncio
async def test_offline_configuration_and_arbitrary_parameters(case, monkeypatch):
    with pytest.raises(ValidationError):
        api.PublicCheck(subject_id='sample', url='https://localhost/')
    with pytest.raises(HTTPException) as exc:
        await api.check_public_profile(api.PublicCheck(subject_id='missing'))
    assert exc.value.status_code == 404
    monkeypatch.setenv('DNEWS_SUBJECT_ONLINE', '0')
    with pytest.raises(flow.Changed):
        await flow.enrich('sample')
    assert not case['calls']


@pytest.mark.asyncio
async def test_failed_card_update_rolls_back_discovery_and_report(case):
    with subjects.connect() as db, db:
        db.execute("""CREATE TRIGGER prevent_updates BEFORE UPDATE ON subjects
                      BEGIN SELECT RAISE(ABORT, 'fail'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        await flow.enrich('sample')
    assert not flow.latest()
    with closing(discovery._connect()) as db:
        assert not db.execute('SELECT 1 FROM discovery_items').fetchone()


@pytest.mark.asyncio
async def test_concurrent_manual_change_prevents_write(case, monkeypatch):
    async def change(*args, **kwargs):
        with subjects.connect() as db, db:
            db.execute("UPDATE subjects SET payload=json_set(payload,'$.name','changed') WHERE id='sample'")
        return '{"papers":[0],"projects":[],"notices":[]}'
    monkeypatch.setattr(analysis_connection, 'complete', change)
    with pytest.raises(flow.Changed):
        await flow.enrich('sample')
    assert get_card()['name'] == 'changed' and not flow.latest()


def test_project_requires_role_for_correct_organization_and_rejects_solicitations(case):
    rows = list(web._projects(PROJECT, case['school'], False))
    assert len(rows) == 1 and rows[0]['role'] == '承担'
    assert not list(web._projects(PROJECT, {'name': '学校实验室', 'aliases': []}, False))
    assert not list(web._projects({**PROJECT, 'title': '项目申报指南'}, case['school'], False))
    assert not list(web._projects({**PROJECT, 'text': PROJECT['text'].replace('承担', '拟承担')}, case['school'], False))


def test_profile_lists_are_not_proof_of_principal_investigator(case):
    page = {'url': PROFILE, 'title': 'Jing Zhang 科研项目', 'text': '',
            'links': {PROFILE + '/projects': '自然科学基金项目：模拟电路的自动设计与验证（2025-2027）'}}
    rows = list(web._projects(page, case['person'], True))
    assert len(rows) == 1 and rows[0]['role'] == '主页列出，分工未说明'


def test_lab_byline_must_include_specific_lab_and_complete_publisher_affiliations(case):
    w, c = publication()
    alias = 'State Key Laboratory of Example'
    team = {'kind': 'team', 'name': '样例实验室', 'aliases': [alias]}
    info = {'inst': 'I55', 'orgNames': {'sampleuniversity'}}
    a = w['authorships'][0]
    a['institutions'].append({'id': 'https://openalex.org/I56', 'country_code': 'CN', 'display_name': 'University Council'})
    a['raw_affiliation_strings'] = ['State Key Lab of Example, Sample University, University Council', 'Another University']
    date_now = date(2026, 12, 19)
    published, _ = judgment_publications.verify_metadata(w, c, date_now, target_unit='I55')
    assert not bib._credit(team, info, published, w)
    c['author'][0]['affiliation'] = [{'name': n} for n in reversed(a['raw_affiliation_strings'])]
    published, _ = judgment_publications.verify_metadata(w, c, date_now, target_unit='I55')
    assert '样例实验室' in bib._credit(team, info, published, w)
    assert not bib._credit({**team, 'aliases': ['Different Lab']}, info, published, w)
    assert len(published['people'][0]['allUnits']) == 2


@pytest.mark.parametrize('url', ['file:///test', 'http://127.0.0.1/', 'http://[::1]', 'https://x.edu.cn:8443',
                                  'https://admin:pass@test.edu.cn/', 'javascript:alert(1)', 'http://a.internal/'])
def test_only_public_links(url):
    assert not network.public_url(url)


def test_person_name_must_not_be_part_of_another_name():
    person = {'kind': 'person', 'name': '张三', 'aliases': ['San Zhang']}
    assert web._named(person, '张三教授 - 北京示例大学')
    assert web._named(person, '示例大学 张三--个人主页')
    assert not web._named(person, '张三丰教授的研究方向')
    assert not web._named(person, '欧阳张三-示例大学')
    assert not web._named(person, 'Xiaosan Zhang')


@pytest.mark.asyncio
@pytest.mark.parametrize('mixed', [False, True])
async def test_reading_cost_counted_once_even_if_several_cards_share_a_call(case, monkeypatch, mixed):
    from scripts.enrich_subject_profiles import reading_usage
    from src import ic_paper_analysis
    db_path = discovery._path()
    ic_paper_analysis.initialize(db_path)
    await flow.enrich('sample')
    discovery.upsert_items([dict(title='Other paper', url='https://example.org/other', source='Journal',
                                  content_type='paper', abstract_text='An independent abstract about chip design.',
                                  verification_note='' if mixed else bib.PROFILE_NOTE)], db_path=db_path)
    monkeypatch.setattr(analysis_connection, 'credentials',
                        lambda: ({'model': 'fixture', 'base_url': 'https://api.deepseek.com'}, 'not-persisted'))

    async def respond(*args, **kwargs):
        # An invalid response costs tokens too. Retain no raw response or prompt.
        return analysis_connection.CompletionText('invalid', usage={'total_tokens': 700, 'secret': 'do-not-save'},
                                                  policy={}, elapsed_seconds=1)

    monkeypatch.setattr(analysis_connection, 'complete', respond)
    assert await ic_paper_analysis.process_next(db_path)
    with closing(discovery._connect()) as db:
        rows = db.execute('SELECT item_ids,usage FROM ic_paper_reading_usage').fetchall()
        assert len(rows) == 1 and len(json.loads(rows[0][0])) == 2
        assert json.loads(rows[0][1]) == {'total_tokens': 700}
    summary = reading_usage()
    label = '含其他论文的混合批次，整批用量' if mixed else '仅补库论文'
    assert summary['按批统计'][label]['fixture'] == {'调用次数': 1, 'total_tokens': 700}


@pytest.mark.asyncio
async def test_removed_paper_cannot_be_restored_while_adding_projects(case):
    w, _ = case['publication']
    with closing(discovery._connect()) as db, db:
        db.execute('BEGIN')
        discovery.upsert_in_transaction(db, [{
            'content_type': 'paper', 'title': w['title'], 'url': w['doi'],
            'doi': w['doi'].split('doi.org/')[1], 'published_at': w['publication_date'], 'source': 'source',
        }], 'collected')
        item_id = db.execute('SELECT id FROM discovery_items').fetchone()[0]
    discovery.remove_items([item_id], '不再收录')
    result = await flow.enrich('sample')
    assert result['report']['stats']['papers'] == 0
    assert get_card()['publicProfile']['projects'] and not get_card()['publicProfile']['papers']
    with closing(discovery._connect()) as db:
        assert not db.execute('SELECT 1 FROM discovery_items').fetchone()


def test_derive_institution_from_known_doi_requires_publisher_and_full_name(case):
    w, cross = case['publication']
    person = case['person']
    person['sources']['record'] = {'url': w['doi']}
    person['results'] = [{'title': w['title'], 'sources': ['record'], 'role': '署名 Sample University'}]
    class Client:
        def api(self, url):
            return w if url.startswith(bib.OA) else {'message': cross}
    assert bib._from_previous_paper(person, {}, 'A71', Client())['externalId'] == 'I55'
    assert not bib._from_previous_paper(person, {}, 'A70', Client())
    cross['author'][1]['affiliation'] = [{'name': 'Another University'}]
    assert not bib._from_previous_paper(person, {}, 'A71', Client())


def test_previous_verified_school_id_is_used_without_rewriting_card(case):
    with subjects.connect() as db, db:
        db.execute("UPDATE subjects SET payload=json_remove(payload,'$.externalId') WHERE id='school'")
        db.execute("INSERT INTO subject_leads VALUES ('I55','institution','Sample University')")
        db.execute("INSERT INTO subject_lead_reviews VALUES ('I55','2026-01-01','school','','','{}')")
        assert flow._state(db, 'sample')['family']['school']['externalId'] == 'I55'
        db.execute("UPDATE subject_lead_reviews SET issue='单位待核' WHERE lead_id='I55'")
        assert 'externalId' not in flow._state(db, 'sample')['family']['school']
    assert not next(c for c in subjects.catalog() if c['id'] == 'school').get('externalId')


def test_same_model_documents_ignore_unchosen_rows_only():
    from src import judgment_team_fit as fit
    sources = {str(i): {'registered': False, 'origin': False, 'domestic': True, 'title': str(i)}
               for i in range(1, 22)}
    service = {'model': 'test', 'base_url': 'https://example.org'}
    first, old = fit._input_keys(service, {'title': 'log'}, 'rtl', sources)
    sources['17']['title'] = 'other'
    second, changed = fit._input_keys(service, {'title': 'log'}, 'rtl', sources)
    assert first == second and old != changed
    sources['17']['origin'] = True
    assert first != fit._input_keys(service, {'title': 'log'}, 'rtl', sources)[0]
    sources['17']['origin'] = False
    sources['1']['title'] = 'relevant change'
    assert first != fit._input_keys(service, {'title': 'log'}, 'rtl', sources)[0]


def test_web_private_dns_and_cross_domain_redirects_never_followed(monkeypatch):
    monkeypatch.setattr(network.socket, 'getaddrinfo', lambda *a, **kw: [(None, None, None, '', ('127.0.0.1', 443))])
    reader = network.Reader()
    assert not reader.html('https://www.example.edu.cn/')
    assert not reader.requests
    class Redirect:
        def html(self, url):
            assert url == PROFILE
            return 'https://outside.test.org/'
    assert not web._page(Redirect(), PROFILE)


@pytest.mark.asyncio
async def test_no_model_does_not_publish_unreviewed_projects(case):
    case['model']['key_configured'] = False
    reply = (await flow.enrich('sample'))['report']
    assert reply['usage']['calls'] == 0
    assert reply['stats']['projects'] == 0 and reply['stats']['papers'] == 1
    assert '未配置模型' in reply['warnings'][0]


@pytest.mark.asyncio
async def test_late_user_edit_invalidates_cache_and_does_not_duplicate_profile(case):
    await flow.enrich('sample')
    with subjects.connect() as db, db:
        db.execute("UPDATE subjects SET payload=json_set(payload,'$.summary','hello') WHERE id='sample'")
    new = await flow.enrich('sample')
    assert not new['cached'] and new['report']['stats']['inserted'] == 0
    profile = get_card()['publicProfile']
    assert len(profile['projects']) == 1 and len(profile['sites']) == 2 and len(profile['papers']) == 1
    assert get_card()['summary'] == 'hello'
