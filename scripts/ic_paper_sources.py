"""Inventory existing public paper links. Download only when explicitly requested.

No search, inferred publisher routes, credentials, redirects or discovery writes.
Use as a module, from the project root. Data stays in the ignored cache directory.
"""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

CACHE = Path('.runtime/ic-paper-library')
MAX_BYTES = 44_000_000
PREPRINT = re.compile(r'(?:https?://(?:www\.|export\.)?arxiv\.org/(?:pdf|abs|html)/|'
                      r'(?:https://doi\.org/|doi:)?10\.48550/arxiv\.|arxiv:)'
                      r'(\d{4}\.\d{4,5})(v\d+)?(?:\.pdf)?/?$', re.I)


def arxiv(raw):
    m = PREPRINT.fullmatch(str(raw).strip().split('#')[0].split('?')[0])
    return m[1] if m else ''


def digest(text):
    return sha256(text.encode('utf8')).hexdigest()


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.new')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), 'utf8')
    tmp.replace(path)


def read(path):
    return json.loads(path.read_text('utf8'))


def public_pdf(url):
    try:
        p = urlsplit(url)
        return bool(p.scheme == 'https' and p.netloc == p.hostname and p.hostname and
                    not re.search(r'[\s\\\x00-\x1f]', url) and len(url) < 1000 and
                    re.search(r'(?:\.pdf$|/pdf(?:direct)?(?:/|$))', p.path, re.I) and
                    re.fullmatch(r'(?:(?:arnumber|version)=\d+)?', p.query))
    except ValueError:
        return False


def inventory(materials, cards, *, legacy=None, alternatives=()):
    """Only explicit links, no task titles, decisions, notes or user prompts."""
    from src.ic_topic_scope import source_keys
    sources = {}

    def add(url, title, aliases, origin, material=''):
        raw = url.split('#')[0]
        if ref := arxiv(raw):
            raw = 'https://arxiv.org/pdf/' + ref
        if not title or not public_pdf(raw):
            return
        doc = sources.setdefault(raw, dict(url=raw, bindings=[], origins=[]))
        binding = dict(title=title, keys=sorted(aliases | source_keys(raw)), item=material)
        requested = str(materials.get(material, {}).get('public_arxiv_version') or '')
        if ref and re.fullmatch(re.escape(ref) + r'v[1-9][0-9]*', requested):
            binding['edition'] = requested
        if binding not in doc['bindings']:
            doc['bindings'].append(binding)
        if origin not in doc['origins']:
            doc['origins'].append(origin)

    for key, m in materials.items():
        if m['kind'] != 'paper' or not (m.get('source_excerpt') or m.get('public_bibliography')):
            continue
        keys = m.get('keys') or source_keys(m['url'])
        for u in [m['url'], *sorted(k for k in keys if k.startswith(('doi:', 'arxiv:')))]:
            add(u, m['title'], keys, 'catalog', key)
    for card in cards.values():
        for w in card.get('results', ()):
            links = [s['url'] for s in w.get('sources', ()) if s.get('url')]
            if not links:
                continue
            # Other works in a bibliography are not aliases for the primary.
            primary = source_keys(w.get('url') or links[0], w.get('doi') or '')
            for u in links:
                same = u == links[0] or (w.get('experiment') or {}).get('url') == u
                add(u, w['title'], primary if same else set(), 'work')
    # Reviewed alternative editions of a single work. Never follow a
    # reference list or use the surrounding task as an identity assertion.
    for bundle in alternatives:
        shared = set().union(*(source_keys(u) for u in bundle.get('sources', ())))
        if not shared:
            continue
        bindings = [b for doc in sources.values() for b in doc['bindings'] if shared.intersection(b['keys'])]
        for b in bindings:
            for u in bundle['sources']:
                add(u, b['title'], shared, 'edition', b['item'])
    if legacy:
        for group in sorted(Path(legacy).glob('gap*/manifest.json')):
            if not (group.parent / 'text').is_dir():
                continue
            for doi, row in read(group).items():
                if not isinstance(row, dict) or not row.get('title') or not doi.startswith('10.'):
                    continue
                listing = group.parent / 'text' / (digest(doi)[:24] + '.json')
                if listing.is_file():
                    for u in read(listing).get('pdfs', ()):
                        add(u, row['title'], source_keys(doi=doi), 'archive')
    # A reviewed edition may carry a DOI-only catalogue entry. Require a
    # shared identifier *and* title. Never use title similarity as the join.
    from src.paper_store import same_title
    items = {}
    for item, p in materials.items():
        if p.get('kind') == 'paper' and (p.get('source_excerpt') or p.get('public_bibliography')):
            for key in p['keys']:
                if key.startswith(('arxiv:', 'doi:')):
                    items.setdefault(key, []).append((item, p))
    for doc in sources.values():
        for b in list(doc['bindings']):
            for k in b['keys']:
                options = [(item, m) for item, m in items.get(k, ()) if same_title(b['title'], m['title'])]
                if len(options) == 1:
                    item, p = options[0]
                    add(doc['url'], p['title'], set(b['keys']).union(p['keys']), 'catalog', item)
    return sorted(sources.values(), key=lambda s: ('work' not in s['origins'], s['url']))


def version_links(links, root):
    """Retain the precise edition cited by a work if the public default has changed."""
    from scripts.ic_paper_pages import _pdf
    result = []
    for doc in links:
        uid = arxiv(doc['url'])
        if not uid:
            continue
        found = set()
        for binding in doc['bindings']:
            if m := re.fullmatch(re.escape(uid) + r'(v[1-9][0-9]*)', binding.get('edition', '')):
                found.add(m[1])
            for key in binding['keys']:
                if m := re.search(r'arxiv\.org/(?:abs|pdf|html)/' + re.escape(uid) + r'(v\d+)\b', key):
                    found.add(m[1])
        if not found:
            continue
        local = cached(root, doc['url'])
        if local.is_file():
            try:
                pages, *_ = _pdf(root, local, 'public')
            except (ValueError, RuntimeError, OSError, OverflowError, IndexError):
                pages = []  # The reader records unreadable PDFs in the index audit.
            if pages:
                for m in re.finditer(r'arxiv:\s*' + re.escape(uid) + r'(v\d+)\b', pages[0].text, re.I):
                    found.discard(m[1])
        for version in sorted(found):
            result.append({**doc, 'url': 'https://arxiv.org/pdf/' + uid + version})
    return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def cached(root, url):
    return root / 'pdf' / (digest(url) + '.pdf')


def fetch(sources, root, hosts, *, limit=None):
    """Bounded, sequential, opt-in reads from explicitly permitted public hosts."""
    opener = build_opener(NoRedirect)
    results = Counter()
    last = {}
    log = root / 'fetch.jsonl'
    (root / 'pdf').mkdir(parents=True, exist_ok=True)
    stopped = set()
    attempts = 0
    for doc in sources:
        url = doc['url']
        if not public_pdf(url):
            continue
        host = urlsplit(url).hostname
        if host not in hosts or host in stopped:
            continue
        dest = cached(root, url)
        if dest.is_file():
            results['cached'] += 1
            continue
        if limit is not None and attempts >= limit:
            break
        attempts += 1
        pause = (3.2 if host == 'arxiv.org' else 1.1) - (time.monotonic() - last.get(host, 0))
        if pause > 0:
            time.sleep(pause)
        record = dict(url=url, at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
        try:
            req = Request(url, headers={'Accept': 'application/pdf', 'User-Agent': 'AI4S-Local-Library/1.0'})
            with opener.open(req, timeout=30) as res:
                data = res.read(MAX_BYTES + 1)
                if res.status != 200 or res.geturl() != url or not data.startswith(b'%PDF-'):
                    record['status'] = 'not_pdf'
                elif len(data) > MAX_BYTES or b'%%EOF' not in data[-2048:]:
                    record['status'] = 'oversized_or_incomplete'
                else:
                    temp = dest.with_suffix('.part')
                    temp.write_bytes(data)
                    temp.replace(dest)
                    record.update(status='saved', size=len(data), sha256=sha256(data).hexdigest())
        except HTTPError as err:
            record['status'] = str(err.code)
            if err.code in (401, 403, 429):
                stopped.add(host)
            err.close()
        except (OSError, ValueError) as err:
            record['status'] = type(err).__name__
        last[host] = time.monotonic()
        with log.open('a', encoding='utf8') as f:
            f.write(json.dumps(record, ensure_ascii=False) + '\n')
        results[record['status']] += 1
        if attempts % 10 == 0:
            print(attempts, dict(results), flush=True)
    return dict(results)


def edition_groups(folder):
    """Only declared co-editions from reviewed benchmark registers."""
    for file in sorted(folder.glob('ic_*_benchmarks.json')):
        rows = read(file)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if (isinstance(row, dict) and isinstance(row.get('sources'), list)
                    and all(isinstance(url, str) for url in row['sources'])):
                yield {'sources': row['sources']}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('operation', choices=['inventory', 'fetch'])
    cli.add_argument('--root', type=Path, default=CACHE)
    cli.add_argument('--archives', type=Path)
    cli.add_argument('--versions', action='store_true')
    cli.add_argument('--origin', choices=('catalog', 'archive', 'work', 'edition'))
    cli.add_argument('--host', action='append', default=[])
    cli.add_argument('--limit', type=int)
    args = cli.parse_args()
    manifest = args.root / 'links.json'
    if args.operation == 'inventory':
        from src.ic_judgment import evidence_index
        (materials, _, _), cards = evidence_index()
        groups = edition_groups(Path(__file__).resolve().parents[1] / 'resources')
        docs = inventory(materials, cards, legacy=args.archives, alternatives=groups)
        dump(manifest, docs)
        print(len(docs), Counter(urlsplit(row['url']).hostname for row in docs))
    else:
        links = read(manifest)
        if args.origin:
            links = [doc for doc in links if args.origin in doc['origins']]
        if args.versions:
            links = version_links(links, args.root)
        print(fetch(links, args.root, set(args.host), limit=args.limit))


if __name__ == '__main__':
    main()
