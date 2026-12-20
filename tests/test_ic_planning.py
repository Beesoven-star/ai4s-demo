"""Evidence windows, conservative triage, privacy and atomic task handoff."""
from datetime import date
import json
import re

from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from src import discovery, ic_judgment, ic_planning as planning, ic_topic_scope
from src.web import ic_judgment as api


@pytest.fixture
def library(tmp_path, monkeypatch):
    db = tmp_path / 'news.sqlite'
    monkeypatch.setenv('DNEWS_RESEARCH_DOMAIN', 'ic')
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(db))
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(tmp_path / 'subjects.sqlite'))
    monkeypatch.setattr(ic_judgment, 'today', lambda: date(2027, 2, 28))
    return db


def article(day, title, host='one.test', genre='署名报道', kind='news'):
    return dict(content_type=kind, source=host, title=title, published_at=day, news_genre=genre,
                url=f'https://{host}/{day}/{title.split()[0]}')


def seed(db):
    return discovery.upsert_items([
        article('2027-02-28', 'HBM controller validation'),
        article('2027-02-25', 'High Bandwidth Memory HBM access in GPUs', 'two.test'),
        article('2027-02-21', 'HBM chips are in the news again'),
        article('2027-02-24', 'HBM banner content', 'three.test', '赞助'),
        article('2027-03-01', 'HBM bandwidth forecast', 'future.test'),
        article('2027-01-30', 'HBM vendors meet customers'),
        article('2027-01-29', 'HBM update on new products'),
        article('2027-02-25', 'Novel HBM controller architecture', 'paper.test', kind='paper'),
    ], origin='collected', db_path=db)


def hbm(days=7):
    return next(row for row in planning.board(days)['rows'] if row['topic'] == 'hbm')


def form(row, **kwargs):
    return api.PlanningTask(days=7, version=row['version'], title=row['title'], goal=row['route'],
                            criteria=row['criteria'], **kwargs)


def test_resources_match_scope():
    plans, refs = map(planning._read_json, (planning.PLANS, planning.REFERENCES))
    assert len(plans) == len({r['topic'] for r in plans})
    assert set(planning.SEARCH) == set(planning.TECHNICAL) == set(ic_topic_scope.names()) == {r['topic'] for r in plans}
    for r in plans:
        re.compile(r['pattern'])
        re.compile(planning.TECHNICAL[r['topic']])
        assert set(r['refs']) <= refs.keys()
        assert 3 <= len(set(r['criteria'])) <= 5 and all(len(c) <= 160 for c in r['criteria'])
    assert all(url.startswith('https://') and use for title, url, use in refs.values())


def test_agenda_can_append_bookmarked_proposals():
    html = '<h1>部署简报</h1><h2>小范围验证 · 硅光</h2><p>先核对基线。</p><h1>硅光</h1><p>条件与指标</p>'
    packet = api.download_pdf(api.PdfExport(name='会议材料', html=html, layout='planning-pack'))
    assert packet.media_type == 'application/pdf'
    assert len(re.findall(rb'/Type\s*/Page\b', packet.body)) == 2
    assert b'/Outlines' in packet.body and b'/Dest ' in packet.body
    legacy = api.download_pdf(api.PdfExport(name='简报', html=html, layout='meeting-brief'))
    assert len(re.findall(rb'/Type\s*/Page\b', legacy.body)) == 1


def test_two_windows_and_hotspot_exclusions(library):
    seed(library)
    week = hbm()
    assert week['current']['events'] == 2
    assert week['current']['media'] == 2
    assert week['previous']['events'] == 1
    assert week['technicalPapers'] == 1 and week['status'] == 'verify'
    assert week['delta'] is None and week['trend'] == '样本不足'
    month = hbm(30)
    assert month['current']['events'] == sum(month['current']['thirds']) == 4
    assert month['previous']['events'] == 1
    assert 'future.test' not in str(month) and 'three.test' not in str(month)
    with pytest.raises(HTTPException):
        api.planning(14)


def test_growth_can_mask_loss_of_share():
    label, delta = planning._trend({'events': 6}, {'events': 4}, {'events': 150, 'covered': 30},
                                    {'events': 50, 'covered': 30}, 30)
    assert label == '占比下降' and delta == -4


def test_common_media_are_applied_to_both_numerator_and_denominator(library):
    seed(library)
    week = planning.board(7)
    row = hbm()
    # two.test entered this week. Its report should not enter the like-for-like set.
    assert week['current']['media'] == 2 and week['previous']['media'] == 1
    assert week['current']['common'] == {'media': 1, 'events': 1, 'covered': 1}
    assert week['previous']['common']['events'] == 1
    assert row['current']['common'] == row['previous']['common'] == 1
    assert row['commonDelta'] is None and row['commonTrend'] == '样本不足'
    assert sum(bool(e.get('highlight')) for e in row['events']) == 1


def test_background_reports_do_not_count_as_controller_evidence():
    pattern = re.compile(planning.TECHNICAL['memory-devices'], re.I)
    assert not pattern.search('HBF used in place of DRAM to lower GPU latency')
    assert pattern.search('DRAM interference between conflicting reads and writes')
    assert pattern.search('比较 DRAM 内存控制器的两种调度策略')


def test_finance_headlines_cannot_supply_recency_or_a_second_source(library):
    discovery.upsert_items([
        article('2027-02-28', 'HBM controller vendor raises more funding', 'finance.test'),
        article('2027-02-18', 'HBM controller measurements', 'lab.test'),
        article('2027-02-15', 'HBM bandwidth in large GPU clusters', 'lab.test'),
        article('2027-02-12', 'New HBM controller architecture', 'paper.test', kind='paper'),
    ], origin='collected', db_path=library)
    row = hbm(30)
    assert row['current']['media'] == 2 and row['current']['events'] == 3
    assert row['current']['candidate'] == {'events': 2, 'media': 1, 'days': 2, 'latest': '2027-02-18'}
    assert row['status'] == 'evidence' and row['technicalPapers'] == 1
    assert any('近七天' in g for g in row['gaps']) and any('另一家媒体' in g for g in row['gaps'])
    assert row['events'][0]['business'] and not row['events'][0]['technical']


def test_one_event_two_media_missing_paper_and_stale_evidence():
    counts = dict(events=1, media=2, days=2, latest='2027-02-20', technical=1)
    papers = [{'technical': True}]
    assert planning._decision(counts, papers, '2027-02-14')[0] == 'evidence'
    assert planning._decision(counts | {'events': 2, 'media': 1}, papers, '2027-02-14')[0] == 'evidence'
    assert planning._decision(counts | {'events': 2}, papers, '2027-02-21')[0] == 'evidence'
    assert planning._decision(counts | {'events': 2}, [], '2027-02-14')[0] == 'evidence'
    assert planning._decision(counts | {'events': 2, 'technical': 0}, papers, '2027-02-14')[0] == 'evidence'
    assert planning._decision(counts | {'events': 0}, papers, '2027-02-14')[0] == 'watch'


def test_empty_library_never_promotes_seeded_events(library):
    rows = planning.board()['rows']
    assert rows and all(r['status'] == 'watch' for r in rows)
    with pytest.raises(HTTPException):
        api.create_planning_task('hbm', form(hbm()))


def test_topic_changes_invalidate_plans_and_respect_exclusions(library):
    seed(library)
    row = hbm()
    item = row['events'][0]['reports'][0]['id']
    ic_topic_scope.save_material_review(item, [], '已复核，排除', library)
    assert hbm()['status'] == 'evidence'
    assert planning.board(7)['current']['excluded'] == 1
    assert not planning.board(7)['current']['unassigned']
    with pytest.raises(HTTPException, match='更新'):
        api.create_planning_task('hbm', form(row))


def test_public_analysis_reads_no_private_records(library, monkeypatch):
    seed(library)
    api.save_planning_review('hbm', api.PlanningReview(version=0, demand='PRIVATE_MARKER'))
    monkeypatch.setattr(planning.research_subjects, 'connect', lambda *a: pytest.fail('subject db access'))
    data = planning.analyze(7, library, public=True)
    assert 'PRIVATE_MARKER' not in json.dumps(data)
    assert not data['totals']['extra']
    for row in data['rows']:
        assert 'review' not in row and 'tasks' not in row
        assert all(p['local'] and not p['subjects'] for p in row['papers'])


def test_hold_stale_update_release_and_handoff(library):
    seed(library)
    prior = hbm()
    with pytest.raises(ValidationError):
        api.PlanningReview(version=0, hold=True)
    state = api.PlanningReview(version=0, demand='private need', constraint='no data', hold=True)
    api.save_planning_review('hbm', state)
    assert hbm()['status'] == 'hold'
    with pytest.raises(HTTPException):
        api.save_planning_review('hbm', state)
    with pytest.raises(HTTPException):
        api.create_planning_task('hbm', form(hbm()))
    api.save_planning_review('hbm', api.PlanningReview(version=1, demand='private need'))
    with pytest.raises(HTTPException):
        api.create_planning_task('hbm', form(prior))
    row = hbm()
    result = api.create_planning_task('hbm', form(row))
    assert result['planning']['news'] and result['planning']['papers']
    assert result['planning']['total'] == 2 and result['planning']['priorTotal'] == 1
    assert result['planning']['commonTrend'] == '样本不足'
    example = next(e for e in row['events'] if e.get('highlight'))
    assert result['planning']['news'][0]['id'] == example['reports'][0]['id']
    assert 'private need' not in str(result)
    assert hbm()['status'] == 'linked' and not ic_judgment.in_progress_tasks()
    assert ic_judgment.task_config(result['id'])['owners'] == []
    with pytest.raises(HTTPException):
        api.create_planning_task('hbm', form(hbm()))
    with pytest.raises(ValueError, match='已有'):
        ic_judgment.create_task({'topic': 'hbm', 'owners': [], 'goal': 'test', 'title': 'different title',
                                'criteria': row['criteria']}, planning=result['planning'])
    assert ic_judgment.delete_task(result['id'])
    assert hbm()['status'] == 'verify'


def test_new_tracker_must_have_shared_evidence(library, monkeypatch):
    seed(library)
    row = hbm()
    item = row['events'][0]['reports'][0]
    tracker = dict(id='auto-new', name='新问题', status='active', question='是否已验证？',
                   events=[dict(sources=[item], title='新进展', date='2027-02-28', id='first', boundary='仅披露计划')])
    current = planning.ic_topics.get_topics
    monkeypatch.setattr(planning.ic_topics, 'get_topics', lambda *a, **kw: [*current(*a, **kw), tracker])
    planning._analysis.cache_clear()
    row = hbm()
    assert row['leads'][0]['current'] == 1
    with pytest.raises(HTTPException):
        api.create_planning_task('hbm', form(row, lead='nonexistent'))
    request = form(row, lead='auto-new')
    request.title = '独立的线索补证'
    task = api.create_planning_task('hbm', request)
    assert task['planning']['news'][0]['id'] == item['id']
    assert not task['planning']['papers'] and task['planning']['status'] == '线索补证'
    assert hbm()['status'] == 'verify'
    api.create_planning_task('hbm', form(hbm()))
    assert hbm()['status'] == 'linked'


def test_supplement_is_opt_in_bounded_and_not_evidence(library, monkeypatch):
    seed(library)
    calls = []
    planning._lookup.cache_clear()
    api.save_planning_review('hbm', api.PlanningReview(version=0,demand='private term'))
    prior = hbm()['version']
    entry = {'DOI': '10.1234/paper', 'title': ['HBM bandwidth for GPU inference'], 'type': 'journal-article',
             'published': {'date-parts': [[2025, 3]]}}

    def fake_get(url):
        calls.append(url)
        return {'message': {'items': [entry, entry, {}, entry | {'DOI': 'bad'},
                 entry | {'DOI':'10.1234/dup','title':['Novel HBM controller architecture']},
                 entry | {'DOI':'10.1234/context','title':['HBM controller market']},
                 entry | {'DOI':'10.1234/later','title':['HBM GPU inference 2'],'published':{'date-parts':[[2028]]}}]}}

    monkeypatch.setattr(planning.judgment_verification, '_get', fake_get)
    result = api.supplement_planning('hbm')
    assert len(result['papers']) == 1 and result['papers'][0]['date'] == '2025-03'
    assert 'private' not in calls[0] and calls[0].startswith('https://api.crossref.org/works?')
    assert hbm()['version'] == prior
    assert api.supplement_planning('hbm') == result and len(calls) == 1
    with pytest.raises(HTTPException):
        api.supplement_planning('unlisted')
    planning._lookup.cache_clear()
    monkeypatch.setattr(planning.judgment_verification, '_get', lambda _: (_ for _ in ()).throw(OSError()))
    assert api.supplement_planning('hbm')['warning']
