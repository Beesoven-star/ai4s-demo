"""One resumable run on the current workbench. No scheduled jobs.

Use --plan and --collect, audit the staged works, then run commit_subject_corpus.
Review files contain public metadata
and numeric usage only. Candidate metadata never enters the formal libraries
until its permitted identifiers and the current card are checked again.
"""
import argparse
import asyncio
from collections import Counter
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.ic_preview_server import configure_environment
from src import discovery, subject_campaign as campaign, subject_enrichment as flow
from src import research_subjects as subjects, subject_relevance as relevance
from src.discovery_lock import FileLock


def read(file, default=None):
    return json.loads(file.read_text(encoding='utf8')) if file.is_file() else default


def write(file, data):
    file.parent.mkdir(exist_ok=True, parents=True)
    temp = file.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf8')
    # Another process may be reading the previous snapshot on Windows.
    # Retry only the local rename, never a paid lookup or model call.
    for attempt in range(9):
        try:
            temp.replace(file)
            return
        except PermissionError:
            if attempt == 8:
                raise
            time.sleep(min(.4, .02 * 2 ** attempt))


def stamp():
    return flow._now().isoformat()


def file_for(root, number):
    return root / 'queue' / f'{number:04d}.json'


def event(root, row, stage, **extra):
    data = {'time': stamp(), 'id': row['id'], 'phase': row['phase'], 'stage': stage, **extra}
    with (root / 'events.jsonl').open('a', encoding='utf8') as log:
        log.write(json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n')


def append_status(root, data):
    write(root / 'progress.json', data)
    print(json.dumps(data, ensure_ascii=False), flush=True)


def previous_credits(root):
    log = root / 'events.jsonl'
    if not log.exists():
        return 0
    return sum(round(json.loads(line).get('network', {}).get('openAlexUsd', 0) * 10000)
               for line in log.read_text(encoding='utf8').splitlines() if line.strip())


def _budget_checked(root, plan):
    if not plan or len(plan['rows']) + len(plan['existing']) != plan['total']:
        raise ValueError('记录不全，停止执行')
    ids = set(plan['existing']) | {r['id'] for r in plan['rows']}
    if len(ids) != plan['total'] or not ids.issubset({c['id'] for c in subjects.catalog()}):
        raise ValueError('目录范围已改变，请先检查本次队列')
    if os.getenv('DNEWS_SUBJECT_ONLINE', '1').lower() in ('0','false','off'):
        raise ValueError('当前未允许联网核对')
    return plan


def selection(plan, args):
    for n, row in enumerate(plan['rows'], 1):
        if n < args.start or (args.end and n > args.end):
            continue
        yield n, row


async def collect(root, plan, args):
    counts = Counter()
    start = time.monotonic()
    pool = campaign.Pool(max(0, args.credits - previous_credits(root)))
    slots = asyncio.Semaphore(args.workers)
    model_slots = asyncio.Semaphore(2)

    async def single(n, row):
        file = file_for(root, n)
        sid = row['id']
        old = read(file, {})
        if old and old['id'] != sid:
            raise ValueError('队列编号不匹配')
        if old.get('done') or old.get('applied'):
            counts['reused'] += 1
            return
        async with slots:
            ctx = await asyncio.to_thread(flow._context, sid)
            if 'cached' in ctx:
                write(file, {'id': sid, 'cached': True, 'done': True, 'applied': True, 'report': ctx['cached']})
                counts['cached'] += 1
                return
            if not ctx['service'].get('key_configured'):
                raise ValueError('模型未配置，暂停队列')
            started = time.monotonic()
            rec = {'id': sid, 'signature': ctx['signature'], 'started': stamp()}
            if 'search' in old and old['signature'] == ctx['signature']:
                rec = old
            else:
                client = campaign.CampaignReader(pool, row)
                try:
                    batch = await asyncio.to_thread(flow._search, ctx, client)
                except Exception as exc:
                    event(root, row, 'failedSearch', network=client.usage(), cause=type(exc).__name__)
                    raise
                event(root, row, 'search', network=batch['network'], stats=batch['stats'])
                rec['search'] = batch
                write(file, rec)
            batch = deepcopy(rec['search'])
            async with model_slots:
                await flow._review(ctx, batch)
            if batch['usage'].get('calls'):
                event(root, row, 'review', model=batch['model'], usage=batch['usage'],
                      failed=bool(batch.get('modelError')))
            rec.update(done=True, finished=stamp(), batch=batch, elapsed=round(time.monotonic() - started, 2))
            write(file, rec)
            counts['checked'] += 1
            counts['blocked'] += int(batch['blocked'])
            counts['offers'] += int(any(batch[k] for k in ('projects','publications','sites','notices')))
            counts['papers'] += len(batch['publications'])
            counts['failedModels'] += int(bool(batch.get('modelError')))

    async def guarded(n, row):
        try:
            await single(n, row)
        except Exception as exc:
            counts['errors'] += 1
            event(root, row, 'error', cause=type(exc).__name__,
                  line=[(Path(x.filename).name, x.lineno) for x in traceback.extract_tb(exc.__traceback__)[-3:]])
            print('ERROR', n, type(exc).__name__, flush=True)

    work = list(selection(plan, args))
    for phase in range(3):
        segment = [(n,r) for n,r in work if r['phase']==phase]
        for i in range(0, len(segment), args.batch):
            group = segment[i:i+args.batch]
            if (root / 'pause').exists():
                print('PAUSED', flush=True)
                return
            await asyncio.gather(*(guarded(n, row) for n, row in group))
            append_status(root, {'through': group[-1][0], 'time': stamp(), 'phase': phase, 'run': dict(counts),
                                 'seconds': round(time.monotonic() - start), 'network': pool.stats()})
            if counts['errors'] >= 6 or counts['failedModels'] >= 7:
                raise RuntimeError('异常集中，暂缓后续请求并保留队列进度')
    print('COLLECTION FINISHED', dict(counts), flush=True)


def snapshot(root):
    target = root / 'before'
    target.mkdir(parents=True, exist_ok=False)
    for source in (discovery._path(), subjects.database_path()):
        from contextlib import closing
        with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True)) as con, \
             closing(sqlite3.connect(target/source.name)) as dest:
            con.backup(dest)
            if dest.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('备份校验未通过')


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--plan', action='store_true')
    mode.add_argument('--collect', action='store_true')
    parser.add_argument('--directory', required=True)
    parser.add_argument('--start', type=int, default=1)
    parser.add_argument('--end', type=int)
    parser.add_argument('--batch', type=int, default=16)
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--credits', type=int, default=410)
    args = parser.parse_args()
    if not (1 <= args.workers <= 8 and 1 <= args.batch <= 40 and args.start >= 1 and args.credits >= 0):
        parser.error('请检查批量参数')
    os.environ['DNEWS_DISCOVERY_AUTO'] = '0'
    configure_environment()
    root = (ROOT / '.runtime' / args.directory).resolve()
    if root.parent != (ROOT / '.runtime').resolve():
        parser.error('使用 .runtime 下的独立批次目录')
    if args.plan:
        root.mkdir(exist_ok=False)
        snapshot(root)
        write(root/'plan.json', campaign.plan())
        return
    plan = _budget_checked(root, read(root/'plan.json'))
    if args.collect:
        with FileLock(root/'collect.lock'):
            asyncio.run(collect(root, plan, args))


if __name__ == '__main__':
    main()
