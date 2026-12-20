"""Finish only incomplete OpenAlex lookups after a cooldown. No paid endpoint or DB writes.

The saved byline candidates still require per-work scope and attribution review.
"""
import argparse
from collections import Counter
from datetime import datetime
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.enrich_subject_corpus import configure_environment, read, write, stamp, _budget_checked
from scripts.extend_subject_evidence import byline
from src import subject_campaign as campaign, subject_enrichment as flow, research_subjects as store
from src.discovery_lock import FileLock


def needs_retry(report):
    return (not report['blocked'] and 'OpenAlex' in report['network']['limit']
            and not report['stats']['found'] and not report['linkedWorks'])


class SlowReader(campaign.CampaignReader):
    """Leave ample spacing between filtered queries as well as after a 429."""

    def _read(self, url, service):
        if service == 'OpenAlex' and 'filter=' in url and url not in self.cache:
            delay = self.pool.next_filter - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.pool.next_filter = time.monotonic() + 10
        return super()._read(url, service)


def run(root, plan, budget):
    old = flow.latest()
    todo = []
    counts = Counter()
    for i, row in enumerate(plan['rows'], 1):
        filename = f'{i:04d}.json'
        saved = read(root/'commits'/filename)
        receipt = saved['report']
        if not needs_retry(receipt):
            continue
        dst = root/'retry'/filename
        if dst.exists() and (not read(dst)['network']['limit'] or read(dst)['search']['publications']):
            counts['cached'] += 1
            continue
        if row['id'] != saved['id'] or receipt != old.get(row['id']):
            raise ValueError('核对记录已改变，停止补查')
        todo.append((i, row, dst, receipt['campaignId']))
    history = [read(f) for d in ('retry', 'retry-failed') for f in (root / d).glob('*.json')]
    used = sum(round(rec['network']['openAlexUsd'] * 10000) for rec in history)
    pool = campaign.Pool(max(0, budget - used))
    last_limit = max((datetime.fromisoformat(rec['time']).timestamp() for rec in history
                      if rec['network']['limit']), default=0)
    pool.next_filter = 0
    next_card = max(0, last_limit + 100 - time.time()) + time.monotonic()

    def one(args):
        index, row, dst, key = args
        with store.connect() as db:
            ctx = flow._state(db, row['id'])
            if flow._previous(db, row['id'])['signature'] != ctx['signature']:
                raise ValueError('卡片已改变，停止补查')
        if dst.exists():
            past = read(dst)
            if not past['network']['limit'] or past['search']['publications']:
                raise ValueError('已有成功核对记录')
            write(root/'retry-failed'/(dst.stem+'-'+str(int(datetime.fromisoformat(past['time']).timestamp()))+'.json'), past)
        client = SlowReader(pool, row)
        result = byline(ctx, client)
        network = client.usage()
        record = {'id': row['id'], 'phase': row['phase'], 'stage': 'afterCooldown', 'time': stamp(),
                  'prior': key, 'signature': ctx['signature'], 'search': result, 'network': network}
        write(dst, record)
        return index, result

    for args in todo:
        for attempt in range(2):
            if pool.used >= pool.budget or (pool.remaining is not None and pool.remaining < 10):
                print('quota', dict(counts), pool.stats(), flush=True)
                return
            time.sleep(max(0, next_card - time.monotonic()))
            index, result = one(args)
            if not result['network']['limit'] or result['publications']:
                break
            counts['limited'] += 1
            next_card = time.monotonic() + 120
            if attempt or counts['limited'] > 2:
                print('rate limit', dict(counts), pool.stats(), flush=True)
                return
        counts['checked'] += 1
        counts['candidates'] += len(result['publications'])
        counts['blocked'] += int(result['blocked'])
        if counts['checked'] % 10 == 0:
            print(index, dict(counts), pool.stats(), flush=True)
    print('completed', dict(counts), pool.stats(), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', required=True)
    parser.add_argument('--credits', type=int, default=60)
    opts = parser.parse_args()
    os.environ['DNEWS_DISCOVERY_AUTO'] = '0'
    configure_environment()
    root = (ROOT/'.runtime'/opts.directory).resolve()
    if root.parent != (ROOT/'.runtime').resolve() or not 0 < opts.credits <= 65:
        parser.error('请核实目录和免费额度')
    with FileLock(root/'retry.lock'):
        run(root, _budget_checked(root, read(root/'plan.json')), opts.credits)
