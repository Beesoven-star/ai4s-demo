"""Personal URL subscriptions for the IC workbench."""

import asyncio
from contextlib import closing
from datetime import datetime, timedelta
import ipaddress
import re
import socket
import time
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.etree.ElementTree import ParseError

import aiohttp
from aiohttp.resolver import ThreadedResolver
from bs4 import BeautifulSoup

from scripts.collect_discovery import parse_feed
from src import discovery
from src.discovery_lock import FileLock


MAX_SOURCES = 100
CHECK_INTERVAL = 24 * 3600
RETRY_INTERVAL = 3 * 3600
MIN_CHECK_GAP = 60
MAX_BYTES = 2 * 1024 * 1024
MAX_INITIAL_ENTRIES = 50
_DOMAIN = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?')
_NAT64 = ipaddress.ip_network('64:ff9b::/96')
_SECTION_LINKS = {
    'news': {'news', 'latest news', 'lab news', 'newsroom', 'press releases', '新闻', '新闻动态', '最新动态'},
    'paper': {'publications', 'selected publications', 'research publications', 'papers', '论文', '研究成果', '論文'},
}
_GENERIC_LINKS = set().union(*_SECTION_LINKS.values(), {
    'read more', 'learn more', 'view all', 'details', 'about us', 'contact us', 'privacy policy', 'skip to main content',
    'cookie policy', 'terms of use', '更多', '查看详情', '了解更多', 'privacy statement',
})


class SourceError(ValueError):
    pass


def initialize(db_path):
    with closing(discovery._connect(db_path)) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS organization_watch_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile TEXT NOT NULL,
                organization TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('news','paper')),
                url TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                next_check INTEGER NOT NULL DEFAULT 0,
                checked_at INTEGER,
                succeeded_at INTEGER,
                error TEXT,
                UNIQUE (profile, organization, kind, url)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS organization_watch_active
                ON organization_watch_sources (profile, organization, kind) WHERE active=1;
            CREATE INDEX IF NOT EXISTS organization_watch_due ON organization_watch_sources (active, next_check, id);
            CREATE TABLE IF NOT EXISTS organization_watch_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL REFERENCES organization_watch_sources(id) ON DELETE CASCADE,
                url TEXT NOT NULL,
                title TEXT NOT NULL,
                published_at TEXT,
                collected_at TEXT NOT NULL,
                visible INTEGER NOT NULL DEFAULT 1,
                UNIQUE (source_id, url)
            );
            CREATE INDEX IF NOT EXISTS organization_watch_recent ON organization_watch_entries (source_id, collected_at);
        """)


def _is_public_ip(value):
    ip = ipaddress.ip_address(value)
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or getattr(ip, 'is_site_local', False) or
                                 getattr(ip, 'ipv4_mapped', None) or getattr(ip, 'sixtofour', None) or
                                 getattr(ip, 'teredo', None) or ip in _NAT64)


def public_url(value):
    """Validate the URL shape before it can enter the queue."""
    value = value.strip()
    error = '请输入公开的 HTTP 或 HTTPS 网址（使用标准端口）'
    if not value or len(value) > 2048 or any(char.isspace() or ord(char) < 32 or char == '\\' for char in value):
        raise ValueError(error)
    try:
        parts = urlsplit(value)
        host = parts.hostname
        if parts.scheme not in ('http', 'https') or not host or parts.username is not None:
            raise ValueError(error)
        if parts.port not in (None, 443 if parts.scheme == 'https' else 80):
            raise ValueError(error)
        host = host.rstrip('.').encode('idna').decode().lower()
        if not _DOMAIN.fullmatch(host) or host.endswith(('.localhost', '.local', '.internal')):
            raise ValueError(error)
    except ValueError as exc:
        raise ValueError(error) from exc
    return urlunsplit((parts.scheme, host, parts.path or '/', parts.query, ''))


def subscriptions(db_path, profile):
    with closing(discovery._connect(db_path)) as db:
        db.execute('BEGIN')
        sources = [dict(row) for row in db.execute("""
            SELECT organization, kind, url, checked_at, succeeded_at, next_check, error
            FROM organization_watch_sources WHERE profile=? AND active=1 ORDER BY organization, kind
        """, (profile,))]
        entries = [dict(row) for row in db.execute("""
            SELECT entry.id, source.organization, source.url AS source, source.kind AS content_type,
                   entry.url, entry.title, entry.published_at, entry.collected_at
            FROM organization_watch_entries entry JOIN organization_watch_sources source ON source.id=entry.source_id
            WHERE source.profile=? AND source.active=1 AND entry.visible=1 AND entry.collected_at>=?
            ORDER BY entry.collected_at DESC, entry.id DESC
        """, (profile, _start_day()))]
    return {'sources': sources, 'entries': entries}


def _start_day():
    return (datetime.now(discovery.LOCAL_TZ).date() - timedelta(days=89)).isoformat()


def set_sources(db_path, profile, organization, urls):
    requested = {kind: public_url(value) for kind, value in urls.items() if value}
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        previous = {row['kind']: row for row in db.execute("""
            SELECT id, kind, url FROM organization_watch_sources WHERE profile=? AND organization=? AND active=1
        """, (profile, organization))}
        unchanged = {kind for kind, row in previous.items() if requested.get(kind) == row['url']}
        for kind, row in previous.items():
            if kind not in unchanged:
                db.execute('UPDATE organization_watch_sources SET active=0 WHERE id=?', (row['id'],))
        for kind, url in requested.items():
            if kind not in unchanged:
                db.execute("""
                    INSERT INTO organization_watch_sources (profile,organization,kind,url) VALUES (?,?,?,?)
                    ON CONFLICT (profile,organization,kind,url) DO UPDATE SET active=1,next_check=0
                """, (profile, organization, kind, url))
        if requested.keys() - unchanged:
            active_count = db.execute('SELECT count(*) FROM organization_watch_sources WHERE active=1').fetchone()[0]
            if active_count > MAX_SOURCES:
                raise ValueError('工作台的网址订阅已满，请先移除不用的网址')


def request_check(db_path, profile, organization):
    with closing(discovery._connect(db_path)) as db, db:
        return bool(db.execute("""
            UPDATE organization_watch_sources SET next_check=max(coalesce(checked_at,0)+?,?)
            WHERE profile=? AND organization=? AND active=1
        """, (MIN_CHECK_GAP, int(time.time()), profile, organization)).rowcount)


class PublicResolver(ThreadedResolver):
    async def resolve(self, host, port=0, family=socket.AF_UNSPEC):
        records = await super().resolve(host, port, family)
        if not records or any(not _is_public_ip(record['host']) for record in records):
            raise SourceError('网址解析到了非公开地址')
        return records


async def _download(session, url):
    for _ in range(5):
        try:
            url = public_url(url)
        except ValueError as exc:
            raise SourceError(str(exc)) from exc
        async with session.get(url, allow_redirects=False) as response:
            if response.status in (301, 302, 303, 307, 308) and response.headers.get('Location'):
                url = urljoin(url, response.headers['Location'])
                continue
            if response.status != 200:
                raise SourceError(f'网站返回 HTTP {response.status}')
            body = bytearray()
            async for chunk in response.content.iter_chunked(32_768):
                body.extend(chunk)
                if len(body) > MAX_BYTES:
                    raise SourceError('页面体积超出限制，建议提供 RSS 或较短的列表')
            return bytes(body), str(response.url)
    raise SourceError('网页跳转次数过多')


def _link(base, href):
    if not href or href.startswith('#'):
        return None
    try:
        return public_url(urljoin(base, href))
    except ValueError:
        return None


def _title(value):
    return ' '.join(value.split())[:400]


def _html_entries(page, url, kind):
    content = page.find('main') or page.find(attrs={'role': 'main'}) or page.body or page
    for a in content.find_all('a', href=True):
        if a.find_parent(['nav', 'footer', 'aside']):
            continue
        target = _link(url, a['href'])
        if not target or target == url:
            continue
        title = _title(a.get_text(' ', strip=True))
        if kind == 'paper' and title.lower() in {'pdf', 'doi', 'arxiv', 'paper', 'full text'}:
            row = a.find_parent(['li', 'p'])
            title = _title(row.get_text(' ', strip=True)) if row else title
        if title.lower() in _GENERIC_LINKS or len(title) < (6 if re.search(r'[\u3400-\u9fff]', title) else 12):
            continue
        group = a.find_parent('article') or a.find_parent('li')
        date_tag = group.select_one('time[datetime][itemprop="datePublished"], time[datetime].published') if group else None
        published = date_tag['datetime'][:10] if date_tag else None
        try:
            published = discovery._validate_date(published, '发表于')
        except ValueError:
            published = None
        yield target, title, published


def _section_url(page, url, kind):
    if urlsplit(url).path not in ('', '/', '/index.html', '/index.htm'):
        return None
    for a in page.find_all('a', href=True):
        label = _title(a.get_text(' ', strip=True)).lower()
        if label not in _SECTION_LINKS[kind]:
            continue
        target = _link(url, a['href'])
        if target and target != url and urlsplit(target).hostname == urlsplit(url).hostname:
            return target
    return None


async def _read_entries(session, url, kind, *, follow_section=True, follow_feed=True):
    body, url = await _download(session, url)
    if not body:
        raise SourceError('网站没有返回可读取的内容')
    try:
        entries = parse_feed(body, {'name': url, 'kind': 'feed', 'content_type': kind}, '', base_url=url)
    except (ParseError, ValueError):
        pass
    else:
        return [(target, _title(entry['title']), entry['published_at'])
                for entry in entries if (target := _link(url, entry['url']))]
    page = BeautifulSoup(body, 'html.parser')
    if follow_section and (section := _section_url(page, url, kind)):
        try:
            if entries := await _read_entries(session, section, kind, follow_section=False):
                return entries
        except SourceError:
            pass
    feed = page.find('link', rel='alternate', type=('application/rss+xml', 'application/atom+xml'))
    if follow_feed and feed and (target := _link(url, feed.get('href'))) and target != url:
        try:
            if entries := await _read_entries(session, target, kind, follow_section=False, follow_feed=False):
                return entries
        except SourceError:
            pass
    entries = list(_html_entries(page, url, kind))
    if not entries:
        raise SourceError('未识别到条目，请尝试直接填写新闻列表、论文列表或 RSS')
    return entries


async def fetch_entries(url, kind):
    connector = aiohttp.TCPConnector(resolver=PublicResolver(), use_dns_cache=False)
    try:
        async with asyncio.timeout(25), aiohttp.ClientSession(
            connector=connector, timeout=aiohttp.ClientTimeout(total=8), cookie_jar=aiohttp.DummyCookieJar(),
            headers={'User-Agent': 'AI4S-Workbench/1.0', 'Accept': 'application/rss+xml, application/atom+xml, text/html, */*;q=0.5'},
        ) as session:
            return await _read_entries(session, url, kind)
    except TimeoutError as exc:
        raise SourceError('检查超时') from exc
    except aiohttp.ClientError as exc:
        raise SourceError('暂时无法访问网站') from exc


async def process_next(db_path):
    path = discovery._path(db_path).resolve()
    lock = FileLock(path.with_suffix(path.suffix + '.organization-sources.lock'))
    if not lock.acquire():
        return False
    try:
        with closing(discovery._connect(path)) as db:
            row = db.execute("""
                SELECT id, url, kind, succeeded_at FROM organization_watch_sources WHERE active=1 AND next_check<=?
                ORDER BY next_check,id LIMIT 1
            """, (int(time.time()),)).fetchone()
        if not row:
            return False
        try:
            entries = await fetch_entries(row['url'], row['kind'])
        except SourceError as exc:
            entries, error = [], str(exc)
        else:
            error = None
        checked_at = int(time.time())
        collected_at = discovery._now()
        with closing(discovery._connect(path)) as db, db:
            updated = db.execute("""
                UPDATE organization_watch_sources
                SET next_check=?, checked_at=?, succeeded_at=coalesce(?,succeeded_at), error=?
                WHERE id=? AND active=1
            """, (checked_at + (RETRY_INTERVAL if error else CHECK_INTERVAL), checked_at,
                  None if error else checked_at, error, row['id']))
            if updated.rowcount and entries:
                unique = {}
                for entry in entries:
                    unique.setdefault(entry[0], entry)
                db.executemany("""
                    INSERT INTO organization_watch_entries (source_id,url,title,published_at,collected_at,visible)
                    VALUES (?,?,?,?,?,?)
                    ON CONFLICT (source_id,url) DO UPDATE
                    SET title=excluded.title,published_at=coalesce(excluded.published_at,published_at)
                """, [(row['id'], *entry, collected_at, row['succeeded_at'] is not None or index < MAX_INITIAL_ENTRIES)
                      for index, entry in enumerate(unique.values())])
        return True
    finally:
        lock.close()
