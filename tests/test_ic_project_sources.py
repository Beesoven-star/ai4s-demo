from pathlib import Path
from hashlib import sha256
import json

from bs4 import BeautifulSoup
import pytest

from scripts import collect_ic_project_funding as funding, collect_ic_project_lists as sources
from src import subject_projects as projects


def test_crossref_checks_doi_and_does_not_requery(tmp_path, monkeypatch):
    data = {'queue': [{'doi': '10.1234/abc', 'phase': 0, 'ids': ['h1']}],
            'total': 1, 'cardsWithDoi': 1}
    work = {'DOI': '10.1234/ABC', 'title': ['A chip'],
            'funder': [{'name': 'NSFC', 'award': ['62222222', '62222222']}]}
    calls = []

    def get(url):
        calls.append(url)
        return 200, {}, json.dumps({'message': work}).encode()

    monkeypatch.setattr(funding, 'public_get', get)
    monkeypatch.setattr(funding.time, 'sleep', lambda *args: None)
    funding.collect(tmp_path, data)
    funding.collect(tmp_path, data)
    assert calls == ['https://api.crossref.org/works/10.1234/abc']
    assert funding.references(tmp_path, data)['stats']['mentions'] == 1
    with pytest.raises(ValueError):
        funding.compact(work, {'doi': '10.5555/no'})


def test_rgc_relative_paths_right_leaders_no_autowrite(tmp_path, monkeypatch):
    base = sources.RGC.format('nsfc_crs')
    page = base.removesuffix('.html') + '/list_award_e2025.html'
    index = '<html><a href="funded_research/list_award_e2025.html">2025</a></html>'
    row = ('<html><table><tr><td>CRS_CityU001/25</td><td>集成电路验证</td>'
           '<td>张乙教授 / 大学乙</td><td>合作院系</td><td>张甲教授 / 大学甲</td></tr></table></html>')
    receipt = {base: index, page: row, page.replace('/eng/', '/chs/'): row}
    (tmp_path / 'docs').mkdir()
    for url, body in receipt.items():
        (tmp_path / 'docs' / sha256(url.encode()).hexdigest()).write_text(body, encoding='utf-8')
    monkeypatch.setattr(sources, 'public_get', lambda *_: pytest.fail('offline'))
    result = list(sources.joint(sources.Documents(tmp_path, False)))
    assert [(r['side'], r['pi'], r['org']) for r in result] == [
        ('内地', '张甲', '大学甲'), ('香港', '张乙', '大学乙')]
    assert all(r['decision'] == 'candidate' for r in result)
    with pytest.raises(ValueError):
        projects.validate_list(result)


def test_nmdc_reads_deliverable_not_just_title():
    text = ('项目名称： 专用计算系统 项目编号： 2022YFB4501000 项目类别： 计算 '
            '项目负责人： 张甲 项目承担单位： 研究院 实施周期： 2023-03 至 2026-02 成果信息 芯粒架构与处理器')
    url = sources.NMDC
    row = sources.nmdc_row(BeautifulSoup(text, 'html.parser'), url)
    assert row['grantId'] == '2022YFB4501000' and row['org'] == '研究院'
    assert row['decision'] == 'candidate'
    assert not sources.nmdc_row(BeautifulSoup(text.replace('专用计算系统', '微流控芯片'), 'html.parser'), url)
    assert not sources.nmdc_row(BeautifulSoup(text.replace('2022YFB4501000', 'X'), 'html.parser'), url)
    assert not sources.related('面向干细胞分化的单细胞阵列芯片')
    assert not sources.related('Organ-on-a-chip 生物芯片')
    assert sources.related('面向高密度射频前端的集成电路')


def test_cache_stops_on_throttle_and_blocks_unrelated_host(tmp_path, monkeypatch):
    sent = []

    def denied(url):
        sent.append(url)
        return 429, {}, b''

    monkeypatch.setattr(sources, 'public_get', denied)
    docs = sources.Documents(tmp_path, True)
    assert docs.get(sources.NMDC, 'test') is None
    assert docs.get(sources.NMDC, 'test') is None
    assert sent == [sources.NMDC]
    with pytest.raises(ValueError):
        docs.get('https://example.test/dcs/front/project/list', 'test')


def test_archive_is_valid_and_has_no_ambiguous_roles():
    rows = funding.read(Path(__file__).resolve().parents[1] / 'resources/ic_project_awards_20261220.json')
    projects.validate_list(rows)
    assert not any(r['decision'] != 'awarded' for r in rows)
    assert len({(projects.award_key(r), r.get('side', '')) for r in rows}) == len(rows)


def test_later_dates_agree_for_person_and_host_without_replacing_unrelated_dates():
    rows = funding.read(Path(__file__).resolve().parents[1] / 'resources/ic_project_awards_20261220.json')
    row = next(r for r in rows if r.get('grantId') and (r.get('identityProof') or {}).get('differentHost'))
    projects.validate(row)
    assert row['year'] == 2020
    for role, first in [('承担', '2020 年批准'), ('项目负责人', '2021/01-2024/12')]:
        item = projects.project_item(row, role, '2026-12-20')
        old = {k: v for k, v in item.items() if k != 'approvedYear'}
        old.update(period=first)
        card = {'publicProfile': {'projects': [old]}}
        assert projects._attach(card, item) == 'augmented'
        assert old['period'] == row['period'] and old['approvedYear'] == row['year']
        assert projects._attach(card, item) == 'unchanged'
        old['period'] = '2019 年批准'
        assert projects._attach(card, item) == 'unchanged'
        assert old['period'] == '2019 年批准'
