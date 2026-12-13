import json

from src import discovery, ic_judgment, ic_topic_evaluation, ic_topic_scope, paper_authorship


def test_recommendations_distinguish_hbm_and_rtl():
    hbm = ic_topic_scope.classify('HBM 近存样片', '测试 OPT-6.7B 解码')
    assert [row['id'] for row in hbm][:2] == ['hbm', 'pim']
    rtl = ic_topic_scope.classify('RISC-V RTL 验证', '用黄金模型进行形式验证与功能覆盖')
    assert rtl[0]['id'] == 'rtl'


def test_formal_scope_includes_promoted_tracking_topics():
    names = ic_topic_scope.names()
    assert names['auto-a78e72508ea90a59'] == '硅光计算的可靠性与安全'
    assert names['auto-cd60c61849faa8f8'] == '可审计多智能体验证门控 RTL 生成'
    assert names['auto-0a2ef5a5af7d87f4'] == '小模型强化微调用于模拟电路多轮优化'


def test_formal_topic_reviews_do_not_silently_override_each_other():
    def unique_keys(pairs):
        rows = dict(pairs)
        assert len(rows) == len(pairs), '手工复核文件含重复条目'
        return rows

    reviews = json.loads(ic_topic_scope.REVIEW_RESOURCE.read_text(encoding='utf-8'), object_pairs_hook=unique_keys)
    assert all(set(review['topics']) <= set(ic_topic_scope.names()) for review in reviews.values())


def test_rtl_material_topic_ignores_analog_model_language_and_implementation_flow():
    assert 'rtl' not in {row['id'] for row in ic_topic_scope.classify(
        'Verilog-A compact modeling of a memristor', 'SPICE device simulation in Verilog-AMS')}
    assert 'rtl' not in {row['id'] for row in ic_topic_scope.classify(
        'RTL-to-GDSII physical design', 'Placement and routing in an RTL-to-GDS flow')}
    assert 'rtl' in {row['id'] for row in ic_topic_scope.classify(
        'An RTL-to-GDSII flow with formal verification of generated RTL')}


def test_task_recommendations_prioritize_specific_goal_and_capability(tmp_path):
    db = tmp_path / 'discovery.sqlite'
    cases = [
        ('平台升级', '评估 CXL 扩容', '', ['hbm']),
        ('RISC‑V 处理器', '', 'UVM', ['rtl']),
        ('GPU 系统优化', 'HBM 上做近存计算，测 OPT-6.7B 解码', '', ['hbm', 'pim']),
        ('数字实现', 'RTL-to-GDSII 和布线拥塞', '', ['eda-physical']),
        ('调研计划', '试验硅光调制器与光电共封装', '', ['optics']),
        ('硬件方案', '评估 FeRAM', '', ['memory-devices']),
        ('平台升级', '不做HBM，优先验证UVM', '', ['rtl']),
        ('选题', '不做RTL验证但要做三维封装热仿真', '', ['chiplet', 'power-thermal']),
        ('Research scope', 'Exclude CXL but focus on formal verification', '', ['rtl']),
        ('选题', 'NAND、芯粒、SRAM都暂不考虑，主要关注低温读出', '', ['sensing-embedded']),
        ('文献调研', 'DAC 2026 已发表', '', []),
        ('技术预研', '查 DAC 转换器选型', '', ['analog']),
        ('电源工具调研', 'PDN、器件热分析', '', ['power-thermal']),
        ('内存', '评估 KV cache 卸载到主机内存', '', ['hbm']),
        ('国产 EDA', '优化 RTL2GDS 的 STA/ECO', '', ['eda-physical']),
        ('3DIC', '晶圆对晶圆键合', '', ['chiplet']),
        ('多卡平台', '分析 NVLink / UALink 互联', '', ['ai-accelerators']),
        ('近存', '关注板级实测', '', ['pim']),
        ('安全', '可信执行环境（TEE）', '', ['hardware-security']),
        ('调研', '', '', []),
    ]
    for title, goal, capabilities, expected in cases:
        recommendations = ic_topic_scope.recommend(title, goal, capabilities, db)
        assert [row['id'] for row in recommendations] == expected
        assert all(row['terms'] for row in recommendations)


def test_material_review_controls_topic_index_and_does_not_create_subjects(tmp_path):
    path = tmp_path / 'discovery.sqlite'
    discovery.upsert_items([{
        'title': 'HBM2-PIM Board Test', 'url': 'https://doi.org/10.1234/example',
        'source': 'Lab proceedings', 'content_type': 'paper', 'published_at': '2026-12-01',
    }], db_path=path)
    catalog = ic_topic_evaluation.topic_directory(path)
    assert sum(topic['in_directory'] for topic in catalog) == len(ic_topic_scope.names())
    materials = ic_topic_scope.topic_materials('hbm', [], path)
    assert materials['total'] == 1
    material = materials['items'][0]
    assert not material['subjects']
    ic_topic_scope.save_material_review(material['id'], ['pim'], '主要贡献是存内算子实测。', path)
    assert ic_topic_scope.topic_materials('hbm', [], path)['total'] == 0
    assert ic_topic_scope.topic_materials('pim', [], path)['items'][0]['review']['reason']
    ic_topic_scope.save_material_review(material['id'], [], '资料与库内专题范围无关。', path)
    assert ic_topic_scope.topic_materials('unassigned', [], path)['total'] == 0
    assert ic_topic_scope.topic_materials('assigned', [], path)['total'] == 0
    assert ic_topic_scope.coverage(path)['paper'] == {'total': 1, 'assigned': 0, 'outOfScope': 1}


def test_created_task_preserves_confirmed_topic_metrics_and_owners(tmp_path):
    path = tmp_path / 'subjects.sqlite'
    saved = ic_judgment.create_task({
        'title': '低温 CMOS 电路核验', 'goal': '评估低温读出和测量',
        'topic': 'sensing-embedded', 'criteria': ['工作温度', '测量噪声', '样片原型'], 'owners': [],
    }, path)
    assert saved in ic_judgment.tasks(path)
    scope = ic_judgment.task_config(saved['id'], path)
    assert scope['topic'] == 'sensing-embedded'
    assert scope['owners'] == []
    assert scope['indicators'] == ['criterion-1', 'criterion-2', 'criterion-3']


def test_report_inherits_subject_only_from_a_unique_named_paper(tmp_path, monkeypatch):
    path = tmp_path / 'discovery.sqlite'
    title = 'Stacked Memory Controller Prototype for Research'
    paper_url = 'https://doi.org/10.1234/prototype'
    discovery.upsert_items([
        {'title': title, 'url': paper_url, 'source': 'Proceedings', 'content_type': 'paper'},
        {'title': 'HBM prototype report', 'url': 'https://example.org/report', 'source': 'News',
         'content_type': 'news', 'abstract_text': f'Researchers published “{title}.” Abstract excerpt …'},
        {'title': 'HBM comparison', 'url': 'https://example.org/comparison', 'source': 'News',
         'content_type': 'news', 'abstract_text': f'One vendor mentioned “{title}” during a panel.'},
    ], db_path=path)
    card = {
        'id': 'team-a', 'name': 'Prototype lab', 'kind': 'team', 'aliases': [], 'collaborationScope': 'team',
        'sources': {'paper': {'title': 'Original', 'url': paper_url}},
        'results': [{'title': title, 'year': 2026, 'role': '论文署名团队', 'sources': ['paper'], 'topics': ['hbm']}],
    }
    page = ic_topic_scope.topic_materials('hbm', [card], path, kind='news')
    indexed = {row['url']: row for row in page['items']}
    link = indexed['https://example.org/report']['subjects'][0]
    assert link['id'] == 'team-a' and link['citedPaper']['url'] == paper_url
    assert indexed['https://example.org/comparison']['subjects'] == []

    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(path))
    monkeypatch.setattr(ic_judgment.research_subjects, 'catalog', lambda *args: [card])
    monkeypatch.setattr(ic_judgment, 'works', lambda *args, **kwargs: [])
    results = ic_judgment.cards(link_materials=True)['team-a']['results']
    assert len(results) == 1 and results[0]['title'] == title
    assert {link['kind'] for link in results[0]['materialLinks']} == {'news', 'paper'}


def test_index_links_existing_author_by_name_identifier_and_paper_affiliation(tmp_path, monkeypatch):
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(tmp_path / 'subjects.sqlite'))
    path = tmp_path / 'discovery.sqlite'
    for title, identifier, unit in [
        ('HBM publication with exact identifier', 'A123', 'Laboratory at Publication'),
        ('HBM publication with conflicting identifier', 'A124', 'Current Laboratory'),
        ('HBM publication with missing affiliation', 'A123', ''),
    ]:
        discovery.upsert_items([{
            'title': title, 'url': 'https://example.org/' + title.split()[-2], 'source': 'Proceedings',
            'content_type': 'paper',
            **paper_authorship.byline([{'name': 'Chen, Lin', 'affiliations': [unit],
                                       'openalex_author_id': identifier}], 'OpenAlex', 'https://openalex.org/W123'),
        }], db_path=path)
    card = {'id': 'person-a', 'name': 'Lin Chen', 'kind': 'person', 'aliases': [], 'collaborationScope': 'person',
            'externalId': 'A123', 'affiliation': 'Current Laboratory'}
    page = ic_topic_scope.topic_materials('hbm', [card], path)
    by_title = {row['title']: row['subjects'] for row in page['items']}
    assert by_title['HBM publication with exact identifier'][0]['role'] == '论文署名：Laboratory at Publication'
    assert not by_title['HBM publication with conflicting identifier']
    assert not by_title['HBM publication with missing affiliation']


def test_reviewed_unit_requires_explicit_unconflicted_affiliation(tmp_path, monkeypatch):
    path = tmp_path / 'discovery.sqlite'
    monkeypatch.setattr(ic_topic_scope, 'subject_evidence', lambda: {
        'links': {}, 'affiliation_links': {'specific-unit': [['School of Integrated Circuits', 'Sample University']]},
    })
    for key, affiliations, conflict in [
        ('exact', ['School of Integrated Circuits, Sample University, City'], False),
        ('parent-only', ['Sample University'], False),
        ('separate', ['School of Integrated Circuits, Another University', 'Sample University'], False),
        ('conflict', ['School of Integrated Circuits, Sample University'], True),
    ]:
        discovery.upsert_items([{
            'title': f'HBM study: {key}', 'url': 'https://example.org/' + key, 'source': 'Proceedings',
            'content_type': 'paper',
            **paper_authorship.byline([{'name': 'Lin Chen', 'affiliations': affiliations,
                                       'affiliation_conflict': conflict}], 'Publisher', 'https://example.org/' + key),
        }], db_path=path)
    cards = [{'id': 'specific-unit', 'name': 'Sample University School of Integrated Circuits', 'kind': 'institution',
              'aliases': [], 'collaborationScope': 'unit'}]
    page = ic_topic_scope.topic_materials('hbm', cards, path)
    matched = [(row['title'], row['subjects'][0]['scope']) for row in page['items'] if row['subjects']]
    assert matched == [('HBM study: exact', 'unit')]
    linked = ic_topic_scope.topic_materials('hbm', cards, path, subject_status='linked')
    pending = ic_topic_scope.topic_materials('hbm', cards, path, subject_status='pending', offset=1, limit=1)
    assert linked['total'] == 1 and linked['subjects'] == 1
    assert pending['total'] == 3 and pending['subjects'] == 0 and len(pending['items']) == 1
    assert linked['subjectCoverage'] == pending['subjectCoverage'] == {'linked': 1, 'pending': 3}
    ic_topic_scope.save_material_review(linked['items'][0]['id'], ['hbm', 'pim'], '两项专题均有明确结果。', path)
    coverage = ic_topic_scope.coverage(path, with_subjects=True, cards=cards)
    assert coverage['paper'] == {'total': 4, 'assigned': 4, 'outOfScope': 0, 'linked': 1, 'pendingSubject': 3}
    review = ic_topic_scope.topic_materials('assigned', cards, path, kind='paper', subject_status='pending')
    assert review['total'] == coverage['paper']['pendingSubject']
    assert all(row['inLibrary'] and row['assignments'] and not row['subjects'] for row in review['items'])


def test_publication_partnership_requires_distinct_signers_in_the_same_paper(tmp_path, monkeypatch):
    path = tmp_path / 'discovery.sqlite'
    monkeypatch.setattr(ic_topic_scope, 'subject_evidence', lambda: {'links': {}, 'affiliation_links': {
        'lab-a': [['Alpha Research Lab']], 'lab-b': [['Beta Research Lab']],
    }})
    authors = [{'name': 'Lin Chen', 'affiliations': ['Alpha Research Lab']},
               {'name': 'Yun Wu', 'affiliations': ['Beta Research Lab']}]
    for key, kind, byline in [
        ('independent', 'paper', authors),
        ('double-affiliation', 'paper', [{'name': 'Lin Chen', 'affiliations': ['Alpha Research Lab', 'Beta Research Lab']}]),
        ('news-mention', 'news', authors),
    ]:
        url = 'https://example.org/' + key
        discovery.upsert_items([{'title': 'HBM publishing study ' + key, 'url': url,
                                 'content_type': kind, 'source': 'Example research',
                                 **paper_authorship.byline(byline, 'publisher', url)}], db_path=path)
    cards = [{'id': key, 'name': name, 'kind': 'institution', 'aliases': [], 'collaborationScope': 'unit'}
             for key, name in [('lab-a', 'Alpha Research Lab'), ('lab-b', 'Beta Research Lab')]]
    graph = ic_topic_scope.material_subject_index(path, cards)
    partners = ic_judgment.partnerships([], {row['id']: row for row in cards}, graph)
    rows = partners['lab-a']
    assert rows[0]['id'] == 'lab-b' and rows[0]['form'] == '论文共同署名' and not rows[0]['ai']
    assert [row['url'] for row in rows[0]['sources']] == ['https://example.org/independent']


def test_publication_author_links_bind_only_verified_row_and_affiliation():
    authors = [{'name': 'Chen, Lin', 'affiliations': ['Verified Lab', 'Second affiliation']},
               {'name': 'Yun Wu', 'affiliations': ['Unverified affiliation']}]
    subjects = {
        'person': {'id': 'person', 'scope': 'person', 'authorKeys': ['linchen']},
        'lab': {'id': 'lab', 'scope': 'unit', 'bylineAffiliations': {'linchen': ['Verified Lab']}},
    }
    item = {'id': 'the-paper', 'authorships': authors}
    first, second = ic_topic_scope.publication_author_links(item, subjects)
    assert first['subject_id'] == 'person'
    assert first['affiliation_subjects'] == {'Verified Lab': 'lab'}
    assert 'subject_id' not in second and 'affiliation_subjects' not in second
    reversed_item = {**item, 'authorships': list(reversed(authors))}
    assert ic_topic_scope.publication_author_links(reversed_item, subjects) == [second, first]

    ambiguous = {**item, 'authorships': [*authors, {'name': 'Lin Chen', 'affiliations': ['Other Lab']}]}
    rows = ic_topic_scope.publication_author_links(ambiguous, subjects)
    assert all('subject_id' not in rows[index] and 'identity_context' not in rows[index] for index in (0, 2))


def test_reviewed_publication_affiliation_applies_only_to_that_paper(tmp_path, monkeypatch):
    path = tmp_path / 'discovery.sqlite'
    reviewed = 'https://arxiv.org/abs/2609.12345'
    monkeypatch.setattr(ic_topic_scope, 'subject_evidence', lambda: {
        'links': {}, 'publication_author_affiliations': {'arxiv:2609.12345': {'lin': ['Former Lab']}},
    })
    author = {'name': 'Chen, Lin', 'affiliations': ['Former Lab']}
    for url in [reviewed, 'https://arxiv.org/abs/2609.12346']:
        discovery.upsert_items([{
            'title': f'RTL equivalence study {url[-5:]}', 'url': url, 'source': 'arXiv',
            'content_type': 'paper', **paper_authorship.byline([author], 'arXiv', url),
        }], db_path=path)
    cards = [{
        'id': 'lin', 'name': 'Lin Chen', 'kind': 'person', 'collaborationScope': 'person',
        'aliases': [], 'affiliation': 'Current Lab', 'sources': {'paper': {'url': reviewed}},
        'results': [{'sources': ['paper'], 'role': '论文作者'}],
    }]
    indexed, _, subjects = ic_topic_scope.material_subject_index(path, cards)
    papers = {item['url']: item for item in indexed.values()}
    paper = papers[reviewed]
    assert ic_topic_scope.publication_author_links(paper, subjects[paper['id']])[0]['subject_id'] == 'lin'
    other = papers['https://arxiv.org/abs/2609.12346']
    assert 'subject_id' not in ic_topic_scope.publication_author_links(other, subjects[other['id']])[0]
    conflicted = {**paper, 'authorships': [{**author, 'affiliation_conflict': True}]}
    assert 'subject_id' not in ic_topic_scope.publication_author_links(conflicted, subjects[paper['id']])[0]
    assert ic_topic_scope.verified_publication_affiliations(cards, path) == {'lin': ['Former Lab']}


def test_reviewed_publication_identity_leaves_conflicting_affiliation_unresolved(tmp_path, monkeypatch):
    path = tmp_path / 'discovery.sqlite'
    urls = ['https://doi.org/10.1234/verified', 'https://doi.org/10.1234/unreviewed']
    monkeypatch.setattr(ic_topic_scope, 'subject_evidence', lambda: {
        'links': {}, 'publication_verified_authors': {'doi:10.1234/verified': ['lin']},
    })
    author = {'name': 'Lin Chen', 'affiliations': [], 'affiliation_conflict': True}
    for url in urls:
        discovery.upsert_items([{
            'title': 'RTL equivalence testing', 'url': url, 'source': 'Publisher', 'content_type': 'paper',
            **paper_authorship.byline([author], 'Index', url),
        }], db_path=path)
    cards = [{
        'id': 'lin', 'name': 'Lin Chen', 'kind': 'person', 'collaborationScope': 'person', 'aliases': [],
        'affiliation': 'Current Lab', 'sources': {'paper': {'url': urls[0]}},
        'results': [{'title': 'RTL equivalence testing', 'sources': ['paper'], 'role': '论文作者'}],
    }]
    indexed, _, subjects = ic_topic_scope.material_subject_index(path, cards)
    rows = {item['url']: ic_topic_scope.publication_author_links(item, subjects[item['id']])[0]
            for item in indexed.values()}
    assert rows[urls[0]]['subject_id'] == 'lin'
    assert rows[urls[0]]['affiliation_conflict'] and rows[urls[0]]['affiliations'] == []
    assert 'affiliation_subjects' not in rows[urls[0]]
    assert 'subject_id' not in rows[urls[1]]


def test_news_citation_uses_reviewed_doi_even_when_title_differs(tmp_path, monkeypatch):
    path = tmp_path / 'discovery.sqlite'
    paper_url = 'https://doi.org/10.1234/real'
    news_url = 'https://example.org/article'
    discovery.upsert_items([
        {'title': 'A real HBM board result', 'url': paper_url, 'content_type': 'paper'},
        {'title': 'A real HBM board result', 'url': 'https://doi.org/10.1234/unrelated', 'content_type': 'paper'},
        {'title': 'A different HBM board headline', 'url': news_url, 'content_type': 'news'},
        {'title': 'An unrelated HBM board headline', 'url': 'https://example.org/other', 'content_type': 'news'},
    ], db_path=path)
    items = {item['url']: item for item in ic_topic_scope.indexed_materials(path).values()}
    news_id = items[news_url]['id']
    monkeypatch.setattr(ic_topic_scope, 'subject_evidence', lambda: {
        'links': {}, 'publication_citations': {news_id: ['doi:10.1234/real']},
    })
    cards = [{
        'id': 'lab', 'name': 'Example Lab', 'kind': 'team', 'collaborationScope': 'team',
        'sources': {'paper': {'url': paper_url}}, 'results': [{'sources': ['paper'], 'role': '论文署名团队'}],
    }]
    _, _, subjects = ic_topic_scope.material_subject_index(path, cards)
    assert subjects[news_id]['lab']['citedPaper']['materialId'] == items[paper_url]['id']
    assert not subjects[items['https://example.org/other']['id']]
