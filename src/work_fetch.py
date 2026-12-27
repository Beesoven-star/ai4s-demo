"""Bounded, credential-free HTTPS reads of approved public scholarly sources.

No browser/profile, cookies, login, external model, arbitrary URL API or execution.
A cache hit is still bound to the exact original URL, redirect and content digest.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import threading
import time
from urllib.parse import parse_qsl, quote, unquote, urljoin, urlsplit, urlunsplit
from urllib.request import getproxies, proxy_bypass
from uuid import uuid4

from src import work_archive


PDF_LIMIT = 44_000_000
PAGE_LIMIT = 5_000_000
ARCHIVE_LIMIT = 120_000_000
MAX_REDIRECTS = 5
SITES = (
    'doi.org', 'pmc-oa-opendata.s3.amazonaws.com', 'crossref.org', 'openalex.org', 'pub.orcid.org', 'datacite.org', 'ncbi.nlm.nih.gov',
    'europepmc.org', 'arxiv.org', 'semanticscholar.org', 'openreview.net', 'acm.org',
    'ieee.org', 'ieeexplore.ieee.org', 'sciencedirect.com', 'elsevier.com', 'springer.com',
    'springeropen.com', 'springernature.com', 'nature.com', 'science.org', 'wiley.com',
    'mdpi.com', 'mdpi-res.com', 'acs.org', 'ebi.ac.uk', 'pubmed.ncbi.nlm.nih.gov', 'embs.org', 'iop.org', 'aip.org', 'optica.org', 'oup.com', 'worldscientific.com',
    'jstage.jst.go.jp', 'ieice.org', 'jices.cn', 'cnki.net', 'sciengine.com', 'doi.wanfangdata.com.cn',
    'www.chndoi.org', 'ssrn.com', 'hep.com.cn', 'engineering.org.cn',
    'frontiersin.org', 'usenix.org', 'proceedings.mlr.press', 'aclanthology.org',
    'zenodo.org', 'figshare.com', 'figstatic.com', 'ndownloader.figshare.com', 'osf.io', 'datadryad.org', 'github.com', 'github.io',
    'raw.githubusercontent.com', 'gitlab.com', 'gitee.com', 'huggingface.co',
    'hal.science', 'scispace.com', 'ac.uk', 'edu.cn', 'edu.hk', 'ac.cn', 'cas.cn',
    'edu', 'edu.tw', 'edu.sg', 'edu.au', 'ac.jp', 'ac.kr', 'epfl.ch', 'ethz.ch', 'inria.fr', 'gov.cn', 'nsfc.gov.cn',
)
_BAD = re.compile(r'(?:^|/)(?:login|logout|auth|signin|signup|signout|account|reset|delete|admin|'
                  r'payment|subscribe|manage|settings|oauth|callback|activate|checkout|password|'
                  r'wp-admin|private|internal|unsubscribe|session)(?:[./;_-]|$)|'
                  r'\.(?:exe|bat|cmd|dll|msi|ps1|scr|sh|js|html?\.gz|docm|xlsm|pptm)$', re.I)
_QUERY = re.compile(r'(?i)(?:id|ids|viewType|view|lang|page|format|version|article(?:Id|Number)?|'
                    r'(?:file|item|paper|work|journal|object|content|publication|resource|doc|data|'
                    r'channel|attachment|record|volume|issue|asset)_?id|no|arnumber|doi|pii|download|'
                    r'pdf|type|index|show|locale|sequence|isAllowed|handle|files|filename|raw|v|path)')
_THROTTLE = threading.Lock()
_LAST = {}
_RETRY = {}


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf8')).hexdigest()


def atomic(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.' + uuid4().hex + '.part')
    try:
        tmp.write_bytes(body)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save_json(path, obj):
    atomic(path, json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf8'))


def host_in(host, names=SITES):
    return any(host == n or host.endswith('.' + n) for n in names)


def clean_url(value):
    """Syntactic gate. DNS and host policy are checked separately, also on redirects."""
    if not isinstance(value, str) or len(value) > 1100 or re.search(r'[\s\\\x00-\x1f\x7f]', value):
        return ''
    try:
        p = urlsplit(value)
        host = p.hostname or ''
        if (p.scheme not in ('http', 'https') or p.netloc.lower() != host or len(host) > 253 or
                not re.fullmatch(r'(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,24}', host) or
                host_in(host, ('local', 'test', 'invalid', 'internal', 'localhost', 'onion', 'home.arpa'))):
            return ''
        path = unquote(p.path)
        if (re.search(r'[\x00-\x1f\\@?#\x7f]|(?:^|/)\.\.?(?:/|$)|%[0-9a-fA-F]{2}', path)
                or _BAD.search(path) or path.startswith('//') or ';' in path):
            return ''
        if p.query:
            if not p.query.isascii() or len(p.query) > 310:
                return ''
            for key, val in parse_qsl(p.query, keep_blank_values=True, strict_parsing=True, max_num_fields=8):
                if (host == 'opg.optica.org' and path in ('/abstract.cfm', '/fulltext.cfm', '/viewmedia.cfm')
                        and key.lower() == 'uri' and re.fullmatch(r'[A-Za-z0-9.-]{4,64}', val)):
                    continue
                if (host == 'api.datacite.org' and path == '/dois' and key == 'query' and
                        re.fullmatch(r'relatedIdentifiers\.relatedIdentifier:10\.\d{4,9}/[a-zA-Z0-9._()/-]{1,134}', val)):
                    continue
                if (host == 'api.semanticscholar.org' and key == 'fields' and
                        val == 'title,externalIds,openAccessPdf'):
                    continue
                if (host == 'api.crossref.org' and path == '/works' and
                        ((key == 'query.title' and re.fullmatch(r'[a-zA-Z0-9 -]{16,175}', val))
                         or (key == 'rows' and val == '10')
                         or (key == 'select' and val == 'DOI,title,container-title,type'))):
                    continue
                if (host == 'api.openalex.org' and path == '/works' and key == 'filter' and
                        re.fullmatch(r'title\.search:[\w -]{12,144}', val)):
                    continue
                if not _QUERY.fullmatch(key) or not re.fullmatch(r'[\w~().+/-]{1,146}', val) or '..' in val or '//' in val:
                    return ''
        return urlunsplit(('https', host, quote(p.path or '/', safe="/%,.:_+-=~!$&'()*"), p.query, ''))
    except (ValueError, UnicodeError):
        return ''


def _figshare_download(source, location):
    """A short-lived public Figshare redirect, never saved or surfaced to callers."""
    key = re.fullmatch(r'https://ndownloader\.figshare\.com/files/(\d{4,14})', source)
    if not key or not location or len(location) > 1800 or re.search(r'[\x00-\x20\\\x7f]', location):
        return ''
    p = urlsplit(location)
    if (p.scheme != 'https' or p.netloc != 's3-eu-west-1.amazonaws.com' or p.fragment or
            not re.fullmatch(r'/figshare-production-[a-z0-9-]+/' + key[1] + r'/[A-Za-z_0-9.%+-]+', p.path)
            or not unquote(p.path).endswith(('.pdf', '.docx', '.xlsx', '.tsv', '.csv', '.zip'))
            or re.search(r'[/\\]|\.\.', unquote(p.path.split('/')[-1]))):
        return ''
    params = parse_qsl(p.query, strict_parsing=True, max_num_fields=6)
    if {k for k, _ in params} != {'X-Amz-' + v for v in ('Algorithm', 'Credential', 'Date', 'Expires',
                                                          'SignedHeaders', 'Signature')}:
        return ''
    return location


def _publisher_download(source, location):
    """A public HEP download adds a response filename to a fixed file URL."""
    if (urlsplit(source).hostname != 'journal.hep.com.cn' or not location or len(location) > 1200
            or not location.isascii() or re.search(r'[\x00-\x1f\\\x7f]', location)):
        return ''
    p = urlsplit(location)
    if (p.scheme != 'https' or p.netloc != 'jf2.hep.com.cn' or p.fragment or
            not re.fullmatch(r'/[A-Za-z0-9]{32}\.pdf', p.path) or
            '&' in p.query or re.search(r'[\r\n\x00]', unquote(p.query))):
        return ''
    params = parse_qsl(p.query, strict_parsing=True, max_num_fields=1)
    if (len(params) != 1 or params[0][0] != 'response-content-disposition'
            or not re.fullmatch(r'attachment;\s*filename="[^";/\\]{1,250}\.pdf"', params[0][1], re.I)):
        return ''
    return location.replace(' ', '%20').replace('"', '%22')


def _addresses(host):
    entries = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(e[4][0] for e in entries))
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip, 'ipv4_mapped', None):
            return []
    return sorted(addresses, key=lambda v: ':' in v)


def _open(host, addresses, timeout):
    """Pin the destination checked above, preserve TLS name checks and configured proxies."""
    proxy = getproxies().get('https')
    if proxy and not proxy_bypass(host):
        p = urlsplit(proxy)
        if p.scheme != 'http' or p.username or p.password or not p.hostname:
            raise ValueError('proxy')
        conn = http.client.HTTPSConnection(p.hostname, p.port or 80, timeout=timeout,
                                           context=ssl.create_default_context())
        conn.set_tunnel(host, 443)
        return conn
    conn = http.client.HTTPSConnection(host, 443, timeout=timeout, context=ssl.create_default_context())
    conn._create_connection = lambda _, *a, **kw: socket.create_connection((addresses[0], 443), *a, **kw)
    return conn


def _pace(host):
    with _THROTTLE:
        now = time.monotonic()
        if _RETRY.get(host, 0) > now:
            return False
        delay = 1.5 if host in ('api.openalex.org', 'api.semanticscholar.org') else (
            .80 if host in ('api.crossref.org', 'doi.org') else .48)
        at = max(now, _LAST.get(host, 0) + delay)
        _LAST[host] = at
    if at > now:
        time.sleep(at - now)
    return True


@dataclass(frozen=True)
class Read:
    url: str
    state: str
    final: str = ''
    kind: str = ''
    sha: str = ''
    size: int = 0
    checked: int = 0
    charset: str = ''


class Fetcher:
    """Use one per batch. The on-disk cache is shared across batches and subjects."""
    def __init__(self, root, *, offline=False, refresh=False, budget=100, timeout=12, stop=None):
        self.root = Path(root)
        self.offline = offline
        self.refresh = refresh
        self.remaining = budget
        self.timeout = timeout
        self.stop = stop or threading.Event()
        self.usage = Counter()
        self.seen = {}
        self.bundles = {}
        self.bundle_budget = work_archive.MAX_BUNDLE
        self.lock = threading.Lock()
        self.locks = [threading.Lock() for _ in range(97)]

    def path(self, r):
        if not re.fullmatch('[0-9a-f]{64}', r.sha):
            raise ValueError('digest')
        return self.root / 'blobs' / r.sha[:2] / (r.sha + ('.pdf' if r.kind == 'pdf' else '.bin'))

    def allow_archive(self, item):
        """Only bounded inert files listed by a verified public archive record."""
        if not work_archive.permitted(item.url, item.name, item.size, item.checksum):
            return False
        with self.lock:
            expected = (item.size, item.checksum)
            if item.url in self.bundles:
                return self.bundles[item.url] == expected
            if not self.offline and item.size > self.bundle_budget:
                return False
            self.bundles[item.url] = expected
            self.bundle_budget -= item.size
        return True

    def body(self, r):
        if r.kind == 'bundle':
            raise ValueError('streamed archive')
        path = self.path(r)
        if path.stat().st_size != r.size or r.size > (ARCHIVE_LIMIT if r.kind == 'archive' else PDF_LIMIT):
            raise ValueError('size')
        data = path.read_bytes()
        if digest(data) != r.sha:
            raise ValueError('digest')
        return data

    def _cached(self, url, path, allowed):
        try:
            r = Read(**json.loads(path.read_text('utf8')))
            if r.url != url or (r.final and (r.final != clean_url(r.final) or not allowed(r.final))):
                return None
            if r.state == 'ok':
                if r.kind == 'bundle':
                    if not work_archive.cached(self, r, self.bundles.get(url)):
                        return None
                elif url in self.bundles:
                    return None
                else:
                    self.body(r)
            if self.offline or (not self.refresh and time.time() - r.checked < (
                    90 * 86400 if r.kind in ('pdf', 'data', 'archive', 'bundle') else 7 * 86400 if r.state == 'ok' else
                    86400 if r.state in ('http_403', 'http_404', 'http_202') else 1200)):
                return r
        except (OSError, TypeError, ValueError, AttributeError):
            pass
        return None

    def get(self, value, *, hosts=()):
        url = clean_url(value)
        def allowed(v):
            host = urlsplit(v).hostname
            return host_in(host) or host in hosts
        if not url or not allowed(url):
            return Read(url, 'restricted')
        key = digest(url)
        with self.locks[int(key[:6], 16) % len(self.locks)]:
            prev = self.seen.get(url)
            if prev and (not prev.final or allowed(prev.final)):
                return prev
            path = self.root / 'reads' / (key + '.json')
            if r := self._cached(url, path, allowed):
                self.seen[url] = r
                self.usage['cached'] += 1
                return r
            if self.offline:
                return Read(url, 'uncached')
            with self.lock:
                if self.remaining <= 0 or self.stop.is_set():
                    return Read(url, 'deferred')
                self.remaining -= 1
            r = self._read(url, allowed)
            self.usage[r.state] += 1
            self.seen[url] = r
            if r.state not in ('deferred', 'throttled'):
                # A temporary failure never erases the last usable copy.
                if r.state != 'ok' and path.is_file():
                    try:
                        old = Read(**json.loads(path.read_text('utf8')))
                        if old.state == 'ok' and old.url == url:
                            save_json(path.with_suffix('.last'), vars(r))
                            return r
                    except (OSError, ValueError, TypeError):
                        pass
                save_json(path, vars(r))
            return r

    def _read(self, url, allowed):
        target = url
        temporary = None
        now = int(time.time())
        def fail(state):
            return Read(url, state, target, checked=now)
        try:
            for _ in range(MAX_REDIRECTS + 1):
                if self.stop.is_set():
                    return fail('deferred')
                p = urlsplit(temporary or target)
                host = p.hostname
                cooldown = self.root / 'cooldown' / (digest(host) + '.json')
                if cooldown.is_file():
                    try:
                        until = int(json.loads(cooldown.read_text('utf8'))['until'])
                        if 0 < until - time.time() <= 86400:
                            return fail('throttled')
                    except (KeyError, OSError, ValueError, TypeError):
                        pass
                if not _pace(host):
                    return fail('throttled')
                ips = _addresses(host)
                if not ips:
                    return fail('restricted')
                # File servers may prepare a PDF or a public dataset on demand.
                # Keep landing pages on the shorter timeout. Bound the slower
                # file path as well, and never extend an explicit fast probe.
                file_path = re.search(r'(?i)(?:/pdf/|/files/|/fulltextxml$|\.(?:pdf|docx|xlsx|zip)$)', p.path)
                if url in self.bundles:
                    file_path = True
                timeout = max(self.timeout, 55) if file_path and self.timeout >= 10 else self.timeout
                conn = _open(host, ips, timeout)
                try:
                    resume = work_archive.offset(self, url, self.bundles.get(url))
                    conn.request('GET', p.path + ('?' + p.query if p.query else ''), headers={
                        **({'Range': 'bytes=' + str(resume) + '-'} if resume else {}),
                        'User-Agent': 'AI4S-Academic-Research/1.0',
                        'Accept': ('application/json' if host == 'pub.orcid.org' or host.startswith('api.') and host != 'api.github.com' else
                                   'text/html,application/pdf,application/xhtml+xml,application/json,text/csv,*/*;q=0.2'),
                        'Accept-Encoding': 'identity', 'Connection': 'close',
                    })
                    with conn.getresponse() as response:
                        status = response.status
                        if status in (301, 302, 303, 307, 308):
                            loc = response.getheader('Location')
                            if temporary or url in self.bundles:
                                return fail('redirect_blocked')
                            temporary = _figshare_download(target, loc) or _publisher_download(target, loc)
                            if temporary:
                                continue
                            new = clean_url(urljoin(target, loc)) if loc else ''
                            if not new or not allowed(new):
                                return fail('redirect_blocked')
                            target = new
                            continue
                        if status == 206 and resume:
                            end = self.bundles[url][0]
                            if response.getheader('Content-Range') != f'bytes {resume}-{end-1}/{end}':
                                return fail('digest_mismatch')
                        elif status != 200:
                            if status == 429:
                                delay = response.getheader('Retry-After') or ''
                                retry = min(86400, int(delay) if delay.isdigit() and len(delay) < 8 else 3600)
                                with _THROTTLE:
                                    _RETRY[host] = time.monotonic() + retry
                                save_json(cooldown, dict(until=int(time.time()) + retry))
                            return fail('http_' + str(status))
                        if response.getheader('Content-Encoding', 'identity').lower() not in ('identity', ''):
                            return fail('encoding')
                        mime = response.headers.get_content_type().lower()
                        n = int(response.getheader('Content-Length') or 0)
                        if url in self.bundles:
                            return work_archive.receive(self, fail('incomplete'), response, n,
                                                        self.bundles[url], timeout,
                                                        resume if status == 206 else 0)
                        if n > ARCHIVE_LIMIT:
                            return fail('oversize')
                        head = response.read(2048)
                        kind = _kind(head, mime, p.path)
                        if not kind:
                            return fail('unsupported')
                        limit = PDF_LIMIT if kind == 'pdf' else ARCHIVE_LIMIT if kind == 'archive' else PAGE_LIMIT
                        if n > limit:
                            return fail('oversize')
                        data = bytearray(head)
                        deadline = time.monotonic() + timeout * 3
                        while len(data) <= limit:
                            if self.stop.is_set():
                                return fail('deferred')
                            if time.monotonic() > deadline:
                                return fail('timeout')
                            chunk = response.read(1024 * 128)
                            if not chunk:
                                break
                            data.extend(chunk)
                        if len(data) > limit:
                            return fail('oversize')
                        if (n and len(data) != n) or (kind == 'pdf' and b'%%EOF' not in data[-8192:]):
                            return fail('truncated')
                        charset = str(response.headers.get_content_charset() or '')[:32]
                        r = Read(url, 'ok', target, kind, digest(bytes(data)), len(data), now, charset)
                        atomic(self.path(r), data)
                        return r
                finally:
                    conn.close()
            return fail('redirect_loop')
        except ssl.SSLError:
            return fail('tls')
        except TimeoutError:
            return fail('timeout')
        except socket.gaierror:
            return fail('dns')
        except (OSError, http.client.HTTPException, ValueError, UnicodeError):
            return fail('network')


def _kind(head, mime, path):
    buf = head.lstrip(b'\xef\xbb\xbf \t\r\n')
    if buf.startswith(b'%PDF-'):
        return 'pdf'
    if buf.startswith(b'PK\x03\x04') and ('zip' in mime or 'openxmlformats' in mime or
            mime == 'application/octet-stream' or re.search(r'\.(zip|docx|xlsx)(?:/content)?$', path, re.I)):
        return 'archive'
    if not buf or b'\x00' in buf or buf.startswith((b'MZ', b'PK\x03\x04', b'\x7fELF')):
        return ''
    if buf.startswith((b'{', b'[')) and ('json' in mime or path.lower().endswith('.json')):
        return 'json'
    if path.endswith('.xml') and (buf.startswith((b'<!DOCTYPE article', b'<?xml', b'<article'))):
        return 'html'
    if buf.startswith(b'<') and ('html' in mime or 'xml' in mime or b'<html' in buf.lower()):
        return 'html'
    if (mime in ('text/csv', 'text/tab-separated-values') or
            (mime in ('text/plain', 'application/octet-stream') and path.lower().endswith(('.tsv', '.csv')))):
        return 'data'
    if mime == 'text/plain' and path.lower().endswith(('.txt', '.md')):
        return 'text'
    return ''
