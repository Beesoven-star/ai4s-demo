"""Selections, public evidence and export boundaries of the local visit list."""
from datetime import date
import json
import sqlite3

from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from src import ic_judgment as store, task_matching, visit_agenda, visit_records
from src.web import ic_judgment as tasks, visit_records as api


@pytest.fixture
def local(tmp_path, monkeypatch):
    path = tmp_path / 's.db'
    monkeypatch.setenv('DNEWS_RESEARCH_SUBJECTS_DB', str(path))
    monkeypatch.setenv('DNEWS_DISCOVERY_DB', str(tmp_path / 'discovery.sqlite'))
    monkeypatch.setenv('DNEWS_PAPER_EVIDENCE_DB', str(tmp_path / 'papers.sqlite'))
    monkeypatch.setenv('DNEWS_AUTO_WORK_EVIDENCE', '0')
    monkeypatch.setattr(store, 'today', lambda: date(2026, 12, 25))
    monkeypatch.setattr(store.ic_topics, 'get_topics', lambda: [
        dict(id='sensing-embedded', name='传感器', status='active', events=[], overview='', follow_up='')])
    pilot = task_matching.load_pilot()
    task_matching.install_subjects(pilot)
    task_matching.install_collaboration_subjects(pilot)
    return path


def project(title='采样器温漂', goal='比较光电传感器误差', criteria=None):
    return tasks.add_task(tasks.TaskInput(title=title, goal=goal, topic='sensing-embedded',
        criteria=criteria or ['温漂小于 2 ppm/℃', '重复测量误差低于 1%', '公开标定记录']))['id']


def work(task_id, numbers, who='', name='标定实验室', grade='B', suffix='example'):
    values = {'criterion-' + str(n): dict(value='公开标定及误差记录', status='已公开') for n in numbers}
    return tasks.add_work(task_id, tasks.Work(
        subjectId=who, name=name, city='上海', unitType='university', topic='sensing-embedded',
        title='光电仪器测量记录', url='https://example.test/' + suffix, date='2026-11-05',
        grade=grade, level=3, relation='complementary', reason='记录有标定样例', route='重复测量',
        values=values, evaluation=dict(bottleneck='温度', breadth='一次', enablement='核对过程')))['id']


def choose(rows, note=None):
    return api.select(api.Selection(selections=[dict(taskId=r['taskId'], token=r['token']) for r in rows], note=note))


def target(item):
    return dict(key=item['key'], version=item['version'])


def get(key):
    return next(r for r in api.board()['items'] if r['key'] == key)


def toggle(rows, active):
    return api.activity(api.Activity(targets=list(map(target, rows)), active=active))


def legacy_fields(path, key):
    # Old databases can have private feedback. A read or membership change must
    # neither expose it nor rewrite or delete that historical content.
    fields = dict(status='accepted', feedback={'summary': '私下答复占位符'},
                  review={'reason': '本地判断占位符', 'reviewer': '内部复核人占位符'})
    with sqlite3.connect(str(path) + '.visits.sqlite') as db:
        row = db.execute('SELECT payload FROM judgment_visit_items WHERE id=?', (key,)).fetchone()
        db.execute('UPDATE judgment_visit_items SET payload=? WHERE id=?',
                   (json.dumps({**json.loads(row[0]), **fields}), key))
    return fields


def check_error(expected_status, fn, *args, **kwargs):
    with pytest.raises(HTTPException) as exc:
        fn(*args, **kwargs)
    assert exc.value.status_code == expected_status


def test_same_person_different_tasks(local):
    a = project()
    b = project('光谱仪漂移', '检查光谱仪误差', ['温漂小于 2 ppm/℃', '单次读出时延', '跨批次噪声'])
    who = work(a, [1, 2])
    assert work(b, [1], who, suffix='other') == who
    p, q = api.plan(a), api.plan(b)
    assert len(p['entries']) == 2 and len(q['entries']) == 1
    offers = p['entries'] + q['entries']
    assert len({e['key'] for e in offers}) == 3 and {e['subjectId'] for e in offers} == {who}
    assert choose([*offers, offers[0]])['changed'] == 3
    assert choose(offers)['changed'] == 0
    board = api.board()
    assert len(board['items']) == 3 and len(board['subjects']) == 1
    first, other, same_code = [get(e['key']) for e in offers]
    toggle([first], False)
    assert {r['key'] for r in api.board()['items']} == {other['key'], same_code['key']}
    assert get(other['key']) == other
    assert get(same_code['key']) == same_code
    assert choose([offers[0]])['changed'] == 1
    assert get(first['key'])['version'] == 3
    for task_id in [a, b]:
        data = tasks.comparison(task_id)
        assert 'visitProgress' not in str(data) and 'visitScope' not in data
        public = store.compare(tasks.task(task_id), True)
        assert public['decisions'] == data['decisions']

def add_manual(tid, who, question='能否给出现场标定记录？', *, code='criterion-1', scope=None):
    phase = next(t for t in api.board()['tasks'] if t['id'] == tid)
    return api.manual(api.Manual(subjectId=who, purpose='核实误差', question=question,
                                 taskId=tid, indicator=code, scope=scope or phase['scope']))['keys'][0]


def test_manual_and_match(local):
    tid = project()
    who = work(tid, [1])
    key = add_manual(tid, who)
    assert get(key)['kind'] == 'manual' and get(key)['limited']
    assert key == add_manual(tid, who)
    assert get(key)['version'] == 1
    question = get(key)['question']
    plan = api.plan(tid)
    assert choose(plan['entries'])['keys'] == [key]
    assert get(key)['kind'] == 'match' and get(key)['reason'] and get(key)['question']
    assert [n['question'] for n in get(key)['notes']] == [question]
    for _ in range(2):
        assert add_manual(tid, who, '可否提供重复测量曲线？') == key
    assert len(get(key)['notes']) == 2
    assert len(api.board()['items']) == 1
    check_error(422, add_manual, tid, who, code='criterion-8')
    check_error(409, add_manual, tid, who, scope='0' * 64)
    check_error(409, add_manual, tid, 'nonexistent')
    other = api.manual(api.Manual(subjectId=who, purpose='交流', question='有没有设计说明？'))['keys'][0]
    assert get(other)['kind'] == 'general' and not get(other)['taskId']
    assert len(api.board()['items']) == 2
    assert len(api.board()['subjects']) == 1


def test_scope_and_delete(local):
    a, b = project(), project('另一次测量')
    who = work(a, [1])
    one = add_manual(a, who)
    two = add_manual(b, who)
    original = get(one)
    old = api.plan(a)
    settings = store.task_config(a)
    tasks.scope(a, tasks.Scope(**{**settings, 'indicators': list(reversed(settings['indicators']))}))
    assert get(one) == original
    tasks.scope(a, tasks.Scope(**{**settings, 'goal': '改测低温漂移'}))
    assert [r['key'] for r in api.board()['items']] == [two]
    check_error(409, toggle, [original], True)
    assert get(two)['version'] == 1
    tasks.scope(a, tasks.Scope(**settings))
    assert all(r['key'] != one for r in api.board()['items']) and api.plan(a)['scope'] != old['scope']
    check_error(409, choose, old['entries'])
    new = add_manual(a, who)
    assert new != one and get(new)['version'] == 1
    assert 'visitProgress' not in str(tasks.comparison(a))
    tasks.delete_task(a)
    assert [i['key'] for i in api.board()['items']] == [two]
    check_error(404, api.plan, a)
    with sqlite3.connect(str(local) + '.visits.sqlite') as db:
        assert set(db.execute('SELECT item_id FROM judgment_visit_history')) == {(two,)}


def test_batch_and_versions(local):
    tid = project()
    a = work(tid, [1, 2])
    b = work(tid, [1], name='测量研究室', suffix='second')
    offers = api.plan(tid)['entries']
    assert len(offers) == 3
    check_error(409, choose, [offers[0], dict(offers[1], token='0' * 64)])
    check_error(422, choose, offers, dict(question='何时核对？', purpose='补充'))
    assert not api.board()['items']
    choose(offers)
    records = sorted(api.board()['items'], key=lambda i: i['subjectId'] != a)
    x, y, z = records
    assert x['subjectId'] == y['subjectId'] == a and z['subjectId'] == b
    check_error(422, toggle, [x, x], False)
    assert all(i['version'] == 1 for i in api.board()['items'])
    toggle([y], False)
    check_error(409, toggle, [x, y], False)
    assert get(x['key']) == x  # stale second item rolls back removal of the first
    assert get(z['key']) == z
    assert len(api.board()['items']) == 2
    assert choose(offers)['changed'] == 1
    assert len(api.board()['items']) == 3
    new_y = get(y['key'])
    assert new_y['version'] == 3
    assert new_y['reason'] == y['reason'] and new_y['question'] == y['question']
    toggle([x, new_y, z], False)
    empty = api.board()
    assert not empty['items'] and not empty['subjects']
    assert empty['tasks']
    assert choose(offers)['changed'] == 3


def test_shortlist_routes():
    routes = {(method, route.path) for route in api.router.routes for method in route.methods}
    assert routes == {('GET', '/visits/board'), ('GET', '/visits/plan/{task_id}'),
                      ('POST', '/visits/select'), ('POST', '/visits/manual'), ('POST', '/visits/activity')}


def test_filters_and_privacy(local):
    a = project()
    who = work(a, [1, 2])
    low = work(a, [1], name='弱线索研究室', suffix='weak', grade='C')
    base = tasks.task_evidence(a)
    assert len(api.plan(a)['entries']) == 2
    body = tasks.Survey(task=a, indicator='criterion-2')
    visible = tasks.survey(body)['visitPlan']
    assert [(r['subjectId'], r['indicator']) for r in visible['entries']] == [(who, 'criterion-2')]
    assert not tasks.survey(body.model_copy(update={'regions':['海外']}))['visitPlan']['entries']
    assert low not in {r['subjectId'] for r in visible['entries']}
    row = get(choose(visible['entries'])['keys'][0])
    fields = legacy_fields(local, row['key'])
    assert not fields.keys() & get(row['key']).keys()
    assert '占位符' not in str(api.board())
    toggle([row], False)
    choose(visible['entries'])
    assert get(row['key'])['version'] == 3
    assert '占位符' not in str(api.board())
    with sqlite3.connect(str(local) + '.visits.sqlite') as db:
        saved = json.loads(db.execute('SELECT payload FROM judgment_visit_items WHERE id=?', (row['key'],)).fetchone()[0])
    assert {k: saved[k] for k in fields} == fields
    evidence = tasks.task_evidence(a)
    assert '占位符' not in str(evidence)
    assert 'visitProgress' not in str(evidence) and 'visitScope' not in evidence
    assert evidence['rows'] == base['rows']
    assert 'visitPlan' not in store.survey(body.model_dump())
    assert '占位符' not in str(tasks.survey(body))
    assert '占位符' not in str(tasks.card(who))
    assert '占位符' not in str(store.research_subjects.catalog())


def test_linked_summary_only_uses_one_attributed_public_work():
    source = {'url': 'https://example.test/paper', 'grade': 'B'}
    item = dict(kind='match', subjectId='one', workUrl=source['url'], sources=[source])
    work = dict(reason='在同一台设备上做过三次重复标定。', sources=['a'])
    subject = dict(id='one', sources={'a': source}, results=[work])
    summary = visit_records._linked_summary
    assert summary(item, subject) == work['reason']
    assert summary(item, dict(subject, results=[dict(work, reason='', role='负责设备标定')])) == '负责设备标定'
    assert not summary(item, dict(subject, id='two'))
    assert not summary(item, dict(subject, results=[work, dict(work, reason='另一项工作')]))
    assert not summary(item, dict(subject, results=[dict(work, grade='internal')]))
    assert not summary(item, dict(subject, sources={'a': dict(source, grade='internal')}))
    assert not summary(dict(item, workUrl=source['url'] + '-other'), subject)
    assert not summary(dict(item, kind='general'), subject)
    assert not summary(dict(item, sources=[dict(source, grade='C')]), subject)


def test_public_work_summary_is_scoped_by_source_and_subject():
    url = 'https://example.test/report'
    a = dict(subjectId='a', url=url, grade='B', reason='温度偏差', role='甲做了温度标定',
             evaluation={'bottleneck': '温度偏差'})
    b = dict(subjectId='b', url=url, grade='A', reason='乙记录了功耗')
    peers = [dict(id='a', works=[a, b, dict(a, grade='internal', reason='私有记录')]),
             dict(id='b', works=[b, dict(b, url='file:///data/record')])]
    summaries = visit_agenda._public_work_summaries
    assert summaries(dict(peers=peers)) == {('a', url): a['role'], ('b', url): b['reason']}
    peers[0]['works'].append(dict(a, reason='同一网址的其他记录'))
    assert summaries(dict(peers=peers)) == {('b', url): b['reason']}


def test_input_limits():
    for fields in [dict(feedback='旧反馈'), dict(review='旧意见'), dict(status='planned')]:
        with pytest.raises(ValidationError):
            api.Manual(subjectId='member', purpose='核对方法', question='实际分工如何？', **fields)
    with pytest.raises(ValidationError):
        api.Activity(targets=[], active=False)
    for url in ['file:///temp/record.txt', 'https://user:pw@example.test', 'javascript:alert(1)']:
        with pytest.raises(ValidationError):
            api.Link(title='记录', url=url)
    with pytest.raises(ValidationError):
        api.Target(key='0' * 64, version=0)


def test_notebook_unavailable(local):
    tid = project()
    who = work(tid, [1])
    sidecar = local.with_name(local.name + '.visits.sqlite')
    assert api.board()['items'] == []
    assert not sidecar.exists()
    original = tasks.comparison(tid)
    assert not original.get('visitError')
    sidecar.write_bytes(b'bad-header' * 100)
    check_error(503, api.board)
    check_error(503, add_manual, tid, who)
    assert api.plan(tid)['entries']
    result = tasks.comparison(tid)
    assert 'visitError' not in result and result['decisions'] == original['decisions']
    assert sidecar.read_bytes() == b'bad-header' * 100


def test_material_request_uses_measurement_rules(monkeypatch):
    label = '转速偏差小于 2%'
    question = '能否提供光栅编码器标定表和原始脉冲序列？'
    monkeypatch.setattr(visit_agenda.team_metric_scope, 'inquiry', lambda title: question)
    wanted, ask = visit_agenda._request(label, '', '一般实验记录')
    assert wanted == '光栅编码器标定表和原始脉冲序列'
    assert ask.endswith(question)
    assert visit_agenda._request(label, '约定的标定底稿', '一般实验记录')[0] == '约定的标定底稿'
    # A comparison needs paired data, even if the same device also has a generic profile.
    pair, ask = visit_agenda._request('转速偏差相对基线下降', '', '基线和改进后的测量记录')
    assert pair == '基线和改进后的测量记录' and not ask.endswith(question)
    monkeypatch.setattr(visit_agenda.team_metric_scope, 'inquiry', lambda title: '如何核实？')
    assert visit_agenda._request(label, '', '默认原始记录')[0] == '默认原始记录'


def test_visit_table_keeps_a_subject_together():
    import pypdfium2
    from src.judgment_pdf import export_pdf
    head = '<tr><th>调研对象</th><th>指标</th><th>地区</th><th>需核材料</th><th>联系</th></tr>'
    body = ''.join(f'<tr><td>START{n:02d}</td><td>测量记录</td><td>上海</td>'
                   f'<td>{"温漂实验装置与标定数据" * (4 + n % 8)} END{n:02d}</td><td>未联系</td></tr>'
                   for n in range(18))
    document = export_pdf('拜访清单', '<table>' + head + body + '</table>', layout='visit-list')
    with pypdfium2.PdfDocument(document) as pdf:
        pages = [''.join(page.get_textpage().get_text_bounded().split()) for page in pdf]
    assert len(pages) > 1 and all(p.count('调研对象') == 1 for p in pages)
    for n in range(18):
        assert sum(f'START{n:02d}' in p and f'END{n:02d}' in p for p in pages) == 1
    huge = '<tr><td>超长记录</td><td>' + '核对材料与单项数据。' * 400 + 'DONE</td><td></td><td></td><td></td></tr>'
    document = export_pdf('拜访清单', '<table>' + head + huge + '</table>', layout='visit-list')
    with pypdfium2.PdfDocument(document) as pdf:
        assert len(pdf) > 1 and 'DONE' in ''.join(pdf[len(pdf) - 1].get_textpage().get_text_bounded().split())


def test_four_column_visit_table():
    import pypdfium2
    from src.judgment_pdf import export_pdf
    head = '<tr><th>调研对象</th><th>任务与指标</th><th>调研理由</th><th>具体问题</th></tr>'
    body = ''.join(f'<tr><td>ORG{n:02d}</td><td>光谱测量</td><td>发表过相关标定实验</td>'
                   f'<td>{"温漂实验装置与标定数据" * (5 + n % 5)} ASK{n:02d}</td></tr>' for n in range(20))
    document = export_pdf('拜访清单', '<table>' + head + body + '</table>', layout='visit-list')
    with pypdfium2.PdfDocument(document) as pdf:
        pages = [''.join(page.get_textpage().get_text_bounded().split()) for page in pdf]
    assert len(pages) > 1 and all('调研理由' in p and '具体问题' in p for p in pages)
    for n in range(20):
        assert sum(f'ORG{n:02d}' in p and f'ASK{n:02d}' in p for p in pages) == 1
