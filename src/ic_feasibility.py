"""Local checks for a proposed experiment. No model verdict establishes resource availability."""
import json
import re

from src import ic_problem_discovery as discovery, judgment_criteria as criteria, research_subjects


SCHEMA = """CREATE TABLE IF NOT EXISTS judgment_feasibility (
    signature TEXT PRIMARY KEY, revision INTEGER NOT NULL, payload TEXT NOT NULL
)"""

# A prompt names the missing artifact. A note can document where it was checked,
# without putting that location in the report, the survey URL or a model request.
CHECKS = {
    'inputs': ('样本与输入', '核对样本来源、版本和使用权限，留一份能跑通的最小输入。',
               '能提供哪些可复现的样例、版本和数据使用说明？'),
    'platform': ('设备与工具', '核对设备容量、工具版本、许可和可用时段，记录一次试运行。',
                 '复现实验需要哪些设备和软件版本，能否提供环境清单和运行日志？'),
    'control': ('对照与变量', '先复现基线，再固定输入、环境和预算，明确两组间唯一改变的因素。',
                '能否提供基线配置和对照脚本，说明两组固定了什么、只改了什么？'),
    'decision': ('判定规则', '约定主指标的计算口径、通过条件和不可退化的指标。',
                 '怎样计算主指标和界定可接受的变化，能否提供同口径的对照记录？'),
    'repeat': ('复现与反例', '约定独立复跑或逐例核对办法，保留异常输入、原始日志和停止依据。',
               '如何复查结果和排除偶然波动，能否提供复跑记录或失败样例？'),
    'division': ('队伍分工', '对照具体成果，确认谁能实施、谁来复核、各自交付什么。',
                 '相关成果中实际负责了哪些环节，能否提供分工说明和可复用的交付样例？'),
}

PROTOCOL = tuple(k for k in CHECKS if k != 'division')
_CONTROL = re.compile(r'固定|同一|同样|相同|保持|不变|同等|同批|同条件|等量|相等|统一')
_CHANGE = re.compile(r'(?:仅|只|单独|唯一)(?:改变|改动|调整|切换|变更|替换|引入|比较|变化|改|变量|差异)|'
                     r'其余.{0,20}不变|单因素|唯一.{0,6}因素')
_REPEAT = re.compile(r'独立复|复跑|多次|重复.{0,8}(?:次|运行|测试|实验|测量)|逐[例项条]|对每[个项条例]|随机种子|置信区间|'
                     r'跨批|方差|中位数|分位数|交叉验证|分组复|种子|独立批次|多轮复测')
_ADVERSE = re.compile(r'反例|失败|反转|异常|退化|误报|无改善|无收益|恶化|无提升|不降|不升|下降|未达|超出')


def signature(row, report):
    """The same sources and plan may be shared across windows. Counts and timestamps may change."""
    fields = ('id', 'lane', 'topic', 'question', 'fit', 'hypothesis', 'baseline', 'criteria', 'steps',
              'stop', 'caveat', 'profile', 'citations', 'protocol')
    body = {k: row.get(k) for k in fields}
    if row.get('measurements'):
        body['measurements'] = row['measurements']
    return discovery.digest([report.get('itemVersions', {}).get(row['id']), body])


def _warnings(row):
    """Text checks identify questions for review. Silence never counts as confirmation."""
    plan = row.get('protocol', {})
    warnings = {}
    control = ' '.join([row['baseline'], *row['steps'], plan.get('control', '')])
    if not _CONTROL.search(control):
        warnings['control'] = '未说明两组保持一致的条件，先固定输入、环境和预算。'
    elif not _CHANGE.search(control) and not re.search(r'替代|替换|改为|改成', row['question']):
        warnings['control'] = '需明确唯一改动。若同时引入多种方法，先拆开对照。'
    issue = criteria.first_issue(criteria.plan_descriptions(row), plan)
    if issue:
        warnings['decision'] = issue
    repeat = ' '.join([*row['steps'], *row['criteria'], row['stop'], plan.get('repeat', '')])
    if not _REPEAT.search(repeat):
        warnings['repeat'] = '需明确怎样复跑或逐例复核，区分真实变化和偶然波动。'
    elif not _ADVERSE.search(repeat):
        warnings['repeat'] = '需约定如何记录失败样例，以及何种结果会推翻假设。'
    if any(i.get('state') == 'conflict' for t in row['profile']['tasks'] for i in t.get('indicators', [])):
        warnings['division'] = '已有成果依据存在分歧，先对照原始记录核清实际分工。'
    return warnings


def _clue(row, key):
    if key in row.get('protocol', {}):
        return row['protocol'][key]
    if key == 'division':
        task = row['profile']['tasks'][0]
        return ' · '.join(filter(None, ['、'.join(task.get('owners', [])), task.get('focus')]))
    if key in ('inputs', 'platform'):
        # Older reports only record free text. Quote, never infer a resource from a keyword.
        terms = (r'样例|样本|输入|数据集|基准|用例|轨迹|样品|断言集|负载' if key == 'inputs'
                 else r'设备|仿真|环境|工具|显存|平台|算力|框架|软件|硬件|脚本|容量|许可|工艺')
        chunks = re.split(r'[。；]', row['fit'] + '。' + row['steps'][0])
        matches = [s for s in chunks if re.search(terms, s)]
        return (matches[-1] if key == 'platform' else matches[0]) if matches else ''
    criterion = next((s for s in row['criteria'] if criteria.criterion_warning(s)), row['criteria'][0])
    return {'control': row['baseline'], 'decision': criterion, 'repeat': row['stop']}[key]


def _draft(row, checks, action):
    # Keep the technical indicators for matching even when the first milestone is collecting evidence.
    gaps = [c['label'] for c in checks if c['state'] != 'confirmed']
    lines = ['本轮先核实' + '、'.join(gaps) + '。条件确认前不启动对照实验。', action] if gaps else []
    lines.extend([row['hypothesis'], '对照方案　' + row['baseline']])
    steps = [f'{n}. {step}' for n, step in enumerate(row['steps'], 1)]
    tail = '暂停条件　' + row['stop']
    if len('\n'.join([*lines, *steps, tail])) > 1200:
        steps = ['具体实验步骤见建项依据中的原验证方案。']
    return {'title': row['question'], 'goal': '\n'.join([*lines, *steps, tail]), 'criteria': row['criteria']}


def _assessment(row, stamp, revision=0, saved=None):
    saved = saved or {}
    warnings = _warnings(row)
    checks = []
    for key, (label, hint, ask) in CHECKS.items():
        if key == 'division' and not row['profile']['tasks']:
            continue
        saved_item = saved.get('items', {}).get(key, {})
        checks.append({'key': key, 'label': label, 'hint': hint, 'ask': ask, 'proposal': _clue(row, key),
                       'warning': warnings.get(key, ''), 'state': saved_item.get('state', 'unknown'),
                       'note': saved_item.get('note', '')})
    result = _decision(checks, stamp, revision, saved, row['steps'][0])
    result['targets'] = criteria.plan_descriptions(row)
    result['draft'] = _draft(row, checks, result['next'])
    return result


def _decision(checks, stamp, revision, saved, first_step):
    gaps = [c for c in checks if c['state'] != 'confirmed']
    blocked = [c for c in gaps if c['state'] == 'blocked']
    design = [c for c in gaps if c['warning']]
    if blocked:
        stage, label = 'blocked', '条件受限'
    elif design:
        stage, label = 'revise', '先完善方案'
    elif gaps:
        stage, label = 'check', '先核实条件'
    else:
        stage, label = 'ready', '可小范围验证'
    first = next(iter(blocked or design or gaps), None)
    action = (first['warning'] or first['hint']) if first else first_step
    if blocked:
        action = '先解决“' + first['label'] + '”的限制，恢复后再验证。'
    return {'signature': stamp, 'revision': revision, 'updated': saved.get('updated', ''),
            'stage': stage, 'label': label, 'next': action, 'focus': first['key'] if first else '',
            'checks': checks, 'confirmed': len(checks) - len(gaps)}


def read(report):
    """Use a separate table so edits never invalidate a model response or trigger another request."""
    if not report or not report.get('laneVersions'):
        return {}
    rows = {signature(row, report): row for row in report['rows']}
    if not rows:
        return {}
    saved = {}
    with research_subjects.connect() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='judgment_feasibility'").fetchone():
            marks = ','.join('?' for _ in rows)
            for stamp, revision, payload in db.execute(
                    f'SELECT signature,revision,payload FROM judgment_feasibility WHERE signature IN ({marks})',
                    list(rows)):
                saved[stamp] = revision, json.loads(payload)
    return {row['id']: _assessment(row, stamp, *saved.get(stamp, ())) for stamp, row in rows.items()}


def guard(db, stamp, expected):
    current = db.execute('SELECT revision FROM judgment_feasibility WHERE signature=?', (stamp,)).fetchone()
    if (current[0] if current else 0) != expected:
        raise ValueError('可行性记录已更新，请刷新后再确认。')


def _write(db, key, review, body, updated):
    if body['signature'] != review['signature']:
        raise ValueError('验证方案已更新，请刷新后再核对。')
    keys = {c['key'] for c in review['checks']}
    items = body['items']
    if set(items) != keys:
        raise ValueError('请逐项核对当前方案。')
    for item in items.values():
        if item['state'] != 'unknown' and len(item['note'].strip()) < 4:
            raise ValueError('已确认或受限的项目需注明核对依据或受限原因。')
    revision = body['revision']
    payload = {'items': items, 'updated': updated}
    db.execute(SCHEMA)
    guard(db, key, revision)
    db.execute('INSERT INTO judgment_feasibility VALUES (?,?,?) ON CONFLICT(signature) DO UPDATE SET '
               'revision=excluded.revision,payload=excluded.payload',
               (key, revision + 1, research_subjects.encode(payload)))
    return revision + 1, payload


def save(row, report, body, updated):
    stamp = signature(row, report)
    with research_subjects.connect() as db, db:
        db.execute('BEGIN IMMEDIATE')
        latest = db.execute('SELECT payload FROM judgment_problem_briefs WHERE days=?', (body['days'],)).fetchone()
        if not latest or json.loads(latest[0])['version'] != report['version']:
            raise ValueError('研判已变更，请刷新后再核对。')
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='judgment_tasks'").fetchone():
            if any(json.loads(r[0]).get('planning', {}).get('lead') == 'insight-' + row['id']
                   for r in db.execute('SELECT payload FROM judgment_tasks')):
                raise ValueError('这条建议已建项，请到任务中继续核对。')
        saved = _write(db, stamp, _assessment(row, stamp), body, updated)
    return _assessment(row, stamp, *saved)


def snapshot(assessment):
    """A task keeps the decision and open items at creation, never private notes."""
    return {k: assessment[k] for k in ('signature', 'revision', 'updated', 'stage', 'label', 'next', 'confirmed')} | {
        'checks': [{k: item[k] for k in ('key', 'label', 'state', 'warning', 'ask', 'hint')} |
                   {'proposal': item['proposal'] if item['key'] != 'division' else ''}
                   for item in assessment['checks']]}


def _task_checks(origin, new_plan, reset, targets):
    """One checklist for all entry points, even when there is no upstream report."""
    original = {i['key']: i for i in (origin or {}).get('checks', [])}
    checks = []
    for key, (label, hint, ask) in CHECKS.items():
        item = {'key': key, 'label': label, 'hint': hint, 'ask': ask, 'warning': '',
                'proposal': '', 'state': 'unknown', 'note': ''}
        if key != 'division' and not new_plan and key in original:
            item.update(original[key])
            if reset:
                item['state'] = 'unknown'
        if key == 'decision':
            item['warning'] = criteria.first_issue(targets) or item['warning']
        checks.append(item)
    return checks


def task_review(task_id, body=None, updated=''):
    """Use the active task and selected indicators, never a client-supplied list or an expired report."""
    from src import ic_judgment as store, task_matching

    with research_subjects.connect() as db, db:
        store.prepare(db)
        db.execute('BEGIN IMMEDIATE' if body else 'BEGIN')
        stored = db.execute('SELECT payload FROM judgment_tasks WHERE id=?', (task_id,)).fetchone()
        task = json.loads(stored[0]) if stored else next(
            (t for t in task_matching.load_pilot()['tasks'] if t['id'] == task_id), None)
        if not task:
            raise ValueError('任务不存在或已删除。')
        config = store._read_task_config(db, task_id)
        scope = store.review_scope(task, config)
        plan = task.get('planning', {})
        origin = plan.get('feasibility')
        epoch = db.execute('SELECT version FROM judgment_review_versions WHERE task_id=?', (task_id,)).fetchone()
        version = epoch[0] if epoch else 0
        # Keep old confirmations readable for unchanged insight tasks. Later
        # revisions have a monotone generation so A -> B -> A cannot revive a sign-off.
        if origin and not version:
            stamp = discovery.digest([task_id, origin['signature'], config])
        else:
            stamp = discovery.digest([task_id, (origin or {}).get('signature'), scope, version])
        key = task_id + '/' + stamp
        baseline = store.review_scope(task, None)
        new_plan = bool(plan.get('edited')) or any(scope[k] != baseline[k] for k in ('title', 'goal', 'topic', 'indicators'))
        changed = new_plan or bool(origin and scope['owners']) or bool(version)
        targets = criteria.describe_all(scope['indicators'], () if new_plan else plan.get('measurements', ()),
                                        None if new_plan else plan.get('protocol'))
        checks = _task_checks(origin, new_plan, changed, targets)
        revision, saved = 0, {}
        if body:
            revision, saved = _write(db, key, {'signature': stamp, 'checks': checks}, body, updated)
        elif db.execute("SELECT 1 FROM sqlite_master WHERE name='judgment_feasibility'").fetchone():
            prior = db.execute('SELECT revision,payload FROM judgment_feasibility WHERE signature=?', (key,)).fetchone()
            if prior:
                revision, saved = prior[0], json.loads(prior[1])
            elif not changed and origin and origin['revision']:
                original = db.execute('SELECT payload FROM judgment_feasibility WHERE signature=? AND revision=?',
                                      (origin['signature'], origin['revision'])).fetchone()
                if original:
                    saved = json.loads(original[0])
                    saved['items'].pop('division', None)
        for check in checks:
            check.update(saved.get('items', {}).get(check['key'], {}))
        first = plan['steps'][0] if not new_plan and plan.get('steps') else '按当前目标复现基线，保留输入、输出与原始记录。'
        return _decision(checks, stamp, revision, saved, first) | {'scopeChanged': changed, 'targets': targets}
