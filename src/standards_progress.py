"""Automatically follow official interconnect and memory standard milestones."""

import asyncio
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import json
import logging
from pathlib import Path
import re
from threading import Lock
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from bs4 import BeautifulSoup

from src import discovery


LOGGER = logging.getLogger(__name__)
SNAPSHOT = Path(__file__).resolve().parents[1] / 'resources' / 'ic_standards_snapshot.json'
REFRESH_EVERY = timedelta(hours=6)
RETRY_AFTER = timedelta(minutes=30)
MAX_PAGE_BYTES = 2_000_000
FAMILIES = {'ucie': 'UCIe', 'pcie': 'PCIe', 'hbm': 'HBM', 'ddr': 'DDR'}
MONTHS = {name: index for index, name in enumerate(
    'January February March April May June July August September October November December'.split(), 1
)}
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
MEMORY_NAME = r'(?P<name>SPHBM|HBM|DDR)\s*(?P<version>\d+(?:\.\d+)*E?)'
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
    'pcie_newsroom': Feed('pcie', 'PCI-SIG 新闻中心', 'https://pcisig.com/newsroom'),
    'pcie_releases': Feed('pcie', 'PCI-SIG 发布公告', 'https://pcisig.com/newsroom/news-releases'),
    'jedec_news': Feed('jedec', 'JEDEC 官方公告', JEDEC + '/news/pressreleases'),
    'jedec_memory': Feed('jedec', 'JEDEC 内存规范目录', JEDEC + '/category/technology-focus-area/main-memory-ddr-sdram'),
    'jedec_recent': Feed('jedec', 'JEDEC 最近发布的规范', JEDEC + '/recently-published'),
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
        if self.family in ('hbm', 'ddr'):
            # The catalogue gives publication months while press releases can give the full date.
            fields += (self.series, self.document, self.date[:7] if self.status == 'released' else self.date)
        return ':'.join(fields)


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
    return Event(source, 'ddr' if name == 'DDR' else 'hbm', marker['version'].lower(),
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
    marker = re.search(rf'\b{MEMORY_NAME}\b', title, re.I)
    if (not marker or not day or not url or MEMORY_NOT_BASE.search(title) or
            not re.fullmatch(JEDEC_DOC, document, re.I)):
        return None
    if marker['name'].upper() == 'DDR' and not re.fullmatch(r'DDR\s*\d+\s+SDRAM(?:\s+(?:standard|specification))?', title, re.I):
        return None
    if marker['name'].upper().endswith('HBM') and not re.fullmatch(
            rf'(?:Standard Package )?High Bandwidth Memory\s+\({MEMORY_NAME}\)\s+(?:S?DRAM)', title, re.I):
        return None
    return _memory_event(source, marker, 'released', day, title, url, document.upper(), edition)


def _jedec_memory_events(soup, read):
    source = 'jedec_memory'
    base = FEEDS[source].url
    content = soup.select_one('.field-item[property="content:encoded"]')
    if not content:
        raise ValueError('JEDEC 内存规范目录暂不可读')
    seen = set()
    for entry in content.find_all(['p', 'li']):
        entry_text = _text(entry)
        if development := re.match(r'^(.+?)\s+(?:is|are) in development\b', entry_text, re.I):
            linked = {_text(link).upper() for link in entry.find_all('a', href=True)}
            for marker in re.finditer(rf'\b{MEMORY_NAME}\b', development[1], re.I):
                name = marker['name'].upper() + marker['version'].upper()
                if name not in linked:
                    yield _memory_event(source, marker, 'development', '', f'{name} in development at JEDEC', base)
        # The current specifications are linked from the main paragraphs. Older
        # generations are in a separate list and kept in the initial history.
        if entry.name != 'p' or not re.search(rf'\b{MEMORY_NAME}\b', entry_text, re.I):
            continue
        for link in entry.find_all('a', href=True):
            url = _jedec_url(base, link['href'], '/standards-documents/docs/')
            if not url or url in seen or not re.fullmatch(JEDEC_DOC, _text(link), re.I):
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


def parse(source, html, read=None):
    soup = BeautifulSoup(html, 'html.parser')
    if source == 'ucie':
        events = _ucie_events(soup)
    elif source == 'pcie_catalog':
        events = _pcie_catalog_events(soup)
    elif source == 'jedec_news':
        events = _jedec_news_events(soup, read)
    elif source == 'jedec_memory':
        events = _jedec_memory_events(soup, read)
    elif source == 'jedec_recent':
        events = _jedec_recent_events(soup)
    else:
        events = _pcie_announcement_events(soup, source)
    return list({event.key: event for event in events}.values())


def _version_key(value):
    version, suffix = re.fullmatch(r'(\d+(?:\.\d+)*)([a-z]?)', value).groups()
    return tuple(map(int, version.split('.'))), suffix


def _progress(events):
    events = [event for event in events if not event.get('series')]
    released = max((event for event in events if event['status'] == 'released'),
                   key=lambda event: (_version_key(event['version']), event['date'][:7],
                                      SOURCE_PRIORITY.get(event['source'], 1), event['date'],
                                      event.get('document', '')),
                   default=None)
    preview = max((event for event in events if event['status'] != 'released' and
                   (released is None or _version_key(event['version']) > _version_key(released['version']))),
                  key=lambda event: (_version_key(event['version']), event['status'] == 'draft',
                                     _version_key(event['revision']) if event['revision'] else ((), ''), event['date']),
                  default=None)
    return released, preview


SCHEMA = """
CREATE TABLE IF NOT EXISTS ic_standard_events (
    id TEXT PRIMARY KEY, priority INTEGER NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ic_standard_feeds (
    source TEXT PRIMARY KEY, checked_at TEXT, success_at TEXT, error TEXT
);
"""
SOURCE_PRIORITY = {'pcie_catalog': 2, 'jedec_recent': 2, 'jedec_memory': 3}


def _store_events(db, events, *, seed=False):
    statement = 'INSERT INTO ic_standard_events VALUES (?,?,?)'
    conflict = 'ON CONFLICT(id) DO NOTHING' if seed else '''
        ON CONFLICT(id) DO UPDATE SET priority=excluded.priority,payload=excluded.payload
        WHERE excluded.priority>=ic_standard_events.priority'''
    db.executemany(statement + ' ' + conflict,
        [(event.key, SOURCE_PRIORITY.get(event.source, 1), json.dumps(asdict(event), ensure_ascii=False))
         for event in events])


@lru_cache(maxsize=1)
def _snapshot():
    return json.loads(SNAPSHOT.read_text(encoding='utf-8')) if SNAPSHOT.is_file() else {'events': []}


def initialize(db_path=None):
    with closing(discovery._connect(db_path)) as db:
        db.executescript(SCHEMA)
        with db:
            db.execute('BEGIN IMMEDIATE')
            _store_events(db, [Event(**event) for event in _snapshot()['events']], seed=True)


def _claim(db_path):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    due = []
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        states = {state['source']: state for state in db.execute('SELECT * FROM ic_standard_feeds')}
        for source in FEEDS:
            state = states.get(source)
            if state and state['checked_at']:
                interval = REFRESH_EVERY if state['checked_at'] == state['success_at'] else RETRY_AFTER
                if datetime.fromisoformat(state['checked_at']) + interval > now:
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
    events = parse(source, _read_page(FEEDS[source].url), read=_read_page)
    if source in ('jedec_news', 'jedec_recent'):
        return events  # A healthy list can have no recent memory milestones.
    if not any(event.status != 'development' for event in events):
        raise ValueError('官方页面中未识别到标准版本记录')
    return events


def _finish(db_path, source, stamp, events, error):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        current = db.execute('SELECT checked_at FROM ic_standard_feeds WHERE source=?', (source,)).fetchone()
        if not current or current['checked_at'] != stamp:
            return
        if error:
            db.execute('UPDATE ic_standard_feeds SET error=? WHERE source=?', (error, source))
        else:
            _store_events(db, events)
            db.execute('UPDATE ic_standard_feeds SET success_at=?,error=NULL WHERE source=?', (stamp, source))


async def process_next(db_path):
    stamp, due = await asyncio.to_thread(_claim, db_path)
    if not due:
        return False

    async def sync_source(source):
        try:
            events = await asyncio.to_thread(_fetch, source)
        except ValueError as error:
            await asyncio.to_thread(_finish, db_path, source, stamp, [], str(error))
        except (URLError, TimeoutError, OSError):
            await asyncio.to_thread(_finish, db_path, source, stamp, [], '暂时无法访问官方页面')
        else:
            await asyncio.to_thread(_finish, db_path, source, stamp, events, None)
            LOGGER.info('Standards refresh: %s, %d milestones', source, len(events))

    await asyncio.gather(*(sync_source(source) for source in due))
    return False


def get_standards(db_path=None):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN')
        events = [json.loads(row['payload']) | {'id': row['id']}
                  for row in db.execute('SELECT id,payload FROM ic_standard_events')]
        states = {state['source']: dict(state) for state in db.execute('SELECT * FROM ic_standard_feeds')}
    return _overview(events, states)


def public_overview(connection):
    tables = {row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE name IN ('ic_standard_events','ic_standard_feeds')"
    )}
    events = [json.loads(payload) | {'id': ident}
              for ident, payload in connection.execute('SELECT id,payload FROM ic_standard_events')
              ] if 'ic_standard_events' in tables else []
    if not events:
        events = [row | {'id': Event(**row).key} for row in _snapshot()['events']]
    states = {source: {'success_at': success_at} for source, success_at in connection.execute(
        'SELECT source,success_at FROM ic_standard_feeds'
    )} if 'ic_standard_feeds' in tables else {}
    return _overview(events, states)


def _overview(events, states):
    events.sort(key=lambda event: (event['date'], _version_key(event['version'])), reverse=True)
    families = []
    for key, name in FAMILIES.items():
        milestones = [event for event in events if event['family'] == key]
        released, preview = _progress(milestones)
        families.append({'id': key, 'name': name, 'released': released, 'preview': preview})
    feeds = [{'id': key, **asdict(feed), **states.get(key, {})} for key, feed in FEEDS.items()]
    return {'families': families, 'events': events, 'feeds': feeds, 'snapshot_date': _snapshot().get('verified_on')}
