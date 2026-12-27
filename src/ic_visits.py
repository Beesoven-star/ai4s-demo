"""Rules for evidence-backed visits. Task fit and AI cooperation are independent."""
import re
import unicodedata
from collections import Counter
from calendar import monthrange
from datetime import date
from functools import lru_cache
from urllib.parse import urlsplit

from src import ic_collaborations, ic_decisions, ic_topic_scope, judgment_team_terms as terms

VENUES = {'ISSCC', 'DAC', 'JSSC', 'DATE', 'TCAD', 'IEDM', 'VLSI'}
SCIENCE = {'publication': '高水平成果', 'national-project': '国家级项目', 'award': '重要奖项'}
COOPERATION = {'联合发表论文', '联合承担项目', '共建平台', '落地使用'}
INTENT = re.compile(r'签约|签署.{0,12}(?:意向|谅解|框架|协议)|合作意向|意向合作|达成意向|'
                    r'拟(?:将|与|联合|共建|合作)|计划(?:于|与|联合|共建|合作)|发布会|尚未落地|'
                    r'\b(?:mou|letter of intent|signing ceremony|press conference|plans? to|'
                    r'sign(?:ed|s)? (?:an? )?(?:agreement|memorandum)|memorandum of understanding)\b', re.I)
FOCUS = ('task', 'direction', 'keyword', 'capability', 'material')
LIMITS = ('regions', 'types', 'scopes', 'organization', 'subject')


def _literal(word):
    return (r'(?<![a-z0-9])' if word[0].isascii() and word[0].isalnum() else '') + re.escape(word) + (
        r'(?![a-z0-9])' if word[-1].isascii() and word[-1].isalnum() else '')


@lru_cache(maxsize=256)
def _requirements(raw, synonyms):
    """Match the longest known phrases and retain every unknown qualifier.

    In particular a method like 'inference' cannot by itself satisfy a
    query for a particular device, workload and method.
    """
    query = terms.normalize(raw).strip()
    if not query:
        return ()
    if synonyms:
        return (re.compile('|'.join(_literal(terms.normalize(term)) for term in (query, *synonyms))),)
    matches = []
    for group in (*terms.OBJECTS, *terms.METHODS, *terms.DETAILS):
        for term in group:
            phrase = terms.normalize(term)
            if phrase and phrase in query:
                for found in re.finditer(_literal(phrase), query):
                    matches.append((found.start(), found.end(), group))
    parts = []
    remaining = list(query)
    for start, end, group in sorted(matches, key=lambda m: m[0] - m[1]):
        if None in remaining[start:end]:
            continue
        parts.append(terms._pattern(group))
        remaining[start:end] = [None] * (end - start)
    rest = ''.join(t or ' ' for t in remaining)
    for word in re.split(r'[\s,，、。?？]+', rest):
        if word and word not in {'如何', '的', '和', '与', '中', '怎么', '及', 'and', 'of', 'with', 'for'}:
            parts.append(re.compile(_literal(word)))
    return tuple(parts) or (re.compile(_literal(query)),)


def matches_term(query, text, synonyms=()):
    if not query.strip():
        return True
    normalized = terms.normalize(text)
    return all(pattern.search(normalized) for pattern in _requirements(query, synonyms))


def region_name(value):
    return re.sub(r'(?:省|市|特别行政区|壮族自治区|维吾尔自治区|回族自治区|自治区)$', '', (value or '').strip())


def direction_routes(topics):
    """Resolve old identifiers and unambiguous labels against the live taxonomy."""
    names = ic_topic_scope.names()
    names.update({t['id']: t.get('name') for t in topics if t.get('status') == 'active' and t['id'] not in names})
    merged = {t['id']: t.get('merged_into') for t in topics if t.get('status') == 'merged'}
    aliases = {}
    def index(label, key):
        visited = set()
        while key and key not in names and key in merged and key not in visited:
            visited.add(key)
            key = merged[key]
        if label and label not in names and key in names:
            aliases.setdefault(label, set()).add(key)
    for label, key in ic_topic_scope.catalog().get('legacy_labels', {}).items():
        index(label, key)
    for key, name in names.items():
        index(name, key)
    for t in topics:
        if t['id'] in merged:
            index(t['id'], t['id'])
            index(t.get('name'), t['id'])
    return {label: next(iter(keys)) for label, keys in aliases.items() if len(keys) == 1}


def indicator_links(comparison, selected=''):
    """Index attributed cells by subject AND work, never by topic or bare criterion ID."""
    result = {}
    if not comparison:
        return result
    for team in [*comparison['owners'], *comparison['peers']]:
        linked = result.setdefault(team['id'], {})
        for key, cells in team['matrix'].items():
            if selected and selected != key:
                continue
            for cell in cells:
                source = cell['evidence']
                if source['grade'] not in ('A', 'B') or not usable_url(source.get('url')):
                    continue
                direct = cell['status'] in ic_decisions.DIRECT | ic_decisions.NEGATIVE
                for identity in ic_topic_scope.source_keys(cell.get('workUrl') or source['url']):
                    indicators = linked.setdefault(identity, {})
                    indicators[key] = direct or indicators.get(key, False)
    return result


@lru_cache(maxsize=1024)
def _project_topics(title):
    return tuple(t['id'] for t in ic_topic_scope.recommend(title) if t['score'] >= 5)


def usable_url(url):
    if not url or any(c.isspace() for c in url):
        return False
    try:
        parsed = urlsplit(url)
        return bool(parsed.scheme in ('http', 'https') and parsed.hostname
                    and not parsed.username and not parsed.password)
    except ValueError:
        return False


def project_works(subject):
    """An attributable grant is evidence of a role, never of an experimental result."""
    for project in (subject.get('publicProfile') or {}).get('projects', ()):
        title = project.get('title', '').strip()
        link = project.get('source', '')
        period = project.get('period') or ''
        role = project.get('role', '')
        if (not title or not project.get('proof') or not usable_url(link)
                or role not in {'项目负责人', '主持', '承担', '牵头', '负责人', 'PI', '课题负责人'}
                or project.get('authority') not in ('official', 'corroborated')):
            continue
        # Do not use the verification timestamp or the end date of a multi-year
        # project as the date of an award. Unknown award dates stay undated.
        start = re.match(r'((?:19|20)\d\d)(?:[-/年.](0?[1-9]|1[012])(?!\d))?', period.strip())
        year = str(project.get('approvedYear') or (start[1] if start else ''))
        if not re.fullmatch(r'(19|20)\d\d', year):
            year = ''
        when = year + ('-' + start[2].zfill(2) if start and start[2] and start[1] == year else '')
        sponsor = project.get('sponsor', '')
        national = (project['authority'] == 'official' and
                    (project.get('national') is True or re.match(
                        r'^国家(?:自然科学基金|重点研发计划|科技重大专项|重大科技专项|社会科学基金)', sponsor)))
        topics = list(_project_topics(title))
        grade = 'B' if project['authority'] == 'official' else 'C'
        source = {'title': title, 'url': link, 'grade': grade, 'date': when, 'projectRole': role}
        yield {'title': title, 'formalTopics': topics, 'date': when, 'role': role, 'grade': grade,
               'stage': '项目记录', 'science': 'national-project' if national else '',
               'reason': '，'.join(s for s in (sponsor, period, role) if s) + '。该记录仅证明项目经历。',
               'sources': [source], 'grant': True}


def agenda(items, limit=3):
    """Deduplicate questions while retaining the primary source and any second gap citation."""
    result, seen = [], set()
    items = list(items)
    limit = max(limit, len({(i['taskId'], i['indicator']) for i in items if i.get('taskId') and i.get('indicator')}))
    for item in sorted(items, key=lambda i: not bool(i.get('taskId') and i.get('indicator'))):
        text = re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', item['text']).casefold())
        # Identical wording can refer to different indicators and distinct measurements.
        key = (item['taskId'], item['indicator']) if item.get('taskId') and item.get('indicator') else text
        url = item.get('url') or (item.get('source') or {}).get('url')
        if not text or key in seen or not usable_url(url):
            continue
        result.append(item)
        seen.add(key)
        if len(result) == limit:
            break
    return result


def recent(work, as_of):
    """Partial dates qualify only if the available precision establishes recency."""
    year = as_of.year - 3
    cutoff = date(year, as_of.month, min(as_of.day, monthrange(year, as_of.month)[1]))
    raw = str(work.get('date') or work.get('year', ''))[:10]
    try:
        earliest = date.fromisoformat(raw + {4: '-01-01', 7: '-01'}.get(len(raw), ''))
    except ValueError:
        return False
    return cutoff <= earliest <= as_of


def _science(work):
    if work.get('science') in SCIENCE:
        return SCIENCE[work['science']]
    venue = (work.get('venue') or '').strip()
    tokens = set(re.findall('[A-Z]+', venue.upper()))
    # "Engineering" is also a word in the titles of many unrelated journals.
    if (venue.upper() == 'ENGINEERING' or tokens & VENUES) and not tokens & {'WORKSHOP', 'WORKSHOPS', 'DEMO', 'POSTER'}:
        return f'{venue} 成果'
    return ''


def _weight(source):
    return {'A': 3, 'B': 2, 'C': 1}.get(source.get('grade'), 0), source.get('date') or ''


def _confirmed(source):
    return not (source.get('studyId', '').startswith('arxiv:') or
                re.search(r'\bpre[- ]?print\b|预印本', source.get('title', ''), re.I)
                or any(k.startswith('arxiv:') for k in ic_topic_scope.source_keys(source.get('url', ''))))


def visit_order(item, tier):
    sources = item['sources']
    grade = max((_weight(s)[0] for s in sources), default=0)
    strongest = [s for s in sources if _weight(s)[0] == grade]
    latest = max((s.get('date') or '' for s in strongest), default='')
    if tier != 'priority':
        return grade, latest or item['latest']
    # Several co-authors of the same publication count once. Unrelated news
    # dates should not push an older partnership to the top of the visit list.
    confirmed = [s for s in strongest if _confirmed(s)]
    return (grade, bool(confirmed), max((s.get('date') or '' for s in confirmed), default=latest),
            len(confirmed), len(sources))


def qualify(row, partners, ranked, topics, as_of, restrict_sources):
    related = {key for work in ranked for source in work['sources']
               for key in ic_topic_scope.source_keys(source['url'])}
    documented, preprints = {}, {}
    for partner in partners:
        if not partner['ai'] or partner['form'] not in COOPERATION | {'联合公开预印本'}:
            continue
        for source in partner['sources']:
            if (source.get('grade') not in ('A', 'B') or not usable_url(source.get('url'))
                    or INTENT.search(source['title']) or ic_collaborations.EXCLUDED.search(source['title'])):
                continue
            if not topics.intersection(source.get('topics', [partner['topic']])):
                continue
            if source.get('studyId'):
                if not any(work.get('visitStudy') == source['studyId'] for work in ranked):
                    continue
            elif restrict_sources and not related.intersection(ic_topic_scope.source_keys(source['url'])):
                continue
            key = source.get('studyId') or ic_collaborations.study_id(source['url'])
            collection = preprints if partner['form'] == '联合公开预印本' or (
                partner['form'] == '联合发表论文' and not _confirmed(source)) else documented
            if key not in collection or _weight(source) > _weight(collection[key][1]):
                collection[key] = (partner, source)
    if documented:
        ordered = sorted(documented.values(),
                         key=lambda pair: (_weight(pair[1])[0], _confirmed(pair[1]), _weight(pair[1])[1]),
                         reverse=True)
        partner, source = ordered[0]
        others = [p['name'] for p in source.get('parties', ()) if p['id'] != row.get('id')]
        who = others[0] + ('等' if len(others) > 1 else '') if others else partner['name']
        reason = f"与{who}{partner['form']}。" + source.get('aiUse', '有实质 AI 合作依据。')
        return 'priority', reason, [item for _, item in ordered]
    for work in ranked:
        if (work['grade'] not in ('A', 'B') or not recent(work, as_of) or INTENT.search(work['title'])
                or ic_collaborations.EXCLUDED.search(work['title'])):
            continue
        basis = _science(work)
        sources = [s for s in work['sources'] if s.get('grade') in ('A', 'B') and usable_url(s.get('url'))
                   and not INTENT.search(s.get('title', '')) and not ic_collaborations.EXCLUDED.search(s.get('title', ''))]
        if basis and sources and (work.get('science') in ('national-project', 'award') or any(map(_confirmed, sources))):
            return 'potential', f"近三年有{(' ' if basis[0].isascii() else '')}{basis}，本次未见实质 AI 合作依据。", sources
    if preprints:
        ordered = sorted(preprints.values(), key=lambda pair: _weight(pair[1]), reverse=True)
        return 'other', '有联合预印本署名，正式发表或实际合作进度仍待核实。', [s for _, s in ordered]
    lead = ranked[0]
    if INTENT.search(lead['title']):
        reason = '只有签约、宣传或意向线索，需核实是否已开展合作。'
    elif lead['grade'] not in ('A', 'B') or row.get('recordBasis') == 'bibliographic':
        reason = '有相关署名或报道，需核实实际分工和可合作范围。'
    else:
        reason = '有相关成果，尚缺实质 AI 合作或近三年高水平成果的核实依据。'
    return 'other', reason, lead['sources']


def credited_question(offer, question):
    """Ask for confirmation without assigning a particular measurement to a paper author."""
    from src.work_attribution import experimenters
    names = experimenters(offer.get('attribution') or {})
    if names:
        return f"论文列出{'、'.join(names[:4])}参与了实验或开发。请确认本项测试的负责人。" + question
    return question


def author_question(label, question):
    focus = '' if '「' in question else f"关于「{label}」，"
    return focus + '您在这项成果中负责哪些环节？' + question


def task_questions(comparison, selected=''):
    """Give an owner issue only to a peer with evidence on that very indicator."""
    by_id = {}
    for item in comparison['decisions']:
        if selected and item['id'] != selected:
            continue
        gaps = [o for o in item['owners'] if o['state'] == 'gap' and not o['conflict']]
        for person in item.get('contacts', ()):
            by_id.setdefault(person['id'], []).append({
                'text': author_question(item['label'], item['question']), 'authorContact': True,
                'origin': '论文作者与分工', 'taskId': comparison['task']['id'], 'indicator': item['id'],
                'url': person['source']['url'], 'grade': person['source']['grade'],
                'source': person['source'], 'workUrl': person['workUrl'], 'hint': person['excerpt'],
            })
        for offer in item['offers']:
            owner = gaps[0] if gaps else None
            label = item['label']
            gap = owner['basis'][0] if owner else None
            detail = gap['value'].strip().rstrip('。') if gap else ''
            text = f"{owner['name']}在「{label}」有已核实缺口，公开记录为「{detail}」。" if gap else f"围绕「{label}」，"
            if offer['limited']:
                text += '现有资料仅供参考。'
            if not gap and '「' in item['question']:
                text = text.removeprefix(f"围绕「{label}」，")
            by_id.setdefault(offer['id'], []).append({
                'text': text + credited_question(offer, item['question']), 'origin': '同向队伍对照' if owner else '任务指标',
                'taskId': comparison['task']['id'], 'indicator': item['id'],
                'url': gap['evidence']['url'] if gap else offer['source']['url'],
                'grade': gap['evidence']['grade'] if gap else offer['source']['grade'],
                'source': offer['source'], 'hint': offer['hint'], 'workUrl': offer['workUrl'],
            })
    for issues in by_id.values():
        # Only a documented, uncontested gap is allowed to name the owner.
        # With no such gap we can still ask about a supported indicator.
        issues.sort(key=lambda q: q['origin'] != '同向队伍对照')
    return by_id


def follow_up_for(available, topic_map, works, source_keys):
    """A broad topic alone does not attribute its open question to a team's own work."""
    ids = {link['id'] for work in works for link in work.get('materialLinks', ())
           if link['kind'] == 'paper' or link['title'] == work['title']}
    for key in available:
        topic = topic_map.get(key)
        if not topic or not topic.get('follow_up'):
            continue
        for event in topic.get('events', ()):
            for source in event.get('sources', ()):
                url = source.get('url', '')
                if source.get('id') in ids or (url and ic_topic_scope.source_keys(url) & source_keys):
                    return {'text': topic['follow_up'], 'origin': '专题待验证事项', 'topic': key,
                            'progress': event.get('id'), 'topicName': topic['name'],
                            'url': url or works[0]['sources'][0]['url']}
    return None


def question_for_work(work):
    if work.get('grant'):
        return '项目中由贵方负责哪些工作包？哪些公开成果可以验证分工和完成进度？'
    if work['grade'] not in ('A', 'B'):
        return '这项工作由谁具体负责？能否提供公开论文、项目页或实验室主页核实分工？'
    title = work['title']
    if re.search('ADC|传感器接口|读出集成电路|锁相环|整流芯片|电源芯片|DC-DC', title, re.I):
        return '能否提供样片的测试条件和原始曲线，说明不同工况下的性能变化？'
    if re.search('验证|回归|DiffTest|testbench|verif', title, re.I):
        return '能否选择一个失败用例现场复现，并说明如何定位和修正？'
    if re.search('加速|推理|inference|LLM', title, re.I):
        return '能否说明所用模型、批量和硬件配置，并分享一次端到端复测记录？'
    return '能否提供一组可公开的测试数据，供双方在同样条件下复核结果？'


def question_for_conditions(work):
    """Ask about the actual test conditions or boundary cited in this work."""
    if work['grade'] not in ('A', 'B'):
        return None
    for record in [work.get('experiment') or {}, *(work.get('benchmarks') or ())]:
        source = record.get('source') or {}
        url = record.get('url') or source.get('url')
        if not usable_url(url) or source.get('grade', work['grade']) not in ('A', 'B'):
            continue
        conditions = record.get('conditions')
        if isinstance(conditions, dict):
            conditions = '，'.join(f'{k} {v}' for k, v in conditions.items() if v)
        if not conditions or not record.get('result'):
            continue
        excerpt = conditions if len(conditions) <= 95 else conditions[:94] + '…'
        return {'text': f'在「{excerpt}」的条件下，能否提供对照组、原始测量记录和复现实验步骤？',
                'origin': '实验条件', 'url': url, 'grade': source.get('grade') or work['grade']}
    return None


def authors_for(work_keys, people, evidence, material_id, material_subjects):
    """Affiliation alone does not imply authorship of the selected study."""
    if not work_keys:
        return []
    authors = []
    for person in people:
        if material_id and person['id'] not in material_subjects:
            continue
        link = next((s for w in evidence.get(person['id'], {}).get('results', ())
                     if not w.get('grant') and w.get('grade') != 'internal' and (
                         w.get('verifiedByline') or w.get('venue') or w.get('doi')
                         or any(m['kind'] == 'paper' for m in w.get('materialLinks', ())))
                     for s in w.get('sources', ()) if s.get('grade') != 'internal'
                     and usable_url(s.get('url')) and ic_topic_scope.source_keys(s['url']) & work_keys), None)
        if link:
            authors.append({'id': person['id'], 'name': person['name'], 'url': link['url']})
    return authors[:3]


def topic_sources(topics, formal):
    """An emerging direction is linked through exact citations, never all of its parent."""
    related = {}
    for topic in topics:
        if topic['status'] != 'active' or topic['id'] in formal:
            continue
        for event in topic.get('events', ()):
            for source in event.get('sources', ()):
                if source.get('id'):
                    related.setdefault(source['id'], set()).add(topic['id'])
                if usable_url(source.get('url')):
                    for key in ic_topic_scope.source_keys(source['url']):
                        related.setdefault(('citation', key), set()).add(topic['id'])
    return related


def cited_topics(work, event_links):
    return {topic for source in work.get('sources', ()) for key in ic_topic_scope.source_keys(source.get('url') or '')
            for topic in event_links.get(('citation', key), ())}


def empty_topic(topic, formal, indexed, supplemental, relationships, eligible, domestic):
    """Explain gaps in coverage without assigning a parent's evidence to a narrower topic."""
    ids = {source['id'] for event in topic.get('events', ()) for source in event.get('sources', ()) if source.get('id')}
    linked = {identity for mid in ids for identity in relationships.get(mid, {})}
    assigned = Counter(key for mid in sorted(ids)
                       for key in sorted({t['id'] for t in (indexed.get(mid) or supplemental.get(mid) or {}).get('assignments', ())
                                          if t['id'] in formal}))
    options = [{'id': key, 'name': formal[key], 'sources': n} for key, n in assigned.most_common(3)]
    if not ids:
        reason = '该热点暂无可追溯到具体成果的材料。'
    elif not linked:
        reason = '该热点的来源还未关联到主体档案。'
    elif not linked & domestic:
        reason = '已有档案关联，但均不在已确认的国内调研范围内。'
    elif not linked & eligible:
        reason = '目前只关联到上级机构，尚需确认具体团队、院系或人员。'
    else:
        reason = '已有相关主体，尚未找到同时满足所选条件的具体成果。'
    return {'topic': topic['id'], 'sourceCount': len(ids), 'reason': reason, 'alternatives': options}
