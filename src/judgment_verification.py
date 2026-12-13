"""Verify saved online papers against registries, independently of model judgements."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import re
from urllib.parse import quote
from urllib.request import Request, urlopen

from src import research_subjects as store, ic_topic_scope, campus_evidence


def _key(text):
    return re.sub(r'[\W_]', '', text.casefold().replace('&', 'and'))


def _get(url):
    with urlopen(Request(url, headers={'Accept': 'application/json'}), timeout=9) as response:
        return json.loads(response.read(4_000_000))


def _identity(oid, doi, name, unit, profile):
    record = _get('https://pub.orcid.org/v3.0/' + oid + '/record')
    if record['orcid-identifier']['path'] != oid:
        return False
    person = record['person'].get('name') or {}
    family = (person.get('family-name') or {}).get('value', '')
    given = (person.get('given-names') or {}).get('value', '')
    names = {_key(given + family), _key(family + given)}
    if not given or not family or (_key(name) not in names and _key(profile.get('name', '')) not in names):
        return False
    activities = record['activities-summary']
    if not any(x['external-id-type'] == 'doi' and x['external-id-value'].casefold() == doi
               for g in activities['works']['group'] for x in g['external-ids']['external-id']):
        return False
    for kind in ('employment', 'education'):
        for group in (activities.get(kind + 's') or {}).get('affiliation-group', []):
            for entry in group['summaries']:
                org = entry[kind + '-summary']['organization']['name']
                if len(org) > 5 and _key(org) in {_key(part) for part in unit.split(',')}:
                    return True
    return False


def _check(source, anchors):
    report = {'title': source['title'], 'url': source['url'], 'people': [], 'updates': []}
    url = source['url'].lower()
    if not re.fullmatch(r'https://doi.org/10\.\d{4,9}/[-a-z0-9._()/;:]+', url):
        return {**report, 'pending': '缺少可交叉核对的 DOI'}
    doi = url.removeprefix('https://doi.org/')
    try:
        paper = _get('https://api.openalex.org/works/https://doi.org/' + quote(doi))
        cross = _get('https://api.crossref.org/works/' + quote(doi))['message']
        if (paper['doi'].lower() != url or cross['DOI'].lower() != doi or
                not _key(source['title']) == _key(paper['title']) == _key(cross['title'][0])):
            return {**report, 'pending': '题名或 DOI 不一致'}
        index = paper.get('abstract_inverted_index') or {}
        abstract = ' '.join(word for _, word in sorted((i, w) for w, positions in index.items() for i in positions))
        report.update(doi=doi, date='-'.join(str(n).zfill(2) for n in cross['published']['date-parts'][0]),
                      venue=(cross.get('container-title') or ['论文'])[0], abstract=abstract[:3000])
        authors = cross['author']
        for a in paper['authorships'][:16]:
            if set(a.get('countries') or []) != {'CN'}:
                continue
            author = a['author']
            name = author['display_name']
            units = a.get('raw_affiliation_strings') or []
            row = {'name': name, 'unit': ' / '.join(units), 'pending': '作者或逐人署名单位无法唯一交叉核对'}
            report['people'].append(row)
            matches = [b for b in authors if _key(b.get('given', '') + b.get('family', '')) == _key(name)]
            if len(matches) != 1 or len(units) != 1 or not any(
                    _key(x['name']) == _key(units[0]) for x in matches[0].get('affiliation', [])):
                continue
            unit = units[0]
            row['first'] = a.get('author_position') == 'first' and authors[0] == matches[0]
            row['external'] = (author.get('id') or '').split('/')[-1]
            schools = [inst['id'].split('/')[-1] for inst in a.get('institutions', [])
                       if inst.get('type') == 'education' and inst.get('country_code') == 'CN'
                       and re.fullmatch(r'https://openalex.org/I[0-9]+', inst.get('id') or '')]
            if len(schools) == 1:
                row['schoolId'] = schools[0]
            oid = (author.get('orcid') or '').split('/')[-1]
            row['orcidConflict'] = bool(oid)
            if not re.search(r'\b(?:department|school|college|laboratory|lab|institute|research center)\b|学院|研究所|实验室', unit, re.I):
                row['pending'] = '仅核到单位，缺少具体院系或团队和个人身份依据'
                continue
            row['unitVerified'] = True
            if not re.fullmatch(r'(?:\d{4}-){3}\d{3}[\dX]', oid):
                row['pending'] = '已核实论文署名，缺少独立作者标识'
                continue
            row['pending'] = 'ORCID 姓名、机构或论文 DOI 未能同时核实'
            profile = anchors['profiles'].get(oid, {})
            if profile and (_key(profile['byline']) != _key(name) or not _unit_matches(unit, profile['unit'])):
                continue
            try:
                if not _identity(oid, doi, name, unit, profile):
                    continue
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                row['pending'] = 'ORCID 暂无法读取，待重试'
                continue
            row.update(oid=oid, profile=profile, orcidConflict=False)
            row.pop('pending')
        if not report['people']:
            report['pending'] = '没有可逐人核实的国内署名'
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
        return {**report, 'pending': 'OpenAlex 或 Crossref 记录不完整或暂不可用'}
    return report


def _unit_matches(unit, expected):
    return _key(','.join(unit.split(',')[:len(expected.split(','))])) == _key(expected)


def collect(sources):
    anchors = json.loads((store.ROOT / 'resources/ic_identity_anchors.json').read_text(encoding='utf-8'))
    unique = {s['url'].casefold(): s for s in sources if s.get('online')}
    with ThreadPoolExecutor(max_workers=3) as pool:
        reports = list(pool.map(lambda s: _check(s, anchors), list(unique.values())[:6]))
    campus_evidence.supplement(reports, _get)
    return anchors, reports


def _city(unit):
    return next((city for name, city in [('Nanjing','南京'), ('Jinan','济南'), ('Shanghai','上海'),
                                        ('Beijing','北京'), ('Tianjin','天津'), ('Changsha','长沙')]
                 if name.casefold() in unit.casefold()), '')


def _save(db, report, card, role, topic, day, *, affiliation_only=False, summary=None):
    doi = report['doi']
    old = db.execute('SELECT payload FROM subjects WHERE id=?', (card['id'],)).fetchone()
    before = json.loads(old[0]) if old else None
    key = 'doi-' + doi
    sources = card['sources']
    sources.setdefault(key, {'url': report['url'], 'title': '出版记录与作者署名'})
    if sources[key]['url'].casefold() != report['url'].casefold():
        raise ValueError('已有来源标识冲突，需核对')
    for result in card['results']:
        keys = {k for s in result['sources'] for k in ic_topic_scope.source_keys(sources.get(s, {}).get('url', ''))}
        if 'doi:' + doi in keys or (not any(k.startswith('doi:') for k in keys)
                                   and _key(result['title']) == _key(report['title'])):
            if key not in result['sources']:
                result['sources'].append(key)
            break
    else:
        summary = summary or {}
        card['results'].insert(0, {
            'title': report['title'], 'role': role, 'grade': 'C' if affiliation_only else 'B',
            'date': report['date'], 'year': int(report['date'][:4]), 'venue': report['venue'],
            'stage': summary.get('stage', '已发表论文'), 'topics': [topic], 'sources': [key],
            'reason': summary.get('evidence', role), 'boundary': summary.get('boundary', ''),
            'verifiedAbstract': report['abstract'], 'verifiedByline': not affiliation_only,
        })
    if topic not in card['topics']:
        card['topics'].append(topic)
    status = '已有记录'
    if before != card:
        card['reviewedOn'] = max(day, card.get('reviewedOn') or '')
        if before:
            db.execute('UPDATE subjects SET payload=? WHERE id=?', (store.encode(card), card['id']))
            status = '补充证据'
        else:
            db.execute('INSERT INTO subjects(id,payload) VALUES (?,?)', (card['id'], store.encode(card)))
            status = '新增'
    report['updates'].append({'id': card['id'], 'name': card['name'], 'status': status, 'role': role})
    return card['id']


def _person(db, row, cards):
    oid, external, profile = row.get('oid'), row['external'], row['profile']
    link = 'https://orcid.org/' + oid if oid else None
    campus = row.get('campusId')
    labels = {store.normalize_name(x) for x in [row['name'], profile.get('name', '')] if x}
    labels.add(store.normalize_name(' '.join(reversed(row['name'].split()))))
    linked = db.execute('SELECT id FROM subjects WHERE lead_id=?', (external,)).fetchone() if external else None
    found = []
    for card in cards.values():
        if card['kind'] != 'person':
            continue
        ids = {s['url'].rstrip('/').split('/')[-1] for s in card.get('sources', {}).values()
               if s.get('url', '').startswith('https://orcid.org/')}
        overlap = labels.intersection(store.normalize_name(n) for n in [card['name'], *card['aliases']])
        same = ((oid and (oid in ids or card.get('orcid') == oid)) or (campus and overlap and campus == card.get('campusId'))
                or bool(external and card.get('externalId') == external)
                or (linked and linked[0] == card['id']))
        if not same and not overlap:
            continue
        if (not same or not overlap or ids - {oid} or card.get('orcid', oid) != oid or
                (external and card.get('externalId') and card['externalId'] != external)):
            return
        found.append(card)
    if len(found) > 1 or (linked and not found) or (external and db.execute('SELECT 1 FROM subject_lead_conflicts WHERE lead_id=?', (external,)).fetchone()):
        return
    name = profile.get('name', row['name'])
    card = found[0] if found else {
        'id': 'orcid-' + oid if oid else 'campus-' + hashlib.sha256((campus + _key(name)).encode()).hexdigest()[:20],
        'name': name, 'aliases': [row['name']] if name != row['name'] else [],
        'kind': 'person', 'unitType': 'university' if 'university' in row['unit'].lower() else 'institute',
        'affiliation': profile.get('affiliation', row['unit']), 'country': 'CN', 'city': _city(row['unit']),
        'summary': '按论文署名与' + (' ORCID' if oid else '高校个人主页') + '核实，当前合作意向待确认。', 'topics': [],
        'sources': {}, 'identitySources': [], 'results': [], **({'orcid': oid} if oid else {'campusId': campus}),
    }
    card.setdefault('sources', {})
    card.setdefault('identitySources', [])
    if external:
        card.setdefault('externalId', external)
    for url, title in [(link, 'ORCID 身份与成果'), (profile.get('url'), profile.get('basis'))]:
        if url:
            key = 'identity-' + hashlib.sha256(url.encode()).hexdigest()[:16]
            card['sources'].setdefault(key, {'url': url, 'title': title})
            if key not in card['identitySources']:
                card['identitySources'].append(key)
    return card


def apply(db, review, batch, primary, day):
    anchors, reports = batch
    cards = {r['id']: json.loads(r['payload']) for r in db.execute('SELECT id,payload FROM subjects')}
    for report in reports:
        if report.get('pending'):
            continue
        doi = report['doi']
        summary = anchors['papers'].get(doi, {})
        if not all(token in report['abstract'] for token in summary.get('required', [])):
            summary = {}
        topic = summary.get('topic', primary)
        authors = {}
        for row in report['people']:
            if row.get('unitVerified'):
                for unit in anchors['units']:
                    card = cards.get(unit['id'])
                    if (card and card['name'] == unit['name'] and _unit_matches(row['unit'], unit['unit'])
                            and any(s['url'] == unit['url'] for s in card['sources'].values())):
                        _save(db, report, card, row['name'] + ' 的论文署名单位。未据此认定学院整体承担测试。',
                              topic, day, affiliation_only=True)
            if row.get('pending'):
                continue
            card = _person(db, row, cards)
            if not card:
                row['pending'] = '同名或标识冲突，需要人工复核'
                continue
            role = ('第一作者' if row['first'] else '共同作者') + ' · ' + row['unit']
            authors[row.get('oid') or row['campusId']] = _save(db, report, card, role, topic, day, summary=summary)
            if row['external']:
                db.execute('UPDATE subjects SET lead_id=? WHERE id=? AND lead_id IS NULL',
                           (row['external'], card['id']))
            cards[card['id']] = card
        targets = list(authors.values())
        team = summary.get('team')
        if team and all(oid in authors for oid in team['members']):
            identity = 'paper-group-' + hashlib.sha256(doi.encode()).hexdigest()[:16]
            existing = [c for c in cards.values() if c['kind'] == 'team' and (
                c['id'] == identity or team['name'] in [c['name'], *c['aliases']] or
                any('doi:' + doi in ic_topic_scope.source_keys(s['url']) for s in c.get('sources', {}).values()))]
            if not existing or (len(existing) == 1 and existing[0]['id'] == identity):
                card = existing[0] if existing else {
                    'id': identity, 'kind': 'team', 'name': team['name'], 'aliases': [],
                    'affiliation': team['affiliation'], 'city': cards[targets[0]]['city'], 'country': 'CN',
                    'unitType': 'university', 'summary': summary['evidence'], 'topics': [], 'results': [],
                    'sources': {'profile': {'url': team['url'], 'title': '教师主页与团队发表记录'}},
                    'identitySources': ['profile'], 'verifiedMembers': [authors[oid] for oid in team['members']],
                }
                targets = [_save(db, report, card, '论文作者组，未确认常设团队或当前人员组成。', topic, day, summary=summary)]
                cards[identity] = card
            else:
                report['pending'] = '存在同名或同论文团队，未重复建档'
        for match in review['matches']:
            if match['source']['url'] == report['url'] and targets:
                match['subjects'] = list(dict.fromkeys([*match['subjects'], *targets]))
        report.pop('abstract', None)
    if anchors.get('partial'):
        previous = {p['url']: p for p in review.get('verification', {}).get('papers', [])}
        previous.update({p['url']: p for p in reports})
        reports = list(previous.values())
    review['verification'] = {'date': day, 'papers': reports}
    return review
