"""Trace explicitly cited project publications without relabelling a project as one paper.

This channel never transfers team membership, titles or approval to the cited
article. Each public publication has its own DOI, document, and archive links.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from src import paper_text, work_artifacts, work_pages as pages, work_registry as registry
from src.work_documents import read_pdf
from src.work_fetch import clean_url, host_in

_LABEL = re.compile(r'^(?:(?:our|related|published|journal|conference|project|research|the)\s+)?'
                    r'(?:paper|article|publication|(?:相关|研究|项目|发表|学术)?论文)(?:\s*[#第]?\s*\d+)?'
                    r'(?:\s*(?:[（(\[].{1,75}[）)\]]|[：:].{1,96}))?$', re.I)
_FILE = re.compile(r'\.pdf$|^https://arxiv\.org/(?:pdf|abs)/', re.I)
_EXCLUDE = re.compile(r'(?i)poster|slides?|appendix|supplement|highlight|presentation|海报|课件|附件|附录|报告幻灯')
_HEAD = re.compile('^h[1-6]$')
_ARCHIVE = re.compile(r'(?i)\b10\.5281/zenodo\.(\d{4,12})\b')
_HINT = re.compile(r'(?i)\b(?:archived?|arte?ifacts?|artifacts?|replication|reproducibility|code|data(?:set)?)\b|数据|归档|复现')
_OFFICIAL = ('edu', 'edu.cn', 'edu.hk', 'ac.cn', 'cas.cn', 'gov.cn', 'ac.uk')
_IDENT = re.compile(r'[A-Za-z][A-Za-z0-9_-]{3,42}')


@dataclass(frozen=True)
class Reference:
    source: str
    landing: str
    doi: str
    marker: str
    catalogue: str = ''
    title: str = ''
    pdf: str = ''
    review: str = ''


def _canonical_link(url):
    url = clean_url(url)
    if not url:
        return ''
    # A journal document often has both a plain and an abstract route.
    if match := re.fullmatch(r'https://ieeexplore\.ieee\.org/(?:abstract/)?document/(\d{4,12})/?', url):
        return 'ieee:' + match[1]
    if key := registry.doi(url):
        return 'doi:' + key
    return url.rstrip('/')


def _public_html(body, encoding):
    page = BeautifulSoup(pages._html(body, encoding), 'html.parser')
    for tag in page.select('script,style,form,nav,footer,aside,svg,[hidden],.references,.bibliography,'
                           '[role="doc-bibliography"],#references,.related-articles, .ref-list'):
        tag.decompose()
    return page.select_one('article, #readme') or page.select_one('main') or page.body or page


def _marker(title, heading):
    if pages.mentions(title, heading):
        return title
    # Short generic vocabulary (RTL, test, processor etc.) cannot identify a project.
    for name in _IDENT.findall(title):
        if (re.search(r'[a-z][A-Z]|\d.+[A-Za-z]|[A-Za-z].+\d', name)
                or name.isupper() and len(name) >= 5):
            if re.search(r'(?<![A-Za-z0-9])' + re.escape(name) + r'(?![A-Za-z0-9])', heading, re.I):
                return name
    return ''


def listed(body, source, encoding, title):
    """Only links labelled as papers in the project body, never navigation or a bibliography."""
    main = _public_html(body, encoding)
    heading = main.select_one('h1, h2')
    marker = _marker(title, heading.get_text(' ', strip=True) if heading else '')
    if not marker:
        return []
    found = {}
    for a in main.find_all('a', href=True, limit=160):
        if not _LABEL.fullmatch(a.get_text(' ', strip=True)):
            continue
        before = a.find_previous(_HEAD)
        if before and re.search(r'(?i)references|background|related work|参考文献|相关工作', before.get_text()):
            continue
        dest = clean_url(urljoin(source, a['href']))
        if not dest or dest == source or not host_in(urlsplit(dest).hostname):
            continue
        signature = _canonical_link(dest)
        found[signature] = Reference(source, dest, registry.doi(dest), marker)
    return list(found.values())[:4]


def _sections(main):
    for heading in main.find_all(_HEAD, limit=65):
        title = heading.get_text(' ', strip=True)
        links = []
        for node in heading.find_next_siblings(limit=7):
            if _HEAD.fullmatch(node.name) or node.find(_HEAD):
                break
            links.extend(node.find_all('a', href=True, limit=20))
        if links:
            yield title, links
    for block in main.select('li,tr')[:100]:
        title = block.select_one('h1,h2,h3,h4,h5,strong,b,cite,.title')
        if title and not block.find(['li','tr']):
            yield title.get_text(' ', strip=True), block.find_all('a', href=True, limit=24)


def catalogue(body, source, encoding, refs):
    """Join on a publication URL within the same bibliographic record. Never take the next PDF."""
    matches = {}
    main = _public_html(body, encoding)
    for title, anchors in _sections(main):
        if not 12 <= len(title) <= 500 or not paper_text.safe(title):
            continue
        links = [(clean_url(urljoin(source, a['href'])), a.get_text(' ', strip=True)) for a in anchors]
        signatures = {_canonical_link(dest) for dest, _ in links if dest}
        selected = [r for r in refs if _canonical_link(r.landing) in signatures and
                    urlsplit(r.source).hostname == urlsplit(source).hostname]
        if len(selected) != 1:
            continue
        pdfs = {u for u, label in links if u and _FILE.search(u) and not _EXCLUDE.search(label + ' ' + u)}
        ids = list(dict.fromkeys(key for u, _ in links if (key := registry.doi(u))))
        ref = selected[0]
        # A revised/reprinted edition may be mentioned later in a note. The original
        # link must also agree with the external registry's primary URL or DOI.
        if not ids or len(pdfs) != 1 or ref.doi and ref.doi not in ids:
            continue
        proposal = replace(ref, catalogue=source, doi=ref.doi or ids[0], title=title, pdf=next(iter(pdfs)))
        matches.setdefault(_canonical_link(ref.landing), set()).add(proposal)
    return [next(iter(values)) for values in matches.values() if len(values) == 1]


def _registered(run, key):
    urls = registry.public_urls(key)
    if not urls:
        return None
    x = run.api(urls['crossref'], 'project_registry')
    a = run.api(urls['openalex'], 'project_registry')
    if a.get('is_retracted') or a.get('is_paratext'):
        return None
    message = x.get('message') or {}
    if not isinstance(message, dict) or str(message.get('subtype', '')).lower() == 'retraction':
        return None
    left, right = registry.record(key, 'crossref', x), registry.record(key, 'openalex', a)
    if not left or not right or not registry.title_eq(left['title'], right['title']):
        return None
    if not paper_text.safe(left['title']) or not left['authors']:
        return None
    return left, message


def _publisher_url(url, message):
    ref = ((message.get('resource') or {}).get('primary') or {}).get('URL') or ''
    if _canonical_link(url) and _canonical_link(url) == _canonical_link(ref):
        return True
    # Crossref can provide a PII resolver URL and the publisher a preview route.
    if m := re.fullmatch(r'https://www\.sciencedirect\.com/science/article/(?:abs/)?pii/([A-Za-z0-9]{12,32})', url):
        return bool(re.fullmatch(r'https?://linkinghub\.elsevier\.com/retrieve/pii/' + m[1] + '/?', ref))
    return False


def _archive(run, doc, source):
    """Follow the experiment DOI printed beside an archive label in this article."""
    records = {}
    for p in source[0]:
        for m in _ARCHIVE.finditer(p.text):
            if _HINT.search(p.text[max(0, m.start()-112):m.start()]):
                records.setdefault(m[1], p.number)
    result = []
    for ident, page in list(records.items())[:2]:
        dest = 'https://zenodo.org/records/' + ident
        url = work_artifacts.manifest_link(dest)
        data = run.api(url, 'project_archive')
        meta = data.get('metadata') or {}
        key = '10.5281/zenodo.' + ident
        if (str(data.get('id')) != ident or registry.doi(data.get('doi')) != key or
                not isinstance(meta, dict) or meta.get('access_right') != 'open' or
                not registry.title_eq(doc['title'], meta.get('title') or '')):
            continue
        record = dict(doi=key, url=dest, page=page, files=[])
        for item in work_artifacts.manifest(url, data, key, include_bundles=True):
            entry = dict(name=item.name, size=item.size, url=item.url, state='listed')
            if item.category == 'bundle' and run.fetcher.allow_archive(item):
                if (r := run.visit(item.url, 'experiment_bundle')) and r.kind == 'bundle' and r.size == item.size:
                    entry.update(state='checked', sha=r.sha)
            record['files'].append(entry)
        result.append(record)
    return result


def _references(run):
    link_sets = {}
    for url in run.work.urls:
        r = run.sources.get(url)
        if not r or r.kind != 'html' or run.attempts[url].get('publication') or run.attempts[url].get('issue'):
            continue
        body = run.fetcher.body(r)
        refs = listed(body, r.final, r.charset, run.work.title)
        if not refs:
            continue
        crosslinks = []
        menu, _ = pages.profile_links(body, r.final, r.charset)
        for link in menu:
            entry = run.visit(link, 'project_catalogue')
            if (entry and entry.kind == 'html' and
                    urlsplit(entry.final).hostname == urlsplit(r.final).hostname):
                crosslinks.extend(catalogue(run.fetcher.body(entry), entry.final, entry.charset, refs))
        matched = {_canonical_link(ref.landing) for ref in crosslinks}
        for ref in [*crosslinks, *(x for x in refs if x.doi and _canonical_link(x.landing) not in matched)]:
            link_sets.setdefault(_canonical_link(ref.landing), set()).add(ref)
    for matches in link_sets.values():
        if len(matches) == 1:
            yield next(iter(matches))
    # Public news can cite several studies. A specific reviewed title, a visible
    # publisher URL on the official page and two registries are all required.
    for clue in run.leads:
        if not (clue.get('kind') == 'institution' and clue.get('source') == run.work.url
                and registry.title_eq(clue.get('title', ''), run.work.title)):
            continue
        url, title = clean_url(clue.get('url')), clue.get('citedTitle') or ''
        d, published = registry.doi(clue.get('doi')), clean_url(clue.get('publisher'))
        date = str(clue.get('reviewedOn', ''))
        receipt = run.sources.get(url)
        if not (d and title and published and re.fullmatch(r'\d{4}-\d{2}-\d{2}', date)
                and receipt and receipt.kind == 'html' and host_in(urlsplit(receipt.final).hostname, _OFFICIAL)):
            continue
        article = _public_html(run.fetcher.body(receipt), receipt.charset)
        txt = article.get_text(' ', strip=True)
        links = {clean_url(urljoin(receipt.final, a['href'])) for a in article.select('a[href]')}
        links.update(clean_url(m[0].rstrip('.,;)')) for m in pages._URL.finditer(txt))
        if pages.mentions(title, txt) and published in links:
            yield Reference(url, published, d, '', title=title, review=date)


def _documents(run, ref, info):
    # Prefer the exact PDF explicitly stated on the publisher's article page.
    if ref.doi and registry.doi(ref.landing) == ref.doi:
        r = run.visit(ref.landing, 'project_publication')
        if r and r.kind == 'html':
            scan = pages.scan(run.fetcher.body(r), r.final, [info['title']], [ref.doi], charset=r.charset)
            if (scan.state == 'publication' and scan.anchored and ref.doi in scan.ids
                    and registry.title_eq(info['title'], scan.article)):
                for url, kind, via in scan.links:
                    if kind == 'paper' and via == 'citation':
                        yield url
        elif r and r.kind == 'pdf':
            yield r.url
    if ref.pdf:
        # A catalogue may use a separate publication host. New hosts must be
        # explicitly listed by the operator or already allowed as public sources.
        key = urlsplit(ref.pdf).hostname
        if not host_in(key) and key not in run.hosts:
            approved = any(clean_url(item.get('url')) == ref.pdf and item.get('doi') == ref.doi
                           and registry.title_eq(info['title'], item.get('title') or '')
                           and item.get('kind') == 'project_pdf' for item in run.leads)
            if approved:
                run.hosts.add(key)
        yield ref.pdf


def _publication(run, ref, related):
    pair = _registered(run, ref.doi)
    if not pair:
        return None
    info, message = pair
    if (ref.title and not registry.title_eq(info['title'], ref.title) or
            registry.doi(ref.landing) != ref.doi and not _publisher_url(ref.landing, message)):
        return None
    item = dict(title=info['title'], doi=ref.doi, source=ref.source, landing=ref.landing,
                catalogue=ref.catalogue, marker=ref.marker, reviewedOn=ref.review,
                document='', articleUrl='', total=0, archives=[])
    if ref.review:
        return item
    # Never assign the project title, project URL or team to this DOI.
    pid = registry.public_urls(ref.doi)['publisher']
    work = replace(run.work, title=info['title'], url=pid, urls=(pid,), base='', team_pages=())
    seen = set()
    for url in _documents(run, ref, info):
        if url in seen:
            continue
        seen.add(url)
        r = run.visit(url, 'project_pdf')
        if not r or r.kind != 'pdf':
            continue
        try:
            source = read_pdf(run.fetcher, r)
            found, issue = run.docs.check(work, r.final, source, d=ref.doi, canonical=info['title'],
                                          authors=info['authors'], verified_source=True, via='project_pdf')
        except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError):
            run.problem(r, 'unreadable')
            continue
        if not found or found.article.get('coverage') != 'full':
            run.problem(r, issue or 'incomplete')
            continue
        # The identifying term must recur in the body, not just in a citation.
        marker = paper_text.title_key(ref.marker)
        positions = []
        for p in source[0]:
            body = re.split(r'(?im)^\s*(?:references|bibliography|参考文献)\s*$', p.text, maxsplit=1)
            if marker and marker in paper_text.title_key(body[0]):
                positions.append(p.number)
            if len(body) > 1:
                break
        if not positions:
            run.problem(r, 'project_unverified')
            continue
        doc = found.article
        item.update(document=doc['id'], articleUrl=doc['url'], total=doc['total'],
                    pages=positions[:30], archives=_archive(run, doc, source))
        if found.new:
            related[doc['id']] = doc
        break
    return item


def research(run, related):
    """Independent secondary records. Incomplete evidence cannot affect attribution or directness."""
    out = {}
    if not (run.work.grade in ('A', 'B') and not run.primary and not run.verified and not run.document):
        return []
    for ref in _references(run):
        if ref.doi not in out and len(out) < 3 and (record := _publication(run, ref, related)):
            out[ref.doi] = record
    return list(out.values())


_CREDIT = {
    'conceptualization': '研究构思', 'methodology': '方法设计', 'software': '软件开发',
    'validation': '验证', 'formal analysis': '分析', 'investigation': '研究实施',
    'resources': '资源提供', 'data curation': '数据整理', 'writing': '初稿撰写',
    'editing': '审阅与修改', 'visualization': '可视化', 'supervision': '研究指导',
    'administration': '项目管理', 'funding': '经费获取',
}


def public_notes(run, papers):
    """Keep indexed preview transcriptions outside verified credits and ranking.

    DOI, author list and publisher link must agree. An imported role is a
    navigational cue. It is never passed to match_work or named_roles.
    """
    ids = run.verified | {p['doi'] for p in papers}
    entries = []
    seen = set()
    for note in run.leads:
        d = note.get('doi')
        if (note.get('kind') != 'contribution_index' or not isinstance(d, str) or d not in ids
                or d in seen or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(note.get('reviewedOn', '')))):
            continue
        url = clean_url(note.get('url'))
        data = note.get('roles')
        if not url or not isinstance(data, dict) or not 1 <= len(data) <= 80:
            continue
        pair = _registered(run, d)
        if not pair:
            continue
        info, message = pair
        if not registry.title_eq(info['title'], note.get('title', '')) or not _publisher_url(url, message):
            continue
        people = []
        for name, roles in data.items():
            if (not isinstance(name, str) or info['authors'].count(name) != 1 or not paper_text.safe(name)
                    or not isinstance(roles, list) or not 1 <= len(roles) <= len(_CREDIT)
                    or any(not isinstance(v, str) or v not in _CREDIT for v in roles)):
                break
            people.append(dict(name=name, roles=list(dict.fromkeys(_CREDIT[k] for k in roles))))
        else:
            entries.append(dict(doi=d, title=info['title'], url=url, reviewedOn=note['reviewedOn'],
                                people=people, project=bool(d not in run.verified)))
            seen.add(d)
    return entries
