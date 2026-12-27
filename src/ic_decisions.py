"""Summarize task indicators without turning incomplete evidence into a verdict."""
import hashlib
import json

from src import ic_collaborations, ic_topic_scope, judgment_criteria, judgment_selection, task_matching


PUBLIC = {'A', 'B'}
POSITIVE = {'同口径达标', '优势'}
NEGATIVE = {'同口径未达标', '缺口'}
DIRECT = POSITIVE | {'有成果依据', '已核实同口径', '已公开'}
ACTIONS = {
    'parallel': '用同一组输入复测，核对差异',
    'alternative': '用相同条件试跑另一条路线，比较适用范围',
    'complementary': '确认能提供的工具、样件或测试条件',
    'partner': '沿用已有合作分工，确认可复用的成果',
}
LABELS = {
    'strength': '优势', 'pass': '同口径达标', 'gap': '缺口', 'conflict': '依据有分歧',
    'reference': '有相关成果', 'limited': '口径待核对', 'missing': '未见公开',
}


def owner_relation(work, identity, owners, partners):
    """Require a joint source, the named owner and the same research topic."""
    names = set()
    if owners and work['grade'] in PUBLIC:
        keys = ic_topic_scope.source_keys(work['url'])
        for partner in partners:
            if partner['id'] == identity or partner['id'] not in owners:
                continue
            for source in partner['sources']:
                if source.get('grade') not in PUBLIC or work['topic'] not in source.get('topics', [partner['topic']]):
                    continue
                if source.get('studyId'):
                    same = ic_collaborations.matches(work['url'], source)
                else:
                    same = bool(keys & ic_topic_scope.source_keys(source['url']))
                if same:
                    names.add(partner['name'])
    if names:
        return {**work, 'relation': 'partner', 'partnerName': '、'.join(sorted(names))}
    if work.get('relation') == 'partner':
        return {**work, 'relation': '', 'partnerName': ''}
    return work


def work_link(work):
    """Keep the work identity separate from an excerpt, table or secondary source URL."""
    if work['grade'] not in PUBLIC:
        return {}
    return {'workUrl': work['url'], 'relation': work.get('relation', ''),
            'help': work.get('evaluation', {}).get('enablement', ''), 'partnerName': work.get('partnerName', '')}


def add_methods(task, team, matrix, public):
    for method in task_matching.review_catalog()['methods']:
        key = method['indicator']
        if method['task'] != task or method['team'] != team or key not in matrix:
            continue
        work = next((w for w in public if w['id'] == method['work']), None)
        if not work or any(c['evidence']['url'] == method['url'] for c in matrix[key]):
            continue
        source = {k: method[k] for k in ('title', 'url', 'reviewedOn')}
        matrix[key].append({**work_link(work), 'value': method['value'], 'method': True,
                            'status': '方法参考 · 不可直接比较',
                            'evidence': {**source, 'grade': 'B'}, 'help': method['help']})


def _verdict(cells):
    positive = [cell for cell in cells if cell['status'] in POSITIVE]
    negative = [cell for cell in cells if cell['status'] in NEGATIVE]
    if positive and negative:
        return 'conflict', [positive[0], negative[0]]
    if negative:
        return 'gap', negative[:1]
    if positive:
        return ('strength' if positive[0]['status'] == '优势' else 'pass'), positive[:1]
    direct = [cell for cell in cells if cell['status'] in DIRECT]
    if direct:
        return 'reference', direct[:1]
    return ('limited', cells[:1]) if cells else ('missing', [])


def indicator_view(team, key):
    cells = team['matrix'][key]
    public = [c for c in cells if c['evidence']['grade'] in PUBLIC]
    private = [c for c in cells if c['evidence']['grade'] == 'internal']
    state, basis = _verdict(public)
    internal, reports = _verdict(private)
    combined, _ = _verdict(cells)
    return {'id': team['id'], 'name': team['name'], 'state': state, 'label': LABELS[state],
            'basis': basis, 'internal': LABELS[internal] if reports else '', 'reports': reports,
            'conflict': combined == 'conflict'}


def _offer(team, key):
    state = indicator_view(team, key)
    if state['state'] in ('gap', 'missing', 'conflict'):
        return None
    cell = state['basis'][0]
    evidence = cell['evidence']
    relation = cell.get('relation', '')
    hint = cell.get('help') or cell['value']
    limited = state['state'] == 'limited' or cell['status'] in ('已公开', '已核实同口径')
    return {'id': team['id'], 'name': team['name'], 'relation': relation, 'source': evidence,
            'excerpt': cell.get('quote', ''), 'basisKind': cell.get('basisKind', ''),
            'partnerName': cell.get('partnerName', ''),
            'workUrl': cell.get('workUrl', evidence['url']),
            'hint': hint, 'limited': limited, 'status': cell['status'],
            'action': '先核对测试条件和可迁移范围' if limited else ACTIONS.get(relation, '核对可复用的实验条件')}


def default_peers(peers, indicators, limit=5):
    """Cover complementary indicators first. Never pad the display with blank columns."""
    options = []
    for peer in peers:
        if peer['scope'] == 'person':
            continue
        available = {i['id'] for i in indicators if peer['matrix'].get(i['id'])}
        if not available:
            continue
        direct = {code for code in available if any(c['status'] in DIRECT for c in peer['matrix'][code])}
        options.append(judgment_selection.Option(peer['id'], peer['id'], frozenset(available), frozenset(direct)))
    return [o.key for o in judgment_selection.select(options, limit)]


def outline(owners, peers, indicators, *, task_id=''):
    examples = task_matching.review_catalog()['tasks'].get(task_id, {}).get('questions', {})
    teams = [peer for peer in peers if peer['scope'] != 'person']
    items = []
    for indicator in indicators:
        key = indicator['id']
        views = [indicator_view(owner, key) for owner in owners]
        offers = [offer for team in teams if (offer := _offer(team, key))]
        # Group by the type of evidence on this indicator, never by a score for the team.
        offers.sort(key=lambda offer: offer['limited'])
        states = {owner['state'] for owner in views}
        if any(owner['conflict'] for owner in views):
            action = '先核对相互矛盾的记录'
        elif 'gap' in states:
            action = '先补齐这项缺口'
        elif not views:
            action = '先核对候选队伍的成果' if offers else '补充材料后再确定承担队伍'
        elif 'missing' in states:
            action = '请承担队伍补充材料'
        elif 'limited' in states:
            action = '请双方统一测试条件'
        elif states <= {'pass', 'strength'}:
            action = '留存达标依据，复核适用范围'
        else:
            action = '核实成果能否用于本任务'
        items.append({**indicator, 'owners': views, 'offers': offers, 'action': action,
                      'question': examples.get(key) or judgment_criteria.describe(key, indicator['label'])['ask']})
    return items


def stage_signature(task, config, team, related):
    scope = {'task': task['id'], 'title': task['title'], 'goal': task['question'],
             'config': config, 'related': related, 'team': team['id'], 'level': team['level'],
             'sources': sorted((s['url'], s['grade'], s['date'], s['title']) for s in team['stageEvidence'])}
    return hashlib.sha256(json.dumps(scope, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def stage_audit(teams, records):
    checked = [team for team in teams if team.get('check')]
    agree = sum(team['check']['level'] == team['level'] for team in checked)
    return {'total': len(teams), 'checked': len(checked), 'agree': agree,
            'outdated': sum(team['id'] in records and not team.get('check') for team in teams),
            'percent': round(100 * agree / len(checked), 1) if checked else None}
