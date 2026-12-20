"""Automatically follow official interconnect and memory standard milestones."""

import asyncio
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from html import unescape
import json
import logging
from pathlib import Path
import re
from threading import Lock
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from src import discovery


LOGGER = logging.getLogger(__name__)
SNAPSHOT = Path(__file__).resolve().parents[1] / 'resources' / 'ic_standards_snapshot.json'
REFRESH_EVERY = timedelta(hours=6)
RETRY_AFTER = timedelta(minutes=30)
MAX_PAGE_BYTES = 2_000_000
FAMILIES = {'ucie': 'UCIe', 'pcie': 'PCIe', 'hbm': 'HBM', 'ddr': 'DDR',
            'cxl': 'CXL', 'nvlink': 'NVLink', 'lpddr': 'LPDDR', 'gddr': 'GDDR'}
MEMORY_FAMILIES = {'hbm', 'ddr', 'lpddr', 'gddr'}
MONTHS = {name: index for index, name in enumerate(
    'January February March April May June July August September October November December'.split(), 1
)}
MONTHS.update({name[:3]: index for name, index in MONTHS.items()})
NATURAL_DATE = re.compile(rf"\b({'|'.join(MONTHS)})\s+(\d{{1,2}}),\s*(\d{{4}})\b", re.I)
SHORT_DATE = re.compile(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b')
MONTH_NUMBERS = {name[:3]: index for name, index in MONTHS.items()}
VERSION = r'\d+(?:\.\d+)+[a-z]?'
UCIE_TITLE = re.compile(rf'\b(?:UCIe\s+|Releases?\s+(?:its\s+)?)(?P<version>{VERSION})\s+Specification\b', re.I)
PCIE_TITLE = re.compile(rf'\b(?:PCIe|PCI Express)\s+(?P<version>{VERSION})\s+Specification\b', re.I)
PCIE_BASE = re.compile(rf'^PCI Express Base Specification\s+(?:Revision\s+)?(?P<version>{VERSION})(?:,?\s+Version\s+{VERSION})?$', re.I)
DRAFT = re.compile(rf'\bDraft\s+(?P<draft>{VERSION})\b', re.I)
ALLOWED_HOSTS = {'www.uciexpress.org', 'uciexpress.org', 'pcisig.com', 'www.pcisig.com'}
JEDEC = 'https://www.jedec.org'
JEDEC_HOST = urlsplit(JEDEC).hostname
JEDEC_DOC = r'JESD\s*\d+(?:-\d+)?[A-Z]*(?:\.\d+)?'
MEMORY_NAME = r'(?P<name>SPHBM|HBM|LPDDR|GDDR|DDR)\s*(?P<version>\d+(?:\.\d+)*[EX]?)'
MEMORY_TITLE = re.compile(
    rf'\b{MEMORY_NAME}(?=\s+(?:(?:(?:S?DRAM|Update)\s+)?(?:base\s+)?(?:Specification|Standard|Draft)\b|S?DRAM\s*$)|$)',
    re.I,
)
MEMORY_NOT_BASE = re.compile(r'\b(?:SPD|MRDIMM|CAMM\d*|modules?|clock driver|addend(?:a|um)|test\s+mode|bump map)\b', re.I)
JEDEC_LOCK = Lock()
jedec_next_request = 0.0


@dataclass(frozen=True)
class Feed:
    family: str
    label: str
    url: str


FEEDS = {
    'ucie': Feed('ucie', 'UCIe 联盟公告', 'https://www.uciexpress.org/press-releases'),
    'pcie_catalog': Feed('pcie', 'PCI-SIG 规范目录', 'https://pcisig.com/specifications'),
    'pcie_newsroom': Feed('pcie', 'PCI-SIG 官方博客', 'https://pcisig.com/blog'),
    'pcie_releases': Feed('pcie', 'PCI-SIG 发布公告', 'https://pcisig.com/newsroom/news-releases'),
    'jedec_news': Feed('jedec', 'JEDEC 官方公告', JEDEC + '/news/pressreleases'),
    'jedec_memory': Feed('jedec', 'JEDEC 内存规范目录', JEDEC + '/category/technology-focus-area/main-memory-ddr-sdram'),
    'jedec_recent': Feed('jedec', 'JEDEC 最近发布的规范', JEDEC + '/recently-published'),
    'jedec_mobile': Feed('jedec', 'JEDEC 低功耗内存目录', JEDEC + '/category/technology-focus-area/mobile-memory-lpddr-wide-io-memory-mcp'),
    'ucie_blog': Feed('ucie', 'UCIe 联盟博客', 'https://www.uciexpress.org/blog-feed.xml'),
    'cxl_releases': Feed('cxl', 'CXL 联盟公告', 'https://computeexpresslink.org/news/'),
    'cxl_blog': Feed('cxl', 'CXL 联盟博客', 'https://computeexpresslink.org/blog/'),
    'nvlink_product': Feed('nvlink', 'NVIDIA NVLink 技术页', 'https://www.nvidia.com/en-us/data-center/nvlink/'),
    'nvlink_blog': Feed('nvlink', 'NVIDIA 技术博客', 'https://developer.nvidia.com/blog/tag/nvlink/'),
}


@dataclass(frozen=True)
class Event:
    source: str
    family: str
    version: str
    status: str
    revision: str
    date: str
    title: str
    url: str
    document: str = ''
    series: str = ''
    edition: str = ''

    @property
    def key(self):
        fields = (self.family, self.version, self.status, self.revision)
        if self.family in MEMORY_FAMILIES:
            # The catalogue gives publication months while press releases can give the full date.
            fields += (self.series, self.document, self.date[:7] if self.status == 'released' else self.date)
        return ':'.join(fields)


@dataclass(frozen=True)
class Update:
    source: str
    family: str
    date: str
    title: str
    url: str
    kind: str
    document: str = ''

    @property
    def key(self):
        return f'{self.family}:{self.document or self.url.rstrip("/")}'


def _text(tag):
    return ' '.join(tag.get_text(' ', strip=True).split())


def _clean_title(title):
    return ' '.join(title.replace('®', '').replace('™', '').split())


def _official_link(base, href):
    url = urljoin(base, href or '')
    parsed = urlsplit(url)
    if parsed.scheme == 'https' and parsed.hostname in ALLOWED_HOSTS and not parsed.username and not parsed.password:
        return url
    return base


def _date_in(text):
    if match := NATURAL_DATE.search(text):
        month, day, year = match.groups()
        return date(int(year), MONTHS[month.title()], int(day)).isoformat()
    if match := SHORT_DATE.search(text):
        month, day, year = match.groups()
        return date(int(year), int(month), int(day)).isoformat()
    return None


def _event(source, title, version, status, date_text, href, revision=''):
    day = _date_in(date_text)
    if day is None:
        return None
    feed = FEEDS[source]
    return Event(source, feed.family, version.lower(), status, revision.lower(), day, title,
                 _official_link(feed.url, href))


def _ucie_events(soup):
    for row in soup.select('li'):
        for link in row.find_all('a', href=True):
            title = _text(link)
            marker = _clean_title(title)
            version = UCIE_TITLE.search(marker)
            if not version or not marker.startswith('UCIe') or 'Consortium' not in marker:
                continue
            if draft := DRAFT.search(marker):
                status, revision = 'draft', draft['draft']
            elif re.search(r'\bReleases?\b', marker, re.I) or marker.startswith('UCIe Consortium Advances'):
                status, revision = 'released', ''
            elif re.search(r'\bAnnounces\b', marker, re.I):
                status, revision = 'announced', ''
            else:
                continue
            if event := _event('ucie', title, version['version'], status, _text(row), link['href'], revision):
                yield event


def _pcie_catalog_events(soup):
    for row in soup.select('tr'):
        cells = row.find_all('td', recursive=False)
        if len(cells) < 5 or _text(cells[1]) != 'PCI Express' or _text(cells[2]) != 'Specification':
            continue
        link = cells[0].find('a', href=True)
        title = _text(cells[0])
        version = PCIE_BASE.fullmatch(_clean_title(title))
        if not link or not version:
            continue
        if event := _event('pcie_catalog', title, version['version'], 'released', _text(cells[4]), link['href']):
            yield event


def _pcie_announcement_events(soup, source):
    for row in soup.select('li'):
        row_text = _text(row)
        if source == 'pcie_releases' and not row_text.startswith('PCI-SIG ('):
            continue
        for link in row.find_all('a', href=True):
            title = _text(link)
            marker = _clean_title(title)
            version = PCIE_TITLE.search(marker)
            if not version:
                continue
            if draft := DRAFT.search(marker):
                status, revision = 'draft', draft['draft']
            elif source == 'pcie_releases' and re.match(r'^PCI-SIG Releases (?:PCIe|PCI Express)\b', marker, re.I):
                status, revision = 'released', ''
            elif source == 'pcie_releases' and re.match(r'^PCI-SIG Announces (?:PCIe|PCI Express)\b', marker, re.I):
                status, revision = 'announced', ''
            else:
                continue
            if event := _event(source, title, version['version'], status, row_text, link['href'], revision):
                yield event


def _jedec_url(base, href, prefix):
    url = urljoin(base, href)
    parsed = urlsplit(url)
    if (parsed.scheme == 'https' and parsed.netloc == JEDEC_HOST and not parsed.query and
            not parsed.fragment and re.fullmatch(re.escape(prefix) + r'[A-Za-z0-9%.\-]+', parsed.path)):
        return url
    return None


def _jedec_month(text):
    match = re.search(r'\b([A-Z][a-z]{2})[a-z]*\s+(\d{4})\b', text)
    if match and match[1] in MONTH_NUMBERS:
        return f'{match[2]}-{MONTH_NUMBERS[match[1]]:02d}'
    return None


def _memory_event(source, marker, status, day, title, url, document='', edition='', revision=''):
    name = marker['name'].upper()
    return Event(source, 'hbm' if name == 'SPHBM' else name.lower(), marker['version'].lower(),
                 status, revision, day, title, url, document, 'SPHBM' if name == 'SPHBM' else '', edition)


def _jedec_news_events(soup, read):
    source = 'jedec_news'
    base = FEEDS[source].url
    rows = soup.select('tr:has(td.views-field-created) td.views-field-title a[href]')
    if not rows:
        raise ValueError('JEDEC 公告列表暂不可读')
    for link in rows:
        title = _text(link)
        subject = _clean_title(title).split(':', 1)[0]
        marker = MEMORY_TITLE.search(subject)
        url = _jedec_url(base, link['href'], '/news/pressreleases/')
        if not marker or not url or MEMORY_NOT_BASE.search(subject):
            continue
        page = BeautifulSoup(read(url), 'html.parser').select_one('#block-system-main')
        if not page:
            raise ValueError('JEDEC 公告正文暂不可读')
        lead = _text(page)[:700]
        draft = DRAFT.search(subject)
        if draft:
            status = 'draft'
        elif re.search(r'\b(?:preview\w*|prepares|approaches finalization|under development)\b', subject, re.I):
            status = 'announced'
        elif (re.search(r'\b(?:released|releases|publishes|updates)\b', subject, re.I) or
              re.search(r'\b(?:publication of|(?:today|has) (?:released|published))\b', lead, re.I)):
            status = 'released'
        else:
            continue
        day = _date_in(lead[:170]) or _jedec_month(_text(link.find_parent('tr').select_one('.views-field-created')))
        cited_doc = re.search(rf'\b{JEDEC_DOC}\b', subject, re.I)
        if not cited_doc and status == 'released':
            cited_doc = re.search(rf'\b{JEDEC_DOC}\b', lead, re.I)
        document = cited_doc[0].upper().replace(' ', '') if cited_doc else ''
        if day:
            yield _memory_event(source, marker, status, day, title, url, document,
                                revision=draft['draft'] if draft else '')


def _jedec_catalog_event(source, title, document, day, url, edition=''):
    title = _clean_title(title)
    memory_title = re.sub(r'^Low Power Double Data Rate \(LPDDR\) (\d+)/\1X$', r'LPDDR\1', title, flags=re.I)
    marker = re.search(rf'\b{MEMORY_NAME}\b', memory_title, re.I)
    if (not marker or not day or not url or MEMORY_NOT_BASE.search(title) or
            not re.fullmatch(JEDEC_DOC, document, re.I)):
        return None
    if marker['name'].upper() == 'DDR' and not re.fullmatch(r'DDR\s*\d+\s+SDRAM(?:\s+(?:standard|specification))?', title, re.I):
        return None
    if marker['name'].upper() == 'LPDDR' and not re.fullmatch(
            r'(?:Low Power Double Data Rate \d+X? (?:SDRAM )?\()?LPDDR\s*\d+X?\)?(?: SDRAM)?(?: Standard| Specification)?', memory_title, re.I):
        return None
    if marker['name'].upper() == 'GDDR' and not re.fullmatch(
            r'(?:Graphics Double Data Rate \d+X? SGRAM Standard \()?GDDR\s*\d+X?\)?(?: SGRAM)?(?: Standard)?', title, re.I):
        return None
    if marker['name'].upper().endswith('HBM') and not re.fullmatch(
            rf'(?:Standard Package )?High Bandwidth Memory\s+\({MEMORY_NAME}\)\s+(?:S?DRAM)', title, re.I):
        return None
    return _memory_event(source, marker, 'released', day, title, url, document.upper(), edition)


def _jedec_memory_events(soup, read, source):
    base = FEEDS[source].url
    content = soup.select_one('.field-item[property="content:encoded"]')
    if not content:
        raise ValueError('JEDEC 内存规范目录暂不可读')
    seen = set()
    mobile = source == 'jedec_mobile'
    for entry in content.find_all(['p', 'li', 'div'] if mobile else ['p', 'li']):
        entry_text = _text(entry)
        if development := re.match(r'^(.+?)\s+(?:is|are) in development\b', entry_text, re.I):
            linked = {_text(link).upper() for link in entry.find_all('a', href=True)}
            for marker in re.finditer(rf'\b{MEMORY_NAME}\b', development[1], re.I):
                name = marker['name'].upper() + marker['version'].upper()
                if name not in linked:
                    yield _memory_event(source, marker, 'development', '', f'{name} in development at JEDEC', base)
        # The current specifications are linked from the main paragraphs. Older
        # generations are in a separate list and kept in the initial history.
        if (not mobile and entry.name != 'p') or not re.search(rf'\b{MEMORY_NAME}\b', entry_text, re.I):
            continue
        for link in entry.find_all('a', href=True):
            url = _jedec_url(base, link['href'], '/standards-documents/docs/')
            if not url or url in seen:
                continue
            if mobile and not re.search(r'/jesd209-\d+[a-z]*$', url, re.I):
                continue
            if not mobile and not re.fullmatch(JEDEC_DOC, _text(link), re.I):
                continue
            seen.add(url)
            page = BeautifulSoup(read(url), 'html.parser')
            title = page.select_one('h1')
            fields = page.select('#block-system-main .date-display-single')
            if not title or not fields:
                raise ValueError('JEDEC 规范详情暂不可读')
            if canonical := page.select_one('link[rel="canonical"][href]'):
                url = _jedec_url(url, canonical['href'], '/standards-documents/docs/') or url
            document = re.match(JEDEC_DOC, _text(page.select_one('#block-system-main')), re.I)
            edition = re.search(r'\bVersion\s+(\d+(?:\.\d+)+)\b', ' '.join(map(_text, fields)), re.I)
            day = next((value for field in fields if _text(field).startswith('Published:')
                        and (value := _jedec_month(_text(field)))), None)
            if document and (event := _jedec_catalog_event(source, _text(title), document[0], day, url,
                                                           edition[1] if edition else '')):
                yield event


def _jedec_recent_events(soup):
    source = 'jedec_recent'
    base = FEEDS[source].url
    rows = soup.select('tr:has(td.views-field-field-doc-full-number)')
    if not rows:
        raise ValueError('JEDEC 最近发布的规范列表暂不可读')
    for row in rows:
        link = row.select_one('td.views-field-title a[href]')
        document = row.select_one('.views-field-field-doc-full-number')
        published = row.select_one('.views-field-field-doc-date-published')
        if not link or not document or not published:
            continue
        url = _jedec_url(base, link['href'], '/standards-documents/docs/')
        if event := _jedec_catalog_event(source, _text(link), _text(document), _jedec_month(_text(published)), url):
            yield event


def _publisher_url(source, href, prefix):
    base = FEEDS[source].url
    url = urljoin(base, href)
    parts = urlsplit(url)
    if parts.scheme == 'https' and parts.netloc == urlsplit(base).netloc and parts.path.startswith(prefix):
        return parts._replace(fragment='', query='').geturl()
    return None


def _posts(source, soup):
    selectors = {
        'pcie_newsroom': ('.views-row', '.views-field-title a[href]', '.views-field-created', '/blog/'),
        'cxl_blog': ('.vtm_ue_card', '.vtm_ue_title a[href]', '.vtm_ue_meta, .vtm_ue_event_date', '/blog/'),
        'cxl_releases': ('.vtm_ue_card', '.vtm_ue_title a[href]', '.vtm_ue_event_date', '/wp-content/'),
        'nvlink_blog': ('.js-post-card', 'a.carousel-row-slide__link[href]', '.post-published-date', '/blog/'),
    }
    rows, titles, dates, prefix = selectors[source]
    for row in soup.select(rows):
        link, published = row.select_one(titles), row.select_one(dates)
        if link and published and (day := _date_in(_text(published))):
            url = _publisher_url(source, link['href'], prefix)
            title = row.get('data-title') or _text(link)
            if url and title:
                yield title, day, url


def _blog_records(source, soup, updates):
    posts = list(_posts(source, soup))
    if not posts:
        # Support older PCI-SIG newsroom lists as well as the full blog archive.
        if source == 'pcie_newsroom':
            drafts = list(_pcie_announcement_events(soup, source))
            if drafts:
                yield from drafts
                return
        raise ValueError('官方文章列表暂不可读')
    family = FEEDS[source].family
    for title, day, url in posts:
        clean = _clean_title(title)
        if source == 'cxl_releases':
            release = re.match(rf'^CXL Consortium (Releases?|Announces?) (?:the )?(?:Compute Express Link|CXL) '
                               rf'({VERSION}) Specification\b', clean, re.I)
            if release and (release[1].lower().startswith('release') or re.search(r'\bspecification release\b', clean, re.I)):
                # The CXL 2.0 press release itself is dated 2020, unlike the index.
                if url.endswith('/CXL_2.0-Press-Release_FINAL.pdf') and day == '2021-11-10':
                    day = '2020-11-10'
                yield Event(source, family, release[2].lower(), 'released', '', day, title, url)
            continue
        if source == 'pcie_newsroom':
            version = PCIE_TITLE.search(clean)
            draft = DRAFT.search(clean)
            if not draft and re.search(r'\bdraft\b', clean, re.I):
                draft = re.search(rf'\bVersion\s+(?P<draft>{VERSION})\b', clean, re.I)
            if version and draft:
                yield Event(source, family, version['version'].lower(), 'draft', draft['draft'].lower(), day, title, url)
                continue
            if not re.search(r'\bPCI(?:e| Express|-SIG)\b', clean, re.I):
                continue
        if source == 'nvlink_blog' and not re.search(r'\bNVLink\b', clean, re.I):
            continue
        if source == 'cxl_blog' and 'CXL' not in clean.upper():
            continue
        if len(updates) < 12:
            kind = '会议与工作组' if re.search(r'\b(DevCon|Summit|Conference|Workshop|FMS|work group)\b', clean, re.I) else '技术解读'
            updates.append(Update(source, family, day, title, url, kind))


def _ucie_posts(html):
    try:
        root = ElementTree.fromstring(html)
    except ElementTree.ParseError as exc:
        raise ValueError('UCIe 博客列表暂不可读') from exc
    for item in root.findall('./channel/item'):
        url = _publisher_url('ucie_blog', item.findtext('link', '').strip(), '/post/')
        title = unescape(item.findtext('title', '')).strip()
        published = item.findtext('pubDate')
        if url and title and published:
            day = parsedate_to_datetime(published).date().isoformat()
            yield Update('ucie_blog', 'ucie', day, title, url, '联盟动态')


def _nvlink_generation(soup):
    ordinals = 'first second third fourth fifth sixth seventh eighth ninth tenth'.split()
    versions = []
    for block in soup.select('p, h1, h2, h3'):
        for match in re.finditer(r'\b(\w+)[-‑ ]generation (?:NVIDIA )?NVLink\b', _text(block), re.I):
            word = match[1].lower()
            if word in ordinals:
                versions.append(ordinals.index(word) + 1)
            elif number := re.fullmatch(r'(\d{1,2})(?:st|nd|rd|th)', word):
                versions.append(int(number[1]))
    if versions:
        generation = str(max(versions))
        yield Event('nvlink_product', 'nvlink', generation, 'generation', '', '',
                    f'NVIDIA NVLink 第 {generation} 代', FEEDS['nvlink_product'].url)


def _jedec_updates(source, soup, events):
    recent = source == 'jedec_recent'
    known = {e.url for e in events}
    prefix = '/standards-documents/docs/' if recent else '/news/pressreleases/'
    for link in soup.select('tr td.views-field-title a[href]'):
        title = _text(link)
        marker = re.search(r'\b(SPHBM|HBM|LPDDR|GDDR|DDR)(?=\d|\b)', title, re.I)
        url = _jedec_url(FEEDS[source].url, link['href'], prefix)
        if not marker or not url or url in known:
            continue
        family = 'hbm' if marker[1].upper() == 'SPHBM' else marker[1].lower()
        row = link.find_parent('tr')
        published = row.select_one('.views-field-field-doc-date-published' if recent else '.views-field-created')
        if not published or not (day := _jedec_month(_text(published))):
            continue
        if stamp := published.select_one('.date-display-single[content]'):
            value = stamp['content'][:10]
            if value.startswith(day + '-') and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
                day = value
        document = row.select_one('.views-field-field-doc-full-number')
        kind = '配套规范' if recent else '组织公告'
        yield Update(source, family, day, title, url, kind, _text(document) if document else '')


def parse(source, html, read=None, *, updates=None):
    if updates is None:
        updates = []
    if source == 'ucie_blog':
        updates.extend(_ucie_posts(html))
        if not updates:
            raise ValueError('UCIe 博客列表暂不可读')
        return []
    soup = BeautifulSoup(html, 'html.parser')
    if source == 'ucie':
        events = _ucie_events(soup)
    elif source == 'pcie_catalog':
        events = _pcie_catalog_events(soup)
    elif source == 'jedec_news':
        events = _jedec_news_events(soup, read)
    elif source in ('jedec_memory', 'jedec_mobile'):
        events = _jedec_memory_events(soup, read, source)
    elif source == 'jedec_recent':
        events = _jedec_recent_events(soup)
    elif source in ('pcie_newsroom', 'cxl_releases', 'cxl_blog', 'nvlink_blog'):
        events = _blog_records(source, soup, updates)
    elif source == 'nvlink_product':
        events = _nvlink_generation(soup)
    else:
        events = _pcie_announcement_events(soup, source)
    records = list({event.key: event for event in events}.values())
    if source in ('jedec_recent', 'jedec_news'):
        updates.extend(_jedec_updates(source, soup, records))
    return records


def _version_key(value):
    version, suffix = re.fullmatch(r'(\d+(?:\.\d+)*)([a-z]?)', value).groups()
    return tuple(map(int, version.split('.'))), suffix


def _progress(events):
    events = [event for event in events if not event.get('series')]
    released = max((event for event in events if event['status'] in ('released', 'generation')),
                   key=lambda event: (_version_key(event['version']), event['date'][:7],
                                      SOURCE_PRIORITY.get(event['source'], 1), event['date'],
                                      event.get('document', '')),
                   default=None)
    preview = max((event for event in events if event['status'] not in ('released', 'generation') and
                   (released is None or _version_key(event['version']) > _version_key(released['version']))),
                  key=lambda event: (_version_key(event['version']), event['status'] == 'draft',
                                     _version_key(event['revision']) if event['revision'] else ((), ''), event['date']),
                  default=None)
    return released, preview


SCHEMA = """
CREATE TABLE IF NOT EXISTS ic_standard_events (
    id TEXT PRIMARY KEY, priority INTEGER NOT NULL, payload TEXT NOT NULL, added_at TEXT
);
CREATE TABLE IF NOT EXISTS ic_standard_updates (
    id TEXT PRIMARY KEY, payload TEXT NOT NULL, added_at TEXT
);
CREATE TABLE IF NOT EXISTS ic_standard_feeds (
    source TEXT PRIMARY KEY, checked_at TEXT, success_at TEXT, error TEXT
);
"""
SOURCE_PRIORITY = {'pcie_catalog': 2, 'jedec_recent': 2, 'jedec_memory': 3}


def _store_events(db, events, *, seed=False):
    statement = 'INSERT INTO ic_standard_events (id,priority,payload,added_at) VALUES (?,?,?,?)'
    added = None if seed else datetime.now(timezone.utc).isoformat(timespec='seconds')
    conflict = 'ON CONFLICT(id) DO NOTHING' if seed else '''
        ON CONFLICT(id) DO UPDATE SET priority=excluded.priority,payload=excluded.payload
        WHERE excluded.priority>=ic_standard_events.priority'''
    db.executemany(statement + ' ' + conflict,
        [(event.key, SOURCE_PRIORITY.get(event.source, 1), json.dumps(asdict(event), ensure_ascii=False), added)
         for event in events])


def _store_updates(db, updates):
    added = datetime.now(timezone.utc).isoformat(timespec='seconds')
    db.executemany('''INSERT INTO ic_standard_updates (id,payload,added_at) VALUES (?,?,?)
                      ON CONFLICT(id) DO UPDATE SET payload=excluded.payload''',
                   [(item.key, json.dumps(asdict(item), ensure_ascii=False), added) for item in updates])


@lru_cache(maxsize=1)
def _snapshot():
    return json.loads(SNAPSHOT.read_text(encoding='utf-8')) if SNAPSHOT.is_file() else {'events': []}


def initialize(db_path=None):
    with closing(discovery._connect(db_path)) as db:
        db.executescript(SCHEMA)
        with db:
            db.execute('BEGIN IMMEDIATE')
            # Earlier versions recorded publication dates only. Never invent a discovery time.
            if 'added_at' not in {r[1] for r in db.execute('PRAGMA table_info(ic_standard_events)')}:
                db.execute('ALTER TABLE ic_standard_events ADD COLUMN added_at TEXT')
            _store_events(db, [Event(**event) for event in _snapshot()['events']], seed=True)


def _claim(db_path, *, force=False):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    due = []
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        states = {state['source']: state for state in db.execute('SELECT * FROM ic_standard_feeds')}
        for source in FEEDS:
            state = states.get(source)
            if state and state['checked_at']:
                interval = REFRESH_EVERY if state['checked_at'] == state['success_at'] else RETRY_AFTER
                if not force and datetime.fromisoformat(state['checked_at']) + interval > now:
                    continue
            db.execute('''INSERT INTO ic_standard_feeds (source,checked_at) VALUES (?,?)
                          ON CONFLICT(source) DO UPDATE SET checked_at=excluded.checked_at''', (source, now.isoformat()))
            due.append(source)
    return now.isoformat(), due


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_page(url):
    global jedec_next_request
    # Use the client's standard proxy and TLS settings for these public, fixed sources.
    opener = build_opener(_NoRedirect())
    for _ in range(3):
        parsed = urlsplit(url)
        if parsed.hostname == JEDEC_HOST:
            # JEDEC's public site specifies a 10-second crawl delay.
            with JEDEC_LOCK:
                sleep(max(0, jedec_next_request - monotonic()))
                jedec_next_request = monotonic() + 10
        request = Request(url, headers={'User-Agent': 'AI4S-Standards/1.0'})
        try:
            with opener.open(request, timeout=18) as response:
                html = response.read(MAX_PAGE_BYTES + 1)
        except HTTPError as error:
            code = error.code
            location = error.headers.get('Location', '')
            error.close()
            prefix = '/standards-documents/docs/'
            if (code in (301, 302, 307, 308) and parsed.hostname == JEDEC_HOST and parsed.path.startswith(prefix)
                    and location and (redirect := _jedec_url(url, location, prefix)) and redirect != url):
                url = redirect
                continue
            raise ValueError('官方页面返回 HTTP ' + str(code)) from error
        if len(html) > MAX_PAGE_BYTES:
            raise ValueError('官方页面超过处理上限')
        return html
    raise ValueError('JEDEC 规范链接跳转次数过多')


def _fetch(source):
    updates = []
    events = parse(source, _read_page(FEEDS[source].url), read=_read_page, updates=updates)
    # Intact lists can have no matching posts or drafts in the current window.
    lists = ('jedec_news', 'jedec_recent', 'pcie_newsroom', 'cxl_blog', 'ucie_blog', 'nvlink_blog')
    if source not in lists and not any(event.status != 'development' for event in events):
        raise ValueError('官方页面中未识别到标准版本记录')
    return events, updates


def _finish(db_path, source, stamp, events, error, updates=()):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        current = db.execute('SELECT checked_at FROM ic_standard_feeds WHERE source=?', (source,)).fetchone()
        if not current or current['checked_at'] != stamp:
            return
        if error:
            db.execute('UPDATE ic_standard_feeds SET error=? WHERE source=?', (error, source))
        else:
            _store_events(db, events)
            _store_updates(db, updates)
            db.execute('UPDATE ic_standard_feeds SET success_at=?,error=NULL WHERE source=?', (stamp, source))


async def process_next(db_path, *, force=False):
    stamp, due = await asyncio.to_thread(_claim, db_path, force=force)
    if not due:
        return False

    async def sync_source(source):
        try:
            events, updates = await asyncio.to_thread(_fetch, source)
        except ValueError as error:
            await asyncio.to_thread(_finish, db_path, source, stamp, [], str(error))
        except (URLError, TimeoutError, OSError):
            await asyncio.to_thread(_finish, db_path, source, stamp, [], '暂时无法访问官方页面')
        except Exception:
            LOGGER.exception('Unexpected standards feed format: %s', source)
            await asyncio.to_thread(_finish, db_path, source, stamp, [], '官方页面解析失败')
        else:
            await asyncio.to_thread(_finish, db_path, source, stamp, events, None, updates)
            LOGGER.info('Standards refresh: %s, %d milestones, %d updates', source, len(events), len(updates))

    await asyncio.gather(*(sync_source(source) for source in due))
    return False


def get_standards(db_path=None):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN')
        return _read_overview(db, public=False)


def public_overview(connection):
    return _read_overview(connection, public=True)


def _read_overview(connection, *, public):
    tables = {row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE name IN ('ic_standard_events','ic_standard_feeds','ic_standard_updates')"
    )}
    events = [json.loads(payload) | {'id': ident}
              for ident, payload in connection.execute('SELECT id,payload FROM ic_standard_events')
              ] if 'ic_standard_events' in tables else []
    if not events:
        events = [row | {'id': Event(**row).key} for row in _snapshot()['events']]
    states = {}
    if 'ic_standard_feeds' in tables:
        for key, checked, success, error in connection.execute('SELECT source,checked_at,success_at,error FROM ic_standard_feeds'):
            states[key] = {'checked_at': checked, 'success_at': success}
            if not public:
                states[key]['error'] = error
    updates = []
    last_added = None
    if 'ic_standard_updates' in tables:
        updates = [json.loads(payload) | {'id': ident} for ident, payload in connection.execute(
            'SELECT id,payload FROM ic_standard_updates')]
        last_added = connection.execute('''SELECT max(added_at) FROM (
            SELECT added_at FROM ic_standard_events UNION ALL SELECT added_at FROM ic_standard_updates)''').fetchone()[0]
    return _overview(events, states, updates, last_added)


def _overview(events, states, updates, last_added):
    events.sort(key=lambda event: (event['date'], _version_key(event['version'])), reverse=True)
    families = []
    for key, name in FAMILIES.items():
        milestones = [event for event in events if event['family'] == key]
        released, preview = _progress(milestones)
        families.append({'id': key, 'name': name, 'released': released, 'preview': preview})
    feeds = [{'id': key, **asdict(feed), **states.get(key, {})} for key, feed in FEEDS.items()]
    updates.sort(key=lambda row: row['date'], reverse=True)
    last_checked = max((row['checked_at'] for row in states.values() if row['checked_at']), default=None)
    return {'families': families, 'events': events, 'updates': updates, 'feeds': feeds,
            'last_checked_at': last_checked, 'last_added_at': last_added, 'snapshot_date': _snapshot().get('verified_on')}
