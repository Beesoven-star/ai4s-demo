"""Conservative discovery on publication, project, dataset and team pages.

Links and metadata are leads. Only a separately checked object can supply an
experiment, a credit or an acceptance report. No script, form or archive execution.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

from src import paper_text, paper_credit
from src.work_fetch import clean_url
from src.work_registry import DOI, compact_title, doi, title_eq

_BLOCK = re.compile(r'安全验证|访问验证|访问频率较高|验证码|人机验证|checking (?:your|if the) browser|'
                    r'just a moment|challenge validation|access denied|verify you are human|enable cookies|captcha|'
                    r'robot check|blocked request|request unsuccessful|are you a robot', re.I)
_ACCEPT = re.compile(r'验收(?:报告|证书|意见|材料|结论|文件|证明|单)|结题(?:报告|材料|证书|证明)|'
                     r'(?:project |final )?acceptance (?:report|certificate|record|document)|'
                     r'final (?:technical|project) report|completion (?:report|certificate)', re.I)
_SUPP = re.compile(r'supp(?:lement(?:ary|al)?|l)\b|supporting (?:information|data|material)|'
                   r'(?:source|experiment(?:al)?|raw|research|benchmark) (?:data|files?|results?)|'
                   r'\b(?:dataset|data set|artifact|artefact|reproducibility|appendix)\b|'
                   r'补充(?:材料|数据|文件|信息|实验)|支持信息|数据附件|原始数据|实验(?:记录|日志|数据|附件)|'
                   r'测试(?:日志|记录|数据)|复现实验|附件\s*\d*|数据集|附录|(?:\.(?:csv|tsv|xlsx?|zip|tar\.gz)$)', re.I)
_ROLES = re.compile(r'作者(?:贡献|分工)|人员分工|任务分工|职责(?:分配|清单)|项目(?:成员)?分工|项目人员职责|课题分工|'
                    r'project (?:contributions|responsibilities|team roles)|roles and responsibilities|'
                    r'authors?[’\x27s]* contributions?|credit (?:author|statement)|division of (?:labor|work)', re.I)
_CODE = re.compile(r'(?:github\.com|gitlab\.com|gitee\.com)/[^/ ]+/[^/ ]+|\b(?:source code|code repository|'
                   r'software repository|project repository)\b|开源代码|项目仓库|代码库|源代码', re.I)
_PAPER = re.compile(r'\.pdf(?:[?#]|$)|/pdf(?:/|$)|arxiv\.org/(?:pdf|abs)/|(?:全文|论文)(?:下载|原文|地址|链接)|'
                    r'\b(?:preprint|paper|download pdf|full[ -]text|pdf)\b', re.I)
_URL = re.compile(r'https?://[a-zA-Z\d.-]+/[a-zA-Z\d._()+%~:/?-]+')
_ACCEPTED = re.compile(r'验收(?:结论|结果|意见)?[：:\s为]*(?:合格|通过|优秀)|(?:同意|正式|顺利|已)?通过.{0,14}验收|'
                       r'(?:准予|同意)结题|(?:project|results?|deliverables?) (?:were |was |have been )?'
                       r'(?:formally )?(?:accepted|approved)|(?:accepted|approved) by the (?:review|acceptance)', re.I)
_UNPROVEN = re.compile(r'未(?:予|能|获)?通过|不(?:予|能|同意)?验收|不合格|不通过|拟(?:于|通过|验收)|'
                        r'待验收|申请(?:书|表|验收)|验收通知|模板|样例|草案|拟同意|待签|预验收|填写说明|招标|立项公示|'
                        r'验收公示|验收新闻|验收报道|验收公告|拟予|有条件通过|尚未|未予|未获|未完成|验收工作会议|'
                        r'新闻稿|新闻中心|记者报道|验收会在|验收工作会|新闻动态|会议纪要|结题公示|'
                        r'\b(?:template|unapproved|pending|planned|application|proposal|draft|not|failed|conditional(?:ly)?|news|notice)\b', re.I)
_MULTI = re.compile(r'成果(?:一|二|三|四|[1-9])|第[一二三四五六七八九十]项成果|(?:多项|[两三四五六七八九十\d]+项)(?:研究|科研|芯片|设计)?成果|'
                    r'多[篇项]|[二三四五六七八九十2-9][篇项]|[+＋][2-9]|系列研究|(?:selected |recent )?publications?|论文列表|成果列表', re.I)


@dataclass
class Scan:
    state: str = 'page'
    title: str = ''
    article: str = ''
    ids: list = field(default_factory=list)
    links: list = field(default_factory=list)
    text: str = ''
    anchored: bool = False
    collective: bool = False


def kind_for(label, url):
    words = label[:300] + ' ' + url
    for k, regex in [('acceptance', _ACCEPT), ('roles', _ROLES), ('supplement', _SUPP),
                     ('code', _CODE), ('paper', _PAPER)]:
        if regex.search(words):
            return k
    if doi(url) and urlsplit(url).hostname in ('doi.org', 'dx.doi.org'):
        return 'landing'
    return ''


def mentions(title, text):
    key = paper_text.title_key(title)
    return len(key) >= 8 and key in paper_text.title_key(text)


def _html(body, charset):
    for codec in [charset, 'utf-8-sig', 'gb18030']:
        if codec and codec.lower() in ('gb18030', 'gbk', 'gb2312', 'utf-8', 'utf8', 'utf-8-sig', 'big5'):
            try:
                return body.decode(codec)
            except UnicodeError:
                continue
    return body.decode('utf-8', errors='replace')


def scan(body, url, titles=(), identifiers=(), *, charset='', primary=False):
    page = BeautifulSoup(_html(body, charset), 'html.parser')
    title = page.title.get_text(' ', strip=True) if page.title else ''
    for node in page.select('script, style, nav, input, button, select, textarea, footer, noscript, svg, template, '
                            '[hidden], [aria-hidden="true"], .references, .ref-list, .bibliography, '
                            '[role="doc-bibliography"], #references, .article-references, .related-articles, .mag_rich_ref_table, [class*="cankaowenxian"]'):
        node.decompose()
    head = page.get_text(' ', strip=True)[:320]
    if _BLOCK.search(title[:180]) or (len(page.get_text(strip=True)) < 2000 and _BLOCK.search(head)):
        return Scan('challenge')
    result = Scan(title=title[:320] if paper_text.safe(title) else '')
    metas = {}
    for tag in page.select('meta[content]'):
        name = (tag.get('name') or tag.get('property') or '').lower()
        if name.startswith(('citation_', 'dc.', 'dc:')):
            metas.setdefault(name, tag.get('content', '').strip())
    stated = doi(metas.get('citation_doi') or metas.get('dc.identifier'))
    article = compact_title(metas.get('citation_title') or metas.get('dc.title'))
    result.article = article if article and paper_text.safe(article) else ''
    if stated and identifiers and stated not in identifiers:
        return Scan('doi_conflict', title=result.title)
    main = (page.select_one('.v_news_content, .wp_articlecontent, .TRS_Editor, .article-content, #readme')
            or page.select_one('article') or page.select_one('main, [role="main"]') or page.body or page)
    text = main.get_text(' ', strip=True)
    text = re.split(r'(?i)(?:\bReferences\s+\[?1[.\s\]]|参考文献\s*\[?\s*1\s*[\].、])', text, maxsplit=1)[0]
    result.text = text[:90000]
    result.collective = bool(_MULTI.search(title[:180]) or len(main.select('li')) > 14 and not article and
                             ('publication' in url or len(main.select('li a[href*="doi.org/"]')) > 3))
    match = any(title_eq(t, article) or mentions(t, title[:240]) for t in titles)
    result.anchored = bool(match or (stated and stated in identifiers))
    if stated:
        result.ids.append(stated)
    if article or stated:
        result.state = 'publication'
    if not article and not stated and primary and not result.collective:
        found = list(dict.fromkeys(doi(m[0]) for m in DOI.finditer(result.text)))
        if len(found) == 1 and found[0]:
            result.ids.extend(found)
    seen = set()
    def add(dest, kind, origin):
        if not isinstance(dest, str) or not dest or dest.startswith(('#', 'mailto:', 'javascript:')):
            return
        clean = clean_url(urljoin(url, dest.strip()))
        if not clean or clean == url or clean in seen or not kind:
            return
        if len(result.links) < 24:
            result.links.append((clean, kind, origin))
            seen.add(clean)

    if not article or not titles or result.anchored:
        for key, kind in [('citation_pdf_url', 'paper'), ('citation_fulltext_html_url', 'landing'),
                          ('citation_supplementary_material_url', 'supplement')]:
            add(metas.get(key), kind, 'citation')
    if not result.text and not article:
        result.state = 'empty'
    # For author CVs / multi-item news, inspect only a single matching row.
    for anchor in main.find_all('a', href=True, limit=500):
        dest = anchor['href']
        label = anchor.get_text(' ', strip=True) + ' ' + str(anchor.get('title') or '')
        kind = kind_for(label, dest)
        if not kind:
            continue
        if anchor.find_parent(id=re.compile(r'^(?:bib|ref|cit)[-_]?[0-9]|references', re.I)):
            continue
        near = anchor.find_parent(['li', 'tr', 'p', 'article', 'section', 'div']) or anchor
        row = near.get_text(' ', strip=True)[:1400]
        local = any(mentions(t, row) for t in titles)
        if (result.collective or (not primary and not result.anchored)) and not local:
            continue
        if kind == 'landing' and identifiers and doi(dest) not in identifiers:
            continue
        if kind == 'paper' and re.search(r'\b(?:slides?|presentation|poster|programme?|agenda)\b|海报|议程|简历', label, re.I):
            continue
        add(dest, kind, 'row' if local else 'publication' if result.anchored else 'link')
    if (primary or result.anchored) and not result.collective:
        for match_url in _URL.finditer(result.text):
            dest = match_url[0].rstrip('.,;)')
            kind = kind_for('', dest)
            if kind == 'code' and re.search(r'(?:\.(?:\(|in$)|/issues/|/pull/)', dest):
                continue
            if kind in ('paper', 'code') or (kind == 'landing' and doi(dest) in result.ids):
                add(dest, kind, 'text')
    return result


def acceptance(title, text):
    """An acceptance notice is a lead, not a completed acceptance report."""
    head = paper_text.clean(text[:2400])
    if (not _ACCEPT.search(head[:300]) or not mentions(title, head) or _UNPROVEN.search(head)
            or re.search(r'未(?:能|予|获)?通过|不合格|不通过|未验收|未能验收|验收未通过|'
                         r'\b(?:rejected|failed acceptance|not accepted)\b', text[:15000], re.I)):
        return ''
    for sentence in re.split(r'(?<=[。.!?！？])\s*', paper_text.clean(text[:15000])):
        if (6 <= len(sentence) <= 400 and _ACCEPTED.search(sentence) and not _UNPROVEN.search(sentence)
                and paper_text.safe(sentence)):
            return sentence
    return ''


def roles_from_text(text, authors):
    """Authorship alone, an ambiguous initial, and future plans confer no role."""
    names = list(dict.fromkeys(n for n in authors if isinstance(n, str) and paper_text.safe(n)))[:80]
    if not names or not _ROLES.search(text):
        return []
    pages = [paper_text.Page(1, text[:45000])]
    return [r for r in paper_credit.contributions(pages, [{'name': n} for n in names])
            if paper_credit.affirmative(r['quote']) and r['quote'] in paper_text.clean(text)]


def jats(body, expected):
    """Read publisher-structured credits and supplementary filenames, never references."""
    if (len(body) > 4_800_000 or re.search(rb'<!ENTITY|<!DOCTYPE[^>]*\[', body, re.I)
            or not body.lstrip().startswith(b'<')):
        return {}
    try:
        root = ET.fromstring(body)
    except (ET.ParseError, ValueError, LookupError):
        return {}
    if root.tag != 'article':
        return {}
    front = root.find('front/article-meta')
    if front is None or not expected:
        return {}
    def text(n):
        return paper_text.clean(''.join(n.itertext())) if n is not None else ''
    def key(kind):
        return text(front.find(f"article-id[@pub-id-type='{kind}']"))
    if doi(key('doi')) != expected:
        return {}
    title = text(front.find('title-group/article-title'))
    names, roles = [], []
    for node in front.findall('contrib-group/contrib'):
        if node.get('contrib-type') != 'author':
            continue
        name = (text(node.find('name/given-names')) + ' ' + text(node.find('name/surname'))).strip()
        if not name or len(name) > 100 or not paper_text.safe(name):
            continue
        names.append(name)
        for role in node.findall('role'):
            task = text(role)
            if (3 <= len(task) <= 220 and paper_text.safe(task) and paper_credit.affirmative(task)
                    and paper_credit._ROLE.search(task)):
                roles.append(dict(name=name, role=task, quote=task, page=1))
    for part in [*root.findall('.//sec'), *root.findall('.//fn')]:
        heading = text(part.find('title'))
        if not _ROLES.search(heading) and part.get('fn-type') != 'con':
            continue
        paragraphs = '\n'.join(text(p) for p in part.findall('p'))
        roles.extend(roles_from_text((heading or 'Author contributions') + '\n' + paragraphs, names))
    names_set = set()
    for sup in root.findall('.//supplementary-material') + root.findall('.//media'):
        for obj in sup.iter():
            value = obj.get('{http://www.w3.org/1999/xlink}href', '')
            if re.fullmatch(r'[\w .+-]{2,160}\.(?:pdf|xlsx?|zip|docx?|csv|tsv|txt)', value, re.I):
                names_set.add(value)
    return dict(title=title, authors=names, roles=roles[:120], files=sorted(names_set),
                body=bool(root.find('body') is not None and len(text(root.find('body'))) > 3000))


_QUOTED = re.compile(
    r'[“《「"]\s*([a-zA-Z0-9][^”》」"。\n]{21,320})\s*[”》」"]|'
    r'[（(]\s*([a-zA-Z][a-zA-Z0-9 ,:()/.%+<>=^×−μ–-]{25,250})[）)]\s*”?\s*为题|'
    r'(?:发表论文|论文题目为)\s+([A-Z][a-zA-Z0-9.,+()/:% -]{28,285})|'
    r'论文[一二三四五六七八九十\d]*\s*[:：]\s*([A-Z][a-zA-Z0-9.,+()/:% -]{28,285})|'
    r'\.\s+([A-Z][a-zA-Z\d ,:()/-]{29,240})\s*\.\s*(?:Proceedings|In\s+Proc\.)')
_JOURNAL = re.compile(r'^https://(?:www\.)?nature\.com/articles/(s[0-9a-z-]+)$', re.I)


def announced(scan, title):
    """Extract a citation printed on a public page, never send the internal work label."""
    if scan.article or scan.state != 'page' or len(scan.text) > 16000:
        return []
    items = []
    for m in _QUOTED.finditer(scan.text):
        name = next(x for x in m.groups() if x)
        name = ' '.join(name.split()).strip(' .')
        if re.search(r'[<≥≤]\s*[\d.]|\d\s*[×μ−–]', name):
            # Normalise mathematical typography, but keep every digit for
            # identity checks. The public lookup only contains title words.
            name = name.translate(str.maketrans({'×': 'x', '−': '-', '–': '-', 'μ': 'u',
                                                 '≤': '<=', '≥': '>='}))
        if (len(name) < 26 or len(name.split()) < 4 or not name.isascii() or not paper_text.safe(name)
                or re.search(r'(?:International|European|Annual)\s+(?:\w+\s+){0,5}Conference|'
                             r'Journal of|Transactions on|https?:|<script', name, re.I)):
            continue
        if name not in [v[0] for v in items]:
            items.append((name, m.start()))
    if not items:
        return []
    if len(items) == 1 and not scan.collective:
        return [items[0][0]]
    # A shared page cannot nominate all its titles. An exact distinctive
    # phrase from the local record must occur next to just one item.
    selected = []
    for i, (name, start) in enumerate(items):
        left = max(items[i-1][1] + len(items[i-1][0]) if i else 0, start - 600)
        before = scan.text[left:start]
        if mentions(title, before):
            selected.append(name)
    return selected if len(selected) == 1 else []


def public_title(scan, title):
    """Only query full phrases printed on public profiles or repository pages.

    The local record is a comparison key. Return the public substring, and
    reject partial titles in unrelated prose or a reference list.
    """
    if (scan.article or scan.state != 'page' or not 32 <= len(title) <= 280
            or not title.isascii() or len(title.split()) < 5 or not paper_text.safe(title)):
        return ''
    words = re.findall(r'[A-Za-z0-9]+', title)
    if len(words) < 5:
        return ''
    pattern = r'(?<![A-Za-z0-9])' + r'[\s.,/\-:–—_()]{1,5}'.join(map(re.escape, words)) + r'(?![A-Za-z0-9])'
    found = re.search(pattern, scan.text, re.I)
    return found[0] if found and title_eq(found[0], title) and paper_text.safe(found[0]) else ''


def journal_ids(scan):
    if scan.state != 'page' or scan.collective:
        return []
    # Only a labelled primary article, not an earlier paper in the same report.
    found = []
    for m in _URL.finditer(scan.text):
        link = m[0].rstrip('.;)')
        if re.search(r'(?:论文链接|论文地址|原文链接|article link|full text)\s*[:：]\s*$', scan.text[max(0, m.start()-36):m.start()], re.I):
            if dest := _JOURNAL.match(link):
                found.append('10.1038/' + dest[1].casefold())
            elif d := doi(link):
                found.append(d)
    return list(dict.fromkeys(found))[:3]


_EDITORIAL = re.compile(r'^(?:\d+\s*)?(?:peer[ -]review (?:file|history|report)|transparent peer review|'
                        r'referee reports?|reviews? and responses?|response to (?:the )?reviewers?|'
                        r'author rebuttal|审稿记录|审稿意见|同行评议)', re.I)
_CAPTION = re.compile(r'^(?:\d{1,3}\s+)?(?:Fig(?:ure)?\.?|Table|图|表)\s*[Ss]?\d{1,3}\b', re.I)


def supplementary_extract(source, *, pdf):
    """Page-local source excerpts. Never assign a PDF page to a Word paragraph."""
    from src import paper_facts
    if not source:
        return []
    spans = []
    by_page = {p.number: paper_text.clean(p.text) for p in source}
    for row in paper_facts.extract(source):
        quote = row['quote']
        if quote not in by_page.get(row['page'], '') or len(quote) > 650 or not paper_text.safe(quote):
            continue
        if row['kind'] not in ('setup', 'experiment', 'measured', 'method', 'simulation'):
            continue
        spans.append(dict(kind=row['kind'], quote=quote, page=row['page'] if pdf else None))
        if len(spans) >= 8:
            break
    for page in source:
        if len(spans) >= 10:
            break
        blocks = re.split(r'(?im)(?=^(?:Fig(?:ure)?\.?|Table|图|表)\s*[Ss]?\d{1,3}\b)', page.text)
        for raw in blocks:
            caption = paper_text.clean(re.split('(?im)^Alt Text:', raw)[0])
            if len(caption) > 530:
                caption = re.split(r'(?<=[.。])\s+', caption[:530], maxsplit=2)[0]
            if (30 <= len(caption) <= 530 and _CAPTION.match(caption) and paper_text.safe(caption) and
                    caption in by_page[page.number]):
                spans.append(dict(kind='caption', page=page.number if pdf else None, quote=caption))
                break
    return spans[:10]


def repository_note(text):
    """Store only an explicit non-executable description, never commands or code."""
    for line in re.split(r'(?<=\.)\s+|[\n。]+', text[:5000]):
        line = paper_text.clean(line)
        if (28 <= len(line) <= 300 and paper_text.safe(line)
                and not re.search(r'[<>$;{}|\x60]|://|git (?:clone|pull)|\brun\s+\w+\.(?:sh|py)', line, re.I)
                and re.search(r'\b(?:artifact evaluation|reproducibility|experimental (?:data|results|setup)|'
                              r'we (?:have )?tested|benchmark results|we (?:evaluated|measured))\b|'
                              r'实验(?:环境|数据|结果)|复现(?:材料|说明)', line, re.I)):
            return line
    return ''


# A project responsibility sheet can name people without also being a paper.
# Do not infer the responsible group or author identities from these strings.
_PROJECT_HEADING = re.compile(
    r'(?:项目|课题|团队)?(?:成员|工作人员|人员|参与人)(?:及其|及)?(?:分工|职责)|'
    r'(?:项目|课题)(?:任务)?分工|职责分配|project (?:contributions|responsibilities|team roles)|'
    r'(?:division of (?:labor|work)|roles and responsibilities)\b', re.I)
_PLAN = re.compile(
    r'拟定|[拟将待]|分工计划|计划书|申报|暂定|职责模板|待定|建议|申请书|尚未|未曾|草案|示例|'
    r'\b(?:proposal|planned|tentative|draft|example|expected|pending|should|might|will|proposed)\b', re.I)
_RESPONSIBILITY = re.compile(
    r'(?P<name>[\u3400-\u9fff]{2,4}|[A-Z][a-zA-Z\x27-]{1,40}(?: [A-Z][a-zA-Z\x27-]{1,40}){1,3})'
    r'\s*[:：]\s*(?P<role>(?:负责|完成|设计|开发|搭建|开展|承担|实施|执行|制备|撰写|测量|'
    r'(?i:performed|measured|implemented|designed|developed|tested|validated|collected|conducted)\b)'
    r'[^:：。.!！;；\n]{3,135})[。.!！]?')
_GENERIC_NAME = re.compile(
    r'负责|实验|部门|联系|工作|参与|学生|人员|单位|机构|项目|专题|课题|公司|团队|小组|成员|'
    r'分工|姓名|分配|设计|方案|技术|课题组|专家|[某组处科室部]|'
    r'\b(?:team|group|company|member|engineer|leader|staff|expert|unit|project|lab|department)\b', re.I)


def project_roles(text):
    """Read only literal individual statements in a declared responsibility section."""
    section = _PROJECT_HEADING.search(text[:45000])
    if not section or _PLAN.search(text[max(0, section.start()-160):section.end()+12]):
        return []
    block = re.split(r'\n\s*(?:致谢|附录|附件|签章|评议意见|验收结论|参考文献|references\b|'
                     r'acknowledg|appendix\b)', text[section.end():section.end()+5000], 1, flags=re.I)[0]
    out = []
    for segment in re.split(r'[\r\n;；]+|(?<=[。!！])\s*', block):
        quote = paper_text.clean(segment).strip(' :：')
        m = _RESPONSIBILITY.fullmatch(quote)
        if (not m or _GENERIC_NAME.search(m['name']) or _PLAN.search(quote) or
                not paper_credit.affirmative(quote) or not paper_text.safe(quote) or
                quote not in paper_text.clean(block)):
            continue
        out.append(dict(name=m['name'], role=m['role'].strip(), quote=quote))
    return out[:50]


def standalone_document(text):
    heading = paper_text.clean(text[:400])
    if _ACCEPT.search(heading):
        return 'acceptance'
    if _PROJECT_HEADING.search(heading) or _ROLES.search(heading):
        return 'roles'
    if _SUPP.search(heading[:160]):
        return 'supplement'
    return ''


def linked_repository(url, titles, label=''):
    """Keep an exact repository or system name when a news item lists many projects."""
    parts = [p for p in urlsplit(url).path.split('/') if p]
    if len(parts) < 2:
        return False
    slug = paper_text.title_key(parts[1].removesuffix('.git'))
    if len(slug) < 4:
        return False
    return any(slug in paper_text.title_key(t) or mentions(t, label) for t in titles)


def experimental_attachment(text, bundle=None):
    if bundle and bundle.get('kind') in ('archive', 'xlsx'):
        return bundle['kind'] == 'xlsx' or bool(bundle.get('dataFiles'))
    sample = paper_text.clean(text[:3000])
    if len(sample) < 60 or _EDITORIAL.search(sample[:450]):
        return False
    return bool(re.search(
        r'\b(?:supplement(?:ary|al)?|supporting (?:information|data|materials?)|source data|raw data|'
        r'experimental (?:results?|data|setup)|measurements?|[Tt]able S\d+|[Ff]ig\.? S\d+|'
        r'test (?:data|logs?)|benchmark (?:data|results?))\b|'
        r'实验(?:条件|设置|结果|数据|记录|日志)|测量结果|实测数据|测试(?:记录|数据|报告|结果)|'
        r'补充(?:材料|数据|信息|实验)|原始数据', sample, re.I))


def profile_links(body, url, charset=''):
    """Bounded publication navigation, with DOI links kept in their own local rows."""
    page = BeautifulSoup(_html(body, charset), 'html.parser')
    for tag in page.select('script,style,footer,aside,form,[hidden],.references,.bibliography,[role="doc-bibliography"]'):
        tag.decompose()
    menu, papers = [], {}
    for a in page.find_all('a', href=True, limit=500):
        dest = clean_url(urljoin(url, a['href']))
        if not dest or dest == url:
            continue
        label = a.get_text(' ', strip=True)
        if (urlsplit(dest).hostname == urlsplit(url).hostname and len(label) < 45 and
                re.search(r'^(?:科研|代表性?|研究|主要|学术|近期|发表)?(?:成果|项目成果|论文|出版物|论著)'
                          r'(?:列表|选登|发表|目录)?$|^(?:selected |recent |all )?(?:publications|papers|'
                          r'research outputs?|project reports?)$', label, re.I)):
            menu.append(dest)
        if key := doi(dest):
            row = a.find_parent(['tr', 'li', 'p', 'article', 'section']) or a
            papers.setdefault(key, row.get_text(' ', strip=True)[:1800])
    return list(dict.fromkeys(menu))[:2], papers


_NAMED_SYSTEM = re.compile(
    r'[（(]\s*([A-Z][A-Za-z-]{3,}(?: +[A-Za-z][A-Za-z-]{1,30}){2,8})\s*[,，]\s*'
    r'([A-Z]{3,8})\s*[）)]')


def public_system(scan):
    """An unquoted public result may spell out its acronym and cite a journal."""
    if (scan.collective or scan.article or scan.state != 'page' or len(scan.text) > 13000 or
            not re.search(r'发表|published in', scan.text, re.I)):
        return ''
    names = []
    for m in _NAMED_SYSTEM.finditer(scan.text):
        full, abbr = m.groups()
        if len(full) < 22 or not paper_text.safe(full) or abbr != ''.join(
                w[0].upper() for w in full.split() if w.lower() not in ('and', 'of', 'on', 'the', 'for')):
            continue
        if re.search(r'conference|symposium|transactions|journal|university|institute|society', full, re.I):
            continue
        names.append(full)
    return names[0] if len(set(names)) == 1 else ''
