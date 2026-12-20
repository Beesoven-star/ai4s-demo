"""One bounded round of public literature discovery per task, with a verified follow-up hop."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
import hashlib
from http.client import HTTPException
import json
import os
import re
import sqlite3
import threading
import time
from urllib.parse import urlencode

from src import discovery, ic_judgment as store, judgment_publications as publications
from src import judgment_team_terms as terms, judgment_verification, research_subjects
from src.ic_observations import SHANGHAI


SEARCH_VERSION = 1
PUBLIC_FIELDS = ('id,doi,title,publication_date,abstract_inverted_index,authorships,'
                 'is_retracted,is_paratext,is_authors_truncated')
BASE_FILTER = 'authorships.institutions.country_code:cn,is_retracted:false,has_doi:true'
LIMITS = (6, 3)
_circuits = tuple(threading.Lock() for _ in range(32))
_crossref_lock = threading.Lock()
_last_crossref = 0.0
_BAD_RESPONSE = (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError)


def _now():
    return datetime.now(SHANGHAI).replace(microsecond=0)


def _fetch(url):
    """Use the same public metadata client as the manual verification workflow."""
    global _last_crossref
    if url.startswith('https://api.crossref.org/works/'):
        with _crossref_lock:
            time.sleep(max(0, _last_crossref + 0.55 - time.monotonic()))
            _last_crossref = time.monotonic()
            return judgment_verification._get(url)
    return judgment_verification._get(url)


def _query(query, extra=''):
    params = {'search': query, 'filter': BASE_FILTER + (',' + extra if extra else ''),
              'per_page': 20, 'select': PUBLIC_FIELDS}
    return 'https://api.openalex.org/works?' + urlencode(params)


def _signature(data):
    request = data['request']
    normalized = [terms.normalize(v) for v in (request['title'], request['goal'], *request['indicators'].values())]
    return hashlib.sha256(research_subjects.encode(
        [SEARCH_VERSION, normalized, data['topic'], data['queries']]).encode()).hexdigest()


def _cache(db, signature):
    row = db.execute('SELECT payload FROM judgment_team_searches WHERE signature=? AND expires>?',
                     (signature, _now().isoformat())).fetchone()
    return json.loads(row[0]) if row else None


def _hops(verified, seeds):
    # Only validated public identifiers are sent. Never search by a person's name.
    authors = [a['external'] for w in verified for a in w['group'][:2] if a['external']]
    schools = [w['group'][0]['unitId'] for w in verified]
    works = [publications.identifier(w['openalex'], 'W') for w in verified]
    for seed in seeds:
        authors.extend(seed.get('authors', []))
        schools.extend(seed.get('schools', []))
    follow = []
    for label, field, choices, prefix, limit in [
            ('作者追溯', 'authorships.author.id', authors, 'A', 6),
            ('机构追溯', 'authorships.institutions.id', schools, 'I', 3),
            ('引用追溯', 'cites', works, 'W', 3)]:
        ids = list(dict.fromkeys(x for x in choices if re.fullmatch(prefix + r'[1-9]\d*', x)))[:limit]
        if ids:
            follow.append((label, field + ':' + '|'.join(ids)))
    return follow


def _retrieve(data):
    request, phrases = data['request'], data['queries']
    searched, checked, verified = {}, set(), []
    requests, failed, excluded = Counter(), Counter(), Counter()
    deadline = time.monotonic() + 75
    cost = 0.0
    counts = {}
    query_stopped = False

    def fetch(url):
        try:
            return _fetch(url)
        except _BAD_RESPONSE:
            return None

    def search(batch):
        nonlocal cost
        if not batch:
            return
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = pool.map(fetch, [url for _, url in batch])
            for (label, _), response in zip(batch, results):
                requests['openalex'] += 1
                if not isinstance(response, dict) or not isinstance(response.get('results'), list):
                    failed['OpenAlex'] += 1
                    continue
                meta = response.get('meta')
                value = meta.get('cost_usd') if isinstance(meta, dict) else None
                if isinstance(value, (int, float)) and 0 <= value < 1:
                    cost += value
                counts.setdefault(label, 0)
                for work in response['results'][:20]:
                    if not isinstance(work, dict) or not (doi := publications.doi_of(work.get('doi'))):
                        continue
                    if doi not in searched:
                        searched[doi] = (work, label)
                        counts[label] += 1

    def verify_batch(limit):
        nonlocal query_stopped
        ranked = []
        for doi, (work, via) in searched.items():
            if doi in checked or work.get('is_retracted') is not False or work.get('is_paratext'):
                continue
            if doi.startswith(('10.48550/', '10.5281/')):
                continue  # DataCite records cannot be verified with the publisher registry here.
            title, abstract = publications.clean(work.get('title')), publications.abstract_of(work)
            score = terms.relevance(request, phrases[0], title, abstract)
            if score:
                ranked.append((-score, doi))
        for _, doi in sorted(ranked)[:limit]:
            if time.monotonic() >= deadline:
                query_stopped = True
                return
            work, via = searched[doi]
            checked.add(doi)
            requests['crossref'] += 1
            response = fetch(publications.crossref_url(doi))
            if not isinstance(response, dict) or not isinstance(response.get('message'), dict):
                failed['Crossref'] += 1
                continue
            try:
                report, reason = publications.verify(work, response['message'], store.today())
            except _BAD_RESPONSE:
                report, reason = None, '记录字段不完整'
            if report:
                verified.append({**report, 'via': via})
            else:
                excluded[reason] += 1

    search([('任务检索', _query(q)) for q in phrases])
    verify_batch(LIMITS[0])
    hops = _hops(verified, data.get('seeds', []))
    if time.monotonic() < deadline and hops and failed['OpenAlex'] < len(phrases):
        search([(label, _query(phrases[0], restriction)) for label, restriction in hops])
        verify_batch(LIMITS[1])
    messages = [f'{name} 有 {n} 次请求未成功' for name, n in failed.items()]
    if query_stopped:
        messages.append('已达到本轮检索时间上限')
    info = {'searchedAt': _now().isoformat(), 'queries': phrases, 'found': len(searched),
            'checked': len(checked), 'requests': dict(requests), 'channels': counts,
            'quotaUsd': round(cost, 6), 'excluded': dict(excluded), 'failed': dict(failed)}
    if messages:
        info['warning'] = '，'.join(messages) + '。已保留本库和本轮核实的成果。'
    return verified, info


def _commit(data, signature, reports, info, guard):
    # No HTTP or model calls under a SQLite lock. A write error rolls back both
    # libraries and the receipt. Never revive a paper the user has deleted.
    with closing(discovery._connect()) as db:
        if discovery._path().resolve() != research_subjects.database_path().resolve():
            db.execute('ATTACH DATABASE ? AS people', (str(research_subjects.database_path()),))
        with db:
            db.execute('BEGIN IMMEDIATE')
            guard(db, data)
            if cached := _cache(db, signature):
                return cached, False
            cards = {r['id']: json.loads(r['payload']) for r in db.execute('SELECT id,payload FROM subjects')}
            saved = []
            for report in reports:
                result, reason = publications.save(db, cards, report, data['topic'], store.today().isoformat())
                if result:
                    saved.append(result)
                if reason:
                    info['excluded'][reason] = info['excluded'].get(reason, 0) + 1
            info.update(works=saved, verified=len(saved), papersAdded=sum(w['added'] for w in saved),
                        groupsAdded=sum(w.get('status') == '新增' for w in saved),
                        groupsUpdated=sum(w.get('status') == '补充证据' for w in saved))
            ttl = timedelta(days=7)
            if info.get('warning'):
                ttl = timedelta(hours=6) if saved else timedelta(minutes=30)
            now = _now()
            info['expires'] = (now + ttl).isoformat()
            db.execute('DELETE FROM judgment_team_searches WHERE expires<=?', (now.isoformat(),))
            db.execute('INSERT INTO judgment_team_searches VALUES (?,?,?)',
                       (signature, info['expires'], research_subjects.encode(info)))
            return info, any(w['added'] or w['updated'] or w.get('status') for w in saved)


def enrich(data, guard):
    if os.getenv('DNEWS_TEAM_ONLINE', '1').lower() in ('0', 'false', 'off'):
        return {'warning': '当前设置仅使用本库，未联网。'}, False
    if not data['queries']:
        return {'warning': '没有提取到足够明确的公开技术词，本次只用本库。'}, False
    signature = _signature(data)
    with _circuits[int(signature[:2], 16) % len(_circuits)]:
        with store.connect(None) as db:
            store.prepare(db)
            if cached := _cache(db, signature):
                return cached, False
        reports, info = _retrieve(data)
        try:
            return _commit(data, signature, reports, info, guard)
        except sqlite3.Error:
            return {**info, 'warning': '写入失败，两库未作本轮补充。本轮只使用原有成果。'}, False
