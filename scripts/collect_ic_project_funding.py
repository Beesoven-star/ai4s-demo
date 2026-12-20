"""Collect public funding metadata for the IC cards, without writing any card.

The only data sent to Crossref are public DOIs. Paper funding is a lead, not an
award to an author. One connection, moderate pacing and a resumable local cache.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from urllib.parse import quote
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPRedirectHandler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.ic_preview_server import configure_environment
from src import discovery, ic_judgment, ic_topic_scope, research_subjects as store
from src import subject_campaign as priorities, subject_publications

DOI = re.compile(r'10\.\d{4,9}/[^\s?#\\]+', re.I)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    temp.replace(path)


def plan():
    active = {t['id'] for t in ic_judgment.in_progress_tasks()}
    tasks = [priorities._task(t, ic_judgment.task_config(t['id']) or {}, active) for t in ic_judgment.tasks()]
    catalog = store.catalog()
    matrix = {p['id']: priorities._rank(p, tasks) for p in catalog}
    by_work = defaultdict(set)
    by_card = defaultdict(set)
    by_author = defaultdict(set)
    known = {}
    for p in catalog:
        who = p['id']
        if key := subject_publications.number(p, 'A'):
            by_author[key].add(who)
        sources = subject_publications.sources(p)
        for result in p.get('results', []):
            if result.get('grade') == 'internal':
                continue
            for source in result.get('sources', []):
                url = sources.get(source, {}).get('url', '')
                for tag in ic_topic_scope.source_keys(url):
                    if tag.startswith('doi:') and DOI.fullmatch(tag[4:]):
                        doi = tag[4:].lower()
                        by_work[doi].add(who)
                        by_card[who].add(doi)
                        known.setdefault(doi, result.get('title', ''))
    # Indexed papers may have a public author ID even without an A/B card link.
    # Keep these provisional edges separate from curated authorship.
    with closing(sqlite3.connect(discovery._path().resolve().as_uri() + '?mode=ro', uri=True)) as db:
        for item, in db.execute("SELECT payload FROM discovery_items WHERE content_type='paper'"):
            paper = json.loads(item)
            doi = discovery.normalize_doi(paper.get('doi') or '')
            if not doi or not DOI.fullmatch(doi):
                continue
            doi = doi.lower()
            known[doi] = paper['title']
            for author in paper.get('authorships') or []:
                for who in by_author.get(author.get('openalex_author_id'), ()):
                    by_work[doi].add(who)
                    by_card[who].add(doi)
    queue = []
    for doi, ids in by_work.items():
        phase, score, _ = min(matrix[key] for key in ids)
        queue.append({'doi': doi, 'phase': phase, 'rank': score, 'ids': sorted(ids),
                      'title': known[doi]})
    queue.sort(key=lambda row: (row['phase'], row['rank'], row['doi']))
    return {'active': sorted(active), 'plan': sorted((m, who) for who, m in matrix.items()),
            'queue': queue, 'cardsWithDoi': len(by_card), 'total': len(catalog)}


def compact(work, row):
    if (work.get('DOI') or '').lower() != row['doi']:
        raise ValueError('DOI mismatch')
    funders = []
    for entry in work.get('funder') or []:
        numbers = list(entry.get('award') or [])
        for part in entry.get('award-info') or []:
            values = part.get('award-number', [])
            numbers.extend([values] if isinstance(values, str) else values)
        funders.append({'name': entry.get('name', ''), 'doi': entry.get('DOI', ''),
                        'numbers': sorted(set(x.strip() for x in numbers if isinstance(x, str) and x.strip()))})
    return {'doi': row['doi'], 'title': (work.get('title') or [''])[0], 'funders': funders,
            'authors': [{'name': ' '.join([p.get('given') or '', p.get('family') or '']).strip(),
                         'affiliations': [a['name'] for a in p.get('affiliation') or [] if a.get('name')]}
                        for p in work.get('author') or []],
            'date': datetime.now().isoformat(timespec='seconds')}


class DirectOnly(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def public_get(url, limit=6_000_000):
    """Simple, bounded HTTPS requests. Never follow links returned by a server."""
    opener = build_opener(DirectOnly())
    opener.addheaders = [('User-Agent', 'AI4S-IC-ProjectEvidence/1.0 (noncommercial academic registers)')]
    try:
        with opener.open(url, timeout=25) as response:
            body = response.read(limit + 1)
            if len(body) > limit:
                raise ValueError('超过单次读取上限')
            return response.status, response.headers, body
    except HTTPError as response:
        response.close()
        return response.code, response.headers, b''


def collect(folder, data, phase=None, limit=None, retry=False):
    todo = []
    for row in data['queue']:
        if phase is not None and row['phase'] != phase:
            continue
        key = hashlib.sha256(row['doi'].encode()).hexdigest()
        path = folder / 'crossref' / (key + '.json')
        if path.exists() and (not retry or read(path).get('status') in (200, 404)):
            continue
        todo.append((row, path))
    if limit:
        todo = todo[:limit]
    count = Counter()
    print('queue', len(todo), 'cards', data['total'], data['cardsWithDoi'], flush=True)
    streak = 0
    if todo:
        for index, (row, path) in enumerate(todo, 1):
            if (folder / 'pause-crossref').exists():
                break
            when = time.monotonic()
            result = {'doi': row['doi'], 'status': 0}
            wait = 0
            try:
                status, headers, body = public_get('https://api.crossref.org/works/' + quote(row['doi'], safe='/'))
                result['status'] = status
                if status == 200:
                    result.update(compact(json.loads(body)['message'], row))
                elif status == 429:
                    seconds = headers.get('Retry-After', '')
                    wait = max(90, int(seconds) if seconds.isdigit() else 0)
            except Exception as error:
                result.update(status=0, error=type(error).__name__)
            count[result['status']] += 1
            count['funded'] += int(any(x.get('numbers') for x in result.get('funders', [])))
            save(path, result)
            with (folder / 'crossref.jsonl').open('a', encoding='utf-8') as log:
                log.write(json.dumps({'doi': row['doi'], 'phase': row['phase'], 'status': result['status'],
                                      'time': datetime.now().isoformat(timespec='seconds')}) + '\n')
            if index % 25 == 0 or index == len(todo):
                print(index, row['phase'], dict(count), flush=True)
            streak = 0 if result['status'] in (200, 404) else streak + 1
            if streak >= 5 or result['status'] in (401, 403) or count[429] >= 2:
                print('paused', str(result.get('error')), dict(count), flush=True)
                break
            time.sleep(max(wait, .70 - (time.monotonic() - when)))


def references(folder, data):
    """Deduplicate public acknowledgments. An author link is deliberately not a PI link."""
    summary = Counter()
    mentions = []
    for row in data['queue']:
        path = folder / 'crossref' / (hashlib.sha256(row['doi'].encode()).hexdigest() + '.json')
        if not path.exists():
            summary['missing'] += 1
            continue
        record = read(path)
        if record.get('status') != 200 or record.get('doi') != row['doi']:
            summary['unavailable'] += 1
            continue
        summary['retrieved'] += 1
        summary['numbered'] += int(any(f.get('numbers') for f in record['funders']))
        hits = set()
        for f in record['funders']:
            name = re.sub(r'[^a-z]', '', f['name'].lower())
            if f['doi'] == '10.13039/501100001809' or name in (
                    'nationalnaturalsciencefoundationofchina', 'nsfc', 'nationalnaturalsciencefoundation'):
                program = 'nsfc'
                pattern = r'(?:[1-9]\d{7,10}|[UTWJX]\d[A-Z0-9]{6,9})'
            elif f['doi'] == '10.13039/501100012166' or name.startswith((
                    'nationalkeyresearchanddevelopmentprogram', 'nationalkeyrdprogramofchina')):
                program = 'nkrd'
                pattern = r'20\d{2}YF[A-Z]\d{7}'
            else:
                continue
            for raw in f['numbers']:
                for code in re.findall(r'(?<![A-Z0-9])' + pattern + r'(?![A-Z0-9])', raw.upper()):
                    hits.add((program, code))
        summary['papers'] += bool(hits)
        for scheme, grant in sorted(hits):
            mentions.append({'doi': row['doi'], 'title': record['title'], 'program': scheme,
                             'grantId': grant, 'subjects': row['ids'], 'phase': row['phase']})
    summary['mentions'] = len(mentions)
    summary['distinctNumbers'] = len({(m['program'], m['grantId']) for m in mentions})
    return {'stats': dict(summary), 'mentions': mentions}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder', required=True, type=Path)
    parser.add_argument('--phase', type=int, choices=(0, 1, 2))
    parser.add_argument('--limit', type=int)
    parser.add_argument('--fetch', action='store_true')
    parser.add_argument('--retry', action='store_true')
    parser.add_argument('--summarize', action='store_true')
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to(ROOT / '.runtime'):
        parser.error('Use an experiment folder in .runtime')
    os.environ['DNEWS_DISCOVERY_AUTO'] = '0'
    configure_environment()
    if (folder / 'before' / 'subjects.sqlite').exists():
        os.environ['DNEWS_RESEARCH_SUBJECTS_DB'] = str(folder / 'before' / 'subjects.sqlite')
        os.environ['DNEWS_DISCOVERY_DB'] = str(folder / 'before' / 'discovery.sqlite')
    path = folder / 'funding-plan.json'
    if not path.exists():
        save(path, plan())
    data = read(path)
    print('active', data['active'], 'cards', data['total'], 'with DOI', data['cardsWithDoi'],
          'DOIs by phase', Counter(r['phase'] for r in data['queue']))
    if args.fetch:
        collect(folder, data, args.phase, args.limit, args.retry)
    if args.summarize:
        leads = references(folder, data)
        save(folder / 'paper-funding.json', leads)
        print(leads['stats'])
