"""Build the collection queue from public team cards, independently of tasks and indicators."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, replace
import json
import re
from urllib.parse import urlsplit

from src import paper_text
from src.work_fetch import clean_url, digest
from src.work_registry import doi

PIPELINE = 10
GRADES = ('A', 'B')
SCOPES = ('team', 'unit', 'institution')


@dataclass(frozen=True)
class Work:
    subject: str
    name: str
    scope: str
    domestic: bool
    title: str
    url: str
    urls: tuple
    grade: str
    base: str = ''
    team_pages: tuple = ()
    profile_entries: tuple = ()
    lead_revision: str = ''
    known_ids: tuple = ()

    @property
    def key(self):
        identity = [self.subject, self.url, paper_text.title_key(self.title)]
        if self.grade == 'profile':
            identity.append('profile')
        return digest(json.dumps(identity, ensure_ascii=False))

    @property
    def version(self):
        return digest(json.dumps([PIPELINE, asdict(self)], sort_keys=True, ensure_ascii=False))

    @property
    def priority(self):
        return (self.grade not in GRADES, not self.domestic, bool(self.base), self.key)

    def public(self):
        return dict(key=self.key, version=self.version, subject=self.subject, name=self.name,
                    scope=self.scope, domestic=self.domestic, title=self.title, url=self.url,
                    grade=self.grade, base=self.base)


def _profile(team):
    homes, indexes = [], []
    for key in team.get('identitySources', ()):
        source = team.get('sources', {}).get(key, {})
        url = clean_url(source.get('url'))
        if not url or source.get('grade') in ('internal', 'C', 'private'):
            continue
        parsed = urlsplit(url)
        label = source.get('title') or ''
        if re.fullmatch(r'https://openalex.org/W\d{4,14}', url):
            indexes.append(url)
            continue
        if (doi(url) or parsed.hostname in ('openalex.org', 'api.openalex.org', 'api.crossref.org',
                'pubmed.ncbi.nlm.nih.gov', 'pmc.ncbi.nlm.nih.gov', 'arxiv.org')
                or re.search(r'\.(pdf|docx?|zip|pptx?|xlsx?)$', parsed.path, re.I)
                or re.search(r'署名|作者记录|题录|出版方|通讯录|联系方式', label)):
            continue
        if (parsed.path == '/' or key in ('homepage', 'website', 'lab', 'official', 'profile')
                or re.search(r'团队|官网|主页|实验室|成果|项目|研究组|官方|课题组|研究所|研究中心|院系|公司简介|'
                             r'homepage|lab\b|official|research|profile|publication|project', label, re.I)):
            homes.append(url)
    # A work ID is a candidate only. It does not verify a team's authorship.
    return tuple(dict.fromkeys(homes or indexes))[:2]


def _byline_entries(team, approved):
    """Match a public DOI and a separate publication index in the same row.

    Include later bylines even if the first registered work has already
    been approved. Never send local annotations, titles or people to an API.
    """
    keys = team.get('sources') or {}
    seen = set()
    for work in team.get('results') or ():
        name = work.get('title') or ''
        if work.get('grade') != 'C' or not 8 <= len(name) <= 500 or not paper_text.safe(name):
            continue
        sources = [keys[s] for s in work.get('sources', ()) if isinstance(s, str) and s in keys
                   and keys[s].get('grade') not in ('internal', 'private')]
        links = [clean_url(v.get('url')) for v in sources]
        ids = {doi(u) for u in links if u.startswith('https://doi.org/') and doi(u)}
        if len(ids) != 1:
            continue
        pid = next(iter(ids))
        index = next((u for u in links if re.fullmatch(r'https://openalex.org/W\d{4,14}', u)), '')
        if not index:
            index = next((u for u in links if u.startswith('https://api.crossref.org/works/') and doi(u) == pid), '')
        if not index or pid in approved or pid in seen:
            continue
        seen.add(pid)
        yield index, name, pid


def inventory(catalog, cards, domestic, base, *, include_profiles=True):
    """A repeated citation shares a fetch, not an attribution. No notes, contacts or prompts."""
    for identity, card in cards.items():
        team = catalog.get(identity)
        if not team or team.get('collaborationScope') not in SCOPES:
            continue
        name = str(team.get('name') or '').strip()
        if not name or not paper_text.safe(name):
            continue
        homes = _profile(team)
        rows = {}
        for work in card.get('results', ()):
            if work.get('grade') not in GRADES:
                continue
            title = str(work.get('title') or '').strip()
            sources = work.get('sources') or []
            if (not title or len(title) > 600 or not paper_text.safe(title) or not sources
                    or sources[0].get('grade', work['grade']) not in GRADES):
                continue
            primary = clean_url(sources[0].get('url'))
            if not primary:
                continue
            links = [v for s in sources if s.get('grade', work['grade']) in GRADES and (v := clean_url(s.get('url')))]
            if work.get('doi') and (key := doi(work['doi'])):
                links.append('https://doi.org/' + key)
            doc = base.work(work)
            key = (primary, paper_text.title_key(title))
            args = rows.setdefault(key, [title, work['grade'], (doc or {}).get('id', ''), []])
            args[3].extend(links)
        for (primary, _), (title, grade, article, links) in rows.items():
            yield Work(identity, name, team['collaborationScope'], identity in domestic,
                       title, primary, tuple(dict.fromkeys(links))[:12], grade, article,
                       tuple(v for v in homes if urlsplit(v).hostname != 'openalex.org'))
        # Profile and byline sources surface leads, never verified achievements.
        if not include_profiles:
            continue
        approved = {doi(u) for values in rows.values() for u in values[3] if doi(u)}
        entries = tuple(_byline_entries(team, approved))
        # Only declared public identity pages are navigated. Locally linked
        # identifiers are indexed offline, even for a team with other works.
        seeds = [u for u in homes if not rows or (
            urlsplit(u).hostname != 'openalex.org' and all(u != key[0] for key in rows))]
        seeds.extend(url for url, _, _ in entries if url not in seeds)
        if seeds:
            yield Work(identity, name, team['collaborationScope'], identity in domestic,
                       name, seeds[0], tuple(seeds), 'profile', profile_entries=entries,
                       known_ids=tuple(sorted(approved)))


def catalog_bindings(materials):
    index = defaultdict(list)
    for key, row in materials.items():
        if row.get('kind') != 'paper' or not row.get('public_bibliography'):
            continue
        for alias in row.get('keys') or ():
            if alias.startswith(('doi:', 'arxiv:', 'url:')):
                index[alias].append(key)
    return index


def include_leads(works, leads):
    """A new bibliography import immediately requeues just the affected works."""
    by_source, by_title, by_doi = defaultdict(set), defaultdict(set), defaultdict(set)
    for entry in leads:
        checksum = digest(json.dumps(entry, ensure_ascii=False, sort_keys=True))
        if url := clean_url(entry.get('source')):
            by_source[url].add(checksum)
        if title := paper_text.title_key(entry.get('title', '')):
            by_title[title].add(checksum)
        if key := doi(entry.get('doi')):
            by_doi[key].add(checksum)
    for work in works:
        records = set(by_title.get(paper_text.title_key(work.title), ()))
        for url in work.urls:
            records.update(by_source.get(url, ()))
            records.update(by_doi.get(doi(url), ()))
        if records:
            yield replace(work, lead_revision=digest(''.join(sorted(records))))
        else:
            yield work


def due(works, previous, now, *, refresh=False):
    """New and changed links first. Failed hosts back off without blocking new teams."""
    todo = []
    for w in works:
        old = previous.get(w.key)
        new = not old or old.get('version') != w.version
        if not new and not refresh and old.get('next', 0) > now:
            continue
        todo.append(((not new, *w.priority[:3], 0 if new else old.get('checked', 0), w.key), w))
    return [w for _, w in sorted(todo, key=lambda v: v[0])]


def reschedule(row, old, now):
    attempts = int(old.get('failures', 0)) if old and row['version'] == old.get('version') else 0
    states = {a['state'] for a in row['attempts']}
    if states & {'deferred', 'uncached'}:
        seconds = 180
    elif states & {'network', 'timeout', 'http_429', 'http_502', 'http_503', 'dns', 'throttled'}:
        row['failures'] = attempts + 1
        seconds = min(7 * 86400, 3600 * (2 ** min(attempts, 8)))
    else:
        seconds = (30 if row.get('document') else 7) * 86400
    row.update(checked=now, next=now + seconds)
    return row
