"""Backfill exact-identifier paper authorships from public metadata.

Read-only by default. With --apply, update only authorship fields in existing
discovery records. Never match a paper by title or pair two flat lists.
"""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import discovery, paper_authorship


def paper_doi(item):
    arxiv = item.get('arxiv_id')
    doi = item.get('doi')
    if arxiv and (not doi or item.get('venue_type') == 'preprint'):
        return '10.48550/arxiv.' + arxiv.lower()
    return doi.lower() if doi else None


def read_papers(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT payload FROM discovery_items WHERE content_type='paper'")]


def request_json(url):
    request = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'AI4S Workbench/1.0 (bibliographic metadata)'})
    try:
        with urlopen(request, timeout=12) as response:
            return json.load(response)
    except (HTTPError, URLError, TimeoutError, ValueError) as error:
        return {'error': getattr(error, 'code', None) or type(error).__name__}


def fetch_openalex(dois):
    batches = [dois[index:index + 40] for index in range(0, len(dois), 40)]

    def batch(keys):
        params = {'filter': 'doi:' + '|'.join('https://doi.org/' + key for key in keys),
                  'select': 'id,doi,authorships,is_authors_truncated', 'per_page': 60}
        if key := os.environ.get('OPENALEX_API_KEY'):
            params['api_key'] = key
        response = request_json('https://api.openalex.org/works?' + urlencode(params))
        return response.get('results', []), response.get('error')

    with ThreadPoolExecutor(max_workers=2) as pool:
        scanned = list(pool.map(batch, batches))
    records = [work for batch_rows, _ in scanned for work in batch_rows]
    errors = [error for _, error in scanned if error]
    print(f'OpenAlex returned {len(records)} records; failed batches: {errors}', flush=True)
    return records


def fetch_crossref(dois):
    def lookup(doi):
        response = request_json('https://api.crossref.org/works/' + quote(doi, safe='/'))
        return response.get('message'), response.get('error')

    with ThreadPoolExecutor(max_workers=3) as pool:
        scanned = list(pool.map(lookup, dois))
    records = [record for record, _ in scanned if isinstance(record, dict)]
    print(f'Crossref returned {len(records)} records for {len(dois)} DOIs', flush=True)
    return records


def openalex_by_doi(records, allowed):
    result = {}
    for work in records:
        raw = work.get('doi')
        identity = work.get('id') or ''
        if not raw or not identity.startswith('https://openalex.org/W'):
            continue
        doi = discovery.normalize_doi(raw)
        if doi not in allowed:
            continue
        byline = paper_authorship.openalex(work)
        if byline:
            result[doi] = paper_authorship.merge(result.get(doi, {}), byline)
    return result


def local_candidates(path, dois):
    """The lead index only contains verified-by-index domestic affiliation strings."""
    if not path or not path.is_file():
        return {}
    grouped = defaultdict(list)
    ids = {}
    duplicates = defaultdict(set)
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        for author_id, name, payload in db.execute("""
            SELECT l.id,l.name,e.payload FROM subject_lead_evidence e
            JOIN subject_leads l ON l.id=e.lead_id
            LEFT JOIN subject_lead_conflicts c ON c.lead_id=l.id
            WHERE l.kind='person' AND c.lead_id IS NULL
        """):
            work = json.loads(payload)
            if not work.get('doi') or (doi := discovery.normalize_doi(work['doi'])) not in dois:
                continue
            ids.setdefault(doi, set()).add(work['id'])
            duplicates[doi, paper_authorship.name_key(name)].add(author_id)
            grouped[doi].append((author_id, name, work['affiliations']))
    return {doi: paper_authorship.byline([
        {'name': name, 'affiliations': institutions, 'affiliation_partial': True}
        for name, institutions in dict((name, institutions) for _, name, institutions in entries
                                       if len(duplicates[doi, paper_authorship.name_key(name)]) == 1).items()
    ], 'OpenAlex 国内署名索引', 'https://openalex.org/' + next(iter(ids[doi])), complete=False)
        for doi, entries in grouped.items() if len(ids[doi]) == 1}


def attach(item, indexed):
    original = paper_authorship.normalize(item)
    flat_authors = [name.strip() for name in (item.get('authors') or []) if isinstance(name, str) and name.strip()]
    if original:
        return paper_authorship.merge(original, indexed)
    alt = paper_authorship.normalize(indexed)
    if not alt or alt['authorship_complete'] or not flat_authors:
        return alt
    # Partial domestic index does not cover the paper's full byline. Resolve
    # exact unique names against the paper's retained author list.
    counts = defaultdict(list)
    for author in alt['authorships']:
        counts[paper_authorship.name_key(author['name'])].append(author)
    flat_keys = [paper_authorship.name_key(name) for name in flat_authors]
    rows = []
    for name, key in zip(flat_authors, flat_keys):
        matches = counts[key]
        rows.append({**matches[0], 'name': name} if len(matches) == 1 and flat_keys.count(key) == 1
                    else {'name': name, 'affiliations': []})
    if not any(row['affiliations'] for row in rows):
        return {}
    return {**alt, 'authorships': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--leads', type=Path)
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--openalex-file', type=Path)
    parser.add_argument('--fetch', action='store_true')
    parser.add_argument('--crossref', action='store_true')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    papers = read_papers(args.database)
    dois = sorted({doi for item in papers if (doi := paper_doi(item))})
    cache = json.loads(args.cache.read_text(encoding='utf-8')) if args.cache and args.cache.exists() else {}
    openalex = cache.get('openalex', [])
    if args.openalex_file and args.openalex_file.exists():
        openalex = [*json.loads(args.openalex_file.read_text(encoding='utf-8'))['works'], *openalex]
    crossref = cache.get('crossref', [])
    if args.fetch:
        openalex.extend(fetch_openalex(dois))
    oa = openalex_by_doi(openalex, set(dois))
    if args.crossref:
        crossref.extend(fetch_crossref([doi for doi in dois if not doi.startswith('10.48550/arxiv.') and (
            doi not in oa or not all(row['affiliations'] for row in oa[doi]['authorships']))]))
    if args.cache and (args.fetch or args.crossref):
        args.cache.parent.mkdir(parents=True, exist_ok=True)
        args.cache.write_text(json.dumps({'openalex': list({work['id']: work for work in openalex}.values()),
                                          'crossref': crossref}), encoding='utf-8')
    indexed = dict(oa)
    for work in crossref:
        doi = discovery.normalize_doi(work.get('DOI'))
        if doi in dois:
            source = paper_authorship.crossref(work, 'https://doi.org/' + doi)
            indexed[doi] = paper_authorship.merge(source, indexed.get(doi, {}))
    for doi, data in local_candidates(args.leads, set(dois)).items():
        indexed[doi] = paper_authorship.merge(indexed.get(doi, {}), data)

    updates = {}
    for item in papers:
        byline = attach(item, indexed.get(paper_doi(item), {}))
        if byline:
            updates[item['id']] = byline
    mapped = sum(any(row['affiliations'] for row in data['authorships']) for data in updates.values())
    first = sum(any(row.get('first') for row in data['authorships']) for data in updates.values())
    corresponding = sum(any(row.get('corresponding') for row in data['authorships']) for data in updates.values())
    print(f'All papers: {len(papers)}; author-level records: {len(updates)}; with affiliation: {mapped}; '
          f'with first author: {first}; with corresponding author: {corresponding}', flush=True)
    if not args.apply:
        return
    changed = 0
    with closing(discovery._connect(args.database)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        for item_id in updates:
            row = db.execute('SELECT payload FROM discovery_items WHERE id=?', (item_id,)).fetchone()
            if row:
                item = json.loads(row['payload'])
                updated = attach(item, indexed.get(paper_doi(item), {}))
                if updated and updated != paper_authorship.normalize(item):
                    db.execute('UPDATE discovery_items SET payload=? WHERE id=?', (discovery._json({**item, **updated}), item_id))
                    changed += 1
    print(f'Updated {changed} existing records.', flush=True)


if __name__ == '__main__':
    main()
