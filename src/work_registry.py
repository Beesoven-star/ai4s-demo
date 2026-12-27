"""Identify works before looking for full texts and accompanying material.

Only outgoing lookups are public DOI values and titles returned by registries.
A reference, a related article, and a supplement are different relationships.
"""
from __future__ import annotations

from html import unescape
import re
from urllib.parse import quote, unquote, urlsplit

from src.paper_text import title_key
from src.work_fetch import clean_url

DOI = re.compile(r'(?i)\b10\.\d{4,9}/[a-z0-9._()/-]{2,136}')
_RELATIONS = {
    'is-supplemented-by': 'supplement', 'has-supplement': 'supplement',
    'has-preprint': 'paper', 'is-preprint-of': 'paper', 'is-identical-to': 'paper',
}
_DATA_REL = {
    'issupplementto': 'supplement', 'isdocumentedby': 'supplement',
    'ispreprintof': 'paper', 'isidenticalto': 'paper',
}


def doi(text):
    m = DOI.search(unquote(str(text or '')))
    if not m:
        return ''
    value = m[0].casefold().rstrip('./').removesuffix('.pdf')
    if value.count('(') < value.count(')'):
        value = value.rstrip(')')
    return value if DOI.fullmatch(value) and '..' not in value else ''


def compact_title(value):
    return re.sub(r'\s+', ' ', unescape(re.sub('<[^>]*>', '', str(value or '')))).strip()[:600]


def title_eq(a, b):
    t = title_key(a)
    return len(t) >= 8 and t == title_key(b)


def conference_title_eq(a, b):
    """Allow only a numbered talk prefix before an otherwise identical full title."""
    def strip(value):
        return re.sub(r'^(?:\d{1,2}\.\d{1,2}|[PS]\d{1,2}-\d{1,2})\s+(?=[A-Z])', '', value)
    return title_eq(strip(a), strip(b)) if len(title_key(a)) >= 32 and len(title_key(b)) >= 32 else title_eq(a, b)


def public_urls(d):
    if not d or d != doi(d):
        return {}
    return {
        'crossref': 'https://api.crossref.org/works/' + d,
        'openalex': 'https://api.openalex.org/works/https://doi.org/' + d,
        'publisher': 'https://doi.org/' + d,
        'datacite': 'https://api.datacite.org/dois?query=relatedIdentifiers.relatedIdentifier:' + d,
        's2': 'https://api.semanticscholar.org/graph/v1/paper/DOI:' + d + '?fields=title,externalIds,openAccessPdf'
    }


def lookup_title(title):
    words = ' '.join(re.sub(r'[^\w -]+', ' ', title).split())[:135]
    if len(words) < 20 or len(words.split()) < 4:
        return ''
    return 'https://api.openalex.org/works?filter=title.search:' + quote(words.strip())


def record(d, source, data):
    """Return canonical metadata and candidates. Always recheck the registry ID."""
    if not isinstance(data, dict) or not d or d != doi(d):
        return {}
    result = dict(title='', authors=[], links=[], open=False)

    def link(url, kind, why):
        url = clean_url(url)
        if url and not any(v[0] == url for v in result['links']):
            result['links'].append((url, kind, why))

    if source == 'openalex':
        if doi(data.get('doi')) != d:
            return {}
        result['title'] = compact_title(data.get('title') or data.get('display_name'))
        result['authors'] = [str(a['author']['display_name']) for a in data.get('authorships') or ()
                             if (a.get('author') or {}).get('display_name')]
        result['open'] = bool((data.get('open_access') or {}).get('is_oa'))
        for loc in [data.get('best_oa_location'), *(data.get('locations') or ())]:
            if not loc or not loc.get('is_oa'):
                continue
            link(loc.get('pdf_url'), 'paper', 'openalex')
            landing = loc.get('landing_page_url') or ''
            if not loc.get('pdf_url') and doi(landing) != d:
                link(landing, 'landing', 'openalex')
        pmc = str((data.get('ids') or {}).get('pmcid', ''))
        if pmc and result['open'] and (m := re.search(r'(?:PMC|/)(\d{5,10})/?$', pmc)):
            uid = 'PMC' + m[1]
            link('https://www.ebi.ac.uk/europepmc/webservices/rest/' + uid + '/fullTextXML', 'xml', 'pmc')
            link('https://pmc-oa-opendata.s3.amazonaws.com/metadata/' + uid + '.1.json', 'pmc', 'pmc')
    elif source == 'crossref':
        m = data.get('message') or {}
        if not isinstance(m, dict) or doi(m.get('DOI')) != d:
            return {}
        result['title'] = compact_title((m.get('title') or [''])[0])
        result['authors'] = [' '.join(filter(None, (a.get('given'), a.get('family'))))
                             for a in m.get('author') or () if a.get('family')]
        for relation, rows in (m.get('relation') or {}).items():
            kind = _RELATIONS.get(relation.lower())
            for row in rows if kind else ():
                if row.get('id-type') == 'doi' and (dest := doi(row.get('id'))) and dest != d:
                    link('https://doi.org/' + dest, kind, 'crossref_relation')
        # A Crossref TDM link by itself says nothing about access rights.
        for loc in m.get('link') or ():
            url = loc.get('URL') or ''
            if loc.get('content-type') == 'application/pdf' or re.search(r'/pdf/|\.pdf$', url):
                link(url, 'paper', 'publisher_pdf')
    elif source == 's2':
        ids = data.get('externalIds') or {}
        if doi(ids.get('DOI')) != d:
            return {}
        result['title'] = compact_title(data.get('title'))
        if re.fullmatch(r'\d{4}\.\d{4,5}(?:v\d+)?', str(ids.get('ArXiv', ''))):
            link('https://arxiv.org/pdf/' + ids['ArXiv'], 'paper', 'preprint')
        loc = data.get('openAccessPdf') or {}
        if loc.get('status') not in (None, 'CLOSED'):
            link(loc.get('url'), 'paper', 's2')
    elif source == 'datacite':
        for item in data.get('data') or ():
            a = item.get('attributes') or {}
            for rel in a.get('relatedIdentifiers') or ():
                if (rel.get('relatedIdentifierType') != 'DOI' or
                        doi(rel.get('relatedIdentifier')) != d):
                    continue
                kind = _DATA_REL.get(str(rel.get('relationType')).lower())
                dest = doi(item.get('id'))
                if kind and dest and dest != d:
                    if kind == 'supplement' and (a.get('types') or {}).get('resourceTypeGeneral') == 'Software':
                        kind = 'code'
                    link(a.get('url') or 'https://doi.org/' + dest, kind, 'datacite')
    else:
        return {}
    return result


def preprints(title, data):
    """Title lookup is for discovery only. Verify candidates independently on the PDF."""
    links = []
    for row in data.get('results') or ():
        if not title_eq(row.get('title') or '', title):
            continue
        for loc in row.get('locations') or ():
            url = clean_url(loc.get('pdf_url'))
            if not url or not loc.get('is_oa') or urlsplit(url).hostname != 'arxiv.org':
                continue
            if (url, 'paper', 'title_search') not in links:
                links.append((url, 'paper', 'title_search'))
    return links[:3]


def researcher_urls(crossref, openalex, d):
    """Read only ORCID's public website links, and only for bibliographically linked authors."""
    cr = crossref.get('message') or {}
    if not isinstance(cr, dict) or doi(cr.get('DOI')) != d or doi(openalex.get('doi')) != d:
        return []
    def ident(s):
        m = re.fullmatch(r'(?:https?://orcid\.org/)?(\d{4}-\d{4}-\d{4}-\d{3}[\dX])', str(s or ''))
        return m[1] if m else ''
    names = [ident(a.get('ORCID')) for a in cr.get('author') or ()]
    known = {ident((r.get('author') or {}).get('orcid')) for r in openalex.get('authorships') or ()}
    people = [n for n in names if n and n in known]
    if not people:
        return []
    return ['https://pub.orcid.org/v3.0/' + n + '/researcher-urls'
            for n in dict.fromkeys([people[0], people[-1]])]


def public_profiles(data):
    """Only public university and lab pages. No contact, social or sign-in links."""
    from src.work_fetch import host_in
    hosts = ('edu', 'edu.cn', 'edu.tw', 'edu.hk', 'ac.cn', 'cas.cn', 'edu.sg', 'edu.au',
             'github.io', 'ac.uk', 'ac.jp', 'ac.kr', 'epfl.ch', 'ethz.ch', 'inria.fr')
    result = []
    for entry in data.get('researcher-url') or []:
        if not isinstance(entry, dict) or str(entry.get('visibility')).upper() != 'PUBLIC':
            continue
        url = clean_url((entry.get('url') or {}).get('value'))
        if url and host_in(urlsplit(url).hostname, hosts):
            result.append(url)
    return list(dict.fromkeys(result))[:2]


def crossref_title(citation):
    """Only ASCII titles or acronym expansions extracted from a public article."""
    query = ' '.join(re.sub(r'[^A-Za-z0-9 -]', ' ', citation).split())[:170]
    if len(query) < 16 or len(query.split()) < 3:
        return ''
    return ('https://api.crossref.org/works?query.title=' + quote(query) +
            '&rows=10&select=DOI,title,container-title,type')


def journal_candidates(data, citation, *, headline='', body='', venue_context=''):
    """A partial name requires an identical journal and the full technical phrase."""
    message = data.get('message') or {}
    found, venues = {}, {}
    for article in message.get('items') or ():
        key = doi(article.get('DOI'))
        name = compact_title((article.get('title') or [''])[0])
        if not key or not name:
            continue
        if headline:
            journal = compact_title((article.get('container-title') or [''])[0])
            match = (article.get('type') == 'journal-article' and len(title_key(journal)) >= 8
                     and title_key(journal) in title_key(headline) and title_key(journal) in title_key(body)
                     and title_key(citation) in title_key(name) and len(title_key(citation)) >= 20)
        else:
            match = conference_title_eq(citation, name)
        if match:
            found[key] = name
            venues[key] = compact_title((article.get('container-title') or [''])[0])
    if len(found) > 1 and venue_context:
        def mentioned(v):
            if len(title_key(v)) >= 10 and title_key(v) in title_key(venue_context):
                return True
            return any(re.search(r'(?<![A-Za-z])' + re.escape(code) + r'(?![A-Za-z])', venue_context)
                       for code in re.findall(r'\(([A-Z]{4,12})\)', v))
        chosen = {key: found[key] for key, venue in venues.items() if mentioned(venue)}
        if len(chosen) == 1:
            return chosen
    return found
