"""Build and validate a replacement evidence index offline from already-linked papers."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from difflib import SequenceMatcher
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from scripts.ic_paper_sources import CACHE, digest, read, arxiv, dump, version_links
from scripts.ic_paper_pages import documents, archives
from src import paper_facts, paper_credit, paper_store, paper_text

_ID = re.compile(r'(?i)\barxiv\s*:\s*(\d{4}\.\d{4,5})(v\d+)?\s*(?:\[|$)', re.M)
_DOI = re.compile(r'(?i)(?:doi\s*[:：]|https?://(?:dx\.)?doi\.org/)\s*(10\.\d{4,9}/[^\s,;，；。<>]+)')


def _title_variant(title, first):
    # Only after an exact identifier match. Preprint titles can abbreviate a
    # term or change typography. A bibliography ID cannot bind an unrelated PDF.
    key = paper_text.title_key(title)
    if len(key) < 32 or len(key) > 450:
        return False
    head = paper_text.title_key(first[:1100])[:len(key) + 60]
    blocks = SequenceMatcher(None, key, head, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size >= 4) >= .70 * len(key) and max(b.size for b in blocks) >= 15


def identifier_text(text, verified_doi):
    """Repair a PDF hyphen glyph only while checking an independently confirmed DOI."""
    if not verified_doi or '-' not in verified_doi:
        return text
    pattern = r'(?:[-\u2010\u2011\u00ad]\s*|\s+)'.join(re.escape(p) for p in verified_doi.split('-'))
    return re.sub(r'(?i)\b' + pattern + r'(?![a-z0-9_/-]|\.[a-z0-9])', lambda _: verified_doi, text)


def _edition(link, first):
    expected = arxiv(link['url'])
    ids = {m[1] + (m[2] or '') for m in _ID.finditer(first)}
    if len(ids) > 1:
        return '', [], 'conflicting_identifiers'
    if expected and ids and not all(x.split('v')[0] == expected for x in ids):
        return '', [], 'identifier_mismatch'
    actual = next(iter(ids)) if len(ids) == 1 else ''
    if paper_store.edition(link['url']) and actual and paper_store.edition(link['url']) != actual:
        return '', [], 'edition_mismatch'
    by_id = expected and actual and expected == actual.split('v')[0]
    eligible = []
    for b in link['bindings']:
        title = b['title']
        if paper_text.title_matches(title, first):
            eligible.append(b)
            continue
        # An acronym and its expansion may differ before an identical subtitle.
        parts = re.split('[：:]', title, maxsplit=1)
        if (len(parts) == 2 and len(paper_text.title_key(parts[1])) > 45 and
                paper_text.title_key(parts[1]) in paper_text.title_key(first[:600]) and
                paper_text.title_key(parts[0]).lstrip('a') in paper_text.title_key(first[:1800])):
            eligible.append(b)
            continue
        if by_id:
            # Translated labels must retain the work's distinctive name.
            lead = re.split('[：:]', title, 1)[0]
            marker = paper_text.title_key(lead)
            if (len(marker) >= 4 and marker in paper_text.title_key(first[:1800])) or (
                    b.get('item') and _title_variant(title, first)):
                eligible.append(b)
    if not eligible:
        return '', [], 'title_unverified'
    if not expected:
        header = identifier_text(first[:1800], link.get('verified_doi'))
        stated = {x.rstrip('.;)').casefold() for x in _DOI.findall(header)}
        required = {k[4:].casefold() for b in eligible for k in b['keys'] if k.startswith('doi:')}
        if stated and required and not stated & required:
            return '', [], 'doi_conflict'
    # A title-verified PDF may lack an arXiv stamp. Use the edition of the
    # requested URL only for an exact title match. Record the basis separately.
    return actual or paper_store.edition(link['url']), eligible, ''


def process(link, source, materials, *, front_page=1, author_names=()):
    pages, total, origin, sha = source
    if front_page not in (1, 2) or front_page > len(pages):
        return None, 'no_title_page'
    edition, bindings, reason = _edition(link, pages[front_page - 1].text)
    if reason:
        return None, reason
    url = link['url']
    family = arxiv(url) or digest(url)
    if edition and arxiv(url):
        url = 'https://arxiv.org/pdf/' + edition
    readable = [p.number for p in pages if len(re.sub(r'\s', '', p.text)) >= 55]
    if not readable:
        return None, 'no_text'
    status = 'fragment' if origin == 'fragment' else (
        'partial' if total != len(pages) or len(readable) < len(pages) or
        any(len(p.text) >= paper_text.MAX_CHARS for p in pages) else 'full')
    title = bindings[0]['title']
    ident = digest(url + '|' + sha)[:24]
    # Only the matching edition inherits a versioned catalogue ID and
    # its author metadata. A newer revision can remain independently readable.
    bindings = [{**b, 'item': ''} if b.get('edition') and b['edition'] != edition else b for b in bindings]
    authors = []
    for b in bindings:
        entry = materials.get(b.get('item'), {})
        authors.extend(entry.get('authorships') or ())
        if not entry.get('authorships'):
            authors.extend({'name': name} for name in entry.get('public_authors', ()) if isinstance(name, str))
    authors.extend({'name': name} for name in author_names if name)
    if front_page == 1:
        credit = paper_credit.extract(pages, authors, title)
    else:
        # Retain the repository cover and physical page citations in the index.
        body = [paper_text.Page(p.number - 1, p.text) for p in pages[1:]]
        credit = paper_credit.extract(body, authors, title)
        for row in [*credit['roles'], *credit['people']]:
            row['page'] += 1
    hashes = {p.number: paper_text.fingerprint(p.text) for p in pages}
    rows = paper_facts.extract(pages) if status != 'fragment' else []
    normalized = {p.number: paper_text.clean(p.text) for p in pages}
    limits = paper_facts.limitations(pages) if status != 'fragment' else []
    limits = [r for r in limits if r['quote'] in normalized.get(r['page'], '')]
    rows = [r for r in rows if r['quote'] in normalized.get(r['page'], '')]
    credit['roles'] = [r for r in credit['roles'] if r['quote'] in normalized.get(r['page'], '')]
    for row in rows:
        row['id'] = digest(str(row['page']) + '|' + hashes[row['page']] + '|' + row['quote'])[:24]
        assert all(v['text'] in row['quote'] for v in row['values'])
        assert all(v in row['quote'] for v in row['conditions'])
    article = dict(id=ident, family=family, default=bool(link.get('preferred', not paper_store.edition(link['url']))),
                   origin=origin, url=url, title=title, edition=edition, bindings=bindings,
                   coverage=status, pages=hashes, total=total, readable=readable,
                   identity='arxiv' if arxiv(url) and _ID.search(pages[0].text) else 'title',
                   sha256=sha, credit=credit, limitations=limits)
    return (article, rows), ''


def build(output, sources, materials, *, errors=None, allow_empty=False):
    """Never replace a previous generation with a partial transaction."""
    errors = [] if errors is None else errors
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        with closing(sqlite3.connect(output.as_uri()+'?mode=ro', uri=True)) as c:
            names = {n for n, in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if names and names != {'documents', 'library', 'passages'}:
                raise ValueError('目标不是论文证据索引')
    fd, name = tempfile.mkstemp(prefix='papers-', suffix='.sqlite', dir=output.parent)
    os.close(fd)
    tmp = Path(name)
    counter = Counter()
    fingerprint = sha256()
    try:
        with closing(sqlite3.connect(tmp)) as db, db:
            db.execute('PRAGMA foreign_keys=ON')
            paper_store.new_database(db)
            seen = set()
            for link, source in sources:
                processed, reason = process(link, source, materials)
                if reason:
                    errors.append(dict(url=link['url'], origin=source[2], reason=reason))
                    continue
                article, rows = processed
                if article['id'] in seen:
                    continue
                seen.add(article['id'])
                fingerprint.update(json.dumps(processed, sort_keys=True, ensure_ascii=False).encode())
                paper_store.insert(db, article, rows)
                counter[article['coverage']] += 1
            if not counter and not allow_empty:
                raise ValueError('无可确认身份的论文，保留已有索引')
            meta = dict(revision=fingerprint.hexdigest(), coverage=counter, excluded=len(errors))
            db.execute('INSERT INTO library VALUES (?)', (json.dumps(meta),))
            if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok' or db.execute('PRAGMA foreign_key_check').fetchall():
                raise RuntimeError('论文索引一致性检查失败')
        os.replace(tmp, output)
        return meta
    finally:
        tmp.unlink(missing_ok=True)


def local_links(materials, links, folder):
    """An existing catalogue ID can point to a locally held publisher PDF.

    The public article page remains the link. Never expose a filesystem path
    or read unlisted PDFs. A catalogue ID alone does not prove file identity.
    """
    if not folder:
        return []
    grouped = {b.get('item') for d in links for b in d['bindings']}
    result = []
    for item, material in materials.items():
        if (item in grouped or material.get('kind') != 'paper' or
                not (material.get('source_excerpt') or material.get('public_bibliography')) or not re.fullmatch(r'[\w-]{1,128}', item) or
                not (folder / (item+'.pdf')).is_file() or not paper_store.source_ok(material.get('url', ''))):
            continue
        result.append(dict(url=material['url'], localOnly=True, origins=['local'],
                           bindings=[dict(item=item, keys=sorted(material['keys']), title=material['title'])]))
    return result


def _editions(links, root):
    """Prefer the catalogue edition. Retain distinct cited versions by content."""
    from collections import defaultdict
    from scripts.ic_paper_sources import cached
    editions = defaultdict(list)
    for item in version_links(links, root):
        if cached(root, item['url']).is_file():
            editions[arxiv(item['url'])].append(item)
    for original in links:
        pinned = editions.get(arxiv(original['url']), [])
        if not pinned:
            yield original
            continue
        requested = {b['edition'] for b in original['bindings'] if b.get('edition')}
        def priority(entry):
            version = paper_store.edition(entry['url'])
            return (version not in requested, bool(version), entry['url'])
        items = sorted([*pinned, original], key=priority)
        fingerprints = set()
        has_default = False
        for entry in items:
            path = cached(root, entry['url'])
            if not path.is_file():
                # Once a versioned PDF is available, never fall back to the
                # same preprint's old first/last-page dump as a second edition.
                continue
            raw = sha256(path.read_bytes()).digest()
            if raw in fingerprints:
                continue
            # Prefer a stable, stamped URL to an unversioned byte-identical
            # document when no other edition was specifically requested.
            if entry is original:
                alias = next((d for d in pinned if sha256(cached(root, d['url']).read_bytes()).digest()==raw), None)
                if alias:
                    entry = alias
            fingerprints.add(raw)
            yield {**entry, 'preferred': not has_default}
            has_default = True


def run(materials, root, output, *, local=None, archive=None, only_local=False):
    errors = []
    links = read(root / 'links.json')
    if not only_local:
        links = list(_editions(links, root))
    links.extend(local_links(materials, links, local))
    streams = documents(links, root, archive=archives(archive), local=local,
                        only_local=only_local, errors=errors, validate=_edition)
    result = build(output, streams, materials, errors=errors)
    dump(output.with_suffix('.audit.json'), {'result': result, 'excluded': errors})
    return paper_store.load(output.resolve(), output.stat().st_mtime_ns, output.stat().st_size).stats()


def main():
    from src.ic_topic_scope import indexed_materials
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--root', type=Path, default=CACHE)
    cli.add_argument('--local', type=Path)
    cli.add_argument('--archives', type=Path)
    cli.add_argument('--only-local', action='store_true')
    cli.add_argument('--db', type=Path, default=paper_store.database_path())
    args = cli.parse_args()
    print(run(indexed_materials(), args.root, args.db, local=args.local, archive=args.archives,
              only_local=args.only_local))


if __name__ == '__main__':
    main()
