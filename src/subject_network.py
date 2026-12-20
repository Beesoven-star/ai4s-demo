"""Bounded public metadata and HTML reads for one research subject.

URLs come from a stored citation, a registry or a link on a checked page.
No endpoint accepts arbitrary URLs or request headers from the UI.
"""
from collections import Counter
from http.client import HTTPException
from ipaddress import ip_address
import json
import math
import posixpath
import re
import socket
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, build_opener

from src.campus_evidence import _NoRedirect

API_HOSTS = {'api.openalex.org': 'OpenAlex', 'api.crossref.org': 'Crossref', 'pub.orcid.org': 'ORCID'}
MAX_REQUESTS = {'OpenAlex': 6, 'Crossref': 6, 'ORCID': 1, '网站': 15}
_INTERVALS = {'OpenAlex': .25, 'Crossref': .65, 'ORCID': .5, '网站': .35}
_gate = threading.Lock()
_last = {}


def public_url(value):
    """Only public, credential-free HTTPS pages. Validate again on every redirect."""
    if not isinstance(value, str) or len(value) > 520 or re.search(r'[\s\\\x00-\x1f]', value):
        return ''
    try:
        u = urlsplit(value)
        host = u.hostname or ''
        if (u.scheme not in ('https', 'http') or u.netloc.lower() != host or
                not re.fullmatch(r'(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,24}', host) or
                host.endswith(('.local', '.internal', '.localhost', '.onion', '.test', '.invalid'))):
            return ''
        path = posixpath.normpath('/' + u.path.lstrip('/'))
        if u.path.endswith('/') and path != '/':
            path += '/'
        if (not (path + u.query).isascii() or re.search(
                r'login|logout|signout|/admin|/manage/|download|(?:password|session|token|key)=|'
                r'\.(?:jpg|jpeg|png|pdf|docx?|xlsx?|zip|rar|gif|mp4|js|xml|css)$', path + '?' + u.query if u.query else path, re.I)):
            return ''
        return urlunsplit(('https', host, path, u.query, ''))
    except (ValueError, UnicodeError):
        return ''


def _public(host):
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return bool(records) and all(ip_address(r[4][0]).is_global and not ip_address(r[4][0]).is_multicast
                                 for r in records)


def _throttle(service, host):
    key = host if service == '网站' else service
    with _gate:
        now = time.monotonic()
        if len(_last) > 400:
            for label in list(_last):
                if _last[label] < now - 20:
                    del _last[label]
        due = max(now, _last.get(key, 0) + _INTERVALS[service])
        _last[key] = due
    if due > now:
        time.sleep(due - now)


class Reader:
    """One subject per reader. Do not write any raw page or sensitive contact data to disk."""

    def __init__(self, timeout=85):
        self.requests = Counter()
        self.failures = Counter()
        self.limited = set()
        self.cache = {}
        self.cost = 0.0
        self.unpriced = 0
        self.deadline = time.monotonic() + timeout
        self.capped = set()

    def usage(self):
        return {'requests': dict(self.requests), 'failed': dict(self.failures),
                'limit': sorted(self.limited), 'capped': sorted(self.capped),
                'openAlexUsd': round(self.cost, 6), 'unpriced': self.unpriced}

    def _observe(self, service, response):
        """Optional in-process quota observation. Never persist response headers."""

    def _read(self, url, service):
        if url in self.cache:
            return self.cache[url]
        if service in self.limited:
            return
        if self.requests[service] >= MAX_REQUESTS[service] or self.deadline <= time.monotonic():
            self.capped.add(service)
            return
        self.cache[url] = None
        host = urlsplit(url).hostname
        web = service == '网站'
        try:
            if web and (not public_url(url) or host in API_HOSTS or not _public(host)):
                self.failures[service] += 1
                return
            _throttle(service, host)
            req = Request(url, headers={'User-Agent': 'AI4S-Academic-Research/1.0',
                                        'Accept': 'text/html' if web else 'application/json'})
            self.requests[service] += 1
            with build_opener(_NoRedirect).open(req, timeout=6 if web else 10) as response:
                self._observe(service, response)
                mime = response.headers.get_content_type()
                if web and mime not in ('text/html', 'application/xhtml+xml'):
                    raise ValueError('non-html')
                data = response.read(1_400_000 if web else 5_000_000)
                result = data if web else json.loads(data)
                if not web and not isinstance(result, dict):
                    raise ValueError('non-object')
                if service == 'OpenAlex':
                    reported = response.headers.get('X-RateLimit-Cost-USD')
                    meta = result.get('meta')
                    if reported is None and isinstance(meta, dict):
                        reported = meta.get('cost_usd')
                    try:
                        amount = float(reported)
                        if not math.isfinite(amount) or amount < 0:
                            raise ValueError()
                        self.cost += amount
                    except (ValueError, TypeError):
                        self.unpriced += 1
                self.cache[url] = result
        except HTTPError as exc:
            if web and exc.code in (301, 302, 303, 307, 308) and exc.headers.get('Location'):
                self.cache[url] = exc.headers['Location']
            else:
                self.failures[service] += 1
                if exc.code == 429:
                    self.limited.add(service)
            exc.close()
        except (OSError, UnicodeError, LookupError, ValueError, HTTPException):
            self.failures[service] += 1
        return self.cache[url]

    def api(self, url):
        parsed = urlsplit(url)
        service = API_HOSTS.get(parsed.netloc)
        if not service or parsed.scheme != 'https':
            raise ValueError('不支持的学术接口')
        return self._read(url, service) or {}

    def html(self, url):
        if target := public_url(url):
            return self._read(target, '网站')
