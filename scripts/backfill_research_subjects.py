"""Backfill separate A03 candidates from configured IEEE venues."""

import argparse
from collections import Counter
from datetime import date
import json
import os
from pathlib import Path
import re
import sys
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import research_subjects as store


VENUES = {'JSSC': 'S83637746', 'TCAD': 'S100835903', 'ISSCC': 'S4210210374'}
WORK_TYPES = {'ISSCC': 'conference-paper'}
FIELDS = 'id,doi,display_name,publication_date,primary_location,type,authorships'


def openalex_page(params):
    if key := os.environ.get('OPENALEX_API_KEY'):
        params = {**params, 'api_key': key}
    endpoint = 'https://api.openalex.org/works?' + urlencode(params, safe=':,*')
    request = Request(endpoint, headers={'Accept': 'application/json', 'User-Agent': 'AI4S-workbench/1.0'})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=35) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f'OpenAlex HTTP {error.code}') from None
        except URLError as error:
            if attempt == 2:
                raise RuntimeError(f'OpenAlex 网络请求失败：{error.reason}') from None
        sleep(2 ** attempt)


def work_pages(source, start, end, work_type='article'):
    filters = (f'primary_location.source.id:{source},authorships.institutions.country_code:CN,'
               f'from_publication_date:{start},to_publication_date:{end},type:{work_type}')
    page_size = 200
    params = {'filter': filters, 'select': FIELDS, 'per_page': page_size}
    first = openalex_page({**params, 'page': 1})
    total = first['meta']['count']
    if total > 10_000:
        raise RuntimeError('超过 OpenAlex 基础分页范围，请缩小本次日期窗口')
    seen = set()
    for page_number in range(1, (total + page_size - 1) // page_size + 1):
        page = first if page_number == 1 else openalex_page({**params, 'page': page_number})
        results = page['results']
        seen.update(work['id'] for work in results)
        yield results
    if len(seen) != total:
        raise RuntimeError(f'OpenAlex 分页只取得 {len(seen)} 条不同论文，预期 {total} 条，请重试')


def openalex_id(value, prefix):
    match = re.fullmatch(rf'https://openalex\.org/({prefix}[1-9][0-9]*)', value or '')
    return match[1] if match else None


def records_for(work, venue, skipped=None):
    work_id = openalex_id(work.get('id'), 'W')
    title = work.get('display_name')
    published = work.get('publication_date')
    if not (work_id and title and published):
        return
    doi = urlsplit(work.get('doi') or '')
    evidence = {'id': work_id, 'title': title, 'date': published, 'venue': venue,
                'doi': doi.geturl() if doi.scheme == 'https' and doi.netloc == 'doi.org' and doi.path else None}
    organizations = {}
    for authorship in work.get('authorships') or []:
        institutions = {}
        for institution in authorship.get('institutions') or []:
            if institution.get('country_code') != 'CN' or not institution.get('display_name'):
                continue
            ident = openalex_id(institution.get('id'), 'I')
            if ident:
                institutions[ident] = institution['display_name']
        if not institutions:
            continue
        organizations.update(institutions)
        author = authorship.get('author') or {}
        ident = openalex_id(author.get('id'), 'A')
        if ident and author.get('display_name') and author.get('type') in (None, 'human'):
            names = [authorship['raw_author_name']] if authorship.get('raw_author_name') else []
            if venue == 'ISSCC':
                raw = names[0] if names else ''
                expected = store.normalize_name(author['display_name'])
                forms = {store.normalize_name(raw), store.normalize_name(' '.join(reversed(raw.split())))}
                if not raw or expected not in forms:
                    if skipped is not None:
                        skipped['raw_name_difference'] += 1
                    continue
            yield ident, 'person', author['display_name'], names, {
                **evidence, 'affiliations': list(institutions.values())
            }
    for ident, name in organizations.items():
        yield ident, 'institution', name, [], {**evidence, 'affiliations': [name]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from-date', type=date.fromisoformat, required=True)
    parser.add_argument('--to-date', type=date.fromisoformat, required=True)
    parser.add_argument('--database', type=Path, default=store.database_path())
    parser.add_argument('--venue', action='append', choices=VENUES, help='select a venue; defaults to JSSC and TCAD')
    args = parser.parse_args()
    if args.from_date > args.to_date:
        parser.error('--from-date must be before --to-date')
    records = []
    skipped = Counter()
    for venue in dict.fromkeys(args.venue or ('JSSC', 'TCAD')):
        source = VENUES[venue]
        work_type = WORK_TYPES.get(venue, 'article')
        works = set()
        for page in work_pages(source, args.from_date, args.to_date, work_type):
            for work in page:
                location = work.get('primary_location') or {}
                venue_id = openalex_id((location.get('source') or {}).get('id'), 'S')
                published = date.fromisoformat(work['publication_date'])
                if (venue_id != source or work.get('type') != work_type
                        or not args.from_date <= published <= args.to_date):
                    raise RuntimeError(f'{venue} 返回超出会刊、类型或日期范围的记录，取消导入')
                if work['id'] in works:
                    continue
                if venue == 'ISSCC' and not re.match(r'https://doi\.org/10\.1109/isscc\d*\.20\d{2}\.', (work.get('doi') or '').lower()):
                    continue
                works.add(work['id'])
                records.extend(records_for(work, venue, skipped))
        if not works:
            raise SystemExit(f'{venue} 返回 0 条论文，取消导入，请检查 OpenAlex 口径。')
        print(f'{venue}: {len(works)} works', flush=True)
    count = store.import_leads(records, path=args.database)
    totals = Counter(dict((ident, kind) for ident, kind, *_ in records).values())
    print(f'Imported {count} candidate/work pairs; {totals["person"]} people, '
          f'{totals["institution"]} institutions. No new formal subjects.')
    if skipped:
        print(f'Excluded {skipped["raw_name_difference"]} ISSCC authorships with missing or differing raw names.')


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
