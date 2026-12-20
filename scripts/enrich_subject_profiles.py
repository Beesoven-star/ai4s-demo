"""Run a bounded, resumable batch of public-profile checks on the local IC workbench."""
import argparse
import asyncio
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.ic_preview_server import configure_environment
from src import discovery, research_subjects as subjects, subject_enrichment as flow, subject_publications as bib, subject_sites
from src.ic_observations import SHANGHAI


def inventory():
    """Approximate possible starting points from local, non-conflicting sources. No network."""
    counts = Counter()
    with subjects.connect() as db:
        catalog = {c['id']: bib.linked_school(db, c) for c in subjects.catalog()}
        for card in catalog.values():
            org = bib.school(card, catalog)
            if bib.conflict(db, card):
                counts['身份需核对'] += 1
            elif (org and bib.number(card, 'A')) or bib.number(card, 'I') or card.get('paperGroup'):
                counts['有作者和单位编号或有机构编号'] += 1
            elif any(subject_sites._eligible(u) for u in bib.urls(card)):
                counts['可沿已有网页查找'] += 1
            elif any(bib.papers.doi_of(s.get('url', '')) for s in card.get('sources', {}).values()):
                counts['可从已有 DOI 反查'] += 1
            elif org:
                counts['有上级机构编号'] += 1
            else:
                counts['缺少直接线索'] += 1
    return counts


def reading_usage():
    """Read once per model response, never once per DOI. Do not apportion mixed batches."""
    path = discovery._path().resolve()
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'discovery_items', 'ic_paper_analysis'} <= tables:
            return {}
        papers = dict(db.execute("""SELECT i.id,a.status FROM discovery_items i
            JOIN ic_paper_analysis a ON a.item_id=i.id
            WHERE json_extract(i.payload,'$.verification_note') LIKE ?""", (bib.PROFILE_NOTE + '%',)))
        totals, tracked = {}, set()
        if 'ic_paper_reading_usage' in tables:
            for model, raw_ids, raw_usage in db.execute('SELECT model,item_ids,usage FROM ic_paper_reading_usage'):
                item_ids = set(json.loads(raw_ids))
                relevant = item_ids.intersection(papers)
                if not relevant:
                    continue
                tracked.update(relevant)
                label = '仅补库论文' if relevant == item_ids else '含其他论文的混合批次，整批用量'
                counters = totals.setdefault(label, {}).setdefault(model, Counter())
                data = json.loads(raw_usage)
                counters.update(data)
                counters['调用次数'] += 1
                if 'total_tokens' not in data:
                    counters['未返回用量的调用'] += 1
    return {'阅读状态': dict(Counter(papers.values())), '按批统计': totals,
            '无批次记录的已读论文': sum(state == 'ready' and k not in tracked for k, state in papers.items())}


async def batch(rows, limit):
    checked = 0
    total = Counter()
    model = Counter()
    network = Counter()
    quota = 0
    for card in rows:
        if checked >= limit:
            break
        result = await flow.enrich(card['id'])
        if result['cached']:
            continue
        report = result['report']
        checked += 1
        total.update(report['stats'])
        model.update(report['usage'])
        network.update(report['network']['requests'])
        quota += report['network']['openAlexUsd']
        print(subjects.encode({'id': card['id'], 'name': card['name'], **report}), flush=True)
        if report['network']['limit'] or report.get('reviewFailed'):
            print('检测到限流或模型复核失败。本轮已停止，已核实的资料保留。')
            break
    print(subjects.encode({'checked': checked, 'total': dict(total), 'model': dict(model),
                           'requests': dict(network), 'openAlexUsd': round(quota, 6),
                           '口径': '本批卡片核对。新论文的后台阅读单独计量，可在阅读完成后运行无参数统计。'}))


def main():
    parser = argparse.ArgumentParser(description='按已有卡片追查公开科研资料。默认只统计本地线索。')
    parser.add_argument('--run', action='store_true', help='启用外部检索和模型核对，通过后写入本库')
    parser.add_argument('--limit', type=int, default=5, help='最多新核对多少张卡，默认 5 张')
    parser.add_argument('--id', action='append', help='指定卡片编号，可多次使用')
    args = parser.parse_args()
    if args.limit <= 0:
        parser.error('批次数量须为正整数')
    os.environ['DNEWS_DISCOVERY_AUTO'] = '0'
    configure_environment()
    if not args.run:
        summary = inventory()
        print(subjects.encode({'卡片': sum(summary.values()), '首选起点': dict(summary),
                               '有核对记录': len(flow.latest()), '文库阅读累计': reading_usage()}))
        return
    catalog = {card['id']: card for card in subjects.catalog()}
    if args.id:
        if set(args.id) - set(catalog):
            parser.error('包含不存在的卡片编号')
        rows = [catalog[identity] for identity in dict.fromkeys(args.id)]
    else:
        previous = flow.latest()
        now = datetime.now(SHANGHAI).isoformat()
        rows = [c for c in catalog.values() if previous.get(c['id'], {}).get('expires', '') <= now]
        rows.sort(key=lambda r: previous.get(r['id'], {}).get('checked', ''))
    asyncio.run(batch(rows, args.limit))


if __name__ == '__main__':
    main()
