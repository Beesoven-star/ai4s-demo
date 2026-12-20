"""Compare planning releases against one local snapshot. Explicit --live only. Never publish a run."""
import argparse
import asyncio
from collections import Counter
from contextlib import closing
from datetime import date
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.ic_preview_server import configure_environment


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def freeze(folder):
    from src import ic_judgment, research_subjects, ic_problem_discovery
    target = folder / 'input'
    target.mkdir(parents=True, exist_ok=True)
    manifest = target / 'manifest.json'
    if not manifest.exists():
        for path, name in ((research_subjects.database_path(), 'people.sqlite'),
                           (Path(os.environ['DNEWS_DISCOVERY_DB']), 'materials.sqlite')):
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db, \
                    closing(sqlite3.connect(target/name)) as backup:
                db.backup(backup)
        (target/'work').mkdir(exist_ok=True)
        for file in ic_problem_discovery._directory().glob('*'):
            if file.is_file() and file.suffix.lower() in ic_problem_discovery.SUPPORTED_EXTS:
                shutil.copy2(file, target/'work'/file.name)
        save(manifest, {'date': ic_judgment.today().isoformat()})
    day = date.fromisoformat(read(manifest)['date'])
    os.environ.update(DNEWS_RESEARCH_SUBJECTS_DB=str(target/'people.sqlite'),
                      DNEWS_DISCOVERY_DB=str(target/'materials.sqlite'), DNEWS_WORK_DIR=str(target/'work'))
    ic_judgment.today = lambda: day


async def run(args):
    from src import ic_planning_analysis as briefs, ic_problem_discovery as search, analysis_connection as service
    root = args.folder.resolve()
    freeze(root)
    folder = root/args.variant
    folder.mkdir(exist_ok=True)
    calls = []
    real = service.complete

    async def capture(prompt, **kwargs):
        stamp = time.monotonic()
        call = {'input': search.digest(prompt)}
        calls.append(call)
        try:
            answer = await real(prompt, **kwargs)
            call['usage'] = getattr(answer, 'usage', {})
            save(folder/f'answer-{n}-{len(calls)}.json', str(answer))
            return answer
        except Exception as exc:
            call.update(error=type(exc).__name__, usage=getattr(exc, 'usage', {}))
            raise
        finally:
            call['seconds'] = round(time.monotonic()-stamp, 2)
            save(folder/f'usage-{n}.json', calls)

    for n in range(1, args.runs+1):
        path = folder/f'run-{n}.json'
        if path.exists():
            print('Recorded', path.name)
            continue
        if (folder/f'usage-{n}.json').exists():
            raise SystemExit('Call recorded without final result. Inspect usage before another run.')
        calls.clear()
        start = time.monotonic()
        search._prepare.cache_clear()
        data = search.prepare(args.days)
        version = briefs._version(data, service.status())
        snapshot = folder/'input.json'
        if snapshot.exists() and read(snapshot)['version'] != version:
            raise SystemExit('Different inputs or implementation. Use a new variant.')
        if not snapshot.exists():
            save(snapshot, {'version': version, 'model': service.status()['model'], 'data': data})
        print('Prepared', args.variant, n, version[:10], data['metrics'], flush=True)
        if not args.live:
            return
        result = {'version': version, 'localSeconds': round(time.monotonic()-start, 2)}
        try:
            with patch.object(service, 'complete', capture), patch.object(briefs, '_load', lambda days: None), \
                    patch.object(briefs, '_save', lambda *a, **kw: None):
                board = await briefs.generate(args.days, version, fresh=True)
            result['report'] = board['report']
        except Exception as exc:
            result['error'] = type(exc).__name__
            if not calls or not any(call.get('usage') for call in calls):
                raise
        finally:
            result['calls'] = list(calls)
            usage = Counter()
            for call in calls:
                usage.update(call.get('usage', {}))
            result.update(usage=dict(usage), seconds=round(time.monotonic()-start, 2))
            if usage or 'report' in result:
                save(path, result)
        print('Run', n, len(calls), dict(usage), result.get('error'), [r['question'] for r in
              result.get('report', {}).get('rows', [])], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder', type=Path, required=True)
    parser.add_argument('--variant', required=True)
    parser.add_argument('--days', type=int, choices=(7,30), default=30)
    parser.add_argument('--runs', type=int, choices=range(1,6), default=3)
    parser.add_argument('--live', action='store_true', help='Paid model requests, one trial per run.')
    options = parser.parse_args()
    if not options.folder.resolve().is_relative_to((ROOT/'.runtime').resolve()) or not options.variant.replace('-', '').isalnum() or options.variant == 'input':
        parser.error('Use a dedicated folder below .runtime and a simple variant name.')
    os.environ.update(DNEWS_TEAM_ONLINE='0', DNEWS_DISCOVERY_AUTO='0')
    configure_environment()
    asyncio.run(run(options))
