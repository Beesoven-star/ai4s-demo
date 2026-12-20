"""Cross-check a candidate publication and give credit only to the evidenced bylines."""
from collections import Counter
from datetime import date
import hashlib
from html import unescape
import json
import re
import unicodedata
from urllib.parse import quote

from src import discovery, ic_topic_scope, judgment_verification, paper_authorship


def clean(value):
    if not isinstance(value, str):
        return ''
    return ' '.join(unescape(re.sub(r'<[^>]+>', ' ', value)).split())


def key(value):
    return judgment_verification._key(unicodedata.normalize('NFKC', clean(value)))


def identifier(url, prefix):
    match = re.fullmatch(r'https://openalex\.org/(' + prefix + r'[1-9]\d*)', url or '')
    return match[1] if match else ''


def doi_of(value):
    match = re.fullmatch(r'(?:https://doi\.org/)?(10\.\d{4,9}/[a-z0-9._()/;:+-]{1,180})',
                         value.strip().casefold() if isinstance(value, str) else '')
    return match[1] if match and '..' not in match[1] else ''


def abstract_of(work):
    index = work.get('abstract_inverted_index') or {}
    if not isinstance(index, dict):
        return ''
    words = [(i, word) for word, positions in index.items() if isinstance(positions, list)
             for i in positions if type(i) is int and 0 <= i < 3000]
    return clean(' '.join(w for _, w in sorted(words)))[:4500]


def _unit_variants(entry):
    """Crossref may split a single affiliation into department, name and place."""
    name = clean(entry.get('name'))
    if not name:
        return set()
    def parts(field):
        values = entry.get(field, [])
        return [clean(v) for v in values] if isinstance(values, list) else [clean(values)]
    dept, place = parts('department'), parts('place')
    # No removal of internal words, approximate name matching or city-only matches.
    return {key(' '.join(seq)) for seq in ([name], [name, *place], [*dept, name], [*dept, name, *place])}


def _cross_name(entry):
    return clean(' '.join(clean(entry.get(field)) for field in ('given', 'family'))) or clean(entry.get('name'))


def unit_in_byline(name, raw, *, allow_article=False):
    parts=raw.split(',')
    if key(name) in {key(s) for s in parts}:
        return True
    if not allow_article or len(key(name))<10:
        return False
    # Registry names may omit a leading "The". Parenthesized campuses
    # still have to appear in full, even if separated by a comma.
    def norm(s):
        return key(re.sub(r'^the\s+', '', s.strip(), flags=re.I))
    if norm(name) in {norm(p) for p in parts}:
        return True
    return bool('(' in name and name.rstrip().endswith(')') and norm(name) in {
        norm(' '.join(pair)) for pair in zip(parts,parts[1:])})


def _bylines(work, cross, *, domestic=True, target_unit=''):
    bylines, authors = work.get('authorships') or [], cross.get('author') or []
    names = [clean(a.get('raw_author_name')) or clean(a.get('author', {}).get('display_name')) for a in bylines]
    targets = [key(_cross_name(b)) for b in authors]
    counts = Counter(key(name) for name in names)
    result = []
    for i, (a, name) in enumerate(zip(bylines, names)):
        token = key(name)
        if not token or len(name) > 100 or counts[token] != 1 or targets.count(token) != 1:
            continue
        j = targets.index(token)
        b = authors[j]
        first = i == j == 0 and a.get('author_position') == 'first' and b.get('sequence') == 'first'
        raw = [clean(v) for v in a.get('raw_affiliation_strings') or [] if clean(v)]
        affiliations = b.get('affiliation') or []
        if not raw or len(raw) != len(affiliations) or (not target_unit and len(raw) != 1):
            continue
        matched = [[j for j, field in enumerate(affiliations) if key(label) in _unit_variants(field)]
                   for label in raw]
        if any(len(link) != 1 for link in matched) or len({link[0] for link in matched}) != len(raw):
            continue
        if domestic and set(a.get('countries') or []) != {'CN'}:
            continue
        # A school and its parent academy can share a single complete byline.
        # Resolve only the requested ID when its full name is an explicit
        # component, after checking the complete set of publisher affiliations.
        units = {(identifier(u.get('id'), 'I'), label): clean(u.get('display_name'))
                 for u in a.get('institutions') or [] for label in raw
                 if (not domestic or u.get('country_code') == 'CN') and identifier(u.get('id'), 'I') and
                 unit_in_byline(clean(u.get('display_name')), label, allow_article=bool(target_unit)
                                and identifier(u.get('id'), 'I')==target_unit)}
        if target_unit and any(x[0] == target_unit for x in units):
            units = {k: v for k, v in units.items() if k[0] == target_unit}
        if len(units) != 1:
            continue
        (unit_id, exact_label), unit_name = next(iter(units.items()))
        author = a.get('author') or {}
        oid = (author.get('orcid') or '').split('/')[-1]
        publisher_oid = (b.get('ORCID') or '').split('/')[-1]
        if oid and publisher_oid and oid != publisher_oid:
            continue
        # An exact paper byline is sufficient for a paper author group. Following
        # an author profile is stricter, as a registry may have conflated names.
        external = identifier(author.get('id'), 'A')
        if (key(author.get('display_name')) != token or len(set(author.get('observed_orcids') or [])) > 1
                or sum(row.get('author', {}).get('id') == author.get('id') for row in bylines) != 1):
            external = ''
        result.append({'name': name, 'unit': exact_label, 'unitId': unit_id, 'organization': unit_name,
                       **({'allUnits': raw} if len(raw) > 1 else {}),
                       'first': first, 'external': external})
    return result


def verify_metadata(work, cross, today, *, domestic=True, target_unit=''):
    """These indexes can share publisher metadata. No independent replication is implied."""
    doi, title = doi_of(work.get('doi')), clean(work.get('title'))
    if (not doi or not identifier(work.get('id'), 'W') or work.get('is_retracted') is not False
            or cross.get('type') not in ('journal-article', 'proceedings-article')
            or cross.get('update-to') or cross.get('updated-by') or work.get('is_paratext')):
        return None, '出版状态不符合要求'
    if (doi_of(cross.get('DOI')) != doi or not key(title)
            or key(title) != key((cross.get('title') or [''])[0])):
        return None, '题名或 DOI 不一致'
    published = ((cross.get('published') or {}).get('date-parts') or [[]])[0]
    if not published or len(published) > 3 or not all(type(i) is int for i in published):
        return None, '出版日期不完整'
    try:
        day = date(*(published + [1] * (3 - len(published))))
        indexed = date.fromisoformat(work.get('publication_date') or '')
    except (TypeError, ValueError):
        return None, '出版日期不完整'
    if day > today or indexed > today or day.year != indexed.year:
        return None, '出版日期待核对'
    people = _bylines(work, cross, domestic=domestic, target_unit=target_unit)
    abstract = abstract_of(work)
    if len(abstract) < 80:
        return None, '没有可核对的科研摘要'
    return {'doi': doi, 'url': 'https://doi.org/' + doi, 'title': title,
            'date': day.isoformat() if len(published) == 3 else str(day.year),
            'abstract': abstract, 'venue': clean((cross.get('container-title') or [''])[0]) or '论文',
            'kind': cross['type'], 'openalex': work['id'], 'people': people,
            'updates': [], 'complete': len(people) == len(cross['author']) == len(work['authorships'])
            and not work.get('is_authors_truncated')}, ''


def verify(work, cross, today):
    report, reason = verify_metadata(work, cross, today)
    if not report:
        return None, reason
    first = next((a for a in report['people'] if a['first']), None)
    if not first:
        return None, '第一作者或署名单位未能交叉核实'
    group = [p for p in report['people'] if p['unitId'] == first['unitId'] and key(p['unit']) == key(first['unit'])]
    if len(group) < 2:
        return None, '同单位共同署名不足两人'
    return {**report, 'group': group}, ''


def _paper(report, topic):
    rows = [{'name': p['name'], 'first': p['first'], 'affiliations': p.get('allUnits') or [p['unit']],
             'openalex_author_id': p['external']} for p in report['people']]
    journal = report['kind'] == 'journal-article'
    return {'content_type': 'paper', 'doi': report['doi'], 'title': report['title'], 'url': report['url'],
            'published_at': report['date'], 'source': 'OpenAlex · Crossref', 'venue_name': report['venue'],
            'venue_type': 'journal' if journal else 'conference', 'topics': [topic] if topic else [],
            'publication_status': 'journal_metadata' if journal else 'conference_metadata',
            'abstract_text': report['abstract'], 'summary': report['abstract'], 'summary_kind': 'source',
            'verification_note': '任务检索。核对 DOI、题名、出版年及所列作者的论文署名单位。摘要来自 OpenAlex，未核验任务指标。',
            'authors': [p['name'] for p in report['people']],
            'authorships': rows, 'authorship_complete': report['complete'],
            'authorship_sources': [{'url': report['openalex'], 'label': 'OpenAlex 逐作者署名'},
                                   {'url': crossref_url(report['doi']), 'label': 'Crossref 出版元数据'}]}


def crossref_url(doi):
    return 'https://api.crossref.org/works/' + quote(doi, safe='/')


def _owner(cards, report):
    """Never attach results just because the authors share a school or a surname."""
    doi = 'doi:' + report['doi']
    existing = [card for card in cards.values() if card['kind'] == 'team' and (
        any(doi in ic_topic_scope.source_keys(s.get('url', '')) for s in card.get('sources', {}).values())
        or any(key(r['title']) == key(report['title']) for r in card.get('results', [])))]
    if existing:
        return None
    group = report['group']
    lead = group[0]
    # Reuse a group only when two profile IDs, both names and the exact
    # affiliation recur in a single earlier publication, including the lead.
    ids = {(p['external'], key(p['name'])) for p in group if p['external']}
    prior = [c for c in cards.values() if c.get('paperGroup') and lead['external'] and
             c['paperGroup']['unitId'] == lead['unitId'] and key(c['paperGroup']['unit']) == key(lead['unit'])
             and c['paperGroup']['lead'] == lead['external'] and
             len(ids.intersection((a['external'], key(a['name'])) for a in c['paperGroup']['members'])) >= 2]
    if prior:
        return prior[0] if len(prior) == 1 else None
    schools = [c for c in cards.values() if c['kind'] == 'institution' and c.get('externalId') == lead['unitId']
               and key(lead['organization']) in {key(n) for n in [c['name'], *c.get('aliases', [])]}]
    school = schools[0] if len(schools) == 1 else None
    name = school['name'] if school else lead['organization']
    if not school:
        # Display a local translation from a bilingual faculty alias only. It
        # does not establish the lab, create a parent link or assign membership.
        labels = {match[1] for c in cards.values() if c['kind'] == 'institution'
                  and (match := re.fullmatch(r'(.+?大学)[^大学]+学院', c['name']))
                  and any(key(a.split(',')[-1]) == key(name) for a in c.get('aliases', []))}
        if len(labels) == 1:
            name = next(iter(labels))
    identity = 'paper-group-' + hashlib.sha256(report['doi'].encode()).hexdigest()[:16]
    if identity in cards:
        return None
    label = name + ' · ' + lead['name'] + ' 等论文作者组'
    if any(c['name'] == label for c in cards.values()):
        label = name + ' · ' + lead['name'] + ' 等（' + report['date'][:4] + ' 年论文作者组）'
    return {'id': identity, 'kind': 'team', 'name': label, 'aliases': [], 'country': 'CN',
            'city': school.get('city', '') if school else '', 'affiliation': name,
            **({'parentId': school['id']} if school else {}),
            'unitType': (school or {}).get('unitType', ''), 'sources': {}, 'identitySources': [],
            'topics': [], 'results': [], 'paperGroup': {'unitId': lead['unitId'], 'unit': lead['unit'],
                'lead': lead['external'], 'members': [{'name': p['name'], 'external': p['external']} for p in group]},
            'summary': '按公开论文署名归组。仅确认论文发表时共同署名，当前成员、具体分工与承担条件待核实。'}


def _link_preprint(db, raw, report):
    """An exact title alone cannot connect two publications. Require the entire ordered byline."""
    candidates = [json.loads(row[0]) for row in db.execute(
        "SELECT payload FROM discovery_items WHERE content_type='paper' AND title=? COLLATE NOCASE",
        (report['title'],))]
    if not candidates:
        return True
    if len(candidates) != 1 or not report['complete']:
        return False
    prior = candidates[0]
    if (prior.get('venue_type') != 'preprint' or prior.get('doi') or not prior.get('arxiv_id')
            or not prior.get('authorship_complete')):
        return False
    names = [paper_authorship.name_key(a['name']) for a in prior.get('authorships', [])]
    if (len(names) != len(set(names)) or names != [paper_authorship.name_key(p['name']) for p in report['people']]
            or any(a.get('author_id_conflict') or a.get('affiliation_conflict')
                   or (a.get('openalex_author_id') and p['external'] and a['openalex_author_id'] != p['external'])
                   for a, p in zip(prior['authorships'], report['people']))):
        return False
    raw['arxiv_id'] = prior['arxiv_id']
    return True


def save_publication(db, raw, report):
    """Shared DOI, removal and preprint checks within the caller's transaction."""
    aliases = ('paper:doi:' + report['doi'], 'paper:url:' + report['url'])
    previous = db.execute('SELECT DISTINCT i.payload FROM discovery_items i JOIN discovery_aliases a '
                          'ON i.id=a.item_id WHERE a.identity_key IN (?,?)', aliases).fetchall()
    if len(previous) > 1 or any(key(json.loads(r[0])['title']) != key(report['title']) for r in previous):
        return None, '已有资料与题录冲突'
    if not previous and not _link_preprint(db, raw, report):
        return None, '同题论文版本关系待核对'
    if previous and (prior_id := json.loads(previous[0][0]).get('arxiv_id')):
        raw['arxiv_id'] = prior_id
    status = discovery.upsert_in_transaction(db, [raw], 'collected')
    if status.get('skipped_removed'):
        return None, '保留原有移除决定'
    return {'title': report['title'], 'url': report['url'], 'added': bool(status['inserted']),
              'linkedPreprint': bool(raw.get('arxiv_id')) and not previous,
              'updated': bool(status['updated'])}, ''


def save(db, cards, report, topic, day):
    """The caller holds one transaction spanning the paper and subject libraries."""
    result, reason = save_publication(db, _paper(report, topic), report)
    if not result:
        return None, reason
    result.update(via=report['via'], members=len(report['group']))
    card = _owner(cards, report)
    if not card:
        return result, ''
    group = report['group']
    names = '、'.join(p['name'] for p in group[:3]) + ('等' if len(group) > 3 else '')
    role = names + ' 共同署名。论文署名单位为 ' + group[0]['unit'] + '。'
    for field, title, url in [('openalex', 'OpenAlex 作者及单位', report['openalex']),
                              ('crossref', 'Crossref 论文署名', crossref_url(report['doi']))]:
        source = field + '-' + report['doi']
        card['sources'][source] = {'url': url, 'title': title}
        if source not in card['identitySources']:
            card['identitySources'].append(source)
    summary = {'evidence': role, 'boundary': '依据论文摘要与共同署名。无法据此确认个人分工、当前团队和本任务指标。'}
    judgment_verification._save(db, report, card, role, topic, day, summary=summary)
    cards[card['id']] = card
    return {**result, 'id': card['id'], 'name': card['name'], 'status': report['updates'][-1]['status']}, ''
