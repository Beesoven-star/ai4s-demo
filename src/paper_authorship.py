"""Preserve authorship as reported by publication sources, never from flat lists."""

from collections import Counter
import re
import unicodedata
from urllib.parse import urlsplit


FIELDS = ('authorships', 'authorship_sources', 'authorship_complete')
OPENALEX_AUTHOR = re.compile(r'(?:https://openalex\.org/)?(A[1-9][0-9]*)')


def strings(values):
    if not isinstance(values, (list, tuple)):
        return []
    clean = []
    for value in values:
        if not isinstance(value, str):
            continue
        # Publisher affiliation strings occasionally carry e-mail footnotes.
        value = re.sub(r'\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b', '', value, flags=re.I)
        value = ' '.join(value.split()).strip(' ,;')
        if value and value not in clean:
            clean.append(value)
    return clean


def name_key(name):
    name = unicodedata.normalize('NFKC', name).casefold()
    if name.count(',') == 1:
        family, given = name.split(',')
        name = given + ' ' + family
    return ''.join(char for char in name if char.isalnum())


def is_public_link(url):
    parts = urlsplit(url)
    return parts.scheme in ('https', 'http') and bool(parts.hostname) and not parts.username and not parts.password


def normalize(record):
    rows = []
    entries = record.get('authorships')
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        names = strings([entry.get('name')])
        if not names:
            continue
        row = {'name': names[0], 'affiliations': strings(entry.get('affiliations'))}
        for field in ('first', 'co_first', 'corresponding', 'affiliation_conflict', 'affiliation_partial', 'first_conflict'):
            if entry.get(field) is True:
                row[field] = True
        if entry.get('author_id_conflict') is True:
            row['author_id_conflict'] = True
        elif isinstance(identity := entry.get('openalex_author_id'), str):
            if match := OPENALEX_AUTHOR.fullmatch(identity):
                row['openalex_author_id'] = match[1]
        rows.append(row)
    if not rows:
        return {}
    sources = []
    entries = record.get('authorship_sources')
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        label, url = entry.get('label'), entry.get('url')
        if isinstance(label, str) and label.strip() and isinstance(url, str):
            try:
                if is_public_link(url) and {'label': label.strip(), 'url': url} not in sources:
                    sources.append({'label': label.strip(), 'url': url})
            except ValueError:
                continue
    if not sources:
        return {}
    return {'authorships': rows, 'authorship_sources': sources,
            'authorship_complete': record.get('authorship_complete') is True}


def byline(rows, label, url, *, complete=True):
    return normalize({'authorships': rows, 'authorship_sources': [{'label': label, 'url': url}],
                      'authorship_complete': complete})


def crossref(record, url):
    rows = []
    for author in record.get('author') or []:
        if not isinstance(author, dict):
            continue
        name = ' '.join(value for key in ('given', 'family') if isinstance(value := author.get(key), str)).strip()
        rows.append({'name': name or author.get('name'), 'first': author.get('sequence') == 'first',
                     'corresponding': author.get('corresponding') is True or author.get('is-corresponding') is True,
                     'affiliations': [entry.get('name') for entry in author.get('affiliation') or []
                                      if isinstance(entry, dict)]})
    return byline(rows, 'Crossref 出版元数据', url)


def openalex(record):
    rows = []
    for entry in record.get('authorships') or []:
        if not isinstance(entry, dict):
            continue
        author = entry.get('author') or {}
        names = [org.get('display_name') for org in entry.get('institutions') or [] if isinstance(org, dict)]
        raw = strings(entry.get('raw_affiliation_strings'))
        raw_name = entry.get('raw_author_name') or ''
        display_name = author.get('display_name') or ''
        identity = author.get('id') if raw_name and name_key(raw_name) == name_key(display_name) else None
        rows.append({'name': entry.get('raw_author_name') or author.get('display_name'),
                     'openalex_author_id': identity,
                     'affiliations': raw or names, 'first': entry.get('author_position') == 'first',
                     'corresponding': entry.get('is_corresponding') is True})
    truncated = record.get('is_authors_truncated', len(rows) >= 100)
    return byline(rows, 'OpenAlex 逐作者署名', record['id'], complete=not truncated)


def merge(primary, secondary):
    """Enrich only uniquely matching full names within the same publication."""
    main, extra = normalize(primary), normalize(secondary)
    if not main or not extra:
        return main or extra
    if not main['authorship_complete'] and extra['authorship_complete']:
        main, extra = extra, main
    anchor, more = main['authorships'], extra['authorships']
    keys = Counter(name_key(row['name']) for row in anchor)
    secondary_keys = Counter(name_key(row['name']) for row in more)
    matches = {name_key(row['name']): row for row in more if secondary_keys[name_key(row['name'])] == 1}
    changed = False
    first_main = {name_key(row['name']) for row in anchor if row.get('first')}
    first_more = {name_key(row['name']) for row in more if row.get('first')}

    def institutions(row):
        return {name_key(value) for value in row['affiliations']}

    for row in anchor:
        key = name_key(row['name'])
        other = matches.get(key)
        if not other or keys[key] != 1:
            continue
        previous = dict(row)
        own_id, other_id = row.get('openalex_author_id'), other.get('openalex_author_id')
        if row.get('author_id_conflict') or other.get('author_id_conflict') or (own_id and other_id and own_id != other_id):
            row.pop('openalex_author_id', None)
            row['author_id_conflict'] = True
        elif other_id:
            row['openalex_author_id'] = other_id
        own, added = institutions(row), institutions(other)
        if not row.get('affiliation_conflict'):
            if other.get('affiliation_conflict'):
                row['affiliations'] = []
                row['affiliation_conflict'] = True
            elif not own or (own < added and not other.get('affiliation_partial')):
                row['affiliations'] = other['affiliations']
                if other.get('affiliation_partial'):
                    row['affiliation_partial'] = True
                else:
                    row.pop('affiliation_partial', None)
            elif added and not (own <= added or added <= own) and not other.get('affiliation_partial'):
                row['affiliations'] = []
                row['affiliation_conflict'] = True
        if row.get('affiliation_conflict'):
            row.pop('affiliation_partial', None)
        if other.get('corresponding'):
            row['corresponding'] = True
        if other.get('co_first'):
            row['co_first'] = True
        disagreement = first_main and first_more and first_main != first_more and key in first_main | first_more
        if disagreement or other.get('first_conflict'):
            row.pop('first', None)
            row['first_conflict'] = True
        elif other.get('first') and not row.get('first_conflict'):
            row['first'] = True
        changed |= previous != row
    if not main['authorship_complete']:
        for row in more:
            if name_key(row['name']) not in keys:
                anchor.append(row)
                changed = True
    if changed:
        main['authorship_sources'] = [*main['authorship_sources'],
                                     *(source for source in extra['authorship_sources']
                                       if source not in main['authorship_sources'])]
    return main
