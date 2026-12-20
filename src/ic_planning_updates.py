"""Coalesce imports and task edits. Reconsider the public evidence locally before spending API tokens."""
import asyncio
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import sqlite3
import time

from src import analysis_connection, ic_judgment, ic_planning_analysis as briefs
from src import ic_problem_discovery as discovery, research_subjects, task_matching
from src.discovery_lock import FileLock

LOGGER = logging.getLogger(__name__)
DEBOUNCE = 45


def enabled():
    return os.getenv('DNEWS_PLANNING_AUTO', '1').casefold() not in {'off', 'false', '0', 'no'}


def _path():
    return research_subjects.database_path().with_suffix('.planning-state.json')


def _read():
    try:
        state = json.loads(_path().read_text(encoding='utf-8'))
        return state if isinstance(state, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _write(state):
    target = _path()
    target.parent.mkdir(exist_ok=True, parents=True)
    temp = target.with_suffix('.tmp')
    temp.write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
    os.replace(temp, target)


def _collection(path):
    """The collector persists the final job after ingestion and editor updates. Never inspect a half-written batch."""
    if not Path(path).is_file():
        return ''
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='discovery_collection_jobs'").fetchone():
            return ''
        for job_id, status, payload in db.execute(
                'SELECT id,status,payload FROM discovery_collection_jobs ORDER BY started_at DESC,rowid DESC LIMIT 100'):
            if status == 'running':
                return None
            if status not in ('success', 'partial'):
                continue
            job = json.loads(payload)
            if job.get('trigger') == 'daily' or job.get('inserted') or job.get('updated'):
                return job_id
    return ''


def _signal(path):
    batch = _collection(path)
    if batch is None:
        return None
    # Report caches, contact changes and unrelated card writes never enqueue a job.
    with research_subjects.connect() as db:
        db.execute('BEGIN')
        sources = discovery.task_fingerprint(db)
    docs = discovery._directory()
    files = [task_matching.PILOT]
    if docs.is_dir():
        files.extend(sorted(f for f in docs.iterdir() if f.is_file() and f.suffix.lower() in discovery.SUPPORTED_EXTS))
    return discovery.digest([batch, sources, [(f.name, f.stat().st_mtime_ns) for f in files if f.is_file()]])


def status(days):
    """A lightweight read for an open tab. No preparation, generation or changes on a GET."""
    state, report = _read(), briefs._load(days)
    result = state.get('results', {}).get(str(days), {})
    return {'enabled': enabled(), 'pending': bool(enabled() and state.get('pending')),
            'running': briefs._LOCKS[days].locked(), 'checked': state.get('checked', 0),
            'saved': report['version'] if report else '', 'outcome': result.get('status', '')}

async def _review(days, earlier):
    previous = await asyncio.to_thread(briefs._load, days)
    # 30 d is the primary view. Keep an already used 7 d view current too.
    if days == 7 and not previous:
        return {'status': 'unused'}
    data = await asyncio.to_thread(discovery.prepare, days)
    service = analysis_connection.status()
    version = briefs._version(data, service)
    result = {'version': version, 'date': ic_judgment.today().isoformat(), 'calls': 0}
    if previous and previous.get('version') == version:
        return {**result, 'status': 'unchanged'}
    if not data['bundles']:
        return {**result, 'status': 'insufficient'}
    if not data.get('health', {}).get('semantic', True):
        return {**result, 'status': 'offline'}
    if not service['key_configured']:
        return {**result, 'status': 'unconfigured'}
    if (earlier.get('status') == 'failed' and earlier.get('version') == version
            and earlier.get('date') == result['date']):
        return earlier
    try:
        completed = await briefs.generate(days, version, automatic=True)
    except briefs.AnalysisConflict:
        raise
    except (ValueError, TimeoutError) as error:
        # One attempt per unchanged failed input per day. No private details or response bodies in logs.
        LOGGER.warning('IC planning (%s days) retained the previous brief (%s)', days, type(error).__name__)
        return {'version': version, 'date': result['date'], 'status': 'failed'}
    report = completed['report']
    return {**result, 'status': 'updated', 'updated': report['updated'], 'reused': report['reused'],
            'calls': report['calls'], 'usage': report['usage']}


async def process_next(db_path):
    """Called by the existing in-process worker. Coalesce rapid saves and survive a restart."""
    if not enabled():
        return False
    lock = FileLock(_path().with_suffix('.lock'))
    if not lock.acquire():
        return False
    try:
        stamp = await asyncio.to_thread(_signal, db_path)
        if not stamp:
            return False
        state = _read()
        if 'processed' not in state:
            # Installing the worker is not an ingestion event. Do not charge for historical jobs.
            _write({'processed': stamp})
            return False
        if state['processed'] == stamp:
            if state.pop('pending', None):
                _write(state)
            return False
        now = time.time()
        if state.get('pending') != stamp:
            state.update(pending=stamp, after=now + DEBOUNCE)
            _write(state)
            return False
        if now < state['after']:
            return False
        results = state.setdefault('results', {})
        for days in (30, 7):
            if await asyncio.to_thread(_signal, db_path) != stamp:
                return False
            try:
                results[str(days)] = await _review(days, results.get(str(days), {}))
            except briefs.AnalysisConflict:
                state.update(after=time.time() + DEBOUNCE)
                _write(state)
                return False
            _write(state)
        _write({'processed': stamp, 'checked': int(time.time()), 'results': results})
        return False
    finally:
        lock.close()
