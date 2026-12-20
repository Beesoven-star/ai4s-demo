"""Rules for evidence-backed visits. Task fit and AI cooperation are independent."""
import re
from calendar import monthrange
from datetime import date

from src import ic_collaborations, ic_topic_scope

VENUES = {'ISSCC', 'DAC', 'JSSC', 'DATE', 'TCAD', 'IEDM', 'VLSI'}
SCIENCE = {'publication': '高水平成果', 'national-project': '国家级项目', 'award': '重要奖项'}
COOPERATION = {'联合发表论文', '联合公开预印本', '联合承担项目', '共建平台', '落地使用'}
INTENT = re.compile(r'签约仪式|战略签约|签署.{0,12}(?:意向|谅解|框架)|合作意向|意向合作|'
                    r'拟(?:将|与|联合|共建|合作)|计划(?:于|与|联合|共建|合作)|发布会|尚未落地|'
                    r'\b(?:mou|letter of intent|signing ceremony|plans? to|memorandum of understanding)\b', re.I)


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
    return not source.get('studyId', '').startswith('arxiv:')


def visit_order(item, tier):
    sources = item['sources']
    grade = max((_weight(s)[0] for s in sources), default=0)
    if tier != 'priority':
        return grade, item['latest']
    # Several co-authors of the same publication count once. Unrelated news
    # dates should not push an older partnership to the top of the visit list.
    return (grade, sum(_confirmed(s) for s in sources), len(sources),
            max((s.get('date') or '' for s in sources), default=''))


def qualify(row, partners, ranked, topics, as_of, restrict_sources):
    related = {key for work in ranked for source in work['sources']
               for key in ic_topic_scope.source_keys(source['url'])}
    documented = {}
    for partner in partners:
        if not partner['ai'] or partner['form'] not in COOPERATION:
            continue
        for source in partner['sources']:
            if source.get('grade') not in ('A', 'B') or not source.get('url') or INTENT.search(source['title']):
                continue
            if not topics.intersection(source.get('topics', [partner['topic']])):
                continue
            if source.get('studyId'):
                if not any(work.get('visitStudy') == source['studyId'] for work in ranked):
                    continue
            elif restrict_sources and not related.intersection(ic_topic_scope.source_keys(source['url'])):
                continue
            key = source.get('studyId') or ic_collaborations.study_id(source['url'])
            if key not in documented or _weight(source) > _weight(documented[key][1]):
                documented[key] = (partner, source)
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
        if work['grade'] not in ('A', 'B') or not recent(work, as_of) or INTENT.search(work['title']):
            continue
        basis = _science(work)
        sources = [s for s in work['sources'] if s.get('grade') in ('A', 'B') and s.get('url')]
        if basis and sources:
            return 'potential', f"近三年有{(' ' if basis[0].isascii() else '')}{basis}，本次未见实质 AI 合作依据。", sources
    lead = ranked[0]
    if INTENT.search(lead['title']):
        reason = '只有签约、宣传或意向线索，需核实是否已开展合作。'
    elif lead['grade'] not in ('A', 'B') or row.get('recordBasis') == 'bibliographic':
        reason = '有相关署名或报道，需核实实际分工和可合作范围。'
    else:
        reason = '有相关成果，尚缺实质 AI 合作或近三年高水平成果的核实依据。'
    return 'other', reason, lead['sources']


def task_questions(comparison, selected=''):
    """Give an owner issue only to a peer with evidence on that very indicator."""
    by_id = {}
    for item in comparison['decisions']:
        if selected and item['id'] != selected:
            continue
        gaps = [o for o in item['owners'] if o['state'] == 'gap' and not o['conflict']]
        if not gaps and not selected:
            continue
        for offer in item['offers']:
            owner = gaps[0] if gaps else None
            label = item['label']
            gap = owner['basis'][0] if owner else None
            detail = gap['value'].strip().rstrip('。') if gap else ''
            text = f"{owner['name']}在「{label}」有已核实缺口，公开记录为「{detail}」。" if gap else f"围绕「{label}」，"
            if offer['limited']:
                text += '现有资料仅供参考。'
            by_id.setdefault(offer['id'], []).append({
                'text': text + item['question'], 'origin': '同向队伍对照' if owner else '任务指标',
                'taskId': comparison['task']['id'], 'indicator': item['id'],
                'url': gap['evidence']['url'] if gap else offer['source']['url'],
                'grade': gap['evidence']['grade'] if gap else offer['source']['grade'],
                'source': offer['source'], 'hint': offer['hint'], 'workUrl': offer['workUrl'],
            })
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
                            'progress': event.get('id'), 'topicName': topic['name'], 'url': url}
    return None


def question_for_work(work):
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


def topic_sources(topics, formal):
    """An emerging direction is linked through its own source IDs, never all of its parent."""
    related = {}
    for topic in topics:
        if topic['status'] != 'active' or topic['id'] in formal:
            continue
        for event in topic.get('events', ()):
            for source in event.get('sources', ()):
                if source.get('id'):
                    related.setdefault(source['id'], set()).add(topic['id'])
    return related
