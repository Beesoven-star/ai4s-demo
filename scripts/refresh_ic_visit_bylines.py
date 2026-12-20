"""Refresh missing publisher bylines for the local IC visit review queue.

Run from the project root with python -m scripts.refresh_ic_visit_bylines.
Never sends subject cards, search terms, notes or review decisions. A byline
only populates the review form and cannot assign a visit tier.
"""
import argparse
import json
import time
from urllib.error import HTTPError
from urllib.parse import quote

from scripts.ic_preview_server import configure_environment
from src import ic_collaborations as studies, ic_judgment, judgment_verification


def refresh(candidates, existing, limit, get, today):
    result = dict(existing)
    count = 0
    for key, item in sorted(candidates.items()):
        if not key.startswith('doi:') or item['conflict'] or item['authors'] or count >= limit:
            continue
        count += 1
        try:
            record = get('https://api.crossref.org/works/' + quote(key[4:], safe='/'))['message']
            authors = studies.publication_authors(item, record)
            if authors:
                result[key] = {'title': item['title'], 'authors': authors, 'checkedOn': today.isoformat()}
            else:
                print(key, '尚无可核对的署名')
        except HTTPError as exc:
            print(key, exc.code)
            if exc.code in (403, 429):
                break
        except (OSError, KeyError, TypeError, ValueError) as exc:
            print(key, type(exc).__name__)
        time.sleep(0.6)
    return result


def main():
    parser = argparse.ArgumentParser(description='仅查询有待核实合作的公开 DOI，不写入拜访结论。')
    parser.add_argument('--limit', type=int, default=30)
    args = parser.parse_args()
    configure_environment()
    queue = ic_judgment.collaboration_queue()
    candidates = {item['studyId']: item for item in queue['items'] if item['status'] == 'pending'}
    path = studies.BYLINES
    existing = studies.bylines(path, path.stat().st_mtime_ns)
    result = refresh(candidates, existing, args.limit, judgment_verification._get, ic_judgment.today())
    if result != existing:
        tmp = path.with_suffix('.tmp')
        rows = [f'  {json.dumps(k)}: {json.dumps(result[k], ensure_ascii=False)}' for k in sorted(result)]
        tmp.write_text('{\n' + ',\n'.join(rows) + '\n}\n', encoding='utf-8')
        tmp.replace(path)
    print(f'补充 {len(result) - len(existing)} 篇论文的出版署名。请在调研对象筛选页核实。')


if __name__ == '__main__':
    main()
