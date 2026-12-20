"""Audit or apply a reviewed project manifest, in priority order.

Example: python scripts/backfill_ic_projects.py --folder .runtime/ic-projects-20261220
The default operates on a disposable database snapshot, never the live cards.
"""
import argparse
from contextlib import closing
from datetime import date
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.ic_preview_server import configure_environment
from scripts.collect_ic_project_funding import read, save
from src import research_subjects as store, subject_projects as grants


def backup(source, target):
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as db:
        with closing(sqlite3.connect(target)) as out:
            db.backup(out)
            if out.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('数据库快照校验失败')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--folder', required=True, type=Path)
    cli.add_argument('--apply', action='store_true')
    cli.add_argument('--through-phase', type=int, choices=(0, 1, 2), default=2)
    cli.add_argument('--batch-size', type=int, default=32)
    cli.add_argument('--reviewed', help='批次内的复核清单文件名，默认读取 reviewed.json 或内置已核验项目')
    args = cli.parse_args()
    folder = args.folder.resolve()
    manifest = (folder / (args.reviewed or 'reviewed.json')).resolve()
    if (not folder.is_relative_to(ROOT / '.runtime') or not manifest.is_relative_to(folder)
            or args.batch_size < 1 or args.batch_size > 100):
        cli.error('请使用 .runtime 下的项目批次，单批最多 100 张')
    if not args.reviewed and not manifest.exists():
        manifest = ROOT / 'resources/ic_project_awards_20261220.json'
    if not manifest.is_file():
        cli.error('缺少已核验清单')
    os.environ['DNEWS_DISCOVERY_AUTO'] = '0'
    configure_environment()
    live = store.database_path().resolve()
    if not live.is_file():
        cli.error('现有人员数据库不存在')
    data = read(folder / 'funding-plan.json')
    orders = [(p[0], sid) for p, sid in data['plan']]
    funding = read(folder / 'paper-funding.json')
    rows = read(manifest)
    grants.validate_list(rows)
    stamp = sha256(manifest.read_bytes()).hexdigest()[:12]
    inputs = {p: sha256((folder / p).read_bytes()).hexdigest()
              for p in ('funding-plan.json', 'paper-funding.json')}
    name = folder.name + '-' + stamp
    label = name + '-through-' + str(args.through_phase)
    preview = folder / (label + '.dry-run.json')
    target = folder / (label + '.committed.json')
    print('apply' if args.apply else 'dry run', name, len(rows), flush=True)
    day = date.today().isoformat()
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        if args.apply:
            if not preview.is_file() or read(preview).get('inputs') != inputs:
                cli.error('请先用同一份来源清单完成离线检查')
            if target.exists():
                print('Rechecking a committed campaign without replacing its receipt.')
            copy = folder / (label + '.before.sqlite')
            if not copy.exists():
                staging = Path(tmp) / 'snapshot.sqlite'
                backup(live, staging)
                staging.replace(copy)
            path = live
        else:
            path = Path(tmp) / 'audit.sqlite'
            backup(live, path)

        def show(phase, done, tally):
            print('phase', phase, done, tally.get('added', 0), 'new links', flush=True)

        outcome = grants.campaign(rows, orders, name, path=path, mentions=funding['mentions'],
                                  batch_size=args.batch_size, last_phase=args.through_phase, day=day, report=show)
        outcome.update(id=name, checkedOn=day, throughPhase=args.through_phase, applied=args.apply,
                       activeTasks=data['active'], inputs=inputs)
        with store.connect(path) as db:
            if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('写入后校验失败')
            if db.execute('PRAGMA foreign_key_check(research_project_links)').fetchone():
                raise RuntimeError('项目关联校验失败')
            recorded = {c['id']: c for c in store.catalog(path)}
            for row in outcome['cards']:
                items = recorded[row['id']].get('publicProfile', {}).get('projects', [])
                for key, role, _ in row['links']:
                    if sum(p.get('awardKey') == key and p['role'] == role for p in items) != 1:
                        raise RuntimeError('能力卡回查失败 ' + key)
        output = (target if not target.exists() else target.with_suffix('.recheck.json')) if args.apply else preview
        save(output, outcome)
        print('done', outcome['tallies'], output.name, flush=True)


if __name__ == '__main__':
    main()
