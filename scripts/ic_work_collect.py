"""Incremental collection from approved public sources. Offline by default."""
import argparse
import json
import os
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--fetch', action='store_true', help='use public, unauthenticated HTTPS sources')
    p.add_argument('--cache', type=Path)
    p.add_argument('--refresh', action='store_true', help='ignore the retry schedule')
    p.add_argument('--limit', type=int, default=20, help='number of work records, zero for all')
    p.add_argument('--budget', type=int, default=160)
    p.add_argument('--domestic', action='store_true')
    p.add_argument('--timeout', type=int, default=15)
    options = p.parse_args()
    if min(options.limit, options.budget) < 0 or not 2 <= options.timeout <= 120:
        p.error('数量应为非负整数，超时时间应在 2 至 120 秒之间')
    root = Path(__file__).resolve().parents[1]
    os.environ.setdefault('DNEWS_RESEARCH_DOMAIN', 'ic')
    os.environ.setdefault('DNEWS_DISCOVERY_DB', str(root / 'news-data' / 'discovery-ic.sqlite'))
    os.environ.setdefault('DNEWS_DISCOVERY_SOURCES', str(root / 'resources' / 'discovery_sources_ic.json'))
    from src.work_sync import sync
    print(json.dumps(sync(root=options.cache, limit=options.limit, budget=options.budget,
                          offline=not options.fetch, refresh=options.refresh,
                          only_domestic=options.domestic, timeout=options.timeout), ensure_ascii=False))


if __name__ == '__main__':
    main()
