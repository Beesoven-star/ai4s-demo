"""Section-preserving alternatives to a PDF on a publisher or JATS deposit."""
from __future__ import annotations

from xml.etree import ElementTree as ET
import re
from bs4 import BeautifulSoup

from scripts.ic_paper_index import process
from src import paper_text
from src.work_documents import Verified, bindings
from src.work_pages import roles_from_text, _html
from src.work_registry import doi, title_eq

_ANCHOR = re.compile(r'[A-Za-z_][\w.:-]{0,190}$')
_BACK = re.compile(r'^(?:[0-9. ]+)?(?:references|bibliography|funding|acknowledg|data availability|'
                   r'competing interests|conflict|abstract|availability of data|keywords|appendix|'
                   r'compliance with ethics|ethics statement|change history|rights (?:and|&) permissions|'
                   r'参考文献|致谢|基金|数据可用性|摘要|关键词)', re.I)
_CREDIT = re.compile(r'(?:author[s’\x27]*\s+contributions?|authorship contribution statement|'
                     r'credit statement|作者贡献|作者分工)', re.I)
_PRIMARY = re.compile(r'\b(?:introduction|background)\b|引言|绪论', re.I)
_RESEARCH = re.compile(r'\b(?:methods?|materials|evaluation|experimental|experiments?|results?|'
                       r'methodology|measurements?)\b|方法|实验|结果|测试|评估', re.I)
_END = re.compile(r'\b(?:discussion|conclusions?|summary|limitations)\b|讨论|结论|结束语|总结', re.I)
_PAYWALL = re.compile(r'rent this article|subscribe to (?:read|access)|purchase (?:the |this )?article|'
                      r'get access to the full|sign in to view|access through your institution|'
                      r'购买全文|登录后查看|仅限订阅', re.I)


def _book(name, d, chunks, roles, fmt):
    headings = ' '.join(t for t, _, _ in chunks)
    if (len(chunks) < 3 or len(chunks) > 80 or not _PRIMARY.search(headings)
            or not _RESEARCH.search(headings) or not _END.search(headings)
            or sum(len(s) for _, _, s in chunks) < 4300 or not name or not d):
        return {}
    locations, parts = {}, []
    for i, (heading, anchor, text) in enumerate(chunks, 1):
        if not paper_text.safe(heading) or not text or len(text) > paper_text.MAX_CHARS - 1000:
            return {}
        if _PAYWALL.search(text):
            return {}
        locations[str(i)] = {'heading': heading[:120], 'anchor': anchor if _ANCHOR.fullmatch(anchor) else ''}
        parts.append(paper_text.Page(i, (name + '\n' if i == 1 else '') + heading + '\n' + text))
    return dict(title=name, doi=d, parts=parts, locations=locations, credits=roles, format=fmt)


def published_html(body, charset, name, d):
    """Require publisher metadata and a complete experimental article structure."""
    page = BeautifulSoup(_html(body, charset), 'html.parser')
    metas = {s.get('name', '').lower(): s['content'] for s in page.select('meta[name][content]')}
    title = metas.get('citation_title', '')
    if not title_eq(title, name) or not d or doi(metas.get('citation_doi')) != d:
        return {}
    authors = [s.get('content', '') for s in page.select('meta[name="author"],meta[name="citation_author"]')]
    result = page.select_one('#article-contents, .article-body, #article-body, .fulltext, #article_text_4_crawl, '
                             '[itemprop="articleBody"], .c-article-body') or page.find('article')
    if not result:
        return {}
    for item in result.select('script,style,nav,input,aside,figure,form,table,[hidden],[aria-hidden="true"],'
                              '[role="doc-bibliography"],.references,.bibliography'):
        item.decompose()
    chunks = []
    roles = []
    for heading in result.find_all('h2', limit=100):
        label = heading.get_text(' ', strip=True)
        if _BACK.search(label):
            continue
        section = heading.find_parent('section')
        if not section or section not in result.descendants or len(section.find_all('h2', limit=2)) != 1:
            section = heading.parent
        if len(section.find_all('h2', limit=2)) > 1:
            continue
        block = '\n'.join(p.get_text(' ', strip=True) for p in section.select('p,.html-p,h3,h4')
                          if not p.find_parent(['p', 'table']) and not (p.name == 'p' and p.find_parent(class_='html-p')))
        if _CREDIT.search(label):
            roles.extend(roles_from_text(label + '\n' + block, authors))
            continue
        if block and len(block) > 80:
            chunks.append((label, heading.get('id') or section.get('id') or section.parent.get('id') or '', block))
    if not chunks:
        # Some journals use a flat list of sibling headings and paragraphs.
        # Split within the article container only. Skip all back matter.
        current = None
        content = []
        for node in result.find_all(recursive=False):
            top = node if node.name == 'h2' else node.select_one('h3.level_1, h2')
            if top:
                name = top.get_text(' ', strip=True)
                if not name or _BACK.search(name):
                    current = None
                    continue
                current = (name, top.get('id') or node.get('id') or '', [])
                content.append(current)
            elif current and (node.name in ('p', 'h3', 'h4') or node.select_one('h3.level_2,h4.level_2')):
                current[2].append(node.get_text(' ', strip=True))
        for name, anchor, paras in content:
            text = '\n'.join(paras)
            if _CREDIT.search(name):
                roles.extend(roles_from_text(name + '\n' + text, authors))
            elif len(text) > 80:
                chunks.append((name, anchor, text))
    return _book(title, d, chunks, roles, 'html')


def published_xml(body, jats, d):
    """Input must already have passed the JATS identity and entity checks."""
    if not jats.get('body') or not d or re.search(rb'<!ENTITY|<!DOCTYPE[^>]*\[', body, re.I):
        return {}
    root = ET.fromstring(body)
    chunks = []
    for section in root.findall('body/sec'):
        node = section.find('title')
        if node is None:
            continue
        label = paper_text.clean(''.join(node.itertext()))
        if _BACK.search(label) or _CREDIT.search(label):
            continue
        info = '\n'.join(paper_text.clean(''.join(p.itertext())) for p in section.findall('.//p'))
        if len(info) > 80:
            chunks.append((label, section.get('id', ''), info))
    return _book(jats.get('title'), d, chunks, jats.get('roles', []), 'xml')


def article(work, receipt, book, materials, by_key):
    """Use the same extraction as PDF after verifying the original article's title and DOI."""
    url = receipt.final
    key = 'doi:' + book['doi']
    link = {'url': url, 'bindings': [dict(title=book['title'], keys=[key], item='')], 'preferred': True}
    source = book['parts'], len(book['parts']), book['format'], receipt.sha
    result, reason = process(link, source, {})
    if not result:
        return None, reason
    doc, facts = result
    if not facts or doc['coverage'] != 'full':
        return None, 'no_body'
    # No invented page number, header-derived byline or affiliation from body text.
    doc.update(locations=book['locations'], facts=facts, identity='doi',
               credit={'affiliations': [], 'people': [], 'roles': []})
    extra = bindings(work, doc, book['title'], [key], materials, by_key)
    return Verified(doc, extra, 'structured', True), ''
