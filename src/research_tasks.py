"""SQLite-backed research tasks and incremental material checks."""

import asyncio
from contextlib import closing
from datetime import datetime, timedelta
import json
import sqlite3
from uuid import uuid4

from src import discovery, research_task_scope as scopes


SCHEMA = """
CREATE TABLE IF NOT EXISTS research_tasks (
    id TEXT PRIMARY KEY, description TEXT NOT NULL, scope TEXT NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
    cursor INTEGER NOT NULL DEFAULT 0, checked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS research_task_materials (
    task_id TEXT NOT NULL REFERENCES research_tasks(id) ON DELETE CASCADE,
    item_id TEXT NOT NULL REFERENCES discovery_items(id) ON DELETE CASCADE,
    status TEXT NOT NULL, step TEXT NOT NULL, reason TEXT NOT NULL,
    manual INTEGER NOT NULL DEFAULT 0, score INTEGER NOT NULL, basis TEXT NOT NULL,
    PRIMARY KEY (task_id, item_id)
);
CREATE TABLE IF NOT EXISTS research_task_routes (
    task_id TEXT NOT NULL REFERENCES research_tasks(id) ON DELETE CASCADE,
    version INTEGER NOT NULL, steps TEXT NOT NULL, created_at TEXT NOT NULL,
    label TEXT NOT NULL, PRIMARY KEY (task_id, version)
);
CREATE TABLE IF NOT EXISTS research_task_model_previews (
    id TEXT PRIMARY KEY, scope TEXT NOT NULL, plan TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS research_task_activity (
    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES research_tasks(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL, message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_task_activity_task ON research_task_activity(task_id, id);
CREATE TABLE IF NOT EXISTS research_task_suggestions (
    task_id TEXT NOT NULL REFERENCES research_tasks(id) ON DELETE CASCADE,
    item_id TEXT NOT NULL REFERENCES discovery_items(id) ON DELETE CASCADE,
    step TEXT NOT NULL, text TEXT NOT NULL, resolved INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (task_id, item_id)
);
CREATE TABLE IF NOT EXISTS research_task_material_changes (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, item_id TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS research_task_material_insert AFTER INSERT ON discovery_items
BEGIN
    INSERT INTO research_task_material_changes(item_id) VALUES (NEW.id);
END;
CREATE TRIGGER IF NOT EXISTS research_task_material_update AFTER UPDATE OF payload ON discovery_items
WHEN NEW.title IS NOT OLD.title
  OR json_extract(NEW.payload, '$.abstract_text') IS NOT json_extract(OLD.payload, '$.abstract_text')
  OR json_extract(NEW.payload, '$.summary') IS NOT json_extract(OLD.payload, '$.summary')
  OR json_extract(NEW.payload, '$.summary_kind') IS NOT json_extract(OLD.payload, '$.summary_kind')
  OR json_extract(NEW.payload, '$.news_scope') IS NOT json_extract(OLD.payload, '$.news_scope')
BEGIN
    INSERT INTO research_task_material_changes(item_id) VALUES (NEW.id);
END;
CREATE TRIGGER IF NOT EXISTS research_task_material_merge AFTER UPDATE OF item_id ON discovery_aliases
WHEN NEW.item_id != OLD.item_id
BEGIN
    INSERT INTO research_task_materials(task_id,item_id,status,step,reason,manual,score,basis)
    SELECT task_id,NEW.item_id,status,step,reason,manual,score,basis
    FROM research_task_materials WHERE item_id=OLD.item_id
    ON CONFLICT(task_id,item_id) DO UPDATE SET status=excluded.status, step=excluded.step,
      reason=excluded.reason, manual=excluded.manual
    WHERE excluded.manual>research_task_materials.manual;
    INSERT OR IGNORE INTO research_task_suggestions(task_id,item_id,step,text,resolved)
    SELECT task_id,NEW.item_id,step,text,resolved FROM research_task_suggestions WHERE item_id=OLD.item_id;
END;
"""


def initialize(db_path=None):
    with closing(discovery._connect(db_path)) as db:
        db.executescript(SCHEMA)


def _json(value):
    return json.dumps(value, ensure_ascii=False)


def _get(db, task_id):
    row = db.execute('SELECT * FROM research_tasks WHERE id=?', (task_id,)).fetchone()
    if row is None:
        raise KeyError('未找到该任务')
    return row


def _current_route(db, task_id):
    row = db.execute('SELECT * FROM research_task_routes WHERE task_id=? ORDER BY version DESC LIMIT 1', (task_id,)).fetchone()
    return {'version': row['version'], 'steps': json.loads(row['steps'])}


def _activity(db, task_id, message):
    db.execute('INSERT INTO research_task_activity(task_id,created_at,message) VALUES (?,?,?)',
               (task_id, discovery._now(), message))


def _save_route(db, task_id, version, steps, label):
    db.execute('INSERT INTO research_task_routes VALUES (?,?,?,?,?)',
               (task_id, version, _json(steps), discovery._now(), label))
    _activity(db, task_id, f'路线 v{version} · {label}')


def _checkpoint(db):
    return db.execute('SELECT COALESCE(MAX(seq),0) FROM research_task_material_changes').fetchone()[0]


def _task_summary(row):
    return {'id': row['id'], 'scope': json.loads(row['scope']), 'paused': bool(row['paused']),
            'description': row['description'], 'created_at': row['created_at'], 'checked_at': row['checked_at']}


def list_tasks(db_path=None):
    with closing(discovery._connect(db_path)) as db:
        rows = db.execute("""
            SELECT t.*, (SELECT COUNT(*) FROM research_task_materials m
              WHERE m.task_id=t.id AND m.status='pending') pending
            FROM research_tasks t ORDER BY t.created_at DESC,t.rowid DESC
        """).fetchall()
    return [{**_task_summary(row), 'pending': row['pending']} for row in rows]


def get_task(task_id, db_path=None):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN')
        task = _task_summary(_get(db, task_id))
        rows = db.execute("""
            SELECT d.payload,d.collected_date,m.status,m.step,m.reason,m.manual
            FROM research_task_materials m JOIN discovery_items d ON d.id=m.item_id
            WHERE m.task_id=? AND m.status!='dismissed'
            ORDER BY m.score DESC,d.collected_date DESC,d.id DESC
        """, (task_id,)).fetchall()
        materials = [scopes.public_item(scopes.to_material(row)) | {
            key: row[key] for key in ('status', 'step', 'reason', 'manual')
        } for row in rows]
        task.update(
            route=_current_route(db, task_id), materials=materials,
            activity=[dict(row) for row in db.execute('SELECT id,created_at,message FROM research_task_activity '
                                                      'WHERE task_id=? ORDER BY id DESC LIMIT 30', (task_id,))],
            versions=[dict(row) | {'steps': json.loads(row['steps'])} for row in db.execute(
                'SELECT version,created_at,label,steps FROM research_task_routes WHERE task_id=? ORDER BY version DESC LIMIT 20', (task_id,)
            )],
            suggestions=[dict(row) for row in db.execute('SELECT s.item_id,s.step,s.text,d.title FROM research_task_suggestions s '
                        'JOIN discovery_items d ON d.id=s.item_id WHERE task_id=? AND resolved=0 ORDER BY d.collected_date DESC', (task_id,))],
        )
    return task


def _record_match(db, task_id, match):
    db.execute("""INSERT INTO research_task_materials(task_id,item_id,status,step,reason,score,basis)
        VALUES (:task_id,:id,:status,:step,:reason,:score,:basis)
        ON CONFLICT(task_id,item_id) DO UPDATE SET
          status=CASE WHEN research_task_materials.manual=0 THEN excluded.status ELSE research_task_materials.status END,
          step=excluded.step, reason=excluded.reason, score=excluded.score, basis=excluded.basis
        WHERE research_task_materials.status!='dismissed'
    """, {**match, 'task_id': task_id})


def _refresh_manual(db, task_id, scope, material):
    db.execute("""UPDATE research_task_materials SET step=?,reason=?,score=0,basis=?
        WHERE task_id=? AND item_id=? AND manual=1 AND status='accepted'""",
        (scopes.target_step(scope, material), '手动加入。本条未命中当前自动筛选条件。', material['basis'], task_id, material['id']))


def _history(db, task_id, scope):
    materials = scopes.read_materials(db)
    matches = scopes.rank(scope, materials)
    for match in matches:
        _record_match(db, task_id, match)
    matched_ids = {item['id'] for item in matches}
    manual_ids = {row[0] for row in db.execute("SELECT item_id FROM research_task_materials WHERE task_id=? AND manual=1 AND status='accepted'", (task_id,))}
    unmatched_manual_ids = manual_ids - matched_ids
    for material in materials:
        if material['id'] in unmatched_manual_ids:
            _refresh_manual(db, task_id, scope, material)
    db.execute('UPDATE research_tasks SET cursor=?,checked_at=? WHERE id=?', (_checkpoint(db), discovery._now(), task_id))
    return len(matches)


def save_model_preview(scope, plan, db_path=None):
    key = uuid4().hex
    expires = (datetime.now(discovery.LOCAL_TZ) + timedelta(hours=2)).isoformat(timespec='seconds')
    stored_rows = [{field: item[field] for field in ('id', 'status', 'step', 'reason', 'score', 'basis')} for item in plan['rows']]
    saved = {'rows': stored_rows, 'route': plan['route'], 'cursor': plan['cursor']}
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('DELETE FROM research_task_model_previews WHERE expires_at<=?', (discovery._now(),))
        db.execute('INSERT INTO research_task_model_previews VALUES (?,?,?,?)', (key, scope.model_dump_json(), _json(saved), expires))
    return key


def create_task(description, scope, db_path=None, *, preview_id=None):
    task_id = uuid4().hex
    now = discovery._now()
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        stored_plan = None
        if preview_id:
            row = db.execute('SELECT plan FROM research_task_model_previews WHERE id=? AND scope=? AND expires_at>?',
                             (preview_id, scope.model_dump_json(), now)).fetchone()
            if not row:
                raise ValueError('模型预览已过期、已使用或范围已经变更，请重新预览。')
            stored_plan = json.loads(row['plan'])
            db.execute('DELETE FROM research_task_model_previews WHERE id=?', (preview_id,))
        db.execute('INSERT INTO research_tasks(id,description,scope,created_at,checked_at) VALUES (?,?,?,?,?)',
                   (task_id, description, scope.model_dump_json(), now, now))
        if stored_plan:
            _save_route(db, task_id, 1, stored_plan['route'], '用户确认的模型辅助初稿')
            count = 0
            for match in stored_plan['rows']:
                if db.execute('SELECT 1 FROM discovery_items WHERE id=?', (match['id'],)).fetchone():
                    _record_match(db, task_id, match)
                    count += 1
            db.execute('UPDATE research_tasks SET cursor=? WHERE id=?', (stored_plan['cursor'], task_id))
            _activity(db, task_id, f'已保存模型预览中的 {count} 条收录或待确认候选。')
        else:
            _save_route(db, task_id, 1, scopes.draft_route(scope), '任务确认后的初稿')
            count = _history(db, task_id, scope)
            _activity(db, task_id, f'已筛查历史资料，找到 {count} 条收录或待确认候选。')
    return get_task(task_id, db_path)


def save_scope(task_id, scope, replace_route=False, db_path=None):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        row = _get(db, task_id)
        previous = scopes.Scope.model_validate_json(row['scope'])
        if previous.goal != scope.goal and not replace_route:
            raise ValueError('切换交付目标时，请确认按新目标生成路线版本。')
        db.execute('UPDATE research_tasks SET scope=? WHERE id=?', (scope.model_dump_json(), task_id))
        db.execute('DELETE FROM research_task_materials WHERE task_id=? AND manual=0', (task_id,))
        db.execute('DELETE FROM research_task_suggestions WHERE task_id=? AND resolved=0', (task_id,))
        if replace_route:
            current = _current_route(db, task_id)
            _save_route(db, task_id, current['version'] + 1, scopes.draft_route(scope), '按确认后的范围生成')
        count = _history(db, task_id, scope)
        _activity(db, task_id, f'按更新后的范围重新筛查，找到 {count} 条收录或待确认候选。')
    return get_task(task_id, db_path)


def _check_changes(db, task, *, checkpoint):
    scope = scopes.Scope.model_validate_json(task['scope'])
    task_id = task['id']
    rows = db.execute("""
        SELECT d.payload,d.collected_date FROM discovery_items d JOIN (
            SELECT DISTINCT item_id FROM research_task_material_changes WHERE seq>? AND seq<=?
        ) c ON c.item_id=d.id
    """, (task['cursor'], checkpoint)).fetchall()
    for row in rows:
        material = scopes.to_material(row)
        item_id = material['id']
        old = db.execute('SELECT status,basis,manual FROM research_task_materials WHERE task_id=? AND item_id=?',
                         (task_id, item_id)).fetchone()
        if old and old['status'] == 'dismissed':
            continue
        match = scopes.eligible(scope, material)
        if not match:
            if old and old['manual']:
                _refresh_manual(db, task_id, scope, material)
            elif old:
                db.execute('DELETE FROM research_task_materials WHERE task_id=? AND item_id=?', (task_id, item_id))
                _activity(db, task_id, f"资料更新后移出自动候选 · {material['title']}")
            db.execute('DELETE FROM research_task_suggestions WHERE task_id=? AND item_id=? AND resolved=0', (task_id, item_id))
            continue
        _record_match(db, task_id, match)
        if not old or old['basis'] != match['basis'] or (not old['manual'] and old['status'] != match['status']):
            label = '资料更新' if old else '加入待确认' if match['status'] == 'pending' else '自动加入'
            _activity(db, task_id, f"{label} · {match['title']}")
        if scope.goal == 'reproduce' and match['status'] == 'accepted' and match['basis'] == 'abstract' and match['reproducibility_signal']:
            suggestion = f"核对《{match['title']}》提到的公开资料是否能作为复现基线，并记录可获得的输入与限制。"
            db.execute('INSERT OR IGNORE INTO research_task_suggestions(task_id,item_id,step,text) VALUES (?,?,?,?)',
                       (task_id, item_id, 'baseline', suggestion))
        else:
            db.execute('DELETE FROM research_task_suggestions WHERE task_id=? AND item_id=? AND resolved=0', (task_id, item_id))
    db.execute('UPDATE research_tasks SET cursor=?,checked_at=? WHERE id=?', (checkpoint, discovery._now(), task_id))


def _process_changes(db_path):
    with closing(discovery._connect(db_path)) as db, db:
        if not db.execute('SELECT 1 FROM research_tasks WHERE paused=0 AND cursor<? LIMIT 1', (_checkpoint(db),)).fetchone():
            return False
        db.execute('BEGIN IMMEDIATE')
        checkpoint = _checkpoint(db)
        tasks = db.execute('SELECT * FROM research_tasks WHERE paused=0 AND cursor<?', (checkpoint,)).fetchall()
        for task in tasks:
            _check_changes(db, task, checkpoint=checkpoint)
    return bool(tasks)


async def process_next(db_path):
    return await asyncio.to_thread(_process_changes, db_path)


def change_tracking(task_id, paused, db_path=None):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        task = _get(db, task_id)
        if paused is not None and bool(task['paused']) != paused:
            db.execute('UPDATE research_tasks SET paused=? WHERE id=?', (int(paused), task_id))
            _activity(db, task_id, '暂停跟踪' if paused else '恢复跟踪')
        if paused is False or (paused is None and not task['paused']):
            _check_changes(db, task, checkpoint=_checkpoint(db))
    return get_task(task_id, db_path)


def decide_material(task_id, item_id, status, db_path=None):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        _get(db, task_id)
        result = db.execute('UPDATE research_task_materials SET status=?,manual=1 WHERE task_id=? AND item_id=?',
                            (status, task_id, item_id))
        if not result.rowcount:
            raise KeyError('该资料不在任务中')
        title = db.execute('SELECT title FROM discovery_items WHERE id=?', (item_id,)).fetchone()[0]
        if status == 'dismissed':
            db.execute('UPDATE research_task_suggestions SET resolved=1 WHERE task_id=? AND item_id=?', (task_id, item_id))
        _activity(db, task_id, ('手动加入' if status == 'accepted' else '手动移出') + ' · ' + title)
    return get_task(task_id, db_path)


def edit_route(task_id, version, steps, db_path=None):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        _get(db, task_id)
        current = _current_route(db, task_id)
        if version != current['version']:
            raise ValueError('路线已有更新，请刷新后重新编辑。')
        if sorted(step['id'] for step in steps) != sorted(step['id'] for step in current['steps']):
            raise ValueError('请保留路线步骤的标识。')
        if steps != current['steps']:
            _save_route(db, task_id, version + 1, steps, '手动编辑')
    return get_task(task_id, db_path)


def decide_suggestion(task_id, item_id, accept, db_path=None):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        _get(db, task_id)
        suggestion = db.execute('SELECT * FROM research_task_suggestions WHERE task_id=? AND item_id=? AND resolved=0',
                                (task_id, item_id)).fetchone()
        if suggestion is None:
            raise KeyError('该路线建议已处理或已失效')
        if accept:
            route = _current_route(db, task_id)
            step = next((step for step in route['steps'] if step['id'] == suggestion['step']), None)
            if step is None:
                raise ValueError('当前路线中已没有该步骤。')
            step['notes'] = '\n'.join(filter(None, [step.get('notes'), suggestion['text']]))
            _save_route(db, task_id, route['version'] + 1, route['steps'], '接受资料带来的建议')
        db.execute('UPDATE research_task_suggestions SET resolved=1 WHERE task_id=? AND item_id=?', (task_id, item_id))
    return get_task(task_id, db_path)
