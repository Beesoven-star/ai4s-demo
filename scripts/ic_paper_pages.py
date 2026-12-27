"""Read local PDFs and existing page archives. A fragment stays a fragment."""
from __future__ import annotations

import argparse
from collections import Counter
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from scripts.ic_paper_sources import CACHE, MAX_BYTES, arxiv, cached, digest, public_pdf, read
from src.paper_text import MAX_CHARS, MAX_PAGES, Page, pdf_pages

PAGE_VERSION = '1'


def _pdf(root, pdf, kind):
    if pdf.stat().st_size > MAX_BYTES:
        raise ValueError('oversized')
    raw = sha256(pdf.read_bytes()).hexdigest()
    target = root / 'pages' / (raw + '.json.gz')
    if target.is_file():
        try:
            with gzip.open(target, 'rt', encoding='utf8') as stream:
                obj = json.load(stream)
            if (isinstance(obj, dict) and obj.get('version') == PAGE_VERSION and raw == obj.get('hash')
                    and isinstance(obj.get('total'), int) and isinstance(obj.get('pages'), list)
                    and 0 < len(obj['pages']) <= MAX_PAGES and all(isinstance(s, str) for s in obj['pages'])):
                pages = [Page(i+1, s) for i, s in enumerate(obj['pages'])]
                return pages, obj['total'], kind, raw
        except (EOFError, ValueError, OSError):
            pass  # Re-read the raw PDF if the derived page cache was interrupted.
    pages, total = pdf_pages(pdf)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix('.' + str(os.getpid()) + '.new')
    with gzip.open(tmp, 'wt', encoding='utf8') as stream:
        json.dump(dict(hash=raw, pages=[p.text for p in pages], total=total, version=PAGE_VERSION),
                  stream, ensure_ascii=False)
    tmp.replace(target)
    return pages, total, kind, raw


def archives(folder):
    """Import earlier raw page dumps, never summaries or extracted suggestions."""
    sources = {}
    if not folder:
        return sources
    for f in sorted(folder.glob('full*/arxiv.json')):
        for item, ref in read(f).items():
            if not re.fullmatch(r'[\w-]{1,80}', item) or not re.fullmatch(r'\d{4}\.\d{4,5}', ref):
                continue
            p = f.parent / (item + '.txt')
            if not p.is_file():
                continue
            raw = p.read_bytes()
            # Original export wrote CRLF lines and separated pages with LF.
            # Windows text mode converted these to CRCRLF and CRLF respectively.
            splitter = rb'(?<!\r)\r\n' if b'\r\r\n' in raw else rb'(?<!\r)\n'
            parts = re.split(splitter, raw)
            # The last page number was never stored. Do not invent it.
            pages = [Page(i + 1, s.decode('utf8')[:MAX_CHARS]) for i, s in enumerate(parts[:2])]
            if len(parts) not in (2, 3):
                continue
            sources['https://arxiv.org/pdf/'+ref] = (pages, None, 'fragment', sha256(raw).hexdigest())
    for f in sorted(folder.glob('gap*/papers/*.json')):
        obj = read(f)
        url = obj.get('url', '').split('#')[0]
        raw = obj.get('pages')
        if not public_pdf(url) or not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
            continue
        pages = [Page(i+1, text[:MAX_CHARS]) for i, text in enumerate(raw[:MAX_PAGES])]
        sources[url] = (pages, len(raw) if len(raw) < 120 else None, 'archive', sha256(f.read_bytes()).hexdigest())
    return sources


def documents(links, root, *, archive=None, local=None, only_local=False, errors=None, validate=None):
    """Use a verified supplied file, a complete legacy PDF dump, or the public cache."""
    errors = errors if errors is not None else []
    for link in links:
        url = link['url']
        if not public_pdf(url) and not (local and link.get('localOnly')):
            continue
        raw = (archive or {}).get(url)
        inputs = []
        if local:
            ids = [digest(url), arxiv(url), *(b.get('item') for b in link['bindings'])]
            for name in dict.fromkeys(ids):
                if name and re.fullmatch(r'[\w.-]{1,128}', name):
                    pdf = local / (name + '.pdf')
                    if pdf.is_file() and pdf.resolve().is_relative_to(local.resolve()):
                        inputs.append((pdf, 'local'))
        remote = cached(root, url)
        if raw and raw[2] == 'archive':
            inputs.append((None, 'archive'))
        if not only_local and not link.get('localOnly') and remote.is_file():
            inputs.append((remote, 'public'))
        if raw and raw[2] == 'fragment':
            inputs.append((None, 'fragment'))
        for pdf, kind in inputs:
            try:
                result = _pdf(root, pdf, kind) if pdf else raw
            except (ValueError, RuntimeError, OSError, OverflowError, IndexError) as exc:
                errors.append({'url': url, 'origin': kind, 'reason': type(exc).__name__})
                continue
            if not result[0]:
                errors.append({'url': url, 'origin': kind, 'reason': 'no_pages'})
                continue
            if validate:
                reason = validate(link, result[0][0].text)[-1]
                if not reason and not any(len(re.sub(r'\s', '', p.text)) >= 55 for p in result[0]):
                    reason = 'no_text'
                if reason:
                    errors.append({'url': url, 'origin': kind, 'reason': reason})
                    continue
            yield link, result
            break


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--root', type=Path, default=CACHE)
    cli.add_argument('--archives', type=Path)
    cli.add_argument('--local', type=Path)
    args = cli.parse_args()
    errors = []
    counts = Counter()
    for _, (pages, total, kind, _) in documents(read(args.root/'links.json'), args.root,
            archive=archives(args.archives), local=args.local, errors=errors):
        counts[kind] += 1
        if sum(counts.values()) % 30 == 0:
            print(dict(counts), flush=True)
    print(counts, errors[:5])


if __name__ == '__main__':
    main()
