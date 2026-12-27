"""Collect the four evidence channels once per registered work, not once per task."""
from __future__ import annotations

from collections import OrderedDict
import json
import re
from urllib.parse import urlsplit

from scripts.ic_paper_sources import arxiv
from src import paper_text, paper_store, work_pages as pages, work_registry as registry, work_html, work_projects
from src.work_artifacts import Asset, manifest, manifest_link, package
from src.work_documents import Documents, pdf_url, read_pdf
from src.work_fetch import clean_url, host_in, ARCHIVE_LIMIT
from src.work_inventory import catalog_bindings

INDEXES = {'api.openalex.org', 'openalex.org', 'api.crossref.org', 'api.datacite.org', 'api.semanticscholar.org'}
SKIP = ('restricted', 'deferred', 'uncached', 'throttled')
MAX_ATTEMPTS = 42


def _json(fetcher, receipt):
    if receipt.kind == 'json' and receipt.state == 'ok':
        try:
            obj = json.loads(fetcher.body(receipt))
            if isinstance(obj, dict):
                return obj
        except (ValueError, RecursionError):
            pass
    return {}


def _identity(title, canonical):
    return bool(canonical and (registry.title_eq(title, canonical) or
                paper_store.same_title(title, canonical)))


def _candidates(work):
    urls = [u for u in work.urls if urlsplit(u).hostname not in INDEXES]
    return list(dict.fromkeys(urls))


def _source_host(work):
    result = set()
    for u in [*work.urls, *work.team_pages]:
        if not clean_url(u):
            continue
        host = urlsplit(u).hostname
        if host and host not in INDEXES:
            result.add(host)
    return result


def _dedup(rows, keys):
    seen = set()
    for row in rows:
        key = tuple(row.get(k) for k in keys)
        if key not in seen:
            seen.add(key)
            yield row


class Collector:
    def __init__(self, fetcher, base, materials=None, *, leads=()):
        self.fetcher = fetcher
        self.docs = Documents(base, materials or {}, catalog_bindings(materials or {}))
        self.leads = leads

    def collect(self, work, *, related=None):
        run = _Run(self, work)
        return run.collect(related if related is not None else {})


class _Run:
    def __init__(self, collector, work):
        self.fetcher = collector.fetcher
        self.docs = collector.docs
        self.leads = collector.leads
        self.work = work
        self.hosts = _source_host(work)
        self.titles = [work.title]
        self.primary = registry.doi(work.url)
        self.registries = {}
        self.verified = set()
        self.renamed = set()
        self.sources = {}
        self.bodies = {}
        self.alternatives = []
        self.candidates = OrderedDict()
        self.assets = []
        self.attempts = {}
        self.document = None
        self.credits = []
        self.authors = []
        self.researchers = set()
        self.withdrawn = set()
        self.citations = []
        self.ambiguous = False
        self.sections = set()

    def visit(self, url, via):
        url = clean_url(url)
        if not url:
            return None
        if url in self.attempts:
            return self.sources.get(url)
        if len(self.attempts) >= MAX_ATTEMPTS:
            return None
        r = self.fetcher.get(url, hosts=self.hosts)
        self.attempts[url] = dict(url=url, via=via, state=r.state, checked=r.checked)
        if r.state == 'ok':
            self.sources[url] = r
            if r.final != url:
                self.attempts[url]['resolved'] = r.final
            self.attempts[url].update(kind=r.kind, sha=r.sha, size=r.size)
            return r
        return None

    def problem(self, r, reason):
        self.attempts[r.url]['issue'] = reason

    def api(self, url, via):
        receipt = self.visit(url, via)
        return _json(self.fetcher, receipt) if receipt else {}

    def add(self, url, kind, via, d='', *, asset=None):
        u = clean_url(pdf_url(url) if kind in ('paper', 'landing') and arxiv(url) else url)
        if not u or urlsplit(u).hostname in INDEXES or (u, kind) in self.candidates:
            return
        if (kind == 'landing' and u in self.attempts and via != 'source') or len(self.candidates) >= MAX_ATTEMPTS:
            return
        if kind == 'code' and re.search(r'/(?:issues|pull|discussions|commit|compare|actions)(?:/|$)', u):
            return
        self.candidates[(u, kind)] = (asset or Asset(u, kind, via), d)

    def asset(self, receipt, category, via, **kwargs):
        # SHA is of the source object, never of a search result or its caption.
        self.assets.append(dict(url=receipt.url, kind=category, via=via, sha=receipt.sha,
                                size=receipt.size, format=receipt.kind, checked=receipt.checked,
                                **kwargs))

    def inspect_html(self, receipt, d='', *, primary=False, profile=False, via='source'):
        scan = pages.scan(self.fetcher.body(receipt), receipt.final, self.titles, list(filter(None, [d, self.primary])),
                          charset=receipt.charset, primary=primary)
        if scan.state in ('challenge', 'doi_conflict', 'empty'):
            self.problem(receipt, scan.state)
            return
        if scan.state == 'publication' and scan.article and scan.anchored and len(scan.ids) == 1:
            # The publisher may be the first place we learn the DOI.
            # _structured rechecks the registry title before using this object.
            self.alternatives.append((receipt, scan.ids[0], None))
        if scan.state == 'publication':
            self.attempts[receipt.url]['publication'] = True
        if primary or d in self.verified:
            self.bodies[receipt.url] = scan
        if primary and scan.article and (scan.anchored or _identity(self.work.title, scan.article)):
            if scan.article not in self.titles:
                self.titles.append(scan.article)
            if not self.primary and len(scan.ids) == 1:
                self.primary = scan.ids[0]
        if primary and not self.primary and not scan.ids:
            for key in pages.journal_ids(scan):
                scan.ids.append(key)
            self._announced(scan)
        if (not self.primary and not self.work.base and not scan.ids and not any(registry.doi(u) for u in self.work.urls)
                and (primary or profile or via == 'source')):
            # A public project page can show the title without a DOI. Keep
            # noisy search results out of the identity list.
            text = pages.public_title(scan, self.work.title)
            if text and (query := registry.crossref_title(text)):
                choices = registry.journal_candidates(self.api(query, 'journal_search'), text)
                if not choices:
                    choices = self._project_citation(text)
                if len(choices) == 1:
                    self.primary, name = next(iter(choices.items()))
                    self.titles.append(name)
                    scan.ids.append(self.primary)
        if primary and not scan.collective and not self.primary and len(scan.ids) == 1:
            self.primary = scan.ids[0]
        if (scan.anchored and scan.article and len(scan.ids) == 1 and
                _identity(self.work.title, scan.article) and (not d or scan.ids[0] == d)):
            self.verified.add(scan.ids[0])
        if primary and host_in(urlsplit(receipt.url).hostname, ('github.com', 'gitlab.com', 'gitee.com')):
            if scan.text and not re.search(r'Page not found|repository not found', scan.title, re.I):
                self.asset(receipt, 'code', 'source', state='landing')
        if (primary or via == 'institution') and not scan.collective:
            clue = re.search(r'现场.{0,10}验收|通过.{0,8}验收|验收(?:考核|测试|专家|报告|材料)|'
                             r'final acceptance|project acceptance', scan.text[:6200], re.I)
            if clue or pages._ACCEPT.search(scan.title):
                self.asset(receipt, 'acceptance', via, state='lead',
                           excerpt='报道或页面提及验收，尚未取得并核准验收文件。')
        if not scan.collective and scan.anchored and pages._ROLES.search(scan.text):
            self.credits.extend(self.roles(receipt, pages.roles_from_text(scan.text, self.authors), 'html'))
        repositories = {tuple(urlsplit(url).path.split('/')[1:3]) for url, k, _ in scan.links if k == 'code'}
        for u, k, origin in scan.links:
            if profile and origin != 'row' and not scan.anchored:
                continue
            if k == 'code':
                specific = pages.linked_repository(u, self.titles)
                if (len(repositories) > 1 and origin != 'row' and not specific or
                        not (specific or scan.anchored or origin == 'row' or primary and not scan.collective)):
                    continue
            if k in ('paper', 'landing') and not primary and not scan.anchored and origin != 'row':
                continue
            if k == 'landing' and registry.doi(u) in (self.primary, d):
                continue
            self.add(u, k, origin, d or self.primary)

    def _project_citation(self, public_title):
        """Confirm a public project's article when its landing page omits the DOI.

        No local description is sent to a search endpoint. Do not choose a
        winner among multiple editions or let an import become its own proof.
        """
        if query := registry.lookup_title(public_title):
            data = self.api(query, 'public_title')
            hits = {registry.doi(a.get('doi')): a['title'] for a in data.get('results') or ()
                    if isinstance(a, dict) and isinstance(a.get('title'), str)
                    and registry.title_eq(a['title'], public_title) and registry.doi(a.get('doi'))}
            if hits:
                return hits
        leads = {key for item in self.leads if item.get('kind') == 'citation'
                 and item.get('source') == self.work.url
                 and registry.title_eq(public_title, item.get('title', ''))
                 and (key := registry.doi(item.get('url'))) and key == item.get('doi')
                 and clean_url(item.get('url')) == registry.public_urls(key)['publisher']}
        if len(leads) == 1:
            key = next(iter(leads))
            urls = registry.public_urls(key)
            for service in ('openalex', 'crossref'):
                data = self.api(urls[service], 'bibliography')
                name = registry.record(key, service, data).get('title')
                if name:
                    return {key: name} if registry.title_eq(public_title, name) else {}
        return {}

    def _announced(self, scan):
        for citation in pages.announced(scan, self.work.title):
            words = re.findall(r'\b[a-zA-Z][a-zA-Z]{3,}\b', citation)
            for text in dict.fromkeys([citation, ' '.join(words[:7])]):
                if not (query := registry.lookup_title(text)):
                    continue
                result = self.api(query, 'public_title')
                matches = {registry.doi(a.get('doi')): a.get('title') for a in result.get('results', ()) if
                           registry.conference_title_eq(a.get('title') or '', citation) and registry.doi(a.get('doi'))}
                if len(matches) != 1:
                    continue
                self.primary, registered = next(iter(matches.items()))
                if scan.ids and self.primary not in scan.ids:
                    self.problem(self.sources[self.work.url], 'citation_conflict')
                if self.primary not in scan.ids:
                    scan.ids.append(self.primary)
                self.titles.extend([citation, registered])
                return
            link = registry.crossref_title(citation)
            choices = registry.journal_candidates(self.api(link, 'journal_search'), citation,
                                                  venue_context='' if scan.collective else scan.title + ' ' + scan.text) if link else {}
            if len(choices) == 1:
                self.primary, name = next(iter(choices.items()))
                self.titles.extend([citation, name])
                scan.ids.append(self.primary)
                return
        if (not scan.ids and (term := pages.public_system(scan)) and (link := registry.crossref_title(term))):
            meta = self.api(link, 'journal_search')
            choices = registry.journal_candidates(meta, term, headline=scan.title, body=scan.text)
            if len(choices) == 1:
                candidate, canonical = next(iter(choices.items()))
                # A system name and journal are a search hint. Do not treat
                # them as an article title without a corroborated citation.
                reviewed = next((x for x in self.leads if
                    x.get('source') == self.work.url and x.get('doi') == candidate and
                    registry.title_eq(x.get('title') or '', self.work.title) and
                    registry.title_eq(x.get('citedTitle') or '', canonical) and
                    re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(x.get('reviewedOn', '')))), None)
                if reviewed:
                    self.citations.append(dict(title=canonical, doi=candidate, url=self.work.url,
                                               reviewedOn=reviewed['reviewedOn']))
                    self.primary = candidate
                    self.titles.append(canonical)
                    scan.ids.append(candidate)
                else:
                    self.asset(self.sources[self.work.url], 'candidate', 'journal_search', state='lead',
                               source=registry.public_urls(candidate)['publisher'], title=canonical[:420])

    def check_registry(self, d):
        urls = registry.public_urls(d)
        if not urls:
            return
        meta, requests = {}, {}
        for service in ('openalex', 'crossref', 'datacite'):
            item = requests[service] = self.api(urls[service], service)
            meta[service] = registry.record(d, service, item)
            if not meta[service]:
                continue
            if service == 'openalex' and item.get('is_retracted') is True:
                self.withdrawn.add(d)
            if service == 'crossref' and str(item['message'].get('subtype', '')).lower() == 'retraction':
                self.withdrawn.add(d)
        if d in self.withdrawn:
            if any(_identity(self.work.title, m.get('title')) for m in meta.values()):
                self.verified.add(d)
            return
        canonical = meta['openalex'].get('title') or meta['crossref'].get('title') or ''
        authors = meta['openalex'].get('authors') or meta['crossref'].get('authors') or []
        primary = self.bodies.get(self.work.url)
        identity = any(_identity(self.work.title, m.get('title')) for m in meta.values())
        # Isolated news with an explicit identifier and exact original title,
        # or a registered translated title with its own DOI and two agreeing registries.
        if canonical and not identity:
            translation = bool(re.search(r'[\u3400-\u9fff]', self.work.title)) != bool(
                re.search(r'[\u3400-\u9fff]', canonical))
            by_page = (primary and not primary.collective and d in primary.ids and
                       pages.mentions(canonical, primary.text))
            # Two registries may repeat the same bad link. Require a distinctive
            # shared identifier on a translated DOI-only record as well.
            markers = [w for w in re.findall(r'[A-Za-z][A-Za-z0-9_-]{3,}', self.work.title) if len(w) >= 5]
            by_doi = (registry.doi(self.work.url) == d and translation and any(
                w.casefold() in canonical.casefold() for w in markers) and
                      registry.title_eq(canonical, meta['crossref'].get('title') or '')
                      and registry.title_eq(canonical, meta['openalex'].get('title') or ''))
            # A curator may import the title actually cited by an already
            # registered institution. This is bibliography only. A matching
            # DOI, both registries and the document itself are still required.
            if translation and d == registry.doi(self.work.url):
                for lead in self.leads:
                    source = clean_url(lead.get('reportedBy'))
                    if (source and source in self.work.urls and source != self.work.url and
                            host_in(urlsplit(source).hostname, ('edu', 'edu.cn', 'ac.cn', 'cas.cn',
                                                              'ac.uk', 'edu.hk', 'gov.cn')) and
                            re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(lead.get('reviewedOn', ''))) and
                            lead.get('doi') == d and lead.get('source') == self.work.url and
                            registry.title_eq(self.work.title, lead.get('title') or '') and
                            registry.title_eq(canonical, meta['crossref'].get('title') or '') and
                            registry.title_eq(canonical, meta['openalex'].get('title') or '') and
                            registry.title_eq(canonical, lead.get('citedTitle') or '')):
                        self.citations.append(dict(url=source, title=canonical, doi=d,
                                                   reviewedOn=lead['reviewedOn']))
                        break
            if by_page or by_doi or any(t['doi'] == d for t in self.citations) or any(
                    registry.title_eq(canonical, t) for t in self.titles[1:]):
                self.renamed.add(d)
                identity = True
        if not identity and primary and d in primary.ids and canonical and self.work.url in self.attempts:
            self.attempts[self.work.url]['issue'] = 'citation_conflict'
        if identity:
            self.verified.add(d)
            self.researchers.update(registry.researcher_urls(requests['crossref'], requests['openalex'], d))
            self.authors.extend(authors)
            if canonical and canonical not in self.titles:
                self.titles.append(canonical)
        self.registries[d] = dict(title=canonical, authors=authors, confirmed=identity,
                                  open=meta['openalex'].get('open', False))
        for name, value in meta.items():
            for u, kind, via in value.get('links', []):
                if via == 'publisher_pdf' and not self.registries[d]['open']:
                    continue
                if kind not in ('paper', 'landing') and not identity:
                    continue
                self.add(u, kind, via, d)
        self.add(urls['publisher'], 'landing', 'publisher', d)

    def fallback_publications(self):
        # An "open" flag is not a usable paper. Try additional open versions
        # only when the primary file and publisher HTML were insufficient.
        for d, entry in self.registries.items():
            if d in self.withdrawn:
                continue
            urls = registry.public_urls(d)
            record = registry.record(d, 's2', self.api(urls['s2'], 's2'))
            for u, k, v in record.get('links', ()):
                self.add(u, k, v, d)
            if d in self.verified and (query := registry.lookup_title(entry['title'])):
                data = self.api(query, 'title_search')
                for u, k, v in registry.preprints(entry['title'], data):
                    self.add(u, k, v, d)

    @staticmethod
    def roles(receipt, rows, via):
        return [dict(name=role['name'], role=role['role'], quote=role['quote'],
                     url=receipt.url, sha=receipt.sha, via=via,
                     page=role['page'] if via == 'pdf' else None)
                for role in rows if role.get('name') and role.get('role') and
                all(paper_text.safe(role[k]) for k in ('name', 'role', 'quote'))]

    def registry_asset(self, item, d):
        u = item.url if item.category == 'pmc' else manifest_link(item.url)
        if not u or d not in self.verified:
            return False
        meta = self.api(u, item.via)
        if item.category != 'pmc' and meta:
            receipt = self.sources[u]
            self.asset(receipt, item.category, item.via, state='landing', source=item.url)
        if item.category == 'pmc' and meta.get('is_retracted') is True and registry.doi(meta.get('doi')) == d:
            self.withdrawn.add(d)
            return True
        for f in manifest(u, meta, d):
            self.add(f.url, f.category, f.via, d, asset=f)
        return True

    def choose(self, candidate):
        if not candidate:
            return
        if not self.document:
            self.document = candidate
            return
        current = self.document.article
        if current['id'] == candidate.article['id'] or current['sha256'] == candidate.article['sha256']:
            return
        if current['coverage'] != 'full' and candidate.article['coverage'] == 'full':
            self.document = candidate
            return
        if (not self.work.base and current['coverage'] == candidate.article['coverage'] and
                current['family'] != candidate.article['family'] and
                not registry.title_eq(current['title'], candidate.article['title'])):
            self.ambiguous = True

    def read_asset(self, item, d):
        k, u, via = item.category, item.url, item.via
        if d in self.withdrawn:
            return
        if k == 'pmc' or k in ('supplement', 'code') and manifest_link(u):
            self.registry_asset(item, d)
            return
        if k in ('paper', 'landing'):
            if self.work.base and k == 'paper':
                return
            if self.document and self.document.article['coverage'] == 'full' and k == 'paper':
                return
            if existing := self.docs.known(self.work, u, self.registries.get(d, {}).get('title', ''), d):
                self.choose(existing)
                if k == 'paper':
                    return
        if item.size > ARCHIVE_LIMIT:
            self.attempts[u] = dict(url=u, via=via, state='oversize')
            return
        receipt = self.visit(u, via)
        if not receipt:
            return
        body = self.fetcher.body(receipt)
        if not item.valid(body):
            self.problem(receipt, 'digest_mismatch')
            return
        if k == 'xml':
            j = pages.jats(body, d) if d in self.verified else {}
            if not j or not registry.title_eq(j.get('title', ''), self.registries.get(d, {}).get('title', '')):
                self.problem(receipt, 'xml_unverified')
                return
            if j['body']:
                self.alternatives.append((receipt, d, j))
            self.credits.extend(self.roles(receipt, j['roles'], 'xml'))
            self.asset(receipt, 'structured', via, state='verified', full=bool(j['body']),
                       authorCount=len(j['authors']), roleCount=len(j['roles']))
            return
        if (receipt.kind == 'html' and k in ('landing', 'paper', 'supplement') and
                host_in(urlsplit(u).hostname, ('github.com', 'gitlab.com', 'gitee.com'))):
            k = 'code'
        if receipt.kind == 'html' and k in ('landing', 'paper'):
            self.inspect_html(receipt, d, primary=u == self.work.url, via=via)
            return
        if k == 'code':
            if receipt.kind == 'html':
                scan = pages.scan(body, receipt.final)
                if scan.state not in ('challenge', 'empty') and not re.search(
                        r'page not found|sign in to|repository not found', scan.title, re.I):
                    note = pages.repository_note(scan.text)
                    self.asset(receipt, 'reproduction' if note else k, via, state='landing', excerpt=note)
            return
        article = self.registries.get(d, {})
        if receipt.kind == 'pdf':
            try:
                source = read_pdf(self.fetcher, receipt)
            except Exception:
                self.problem(receipt, 'unreadable')
                return
            text = '\n'.join(p.text for p in source[0])[:120000]
            if pages._EDITORIAL.search(paper_text.clean(text[:380])):
                self.asset(receipt, 'editorial', via, state='lead')
                return
            if k in ('paper', 'landing', 'supplement') and not re.search(
                    r'abstract\b|摘\s*要', text[:1400], re.I):
                k = pages.standalone_document(text) or k
            if k in ('paper', 'landing'):
                if d in self.withdrawn:
                    return
                candidate, error = self.docs.check(
                    self.work, receipt.url if arxiv(receipt.url) else receipt.final, source,
                    d=d, canonical=article.get('title', ''), authors=article.get('authors', []),
                    verified_source=d in self.verified, translated=d in self.renamed, via=via)
                if candidate:
                    self.choose(candidate)
                else:
                    self.problem(receipt, error)
                    if via == 'source':
                        self.asset(receipt, 'other', via, state='lead')
                return
        elif receipt.kind == 'archive':
            bundle = package(body)
            if not bundle:
                self.problem(receipt, 'bad_archive')
                return
            text = bundle.get('text', '')
            if k in ('paper', 'landing', 'supplement') and text:
                k = pages.standalone_document(text) or k
        elif receipt.kind in ('text', 'data'):
            text = body[:80000].decode('utf-8', errors='replace')
        elif receipt.kind == 'html':
            obj = pages.scan(body, receipt.final, self.titles, (d,), charset=receipt.charset)
            if obj.state in ('challenge', 'empty'):
                self.problem(receipt, obj.state)
                return
            text = obj.text
        else:
            self.problem(receipt, 'unsupported')
            return
        if k in ('paper', 'landing'):
            k = pages.kind_for('', receipt.url) or 'other'
        if k not in ('roles', 'acceptance', 'supplement'):
            self.problem(receipt, 'unclassified')
            return
        details = {}
        if receipt.kind == 'archive':
            details.update(package=bundle['kind'], files=bundle['files'], dataFiles=bundle['dataFiles'])
            details.update({key: bundle[key] for key in ('entries', 'sheets', 'range') if key in bundle})
        matches = any(pages.mentions(t, text[:2800]) for t in self.titles)
        host = urlsplit(receipt.final).hostname
        official = via == 'source' or (via in ('row', 'publication', 'link') and (
            host in self.hosts or host_in(host, ('gov.cn', 'edu.cn', 'ac.cn', 'cas.cn', 'edu', 'ac.uk'))))
        document = receipt.kind == 'pdf' or (receipt.kind == 'archive' and bundle['kind'] == 'docx')
        if k == 'acceptance':
            conclusion = next((x for t in self.titles if (x := pages.acceptance(t, text))), '')
            if conclusion and document and official:
                details['conclusion'] = conclusion
        # A declaration can be an independent project sheet or part of a verified report.
        if matches and (k == 'supplement' and self.authors or k == 'roles' and official
                        or details.get('conclusion')):
            quotes = pages.roles_from_text(text, self.authors)
            if document and official and k in ('roles', 'acceptance'):
                quotes += pages.project_roles(text)
            if quotes:
                rows = list(_dedup(self.roles(receipt, quotes, 'declaration'), ('name', 'role')))
                if receipt.kind == 'pdf':
                    for role in rows:
                        hits = [p.number for p in source[0] if role['quote'] in paper_text.clean(p.text)]
                        role['page'] = hits[0] if len(hits) == 1 else None
                details['roleCount'] = len(rows)
                self.credits.extend(rows)
        linked = (d in self.verified and via in ('figshare', 'zenodo', 'pmc', 'crossref_relation', 'datacite')
                  or via in ('citation', 'publication') and d in self.verified or matches)
        verified = (bool(details.get('conclusion')) if k == 'acceptance' else bool(details.get('roleCount'))
                    if k == 'roles' else (linked and receipt.kind in ('pdf', 'archive', 'data', 'text')))
        if k == 'supplement' and verified:
            if receipt.kind == 'data':
                verified = len(text.splitlines()) > 1 and bool(re.search(r'[,\t;]', text[:800]))
            else:
                verified = pages.experimental_attachment(text, bundle if receipt.kind == 'archive' else None)
        if k == 'supplement' and verified:
            if receipt.kind == 'pdf':
                details['excerpts'] = pages.supplementary_extract(source[0], pdf=True)
            elif receipt.kind == 'archive' and bundle['kind'] == 'docx':
                details['excerpts'] = pages.supplementary_extract([paper_text.Page(1, text)], pdf=False)
                details['characters'] = len(text)
                if not text.strip() or pages._EDITORIAL.search(paper_text.clean(text[:380])):
                    verified = False
        self.asset(receipt, k, via, state='verified' if verified else 'lead', **details)

    def _publication_menu(self, receipt, via):
        """One extra same-site link level, and only links from a matching row count."""
        if receipt.kind != 'html' or receipt.url in self.sections:
            return
        self.sections.add(receipt.url)
        links, _ = pages.profile_links(self.fetcher.body(receipt), receipt.final, receipt.charset)
        for u in links:
            if u in self.attempts:
                continue
            if (child := self.visit(u, via)) and child.kind == 'html':
                self.inspect_html(child, self.primary, profile=True, via=via)

    def _sources(self):
        work = self.work
        if work.base in self.docs.base.docs:
            self.choose(self.docs.known(work, work.url))
        for url in _candidates(work):
            if self.document is None and (found := self.docs.known(work, url)):
                self.choose(found)
            host = urlsplit(url).hostname
            if host in ('doi.org', 'dx.doi.org'):
                continue
            if arxiv(url):
                self.add(url, 'paper', 'source', self.primary)
                continue
            kind = pages.kind_for('', url)
            if kind in ('paper', 'supplement', 'acceptance', 'roles') or url.lower().endswith(('.docx', '.xlsx')):
                self.add(url, kind or 'landing', 'source', self.primary)
                continue
            receipt = self.visit(url, 'source')
            if not receipt:
                continue
            if receipt.kind == 'html':
                self.inspect_html(receipt, self.primary, primary=url == work.url)
            else:
                self.add(url, 'landing', 'source', self.primary)
        ds = [self.primary, *(registry.doi(u) for u in _candidates(work))]
        for d in list(dict.fromkeys(d for d in ds if d))[:3]:
            self.check_registry(d)
        for u in work.team_pages:
            if self.work.base:
                continue
            known = u in self.attempts
            if (r := self.visit(u, 'profile')) and r.kind == 'html':
                if not known:
                    self.inspect_html(r, self.primary, profile=True, via='profile')
                if u != work.url or u in self.bodies and self.bodies[u].collective:
                    self._publication_menu(r, 'profile')
        if self.primary and self.primary not in ds:
            self.check_registry(self.primary)

    def _additional_sources(self):
        work = self.work
        # Try curated URLs only after all automatic sources. Extra project
        # records can still supplement a paper which is already complete.
        for entry in self.leads:
            if entry.get('kind') in ('citation', 'contribution_index', 'project_pdf'):
                continue  # Registry hints are never documents or attachments.
            if (entry.get('doi') in self.verified or entry.get('source') == work.url) and (
                    any(registry.title_eq(t, entry.get('title') or '') for t in self.titles)):
                # Local, reviewed imports contain public catalogue or repository
                # URLs only. Their content is still untrusted.
                url = clean_url(entry.get('url'))
                if self.document and self.document.article['coverage'] == 'full' and not entry.get('kind'):
                    continue
                if url:
                    self.hosts.add(urlsplit(url).hostname)
                    if entry.get('kind') in ('acceptance', 'roles', 'supplement'):
                        self.add(url, entry['kind'], 'row', entry.get('doi') or self.primary)
                    elif entry.get('kind') == 'institution':
                        if (r := self.visit(url, 'institution')) and r.kind == 'html':
                            self.inspect_html(r, self.primary, via='institution')
                    else:
                        self.add(url, 'paper', 'bibliography', entry.get('doi') or self.primary)

    def _structured(self):
        pending, self.alternatives = self.alternatives, []
        for receipt, d, xml in sorted(pending, key=lambda v: bool(v[2])):
            if d not in self.verified or d in self.withdrawn or self.ambiguous:
                continue
            if xml and self.document:
                continue
            if paper_store.edition(self.work.url) or self.work.grade not in ('A', 'B'):
                continue
            source = self.fetcher.body(receipt)
            title = self.registries.get(d, {}).get('title') or self.work.title
            book = (work_html.published_xml(source, xml, d) if xml else
                    work_html.published_html(source, receipt.charset, title, d))
            if not book:
                continue
            if not xml:
                self.credits.extend(self.roles(receipt, book['credits'], 'html'))
                self.asset(receipt, 'structured', 'publisher', state='verified', full=True,
                           roleCount=len(book['credits']))
            if not self.document:
                candidate, issue = work_html.article(self.work, receipt, book, self.docs.materials, self.docs.by_key)
                if candidate:
                    self.choose(candidate)
                elif issue:
                    self.problem(receipt, issue)

    def _profile(self):
        # A profile has no reviewed work title. Gather public leads without
        # creating a team assignment or copying references from other rows.
        seen = set(self.work.known_ids)
        local = {url for url, _, _ in self.work.profile_entries}

        def candidate(receipt, key, meta, context=''):
            title = meta.get('title')
            if (not title or not paper_text.safe(title) or not key or key in seen
                    or context and not pages.mentions(title, context)):
                return
            self.asset(receipt, 'candidate', 'profile', state='lead',
                       source=registry.public_urls(key)['publisher'], title=title[:420])
            seen.add(key)

        for url, title, key in self.work.profile_entries:
            if (url not in self.work.urls or key in seen or not registry.public_urls(key)
                    or not paper_text.safe(title)):
                continue
            self.attempts[url] = dict(url=url, via='profile', state='local')
            doc = self.docs.base.resolve({'doi:' + key}, title)
            match = doc and registry.title_eq(title, doc['title']) and doc['coverage'] == 'full'
            self.assets.append(dict(url=url, sha='', size=0, format='index', kind='candidate',
                                    source=registry.public_urls(key)['publisher'], title=title,
                                    publicationUrl=doc['url'] if match else '',
                                    via='local', state='lead', excerpt=(
                                        '原库有同题名、同编号的正文。团队归属和分工仍待核。' if match else
                                        '本地已有公开署名题录，待核实研究分工。')))
            seen.add(key)
        queue = [u for u in dict.fromkeys(self.work.urls) if u not in local]
        for url in queue:
            if m := re.fullmatch(r'https://openalex.org/(W[0-9]{4,14})', url):
                endpoint = 'https://api.openalex.org/works/' + m[1]
                data = self.api(endpoint, 'profile')
                if data.get('id') == url and not data.get('is_retracted'):
                    key = registry.doi(data.get('doi'))
                    if key:
                        candidate(self.sources[endpoint], key, registry.record(key, 'openalex', data))
                continue
            r = self.visit(url, 'profile')
            if not r or r.kind != 'html':
                continue
            body = self.fetcher.body(r)
            obj = pages.scan(body, r.final, charset=r.charset, primary=True)
            if obj.state in ('challenge', 'empty'):
                self.problem(r, obj.state)
                continue
            menu, linked = pages.profile_links(body, r.final, r.charset)
            if url in self.work.urls:
                queue.extend(v for v in menu if v not in queue)
            for match in registry.DOI.finditer(obj.text):
                key = registry.doi(match[0])
                linked.setdefault(key, obj.text[max(0, match.start()-540):match.end()+240])
            for key, context in [(k, c) for k, c in linked.items() if k not in seen][:6]:
                urls = registry.public_urls(key)
                if not urls or not context or key in seen or len(self.assets) >= len(local) + 12:
                    continue
                data = self.api(urls['openalex'], 'openalex')
                if not data.get('is_retracted'):
                    candidate(r, key, registry.record(key, 'openalex', data), context)

    def collect(self, related):
        if self.work.grade == 'profile':
            self._profile()
        else:
            self._sources()
            i = 0
            while i < len(self.candidates):
                item, d = list(self.candidates.values())[i]
                self.read_asset(item, d)
                i += 1
            self._structured()
            if not self.document and not self.ambiguous:
                self.fallback_publications()
                while i < len(self.candidates):
                    item, d = list(self.candidates.values())[i]
                    self.read_asset(item, d)
                    i += 1
            if not self.document and not self.ambiguous:
                for endpoint in sorted(self.researchers)[:2]:
                    for u in registry.public_profiles(self.api(endpoint, 'researcher')):
                        if u in self.attempts:
                            continue
                        if (r := self.visit(u, 'author')) and r.kind == 'html':
                            self.inspect_html(r, self.primary, profile=True, via='author')
                            self._publication_menu(r, 'author')
                while i < len(self.candidates):
                    item, d = list(self.candidates.values())[i]
                    self.read_asset(item, d)
                    i += 1
            self._structured()
            if not self.ambiguous and self.primary not in self.withdrawn:
                self._additional_sources()
                while i < len(self.candidates):
                    item, d = list(self.candidates.values())[i]
                    self.read_asset(item, d)
                    i += 1
                self._structured()
        withdrawn = self.primary in self.withdrawn or bool(self.verified.intersection(self.withdrawn))
        if self.ambiguous or withdrawn:
            self.document = None
            self.credits = []
            self.assets = [{**a, 'state': 'lead'} for a in self.assets]
        projects, notes = [], []
        if self.work.grade in ('A', 'B') and not (self.ambiguous or withdrawn):
            projects = work_projects.research(self, related)
            notes = work_projects.public_notes(self, projects)
        doc = self.document.article if self.document else {}
        if doc:
            self.credits.extend(dict(name=r['name'], role=r['role'], quote=r['quote'], url=doc['url'],
                                     page=r['page'], via='pdf', sha=doc['sha256']) for r in doc['credit']['roles'])
        row = {**self.work.public(), 'document': doc.get('id', ''), 'coverage': doc.get('coverage', ''),
               'origin': ('base' if self.work.base else 'alias' if not self.document.new else 'acquired')
               if self.document else '', 'method': self.document.basis if self.document else '',
               'bindings': self.document.links if self.document else [], 'articleUrl': doc.get('url', ''),
               'attempts': list(self.attempts.values()), 'identifiers': sorted(self.verified),
               'assets': list(_dedup(self.assets, ('sha', 'kind', 'source'))),
               'credits': list(_dedup(self.credits, ('name', 'role', 'quote'))),
               'citations': self.citations, 'withdrawn': withdrawn, 'ambiguous': self.ambiguous,
               'withdrawnIds': sorted(self.withdrawn & (self.verified | {self.primary}))}
        if projects:
            row['projectPapers'] = projects
        if notes:
            row['contributionIndex'] = notes
        return row, doc if self.document and self.document.new else {}
