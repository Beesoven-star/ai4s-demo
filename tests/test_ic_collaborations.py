"""Integration and evidence-boundary tests for reviewable IC visit recommendations."""
from datetime import date
from copy import deepcopy
import re

import pytest

from src import ic_collaborations as links, ic_judgment as store, ic_visits, ic_topic_scope
from src.web import ic_judgment as api


TODAY = date(2026, 12, 17)
DOI = '10.1234/test-a2'
URL = 'https://doi.org/' + DOI


def catalog():
    return {key: {'id': key, 'name': '实验室' + key, 'collaborationScope': 'team', 'aliases': ['Lab ' + key],
                  'kind': 'team', 'city': '上海', 'topics': ['rtl'], 'country': '中国'}
            for key in ('alpha', 'beta', 'gamma')}


def graph():
    paper = {'id': 'source', 'title': 'LLM for RTL', 'date': '2026-10-01', 'url': URL, 'kind': 'paper',
             'assignments': [{'id': 'rtl'}], 'keys': ic_topic_scope.source_keys(URL), 'authorships': [],
             'review': '', 'evidence_text': 'Verilog'}
    assignments = {i: {'id': i, 'scope': 'team', 'name': r['name'], 'role': '论文署名',
                       'authorKeys': [i]} for i, r in catalog().items()}
    return {'source': paper}, {}, {'source': assignments}


def candidate():
    return links.discover(graph(), catalog(), set(catalog()))['doi:' + DOI]


def form(**overrides):
    lead = candidate()
    return api.StudyReview(**{
        'studyId': lead['studyId'], 'signature': lead['signature'], 'previous': 'pending', 'status': 'confirmed',
        'track': 'design', 'topic': 'rtl', 'checked': True, 'aiUse': '双方研究用大模型生成 RTL 并验证设计。',
        'question': '能够现场展示一次仿真失败后的修正吗？',
        'parties': [{'id': i, 'author': i + ' Chen', 'affiliation': 'Lab ' + i} for i in ('alpha', 'beta')],
        **overrides,
    }).model_dump()


def test_reviewed_pairs_are_traceable_and_version_specific():
    studies = links.reviewed()
    assert studies
    for key, paper in studies.items():
        assert set(paper['topics']) <= ic_topic_scope.names().keys()
        assert links.matches(paper['url'], paper)
        assert links.matches(paper['bylineUrl'], paper)
        assert not links.EXCLUDED.search(paper['title'])
        assert not ic_visits.INTENT.search(paper['title'])
        assert not any('@' in p['affiliation'] for p in paper['parties'])
        assert key == links.study_id(paper['url'])
    tokenstack = studies['arxiv:2605.05639']
    assert links.matches('https://arxiv.org/abs/2605.05639v2#S7', tokenstack)
    assert not links.matches('https://arxiv.org/abs/2605.05639v1', tokenstack)
    assert not links.matches('https://arxiv.org/html/2605.05639v1#S7', tokenstack)
    assert not links.matches('https://arxiv.org/html/2605.99999v2', tokenstack)


def test_peer_reviewed_coauthors_count_once_per_study(tmp_path):
    db = tmp_path / 'people.sqlite'
    lead = candidate()
    before = store.partnerships([], catalog(), graph(), path=db)
    assert before['alpha'] and not any(p['ai'] for p in before['alpha'])
    body = form()
    body['parties'].append({'id': 'gamma', 'author': 'gamma Cao', 'affiliation': 'Lab gamma'})
    links.save_review(lead, body, TODAY, db)
    after = store.partnerships([], catalog(), graph(), path=db)
    assert len(after['alpha']) == 2 and all(p['ai'] for p in after['alpha'])
    work = {'title': lead['title'], 'date': lead['date'], 'grade': 'C',
            'formalTopics': ['rtl', 'chiplet'], 'sources': [{'url': URL, 'grade': 'C'}]}
    card = {'results': [work], 'partners': after['alpha']}
    ranked = links.visit_works(card)
    assert ranked[0]['grade'] == 'C' and ranked[0]['formalTopics'] == ['rtl']
    assert work['formalTopics'] == ['rtl', 'chiplet'] and 'visitStudy' not in work
    tier, why, sources = ic_visits.qualify(catalog()['alpha'], after['alpha'], ranked, {'rtl'}, TODAY, True)
    assert tier == 'priority' and len(sources) == 1 and sources[0]['grade'] == 'B'
    assert '大模型' in why and len(sources[0]['parties']) == 3
    assert ic_visits.qualify({}, after['alpha'], ranked, {'chiplet'}, TODAY, True)[0] == 'other'
    unrelated = [{**work, 'sources': [{'url': 'https://doi.org/10.1234/other', 'grade': 'C'}]}]
    assert ic_visits.qualify({}, after['alpha'], unrelated, {'rtl'}, TODAY, False)[0] == 'other'
    # The decision is scoped to this workspace and exact byline snapshot.
    assert not links.saved_reviews(tmp_path / 'public.sqlite')
    changed = graph()
    changed[0]['source']['title'] += ' (updated)'
    assert not any(p['ai'] for p in store.partnerships([], catalog(), changed, path=db)['alpha'])
    with pytest.raises(ValueError, match='状态'):
        links.save_review(lead, body, TODAY, db)
    links.save_review(lead, form(previous='confirmed', status='pending'), TODAY, db)
    assert not any(p['ai'] for p in store.partnerships([], catalog(), graph(), path=db)['alpha'])


@pytest.mark.parametrize('field,value', [
    ('checked', False), ('topic', 'pim'), ('signature', '0' * 64), ('aiUse', '双方共同撰写了一篇署名论文。'),
])
def test_confirmed_is_not_a_checkbox_or_a_topic_match(field, value):
    with pytest.raises(ValueError):
        links.decide(candidate(), form(**{field: value}), TODAY)


def test_reject_ambiguous_attribution_or_wrong_publisher():
    lead = candidate()
    body = form()
    assert links.decide(lead, body, TODAY)['status'] == 'confirmed'
    with pytest.raises(ValueError, match='冲突'):
        links.decide({**lead, 'conflict': True}, body, TODAY)
    for name, value in [('author', 'Chen, alpha'), ('affiliation', 'Lab alpha'), ('id', 'outside')]:
        wrong = deepcopy(body)
        wrong['parties'][1][name] = value
        with pytest.raises(ValueError):
            links.decide(lead, wrong, TODAY)
    publication = {'DOI': DOI, 'title': [lead['title']], 'author': [
        {'given': 'alpha', 'family': 'Chen', 'affiliation': [{'name': 'Lab alpha, me@example.test'}]},
        {'given': 'beta', 'family': 'Chen', 'affiliation': [{'name': 'Lab beta'}]}]}
    for mismatch in [{'DOI': DOI+'1'}, {'title': ['unrelated paper']}, {'update-to': ['withdrawn']}]:
        assert not links.publication_authors(lead, publication | mismatch)
    lead['authors'] = links.publication_authors(lead, publication)
    assert len(lead['authors']) == 2 and '@' not in str(lead['authors'])
    assert links.decide(lead, body, TODAY)['paper']['url'] == URL
    body['parties'][0]['affiliation'] = 'Unrelated School'
    with pytest.raises(ValueError, match='出版记录'):
        links.decide(lead, body, TODAY)


def test_lead_is_not_a_mention_or_one_team_with_two_authors():
    g = graph()
    rows = catalog()
    for updates in [{'kind': 'news'}, {'title': 'Withdrawn LLM'}, {'title': 'ordinary measurement', 'evidence_text': ''}]:
        altered = deepcopy(g)
        altered[0]['source'].update(updates)
        assert not links.discover(altered, rows, set(rows))
    for key in ('alpha', 'beta'):
        rows[key].update(collaborationScope='person', publicationInstitutionId='gamma')
    assert not links.discover(g, rows, set(rows))


def test_preprints_are_distinguishable_and_unrelated_news_does_not_change_order():
    published = {'sources': [{'studyId': 'doi:one', 'grade': 'B', 'date': '2025'}], 'latest': '2025'}
    preprint = {'sources': [{'studyId': 'arxiv:one', 'grade': 'B', 'date': '2026'}], 'latest': '2026'}
    assert ic_visits.visit_order(published, 'priority') > ic_visits.visit_order(preprint, 'priority')
    assert ic_visits.visit_order(published, 'priority') == ic_visits.visit_order({**published, 'latest': '2026'}, 'priority')


def test_department_needs_department_affiliation_and_double_signer_is_blocked():
    card = {'scope': 'unit', 'name': '甲大学计算机系', 'aliases': ['Department of Computing, Alpha University']}
    assert not links.attribution_allowed(card, {'affiliation': 'Alpha University'})
    assert links.attribution_allowed(card, {'affiliation': 'Alpha University, Department of Computing'})
    lead, body = candidate(), form()
    entries = [{k: p[k] for k in ('author', 'affiliation')} for p in body['parties']]
    entries.append({'author': 'alpha Chen', 'affiliation': 'Lab beta'})
    with pytest.raises(ValueError, match='重叠'):
        links.decide(lead | {'authors': entries}, body, TODAY)
    parties = [{'scope': 'person', 'name': x, 'aliases': []} for x in ['Amy', 'Bob']]
    raw = [{'name': x, 'affiliations': ['One Lab']} for x in ['Amy', 'Bob']]
    assert '同一单位' in links._blocker(parties, [], False, raw)
    raw[1]['affiliations'] = ['Another Lab']
    assert not links._blocker(parties, [], False, raw)


def test_review_source_refresh_only_includes_public_paper_ids(monkeypatch):
    from scripts import refresh_ic_visit_bylines as updater
    monkeypatch.setattr(updater.time, 'sleep', lambda _: None)
    requested = []
    def fetch(url):
        requested.append(url)
        return {'message': {'DOI': DOI, 'title': ['LLM for RTL'], 'author': [
            {'given': 'Yun', 'family': 'Wu', 'affiliation': [{'name': 'School of Computing'}]}]}}
    lead = candidate()
    data = {lead['studyId']: lead, 'arxiv:2605.05639': lead, 'doi:10.1109/wrong': lead | {'conflict': True}}
    result = updater.refresh(data, {}, 3, fetch, TODAY)
    assert requested == ['https://api.crossref.org/works/' + DOI]
    assert list(result) == [lead['studyId']]
    assert result[lead['studyId']]['authors'] == [{'author': 'Yun Wu', 'affiliation': 'School of Computing'}]


def test_visit_pdf_keeps_the_question_and_supports_previous_four_column_lists():
    import pypdfium2

    for purpose in ('', '<td>RTL 覆盖率如何验证？</td>'):
        html = ('<h1>拜访清单</h1><table><tr><td>研究室</td>' + purpose +
                '<td>上海</td><td>作者</td><td>经办</td></tr></table>')
        result = api.download_pdf(api.PdfExport(name='拜访清单', html=html, layout='visit-list'))
        with pypdfium2.PdfDocument(result.body) as pdf:
            text = pdf[0].get_textpage().get_text_range()
        assert '研究室' in text and '上海' in text and '经办' in text
        assert ('RTL' in text and '覆盖率' in text) == bool(purpose)


def test_meeting_brief_starts_each_new_visit_on_a_new_page():
    body = '<h1>会见准备材料</h1><h2>甲研究院</h2><p>合作依据</p><h3>问题</h3><p>复测方法</p><h2>乙团队</h2><p>比较条件</p>'
    output = api.download_pdf(api.PdfExport(name='会见准备材料', html=body, layout='meeting-brief'))
    assert len(re.findall(rb'/Type\s*/Page\b', output.body)) == 2
