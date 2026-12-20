"""Local queue order and pooled, metered academic lookups for the IC directory."""
from collections import Counter, OrderedDict, defaultdict
from contextlib import nullcontext
import json
import re
import threading
import time
from urllib.parse import urlencode, urlsplit
import zlib

from src import ic_judgment, judgment_team_terms as terms, research_subjects as store
from src import subject_enrichment, subject_publications as bib, subject_network as network
from src.judgment_team_search import PUBLIC_FIELDS


# Retrieval hints only. Actual relevance is checked on the title and abstract.
# Topic IDs are taken from the catalogue's own DOI metadata.
TOPICS = {
    'rtl': 'T11032 T11522 T10904 T10363',
    'eda-physical': 'T11522 T10363 T11032 T11338',
    'analog': 'T10187 T10323 T11417 T11248 T10363',
    'power-thermal': 'T10363 T11527 T11661',
    'ai-accelerators': 'T10904 T11522 T10363 T10502 T13292',
    'memory-devices': 'T10502 T12808 T10558 T10363',
    'pim': 'T10502 T10363 T10904 T10829',
    'hbm': 'T10502 T10363 T11527 T10829',
    'chiplet': 'T11527 T10829 T11661 T11522',
    'optics': 'T10767 T10847 T10187',
    'process': 'T10558 T11338 T12808 T11661',
    'hardware-security': 'T12122 T11032 T11522',
    'sensing-embedded': 'T11992 T10323 T13292 T10904',
}
COMMON = 'T11032 T11522 T10363 T10323 T11527 T10558 T10502 T10187'
PHASES = ('在研任务', '其他任务', '其余卡片')


def _task(task, config, active):
    request = {'title': config.get('title') or task['title'], 'goal': config.get('goal') or task['question'],
               'indicators': {t['id']: t['label'] for t in ic_judgment._task_indicators(task, config)}}
    text = terms.task_text(request)
    groups = (terms.OBJECTS, terms.METHODS, terms.DETAILS)
    return {'id': task['id'], 'topic': config.get('topic') or task['topic'], 'active': task['id'] in active,
            'owners': set(config.get('owners') or []),
            'terms': [set(terms.concepts(text, group)) for group in groups]}


def _rank(card, tasks):
    # Raw public titles + reviewed scope only. No internal instructions leave this process.
    topics = set(card.get('topics') or [])
    for work in card.get('results', []):
        topics.update(work.get('topics', []))
    best = (2, 0, '')
    own = card['id']
    body = ' '.join([card['name'], *[w['title'] for w in card.get('results', [])]])
    concepts = [set(terms.concepts(body, group)) for group in (terms.OBJECTS, terms.METHODS, terms.DETAILS)]
    for t in tasks:
        obj, method, detail = [len(x & y) for x, y in zip(concepts, t['terms'])]
        owner = own in t['owners']
        team = card.get('parentId') in t['owners']
        tagged = t['topic'] in topics
        if not (owner or team or tagged or (obj and (method or detail)) or obj > 1):
            continue
        score = 200 * owner + 80 * team + 40 * tagged + min(obj, 4)*6 + min(method, 3)*4 + min(detail, 4)*3
        best = min(best, (0 if t['active'] else 1, -score, t['id']))
    return best


def plan():
    active = {t['id'] for t in ic_judgment.in_progress_tasks()}
    tasks = [_task(t, ic_judgment.task_config(t['id']) or {}, active) for t in ic_judgment.tasks()]
    reports = subject_enrichment.latest()
    cards = store.catalog()
    counts = Counter(c.get('externalId') for c in cards if c.get('externalId'))
    with store.connect() as db:
        locked = {c['id'] for c in cards if bib.conflict(db, c) or counts[c.get('externalId')] > 1}
    rows, previous = [], []
    for c in cards:
        sid = c['id']
        if reports.get(sid, {}).get('expires', '') > subject_enrichment._now().isoformat():
            previous.append(sid)
            continue
        phase, score, task_id = _rank(c, tasks)
        rows.append({'id': sid, 'phase': phase, 'score': -score, 'task': task_id,
                     'kind': c['kind'], 'author': '' if sid in locked else bib.number(c, 'A'),
                     'school': c.get('publicationInstitutionId') or c.get('parentId') or ''})
    rows.sort(key=lambda r: (r['phase'], r['kind'] not in ('team', 'person'), -r['score'], r['school'], r['id']))
    # A filtered OR request returns a pool of publications. The exact author
    # and institution are rechecked for every single byline, including coauthors.
    for phase in range(len(PHASES)):
        persons = [r for r in rows if r['phase'] == phase and r['author']]
        size = 2 if phase == 0 else 5
        for i in range(0, len(persons), size):
            group = persons[i:i + size]
            for r in group:
                r['group'] = sorted({p['author'] for p in group})
    return {'started': subject_enrichment._now().isoformat(), 'active': sorted(active),
            'existing': previous, 'total': len(cards), 'rows': rows}


def _filter(card, info, authors, broad=False):
    filters = ['has_doi:true', 'is_retracted:false', 'type:article',
               'to_publication_date:' + ic_judgment.today().isoformat()]
    if authors:
        filters.append('authorships.author.id:' + '|'.join(authors))
        if len(authors) == 1:
            filters.append('authorships.institutions.id:' + info['inst'])
    else:
        filters.append('authorships.institutions.id:' + info['inst'])
        topics = COMMON.split() if broad else sorted({x for k in card.get('topics', []) for x in TOPICS.get(k, '').split()})
        filters.append('topics.id:' + '|'.join(topics[:16] or COMMON.split()))
    return bib.OA + 'works?' + urlencode({'filter': ','.join(filters), 'select': PUBLIC_FIELDS,
                        'sort': 'publication_date:desc', 'per_page': 100 if len(authors) != 1 else 45})


class Pool:
    """A bounded response cache for this invocation. No bulk HTML is written to disk."""
    def __init__(self, credits=410):
        self.lock = threading.RLock()
        self.stripes = [threading.Lock() for _ in range(127)]
        self.crossref = threading.Lock()  # Crossref public pool allows one outstanding DOI request.
        self.data, self.sizes = OrderedDict(), 0
        self.calls, self.errors, self.hits = Counter(), Counter(), Counter()
        self.used, self.budget, self.unpriced = 0, credits, 0
        self.backoff = {}
        self.remaining = None

    def stats(self):
        with self.lock:
            return {'requests': dict(self.calls), 'failed': dict(self.errors), 'reused': dict(self.hits),
                    'credits': self.used, 'unpriced': self.unpriced, 'remaining': self.remaining}

    def get(self, url, label):
        with self.lock:
            result = self.data.get(url)
            if result is None:
                return None
            self.data.move_to_end(url)
            self.hits[label] += 1
        kind, packed = result
        raw = zlib.decompress(packed)
        return raw if kind == 'binary' else json.loads(raw)

    def put(self, url, result):
        if result is None:
            return
        binary = isinstance(result, bytes)
        raw = result if binary else json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode()
        packed = zlib.compress(raw, 1)
        with self.lock:
            if url in self.data:
                return
            self.data[url] = ('binary' if binary else 'json', packed)
            self.sizes += len(packed)
            while self.sizes > 112_000_000 or len(self.data) > 3900:
                self.sizes -= len(self.data.popitem(last=False)[1][1])


class CampaignReader(network.Reader):
    def __init__(self, pool, row):
        super().__init__(timeout=160)
        self.pool, self.row = pool, row
        self.reused = Counter()
        self.issues = Counter()

    def usage(self):
        return {**super().usage(), 'reused': dict(self.reused), 'issues': dict(self.issues)}

    def _observe(self, service, response):
        if service == 'OpenAlex':
            amount = response.headers.get('X-RateLimit-Remaining')
            if amount and amount.isdigit():
                with self.pool.lock:
                    self.pool.remaining = int(amount)

    def _read(self, url, service):
        if url in self.cache:
            return self.cache[url]
        pool = self.pool
        key = urlsplit(url).hostname if service == '网站' else service
        with pool.stripes[hash(url) % len(pool.stripes)]:
            previous = pool.get(url, service)
            if previous is not None:
                self.reused[service] += 1
                self.cache[url] = previous
                return previous
            if time.monotonic() < pool.backoff.get(key, 0):
                self.issues[service + '冷却'] += 1
                self.limited.add(service)
                return None
            if service == 'OpenAlex' and ('search=' in url or '.search:' in url):
                # Never issue a paid full-text search for a directory record.
                self.issues['跳过全文搜索'] += 1
                return None
            if service == 'OpenAlex' and 'filter=' in url:
                with pool.lock:
                    if pool.used >= pool.budget or (pool.remaining is not None and pool.remaining < 10):
                        self.capped.add(service)
                        self.issues['达到本批额度'] += 1
                        return None
            with pool.crossref if service == 'Crossref' else nullcontext():
                start = self.requests[service], self.failures[service], self.cost, self.unpriced
                result = super()._read(url, service)
                with pool.lock:
                    pool.calls[service] += self.requests[service] - start[0]
                    pool.errors[service] += self.failures[service] - start[1]
                    pool.used += round((self.cost - start[2])*10000)
                    pool.unpriced += self.unpriced - start[3]
                    if service in self.limited:
                        pool.backoff[key] = time.monotonic() + 65
                pool.put(url, result)
                return result

    def works_for(self, card, info):
        inst = info['inst']
        author = info['author'] or (card.get('paperGroup') or {}).get('lead', '')
        if not inst or (card['kind'] == 'person' and not author):
            return []
        if author and not re.fullmatch(r'A[1-9]\d*', author):
            return []
        group = self.row.get('group', [])
        authors = group if author and author in group else [author] if author else []
        def collect(members):
            data = self.api(_filter(card, info, members))
            rows = data.get('results') or []
            if not members:
                return rows
            return [w for w in rows if any(
                bib.papers.identifier((a.get('author') or {}).get('id'), 'A') == author and
                any(bib.papers.identifier(u.get('id'), 'I') == inst for u in a.get('institutions') or [])
                for a in w.get('authorships') or [])]
        found = collect(authors)
        if len(authors) > 1 and len(found) < 4 and self.pool.used < self.pool.budget - 70:
            # The first page may be dominated by another author's publications.
            found = collect([author]) or found
        return found
