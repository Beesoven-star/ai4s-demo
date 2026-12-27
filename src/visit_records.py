"""Local, versioned visit shortlist. Never use selections to rank public evidence."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from src import ic_judgment as store, task_matching, visit_agenda as agenda
from src.ic_observations import SHANGHAI
from src.research_subjects import encode

SCHEMA = '''
CREATE TABLE IF NOT EXISTS visits.judgment_visit_items (
    id TEXT PRIMARY KEY, subject_id TEXT NOT NULL, task_id TEXT NOT NULL, indicator TEXT NOT NULL,
    scope TEXT NOT NULL, revision INTEGER NOT NULL, active INTEGER NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS visits.visit_scope ON judgment_visit_items (task_id, indicator, subject_id);
CREATE TABLE IF NOT EXISTS visits.judgment_visit_history (
    item_id TEXT NOT NULL REFERENCES judgment_visit_items(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (item_id, revision)
);
'''


class Stale(ValueError):
    """The requested change concerns a different task scope or list revision."""


def _attach(db, *, create):
    # A visit changes neither the retrieval index nor the timestamp of the subject database.
    # Attach for the whole transaction so scope edits and deletes cannot race notebook writes.
    source = Path(db.execute('PRAGMA database_list').fetchone()[2])
    notebook = source.with_name(source.name + '.visits.sqlite')
    if not create and not notebook.exists():
        return False
    db.execute('ATTACH DATABASE ? AS visits', (str(notebook),))
    return True


def forget_task(db, task_id):
    if (_attach(db, create=False) and
            db.execute("SELECT 1 FROM visits.sqlite_master WHERE name='judgment_visit_items'").fetchone()):
        db.execute('DELETE FROM visits.judgment_visit_items WHERE task_id=?', (task_id,))


@contextmanager
def _transaction(path, *, edit=False, notebook=True):
    with store.connect(path) as db:
        store.prepare(db)
        if notebook and _attach(db, create=edit):
            db.executescript(SCHEMA)
        with db:
            db.execute('BEGIN IMMEDIATE' if edit else 'BEGIN')
            yield db


def _attached(db):
    return any(row[1] == 'visits' for row in db.execute('PRAGMA database_list'))


def _scopes(db):
    tasks = [*task_matching.load_pilot()['tasks'], *(
        json.loads(row[0]) for row in db.execute('SELECT payload FROM judgment_tasks'))]
    configs = {r[0]: json.loads(r[1]) for r in db.execute('SELECT task_id,payload FROM judgment_scopes')}
    versions = dict(db.execute('SELECT task_id,version FROM judgment_review_versions'))
    return {t['id']: (t, configs.get(t['id']), agenda.scope_id(t, configs.get(t['id']), versions.get(t['id'], 0)))
            for t in tasks}


def _require(scopes, task_id, scope):
    if task_id not in scopes or scopes[task_id][2] != scope:
        raise Stale('任务已删除或研判范围发生变化，请重新加载后再操作。')
    return scopes[task_id]


def plan(task_id, path=None):
    with _transaction(path, notebook=False) as db:
        tasks = _scopes(db)
        if task_id not in tasks:
            raise KeyError(task_id)
        task, _, stamp = tasks[task_id]
    comparison = store.compare(task, True, path=path)
    with _transaction(path, notebook=False) as db:
        _require(_scopes(db), task_id, stamp)
    return agenda.compile_plan(task, comparison, stamp)


def for_survey(task, comparison, groups, selected, path=None):
    """Only return pairs backed by the disclosed work in this particular filtered survey."""
    with _transaction(path, notebook=False) as db:
        current = _scopes(db).get(task['id'])
        if current is None:
            raise Stale('任务已删除，请重新筛选。')
        _, config, stamp = current
    if config != comparison['config']:
        raise Stale('研判范围已更新，请重新筛选。')
    data = agenda.compile_plan(task, comparison, stamp)
    allowed = {(r['id'], i['indicator'], i['workUrl'], i['evidenceUrl'])
               for group in groups.values() for r in group for i in r['indicatorSources']}
    data['entries'] = [e for e in data['entries']
                       if (e['subjectId'], e['indicator'], e['workUrl'], e['sources'][0]['url']) in allowed]
    data['indicators'] = [i for i in data['indicators'] if not selected or i['indicator'] == selected]
    return data


def _subject(db, subject):
    row = db.execute('SELECT payload FROM subjects WHERE id=?', (subject,)).fetchone()
    if not row:
        raise Stale('调研对象不存在，请核对档案。')
    return json.loads(row[0])


def _now():
    return datetime.now(SHANGHAI).isoformat(timespec='seconds')


def _decode(r):
    return dict(**json.loads(r['payload']), version=r['revision'], active=bool(r['active']))


def _load(db, key):
    r = db.execute('SELECT * FROM visits.judgment_visit_items WHERE id=?', (key,)).fetchone()
    return _decode(r) if r else None


def _save(db, item, action, changes, stamp):
    item['version'] = item.get('version', 0) + 1
    item['updated'] = stamp
    payload = {k: v for k, v in item.items() if k not in ('version', 'active')}
    db.execute('''INSERT INTO visits.judgment_visit_items VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id)
        DO UPDATE SET revision=excluded.revision,active=excluded.active,payload=excluded.payload''',
               (item['key'], item['subjectId'], item['taskId'], item['indicator'], item['scope'],
                item['version'], int(item['active']), encode(payload)))
    event = dict(action=action, at=stamp, active=item['active'], **changes)
    db.execute('INSERT INTO visits.judgment_visit_history VALUES (?,?,?)', (item['key'], item['version'], encode(event)))


# Read only fields needed by the shortlist. Older notebooks can contain private
# replies and review notes. They stay on disk, including when an item is reselected.
_LIST_FIELDS = ('key', 'subjectId', 'name', 'taskId', 'taskTitle', 'indicator', 'label', 'scope',
                'token', 'kind', 'purpose', 'origin', 'question', 'wanted', 'conditions',
                'reason', 'workSummary', 'sources', 'boundary', 'workUrl', 'limited', 'evidenceAsk', 'notes',
                'version', 'active')


def _linked_summary(item, subject):
    """For earlier selections, resolve only one public work of this specific subject."""
    url = item.get('workUrl')
    if (item.get('kind') != 'match' or not url or item.get('subjectId') != subject.get('id')
            or not any(s.get('grade') in ('A', 'B') for s in item.get('sources', []))):
        return ''
    sources = subject.get('sources') or {}
    if not isinstance(sources, dict):
        return ''
    keys = {key for key, source in sources.items()
            if isinstance(source, dict) and source.get('url') == url and source.get('grade') != 'internal'}
    works = [work for work in subject.get('results') or [] if isinstance(work, dict)
             and any(isinstance(k, str) and k in keys for k in work.get('sources') or [])]
    if len(works) != 1 or works[0].get('grade') not in (None, 'A', 'B'):
        return ''
    return (works[0].get('reason') or works[0].get('role') or '').strip()


def board(path=None):
    with _transaction(path) as db:
        scopes = _scopes(db)
        tasks = [dict(id=k, scope=v, title=(c or {}).get('title') or t['title'])
                 for k, (t, c, v) in scopes.items()]
        items, people, profiles = [], {}, {}
        if _attached(db):
            rows = db.execute('''SELECT i.*, s.payload AS subject
                FROM visits.judgment_visit_items i JOIN subjects s ON s.id=i.subject_id
                WHERE i.active=1 ORDER BY i.rowid''')
            for row in rows:
                current = scopes.get(row['task_id'])
                if row['task_id'] and (not current or current[2] != row['scope']):
                    continue
                item = _decode(row)
                key = row['subject_id']
                if key not in people:
                    who = profiles[key] = json.loads(row['subject'])
                    people[key] = dict(id=key, name=who.get('name') or item['name'],
                                       unit=who.get('affiliation') or '', city=who.get('city') or '')
                if not item.get('workSummary'):
                    item['workSummary'] = _linked_summary(item, profiles[key])
                items.append({field: item[field] for field in _LIST_FIELDS if field in item})
    return dict(items=items, subjects=list(people.values()), tasks=tasks)


def _pin(db, item, now, note=None):
    old = _load(db, item['key'])
    if old:
        updated = False
        if note and note not in old.get('notes', []):
            if len(old.get('notes', [])) >= 50:
                raise ValueError('单项补充问题过多，请先整理。')
            old.setdefault('notes', []).append(note)
            updated = True
        if old.get('token') != item.get('token') and item['kind'] == 'match':
            # Retain a previously entered question when a matching public work is found.
            if old['kind'] == 'manual':
                prior = {key: old[key] for key in ('purpose', 'question', 'wanted', 'sources')}
                if prior not in old['notes']:
                    old['notes'].append(prior)
                old.pop('purpose', None)
                old.pop('origin', None)
            old.update(item)
            updated = True
        if not updated and old['active']:
            return False
        old['active'] = True
        _save(db, old, 'update' if updated else 'restore', dict(entry=item, note=note), now)
    else:
        _save(db, dict(**item, active=True, notes=[note] if note else []),
              'plan', dict(entry=item, note=note), now)
    return True


def select(selections, note=None, path=None):
    """Resolve all tokens server side, then write all tasks together or none."""
    wanted = {}
    for s in selections:
        wanted.setdefault(s['taskId'], set()).add(s['token'])
    selected = {}
    for task_id, tokens in wanted.items():
        compiled = plan(task_id, path)
        seen = set()
        for row in compiled['entries']:
            if row['token'] in tokens:
                seen.add(row['token'])
                selected[row['key']] = row
        if tokens != seen:
            raise Stale('指标或依据已变化，请重新筛选后再加入清单。')
    if note and len({item['subjectId'] for item in selected.values()}) != 1:
        raise ValueError('补充问题只能用于同一对象。')
    changed, now = 0, _now()
    with _transaction(path, edit=True) as db:
        scopes = _scopes(db)
        for item in selected.values():
            _require(scopes, item['taskId'], item['scope'])
            _subject(db, item['subjectId'])
            changed += _pin(db, item, now, note)
    return dict(keys=list(selected), changed=changed)


def manual(data, path=None):
    """Save an exploratory question or explicitly requested manual lead, never a public offer."""
    identity = data['subjectId']
    task_id, code, stamp = data['taskId'], data['indicator'], data['scope']
    with _transaction(path, edit=True) as db:
        subject = _subject(db, identity)
        slot = dict(label='', wanted='', conditions=[])
        title = ''
        if task_id:
            task, config, _ = _require(_scopes(db), task_id, stamp)
            title = (config or {}).get('title') or task['title']
            if code:
                slot = next((s for s in agenda.indicator_slots(task, config) if s['indicator'] == code), None)
                if not slot:
                    raise ValueError('指标不在当前任务范围内。')
        elif code or stamp:
            raise ValueError('请先选定任务。')
        context = '' if code else agenda.digest(data['purpose'], data['origin'])
        key = agenda.entry_id(identity, task_id, stamp, code, context)
        item = dict(key=key, subjectId=identity, name=subject['name'], taskId=task_id, taskTitle=title,
                    indicator=code, label=slot['label'], scope=stamp, conditions=slot['conditions'],
                    evidenceAsk=slot.get('evidenceAsk', ''),
                    question=data['question'], wanted=data['wanted'] or slot['wanted'],
                    purpose=data['purpose'], origin=data['origin'], sources=data['sources'], workUrl='',
                    urgent=False, choices=0, limited=True, boundary='自选线索，未计入公开对照',
                    reason=data['reason'], kind='manual' if code else 'general')
        existing = _load(db, key)
        extra = dict(question=data['question'], wanted=data['wanted'], purpose=data['purpose'],
                     sources=data['sources']) if existing and (
            any(existing.get(k) != item[k] for k in ('purpose', 'question', 'wanted', 'sources'))) else None
        changed = _pin(db, item, _now(), extra)
    return dict(keys=[key], changed=int(changed))


def set_active(targets, active, path=None):
    """Apply a selection change atomically, without losing questions or older records."""
    if not targets or len({t['key'] for t in targets}) != len(targets):
        raise ValueError('清单项为空或重复。')
    changed, now = 0, _now()
    with _transaction(path, edit=True) as db:
        scopes = _scopes(db) if active else {}
        for target in targets:
            item = _load(db, target['key'])
            if not item:
                raise KeyError(target['key'])
            if item['version'] != target['version']:
                raise Stale('清单已变更，请刷新后再试。')
            if active:
                _subject(db, item['subjectId'])
                if item['taskId']:
                    _require(scopes, item['taskId'], item['scope'])
            if item['active'] != active:
                item['active'] = active
                _save(db, item, 'restore' if active else 'archive', {}, now)
                changed += 1
    return dict(keys=[t['key'] for t in targets], changed=changed)
