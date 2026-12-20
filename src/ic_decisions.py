"""Summarize task indicators without turning incomplete evidence into a verdict."""
import hashlib
import json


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
# An undated tool manual can inform a question but cannot establish delivery or a stage.
METHODS = [
    {'task': 'rtl', 'team': 'review-rtl-hbm-xiangshan', 'work': 'xiangshan-report',
     'indicator': 'reproduction', 'title': '香山 DiffTest 官方文档 · Trace 调试支持',
     'url': 'https://docs.xiangshan.cc/zh-cn/latest/tools/difftest/', 'reviewedOn': '2026-12-17',
     'value': '公开了记录验证状态并重放调试的方法。尚需核对目标核适配和可交付报告。',
     'help': '请香山团队演示如何记录并重放一次验证过程，留存可复查的日志。'},
]


def add_methods(task, team, matrix, public):
    for method in METHODS:
        key = method['indicator']
        if method['task'] != task or method['team'] != team or key not in matrix:
            continue
        work = next((w for w in public if w['id'] == method['work']), None)
        if not work or any(c['evidence']['url'] == method['url'] for c in matrix[key]):
            continue
        source = {k: method[k] for k in ('title', 'url', 'reviewedOn')}
        matrix[key].append({'value': method['value'], 'method': True, 'workUrl': work['url'],
                            'status': '方法参考 · 不可直接比较',
                            'evidence': {**source, 'grade': 'B'}, 'relation': work['relation'], 'help': method['help']})


QUESTIONS = {
    'riscv': '可否提供核版本、支持的指令范围和一次完整运行记录？',
    'formal': '能否选一条指令，演示从参考规范到目标核的证明，并列出尚未覆盖的状态？',
    'testbench': '能否带一组失败用例和预期输出，在目标核重放并定位偏差？',
    'reproduction': '能否带上版本清单、脚本和一份测试报告，让另一组人独立复跑？',
    'silicon': '能否区分自研样片和现成板卡，提供实测平台、原始记录与复测条件？',
    'bandwidth': '能否在同一负载下给出持续带宽、测量时长和原始读数？',
    'efficiency': '能否统一负载、精度和功耗计量范围后再测一次能效？',
}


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
            'workUrl': cell.get('workUrl', evidence['url']),
            'hint': hint, 'limited': limited, 'status': cell['status'],
            'action': '先核对测试条件和可迁移范围' if limited else ACTIONS.get(relation, '核对可复用的实验条件')}


def outline(owners, peers, indicators):
    teams = [peer for peer in peers if peer['scope'] != 'person']
    items = []
    for indicator in indicators:
        key = indicator['id']
        views = [indicator_view(owner, key) for owner in owners]
        offers = [offer for team in teams if (offer := _offer(team, key))]
        # Group by the type of evidence on this indicator, never by a score for the team.
        offers.sort(key=lambda offer: (offer['limited'], offer['name']))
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
                      'question': QUESTIONS.get(key, '可否按这项指标提供测试条件、原始记录和可交付的材料？')})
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
