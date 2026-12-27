"""Resolve PDF candidates against the registered publication, independent of task content."""
from __future__ import annotations

from dataclasses import dataclass
import re

from scripts.ic_paper_index import process, identifier_text
from scripts.ic_paper_pages import _pdf
from scripts.ic_paper_sources import arxiv
from src import ic_topic_scope as scope, paper_store, paper_text
from src.work_registry import DOI, doi, title_eq


@dataclass(frozen=True)
class Verified:
    article: dict
    links: list
    basis: str
    new: bool


def pdf_url(url):
    return ('https://arxiv.org/pdf/' + (paper_store.edition(url) or arxiv(url))) if arxiv(url) else url


def _relabeled(a, b):
    """A renamed system is accepted only with an identical long subtitle and matching authors."""
    p, q = re.split(r'[:：]', a, maxsplit=1), re.split(r'[:：]', b, maxsplit=1)
    return len(p) == len(q) == 2 and len(paper_text.title_key(p[1])) >= 45 and title_eq(p[1], q[1])


def _byline(authors, first):
    head = paper_text.title_key(first[:3400])
    keys = {paper_text.title_key(n) for n in authors if len(paper_text.title_key(n)) >= 5}
    return sum(k in head for k in keys) >= 2


def _printed_ids(text, expected='', *, confirmed=False):
    """Recognize lost line breaks or hyphens only against an independently verified identifier."""
    text = re.split(r'(?im)^\s*(?:related\s+(?:papers|articles)|recommended\s+articles|相关文章|相关推荐)\b', text)[0]
    text = identifier_text(text, expected if confirmed else '')
    return {doi(m[0]) for m in DOI.finditer(text) if doi(m[0])}


def bindings(work, article, canonical, extra, materials, by_key):
    """The work gets a bounded alias. Never transfer unrelated citations or unverified versions."""
    keys = scope.source_keys(work.url)
    first = dict(title=work.title, keys=sorted(keys), item='')
    all_keys = keys | scope.source_keys(article['url']) | set(extra)
    rows = [first]
    if canonical:
        rows.append(dict(title=canonical, keys=sorted(all_keys), item=''))
    for i in sorted(set().union(*(by_key.get(k, set()) for k in all_keys))):
        m = materials[i]
        if not (title_eq(m['title'], canonical) or title_eq(m['title'], work.title)):
            continue
        pin = m.get('public_arxiv_version')
        if pin and pin != article.get('edition'):
            continue
        checked = all_keys.intersection(m.get('keys') or ())
        if checked:
            rows.append(dict(title=m['title'], keys=sorted(checked), item=i, edition=pin or ''))
    return rows


class Documents:
    def __init__(self, base, materials, by_key):
        self.base, self.materials, self.by_key = base, materials, by_key

    def known(self, work, url, canonical='', did=''):
        if work.grade not in ('A', 'B'):
            return None
        keys = scope.source_keys(url)
        doc = self.base.resolve(keys, work.title, url=url)
        if not doc and canonical and title_eq(canonical, work.title):
            doc = self.base.resolve(keys, canonical, url=url)
        if not doc or doc['coverage'] == 'fragment':
            return None
        if len(doi(work.url)) and any(k.startswith('doi:') and k[4:] != doi(work.url)
                                     for b in doc['bindings'] for k in b['keys']) and not arxiv(url):
            return None
        if paper_store.edition(work.url) and doc.get('edition') != paper_store.edition(work.url):
            return None
        aliases = bindings(work, doc, canonical or doc['title'], keys, self.materials, self.by_key)
        return Verified(doc, aliases, 'existing', False)

    def check(self, work, url, source, *, d='', canonical='', authors=(), verified_source=False,
              translated=False, via=''):
        if work.grade not in ('A', 'B'):
            return None, 'unreviewed'
        pages, total, _, _ = source
        first = pages[0].text if pages else ''
        if not first or total < 2:
            return None, 'incomplete'
        cover = re.search(r'HAL Id:|to cite this version|deposited (?:in|with)|related\s+articles|'
                          r'this article has been accepted and published|repository copy|'
                          r'author[’\x27]s accepted manuscript|institutional repository', first[:1600], re.I)
        front_page = 1
        if (cover and len(pages) > 1 and not re.search(r'\babstract\b', first, re.I) and
                any(paper_text.title_matches(t, pages[1].text[:1100]) for t in (work.title, canonical))):
            front_page = 2
            first = pages[1].text
        early = paper_text.clean(first[:3500])
        if re.search(r'conference (?:agenda|schedule|program(?:me)?)|technical program(?:me)?\s+(?:overview|schedule)|'
                     r'call for papers|期刊目录|会议日程', early[:350], re.I):
            return None, 'program'
        # An abstract, poster or announcement is not a complete paper.
        sample = ' '.join(p.text[:12000] for p in pages[:4])
        if len(paper_text.clean(sample)) < 1300 or not re.search(
            r'\b(?:abstract|introduction|methods?|results?|experiments?|evaluation|background|'
            r'methodology|conclusions?)\b|摘\s*要|引\s*言|关键[词字]|实验结果|结\s*论', sample, re.I):
            return None, 'not_article'
        explicit = set().union(*(_printed_ids(p.text[:1400], d, confirmed=verified_source)
                                 for p in pages[:front_page]))
        if d and not explicit:
            # Journal PDFs sometimes print the DOI only on the copyright line
            # of the title page. Ignore reference-list and prose citations.
            for line in first[-850:].splitlines():
                if re.fullmatch(r'(?i)\s*(?:https?://(?:dx\.)?doi.org/|doi:\s*)10\.\d{4,9}/[a-z0-9.()/_-]+\s*', line):
                    explicit.add(doi(line))
        if d and any(x != d and not x.startswith('10.48550/') for x in explicit):
            return None, 'doi_conflict'
        title = work.title
        exact = paper_text.title_matches(title, first)
        basis = 'title'
        if not exact and canonical and paper_text.title_matches(canonical, first):
            if translated or title_eq(title, canonical):
                title = canonical
                basis = 'publisher_title'
            elif _relabeled(title, canonical) and verified_source and _byline(authors, first):
                title = canonical
                basis = 'subtitle_authors'
        if (verified_source and not paper_text.title_matches(title, first) and d and d in explicit
                and _byline(authors, first)):
            # A broken ff ligature in a PDF's text layer is common. Preserve every
            # digit and token, and require the printed DOI plus the registered authors.
            def ligature_key(t):
                return paper_text.title_key(t).replace('ff', 'f')
            lines = [s.strip() for s in first[:800].splitlines() if s.strip()]
            for n in range(1, min(len(lines), 5) + 1):
                candidate = ' '.join(lines[:n])
                if len(title) > 36 and ligature_key(title) == ligature_key(candidate):
                    title, basis = candidate, 'doi_authors'
                    break
        if not paper_text.title_matches(title, first):
            suffix = re.split('[:：]', title, maxsplit=1)
            subtitle = (len(suffix) == 2 and len(paper_text.title_key(suffix[1])) >= 45 and
                        paper_text.title_matches(suffix[1], first[:620]))
            if subtitle and verified_source and _byline(authors, first):
                title, basis = suffix[1], 'subtitle_authors'
            elif not (arxiv(url) and (verified_source or url in work.urls or via == 'source') and
                      re.search(r'[\u3400-\u9fff]', title)):
                return None, 'title_unverified'
        if via == 'title_search' and not _byline(authors, first):
            return None, 'authors_unverified'
        if canonical and not title_eq(work.title, canonical) and not (translated or exact or
                basis == 'subtitle_authors' or arxiv(url) and via == 'source'):
            return None, 'title_conflict'
        if not verified_source and not (exact or basis == 'subtitle_authors' or via == 'source'):
            return None, 'identity_unverified'
        # A HAL or institutional repository cover can precede the paper. Preserve
        # physical page numbers, including that cover, for every quotation.
        aliases = scope.source_keys(url)
        if d and verified_source:
            aliases |= {'doi:' + d}
        link = {'url': url, 'bindings': [dict(title=title, keys=sorted(aliases), item='')], 'preferred': True,
                'verified_doi': d if verified_source else ''}
        result, error = process(link, source, {}, front_page=front_page, author_names=authors)
        if not result:
            return None, error
        article, facts = result
        if paper_store.edition(work.url) and article['edition'] != paper_store.edition(work.url):
            return None, 'edition_mismatch'
        if not facts and (total < 3 or sum(len(p.text) for p in pages) < 7500):
            return None, 'no_body'
        article.update(title=canonical if basis in ('subtitle_authors', 'doi_authors') and canonical else title,
                       facts=facts, identity='arxiv' if article['identity'] == 'arxiv' else basis)
        # Restore the article title instead of using its subtitle as an alias.
        article['bindings'][0]['title'] = article['title']
        extra = bindings(work, article, article['title'], aliases, self.materials, self.by_key)
        return Verified(article, extra, basis, article['id'] not in self.base.docs), ''


def read_pdf(fetcher, receipt):
    return _pdf(fetcher.root, fetcher.path(receipt), 'public')
