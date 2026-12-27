"""Read-only, versioned paper evidence alongside the discovery database.

The index contains local source spans, never tasks, verdicts, team assignments,
model output or the full text. Loading it requires neither a network nor PDFium.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from src.paper_text import title_key

SCHEMA = 1


def database_path(discovery_path=None):
    override = os.getenv('DNEWS_PAPER_EVIDENCE_DB')
    if override:
        return Path(override).resolve()
    if discovery_path is None:
        from src import discovery
        discovery_path = discovery._path()
    p = Path(discovery_path).resolve()
    return p.with_name(p.stem + '.papers.sqlite')


def signature(discovery_path=None):
    from src import work_store
    path = database_path(discovery_path)
    extra = work_store.signature(path)
    try:
        st = path.stat()
    except OSError:
        return path, 0, 0, extra
    return path, st.st_mtime_ns, st.st_size, extra


def _name(title):
    return title_key(re.split(r'[:：]', title, maxsplit=1)[0])


def same_title(a, b):
    # Used only after a shared identifier or explicit source URL. An arbitrary
    # shared prefix is not sufficient evidence that two publications coincide.
    return title_key(a) == title_key(b) or (
        _name(a) == _name(b) and len(_name(a)) >= 5 and
        (bool(re.search(r'[\u3400-\u9fff]', a)) != bool(re.search(r'[\u3400-\u9fff]', b))))


def source_ok(url):
    try:
        p = urlsplit(url)
        return p.scheme == 'https' and p.hostname and p.netloc == p.hostname and not re.search(r'[\s\\]', url)
    except ValueError:
        return False


def edition(url):
    m = re.search(r'arxiv\.org/(?:pdf|abs|html)/(\d{4}\.\d{4,5}v\d+)', url, re.I)
    return m[1].lower() if m else ''


def page_url(doc, page):
    url = doc['url'].split('#', 1)[0]
    if doc.get('locations'):
        anchor = doc['locations'][str(page)]['anchor']
        return url + ('#' + anchor if anchor else '')
    return url + '#page=' + str(page)


def location(doc, page):
    if doc.get('locations'):
        return doc['locations'][str(page)]['heading']
    return '第 ' + str(page) + ' 页'


def new_database(db):
    db.executescript('''
        CREATE TABLE documents(id TEXT PRIMARY KEY, metadata TEXT NOT NULL);
        CREATE TABLE passages(document TEXT NOT NULL REFERENCES documents(id),
            ordinal INTEGER NOT NULL, page INTEGER NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(document, ordinal));
        CREATE INDEX passage_kinds ON passages(kind, document);
        CREATE TABLE library(info TEXT NOT NULL);
    ''')
    db.execute(f'PRAGMA user_version={SCHEMA}')


def insert(db, article, passages):
    pack = lambda v: json.dumps(v, ensure_ascii=False, separators=(',', ':'))
    db.execute('INSERT INTO documents VALUES (?,?)', (article['id'], pack(article)))
    db.executemany('INSERT INTO passages VALUES (?,?,?,?,?)', (
        (article['id'], i, row['page'], row['kind'], pack(row)) for i, row in enumerate(passages)))


class Library:
    """One immutable materialized snapshot. Resolve conflicts at lookup, not by last write."""
    def __init__(self, documents=(), info=None):
        self.docs = {}
        self.lookup = defaultdict(set)
        self.items = defaultdict(set)
        self.info = info or {}
        self.collection = {}
        self.collection_info = {}
        for doc in documents:
            if not source_ok(doc.get('url', '')):
                continue
            self.docs[doc['id']] = doc
            for b in doc['bindings']:
                for key in b['keys']:
                    if key.startswith(('arxiv:', 'doi:', 'url:', 'work:')):
                        self.lookup[key].add(doc['id'])
                if b.get('item'):
                    self.items[b['item']].add(doc['id'])

    def resolve(self, keys, title='', *, url='', item=''):
        ids = set().union(*(self.lookup.get(k, ()) for k in keys))
        if item:
            ids &= self.items.get(item, set())
        candidates = []
        for i in sorted(ids):
            d = self.docs[i]
            # Do not implicitly transfer a third-party reference or a citation
            # of another method to the publication containing it.
            if not any(set(b['keys']).intersection(keys) and (not title or same_title(title, b['title']))
                       and (not item or b.get('item') == item) for b in d['bindings']):
                continue
            if edition(url) and edition(url) != d['edition']:
                continue
            candidates.append(d)
        exact = [d for d in candidates if url.split('#')[0] == d['url'].split('#')[0]]
        if len(exact) == 1:
            return exact[0]
        if len(candidates) == 1:
            return candidates[0]
        defaults = [d for d in candidates if d.get('default')]
        if len(defaults) == 1 and all(d['family'] == defaults[0]['family'] for d in candidates):
            return defaults[0]
        return None

    def work(self, work):
        from src.judgment_alignment import work_keys
        return self.resolve(work_keys(work), work['title'], url=work['sources'][0]['url'])

    def paper(self, p):
        ref = str(p.get('public_arxiv_version') or '')
        url = p['url']
        if re.fullmatch(r'\d{4}\.\d{4,5}v[1-9]\d*', ref) and 'arxiv:' + ref.split('v')[0] in p.get('keys', ()):
            url = 'https://arxiv.org/pdf/' + ref
        return self.resolve(p.get('keys', ()), p['title'], item=p['id'], url=url)

    def stats(self):
        preferred = {}
        for d in self.docs.values():
            if d['family'] not in preferred or d['default']:
                preferred[d['family']] = d
        types = Counter()
        fields = Counter()
        for doc in preferred.values():
            kinds = {v['kind'] for v in doc['facts']}
            types.update(kinds)
            if doc['credit']['affiliations']:
                fields['affiliations'] += 1
            if any(p['affiliation'] for p in doc['credit']['people']):
                fields['linkedAuthors'] += 1
            if doc['credit']['roles'] or doc.get('declarations'):
                fields['roles'] += 1
            if any(r['conditions'] or r['kind'] == 'setup' for r in doc['facts']):
                fields['conditions'] += 1
            if any(r['values'] for r in doc['facts']):
                fields['readings'] += 1
        return {'documents': len(preferred), 'editions': len(self.docs),
                'coverage': dict(Counter(d['coverage'] for d in preferred.values())),
                'origins': dict(Counter(d['origin'] for d in preferred.values())),
                'kinds': dict(types), 'fields': dict(fields),
                'pages': sum(len(d['pages']) for d in preferred.values() if not d.get('locations')),
                'sections': sum(len(d.get('locations', {})) for d in preferred.values()),
                'items': len(self.items), 'state': self.info.get('state', 'ready'),
                'revision': self.info.get('revision', '')}


@lru_cache(maxsize=3)
def load(path, mtime, size, extra=None):
    if extra and extra[2]:
        from src import work_store
        return work_store.overlay(load(path, mtime, size), extra)
    if not size:
        return Library(info={'state': 'absent'})
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=.8)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            if db.execute('PRAGMA user_version').fetchone()[0] != SCHEMA:
                return Library(info={'state': 'incompatible'})
            info = json.loads(db.execute('SELECT info FROM library').fetchone()[0])
            docs = {i: {**json.loads(meta), 'facts': []}
                    for i, meta in db.execute('SELECT id,metadata FROM documents ORDER BY id')}
            for i, value in db.execute('SELECT document,payload FROM passages ORDER BY document,ordinal'):
                docs[i]['facts'].append(json.loads(value))
        return Library(docs.values(), info)
    except (sqlite3.Error, ValueError, OSError, KeyError, TypeError, AttributeError):
        return Library(info={'state': 'unreadable'})


def current(discovery_path=None):
    return load(*signature(discovery_path))
