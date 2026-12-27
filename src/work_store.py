"""An atomic, read-only overlay for collected public source records.

The old paper generation remains independent. New source links survive a
rebuild and can be withdrawn without rewriting or deleting the original DB.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from src import paper_store

SCHEMA = 1
APP_ID = 0x41495357


def path_for(base):
    return Path(base).with_suffix('.works.sqlite')


def signature(base):
    target = path_for(base)
    try:
        st = target.stat()
        return target, st.st_mtime_ns, st.st_size
    except OSError:
        return target, 0, 0


def _pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


def _open(path):
    db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)
    db.execute('PRAGMA trusted_schema=OFF')
    if (db.execute('PRAGMA application_id').fetchone()[0] != APP_ID or
            db.execute('PRAGMA user_version').fetchone()[0] != SCHEMA):
        db.close()
        raise ValueError('目标不是可识别的成果采集索引')
    return db


def read(path):
    if not path.exists():
        return {}, {}, {}
    with closing(_open(path)) as c:
        data = []
        checksum = sha256()
        for table, field in (('records', 'key'), ('papers', 'id')):
            rows = {}
            for key, raw in c.execute(f'SELECT id,payload FROM {table} ORDER BY id'):
                row = json.loads(raw)
                if row.get(field) != key or not paper_store.source_ok(row.get('url', '')):
                    raise ValueError('采集记录来源与编号不一致')
                rows[key] = row
                checksum.update(raw.encode())
            data.append(rows)
        info = json.loads(c.execute('SELECT metadata FROM generation').fetchone()[0])
        if info.get('revision') != checksum.hexdigest():
            raise ValueError('采集索引与发布批次不一致')
        return *data, info


@contextmanager
def writer(target):
    """OS-managed writer lease. Process death cannot strand the queue."""
    target.parent.mkdir(exist_ok=True, parents=True)
    path = target.with_suffix(target.suffix + '.lock')
    with closing(sqlite3.connect(path, timeout=.25)) as lock:
        try:
            lock.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as e:
            raise BlockingIOError('采集任务正在运行') from e
        try:
            yield
        finally:
            lock.rollback()


def write(path, rows, docs, meta):
    path = Path(path).resolve()
    if path.exists():
        with closing(_open(path)):
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='work-', suffix='.sqlite', dir=path.parent)
    os.close(fd)
    tmp = Path(name)
    try:
        h = sha256()
        with closing(sqlite3.connect(tmp)) as db, db:
            db.execute(f'PRAGMA application_id={APP_ID}')
            db.execute(f'PRAGMA user_version={SCHEMA}')
            for table, values, field in [('records', rows, 'key'), ('papers', docs, 'id')]:
                db.execute(f'CREATE TABLE {table}(id TEXT PRIMARY KEY,payload TEXT NOT NULL)')
                for key, obj in sorted(values.items()):
                    if obj.get(field) != key or not paper_store.source_ok(obj.get('url', '')):
                        raise ValueError('采集记录缺少有效来源')
                    raw = _pack(obj)
                    h.update(raw.encode())
                    db.execute(f'INSERT INTO {table} VALUES (?,?)', (key, raw))
            db.execute('CREATE TABLE generation(metadata TEXT NOT NULL)')
            db.execute('INSERT INTO generation VALUES (?)', (_pack(dict(meta, revision=h.hexdigest())),))
            if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('采集索引未通过完整性检查')
        os.replace(tmp, path)
        return h.hexdigest()
    finally:
        tmp.unlink(missing_ok=True)


def overlay(base, extra):
    if not extra or not extra[2]:
        return base
    try:
        rows, articles, meta = read(extra[0])
        # Existing documents win byte-identical collisions. A second default
        # edition in one arXiv family cannot silently override a pinned article.
        documents = base.docs.copy()
        defaults = {d['family'] for d in documents.values() if d['default']}
        for ident, doc in articles.items():
            if ident in documents or ident != doc['id'] or not paper_store.source_ok(doc['url']):
                continue
            if doc['family'] in defaults:
                doc = {**doc, 'default': False}
            elif doc['default']:
                defaults.add(doc['family'])
            documents[ident] = doc
        # Keep the base file unchanged. A verified retraction also applies
        # to exact DOI aliases, including earlier editions in the old index.
        blocked_keys = {'doi:' + d for row in rows.values() if row.get('withdrawn')
                        for d in row.get('withdrawnIds', ())}
        blocked = {ident for ident, doc in documents.items()
                   if blocked_keys and any(blocked_keys.intersection(b['keys']) for b in doc['bindings'])}
        for ident in blocked:
            documents.pop(ident)
        for row in rows.values():
            ident = row.get('document')
            if row.get('projectPapers'):
                row['projectPapers'] = [p for p in row['projectPapers']
                                        if ('doi:' + p['doi']) not in blocked_keys and
                                        (not p.get('document') or p['document'] in documents)]
            if row.get('contributionIndex'):
                row['contributionIndex'] = [n for n in row['contributionIndex']
                                            if ('doi:' + n['doi']) not in blocked_keys]
            if ident in blocked or row.get('withdrawn'):
                row.pop('projectPapers', None)
                row.pop('contributionIndex', None)
                row.update(document='', coverage='', origin='', articleUrl='', withdrawn=True,
                           credits=[], assets=[{**a, 'state': 'lead'} for a in row['assets']])
                continue
            if not ident or row['grade'] not in ('A', 'B') or row.get('ambiguous') or row.get('withdrawn'):
                continue
            if ident not in documents:
                row.update(document='', coverage='', origin='', stale=True)
                continue
            doc = documents[ident]
            links = list(doc['bindings'])
            for b in row.get('bindings', []):
                if b not in links:
                    links.append(b)
            declarations = {(a['name'], a['role']): a for a in doc.get('declarations', [])}
            for credit in row.get('credits', []):
                if credit['via'] != 'pdf':
                    declarations.setdefault((credit['name'], credit['role']), credit)
            documents[ident] = {**doc, 'bindings': links, 'declarations': list(declarations.values())}
        info = {**base.info, 'revision': sha256((base.info.get('revision', '') + meta['revision']).encode()).hexdigest()}
        if not base.docs and articles and info.get('state') == 'absent':
            info.update(state='ready')
        merged = paper_store.Library(documents.values(), info)
        merged.collection = rows
        merged.collection_info = meta
        return merged
    except (OSError, sqlite3.Error, AttributeError, ValueError, TypeError, KeyError, IndexError):
        # A damaged extra file must never hide a previously readable library.
        lib = paper_store.Library(base.docs.values(), base.info)
        lib.collection_info = {'state': 'unreadable'}
        return lib
