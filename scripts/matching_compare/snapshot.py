"""Take a private, read-only-source snapshot of the workbench before running any engine."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import atexit
import tempfile
import os
from pathlib import Path
import shutil
import sqlite3
import sys

from .common import ROOT, artifact_root, sha, digest, load, write, must, offline

# These names refer to the IC data layout, never to a task, document or team.
DATABASES = ('research-subjects.sqlite', 'discovery-ic.sqlite',
             'discovery-ic.papers.sqlite', 'discovery-ic.papers.works.sqlite')


def source_files():
    return {f.relative_to(ROOT).as_posix(): sha(f)
            for folder, pattern in [('src', '*.py'), ('resources', '*.json')]
            for f in sorted((ROOT / folder).rglob(pattern)) if f.is_file()}


def freeze(folder, source, seed_cache=None):
    folder = artifact_root(folder)
    folder.mkdir(parents=True, exist_ok=False)
    immutable = folder / 'input'
    immutable.mkdir()
    files = {}
    # Only SQLite's backup API reads live files, including committed WAL entries.
    # If another writer updates any input during this window, refuse the mixed snapshot.
    from contextlib import ExitStack
    with ExitStack() as handles:
        opened = {}
        for name in DATABASES:
            p = source / name
            if not p.exists() and name.endswith('.works.sqlite'):
                continue
            must(p.is_file(), f'Input database missing: {p}')
            db = handles.enter_context(closing(sqlite3.connect(p.resolve().as_uri() + '?mode=ro', uri=True, timeout=30)))
            opened[name] = db, db.execute('PRAGMA data_version').fetchone()[0]
        code = source_files()
        # Pin all four SQLite read transactions before the longer backup and integrity checks.
        # Verify their versions overlap at one common instant. WAL writers may then continue.
        for name, (db, version) in opened.items():
            db.execute("BEGIN")
            db.execute("SELECT count(*) FROM sqlite_schema").fetchone()
            must(db.execute("PRAGMA data_version").fetchone()[0] == version, f'Input changed at start: {name}')
        for name, (db, _) in opened.items():
            with closing(sqlite3.connect(immutable / name)) as dest:
                db.backup(dest, pages=4096)
                must(dest.execute('PRAGMA quick_check').fetchall() == [('ok',)], name)
            files[name] = sha(immutable / name)
        for name, (db, version) in opened.items():
            must(db.execute('PRAGMA data_version').fetchone()[0] == version, f'Input changed: {name}')
    must(code == source_files(), 'Code or resources changed during capture')
    models = {}
    from src.team_model_files import MODELS, model_file
    for kind, config in MODELS.items():
        for f, (size, fingerprint) in config['files'].items():
            item = model_file(kind, f)
            must(item.stat().st_size == size and sha(item) == fingerprint, f'Check {kind}/{f}')
            models[kind + '/' + f] = fingerprint
    if seed_cache is not None:
        # Optional for repeat runs. Never write to the workbench model directory.
        with closing(sqlite3.connect(seed_cache.resolve().as_uri() + '?mode=ro', uri=True)) as src, \
                closing(sqlite3.connect(folder / 'features.sqlite')) as dest:
            src.backup(dest)
    record = dict(time=datetime.now(timezone.utc).isoformat(), files=files, code=code,
                  models=models, cache=sha(folder/'features.sqlite') if seed_cache else None,
                  python=sys.version, snapshot=digest([files, code, models]))
    write(folder / 'frozen.json', record)
    print('Frozen inputs:', record['snapshot'], len(files), 'databases')


def connect(folder, current='scratch'):
    """Give workbench code a writable disposable copy. Original inputs are never passed to it."""
    folder = artifact_root(folder)
    frozen = load(folder / 'frozen.json')
    must(source_files() == frozen['code'], 'Source code or reviewed corpus changed since snapshot')
    must(current and Path(current).name == current and current not in ('input', '.', '..'),
         'Invalid isolated scratch directory')
    # Each child gets a newly allocated directory. Release only that directory at process exit.
    temporary = tempfile.TemporaryDirectory(dir=folder, prefix=current + '-', ignore_cleanup_errors=True)
    atexit.register(temporary.cleanup)
    copy = Path(temporary.name)
    must(copy.parent == folder and not copy.is_symlink(), 'Unexpected scratch directory')
    for name, expected in frozen['files'].items():
        must(name in DATABASES, 'Unexpected database name')
        src = folder / 'input' / name
        dst = copy / name
        must(sha(src) == expected, f'Input drift: {name}')
        must(not dst.exists(), f'Use a fresh run directory: {dst}')
        shutil.copyfile(src, dst)
    tmp = copy / 'cache'
    tmp.mkdir(exist_ok=True)
    if frozen['cache'] and os.environ.get('MATCH_COMPARE_COLD') != '1':
        must(sha(folder / 'features.sqlite') == frozen['cache'], 'Rank cache changed')
        shutil.copyfile(folder / 'features.sqlite', tmp / 'features.sqlite')
    os.environ.update(DNEWS_RESEARCH_DOMAIN='ic', DNEWS_DISCOVERY_DB=str(copy/'discovery-ic.sqlite'),
                      DNEWS_RESEARCH_SUBJECTS_DB=str(copy/'research-subjects.sqlite'),
                      DNEWS_PAPER_EVIDENCE_DB=str(copy/'discovery-ic.papers.sqlite'),
                      DNEWS_DISCOVERY_SOURCES=str(ROOT/'resources'/'discovery_sources_ic.json'),
                      DNEWS_DATA_DIR=str(copy/'reports'), DNEWS_WORK_DIR=str(copy/'work'),
                      DNEWS_TEAM_INDEX=str(tmp))
    from src import discovery, research_subjects, paper_store
    for dbfile in (discovery._path(), research_subjects.database_path(), paper_store.database_path()):
        must(dbfile.resolve().parent == copy, 'Unisolated database path')
    return frozen


if __name__ == '__main__':
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--source', type=Path, default=ROOT / 'news-data')
    parser.add_argument('--seed-cache', type=Path)
    args = parser.parse_args()
    freeze(args.folder, args.source, args.seed_cache)
