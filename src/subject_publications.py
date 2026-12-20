"""Follow the identifiers of an existing card to publications. Never merge identities."""
from collections import Counter
from functools import lru_cache
import json
import re
from urllib.parse import urlencode

from src import ic_judgment, ic_topic_scope, judgment_publications as papers, research_subjects
from src.judgment_team_search import PUBLIC_FIELDS
from src.subject_network import public_url
from src.subject_relevance import PROFILE_NOTE, subject_field

OA = 'https://api.openalex.org/'
INVALID = (TypeError, ValueError, KeyError, IndexError, AttributeError, OverflowError)
TECHNICAL = re.compile(r'\b(?:rtl|cpu|gpu|soc|fpga|eda|asic|noc|sram|dram|hbm|mosfet|cmos|verilog|risc-v|'
                       r'vlsi|chip\w*|processors?|accelerators?|semiconductors?|transistors?|memory|interposer|'
                       r'circuits?|analog|wafer\w*|lithograph\w*|hardware|pim|cim|photonics?)\b', re.I)


@lru_cache(maxsize=1)
def seed_sources():
    return json.loads(research_subjects.SEED.read_text(encoding='utf8'))['sources']


def sources(card):
    return seed_sources() | card.get('sources', {})


def urls(card):
    src = sources(card)
    return list(dict.fromkeys(u for key in card.get('identitySources', [])
                              if (u := public_url(src.get(key, {}).get('url', '')))))


def titles(card):
    return {papers.key(w['title']) for w in card.get('results', []) if len(papers.key(w['title'])) >= 20}


def names(card):
    return {papers.key(s) for s in [card['name'], *card.get('aliases', [])] if len(papers.key(s)) >= 2}


def number(card, prefix):
    value = card.get('externalId') or ''
    return value if re.fullmatch(prefix + r'[1-9]\d+', value) else ''


def school(card, catalog):
    """The school is a search boundary, never evidence about its employees or labs."""
    if number(card, 'I'):
        return card
    current = card
    for _ in range(3):
        current = catalog.get(current.get('publicationInstitutionId') or current.get('parentId'))
        if not current:
            return {}
        if number(current, 'I'):
            return current
    return {}


def conflict(db, card):
    rows = db.execute('SELECT * FROM subject_lead_reviews WHERE subject_id=? OR lead_id=?',
                      (card['id'], card.get('externalId') or '')).fetchall()
    for row in rows:
        if (research_subjects._review_locked(row, json.loads(row['details'])) or
                row['issue'] in ('同名待辨', '跨单位待辨') or
                (row['subject_id'] and row['subject_id'] != card['id'])):
            return row['issue'] or '身份待核'
    if db.execute('SELECT 1 FROM subject_lead_conflicts WHERE lead_id=?',
                  (card.get('externalId'),)).fetchone():
        return '作者编号冲突'
    return ''


def linked_school(db, card):
    """Read a previously reviewed identifier as a lookup hint without altering the card."""
    if not card or card['kind'] != 'institution' or number(card, 'I') or conflict(db, card):
        return card
    rows = db.execute("""SELECT r.lead_id, l.name FROM subject_lead_reviews r
                         JOIN subject_leads l ON l.id=r.lead_id
                         WHERE r.subject_id=? AND r.issue='' AND l.kind='institution'""", (card['id'],)).fetchall()
    if len(rows) == 1 and re.fullmatch(r'I[1-9]\d*', rows[0][0]):
        return {**card, 'externalId': rows[0][0], 'aliases': [*card['aliases'], rows[0][1]]}
    return card


def _from_previous_paper(card, family, author, client):
    """Resolve a missing school from a DOI already on file. Do not select the author's latest employer."""
    src = sources(card)
    person = card['kind'] == 'person'
    reference = [*family.values()]
    if card['kind'] != 'person':
        reference.append(card)
    labels = {papers.key(p) for r in reference for s in [r['name'], *r.get('aliases', [])]
              for p in s.split(',') if len(papers.key(p)) >= 6}
    tried = set()
    for old in card.get('results', []):
        doi = next((value for k in old['sources'] if (value := papers.doi_of(src.get(k, {}).get('url')))), '')
        if (not doi or doi in tried or len(tried) >= 2 or
                (person and not author and old.get('grade') not in ('A', 'B'))):
            continue
        tried.add(doi)
        item = client.api(OA + 'works/https://doi.org/' + doi)
        if (papers.doi_of(item.get('doi')) != doi or item.get('is_retracted') is not False or
                papers.key(item.get('title')) != papers.key(old.get('title'))):
            continue
        choices, unique = {}, {}
        previous_author = author
        if person:
            matches = [a for a in item.get('authorships') or []
                       if papers.key(a.get('raw_author_name')) in names(card)]
            if len(matches) != 1:
                continue
            exact = papers.identifier((matches[0].get('author') or {}).get('id'), 'A')
            if not exact or (author and exact != author):
                continue
            previous_author = exact
        for a in item.get('authorships') or []:
            if previous_author and (papers.identifier(a['author'].get('id'), 'A') != previous_author
                                    or papers.key(a.get('raw_author_name')) not in names(card)):
                continue
            for unit in a.get('institutions') or []:
                label = papers.key(unit.get('display_name'))
                if not label or len(label) < 6 or not (identifier := papers.identifier(unit.get('id'), 'I')):
                    continue
                if not any(label in {papers.key(p) for p in raw.split(',')} for raw in a.get('raw_affiliation_strings') or []):
                    continue
                if person and old.get('grade') in ('A', 'B'):
                    unique[identifier] = unit['display_name']
                if label in labels or (previous_author and label in papers.key(old.get('role'))):
                    choices[identifier] = unit['display_name']
                if not person and any(
                        _unit_part(n) in {_unit_part(s) for s in raw.split(',')}
                        for n in (card['name'], *card.get('aliases', [])) if len(papers.key(n)) > 7
                        for raw in a.get('raw_affiliation_strings') or []):
                    unique[identifier] = unit['display_name']
        if not choices and len(unique) == 1:
            choices = unique
        if len(choices) != 1:
            continue
        inst, name = next(iter(choices.items()))
        cross = client.api(papers.crossref_url(doi)).get('message') or {}
        paper, _ = papers.verify_metadata(item, cross, ic_judgment.today(), domestic=False, target_unit=inst)
        if paper and any(p['unitId'] == inst and (not previous_author or p['external'] == previous_author)
                         for p in paper['people']):
            return {'externalId': inst, 'name': name, 'aliases': [],
                    **({'id': card['id']} if not person and papers.key(name) in names(card) else {}),
                    **({'bylineAuthor': previous_author} if previous_author else {})}
    return {}


def _institution_lookup(card, client):
    """Use the official name only, never request a private description or internal label."""
    if (card['kind'] != 'institution' or not card.get('identitySources') or card.get('parentId') or
            not re.fullmatch(r'[\u4e00-\u9fffA-Za-z .()（）-]{5,90}(?:大学|研究所|研究院|有限公司|University|Institute)', card['name'])):
        return {}
    query = urlencode({'search': card['name'], 'select': 'id,display_name,display_name_alternatives,homepage_url',
                       'per_page': 8})
    results = client.api(OA + 'institutions?' + query).get('results') or []
    found = [entry for entry in results if papers.key(card['name']) in {
        papers.key(n) for n in [entry.get('display_name'), *(entry.get('display_name_alternatives') or [])]}]
    if len(found) == 1 and (inst := papers.identifier(found[0].get('id'), 'I')):
        return {**card, 'externalId': inst}
    return {}


def _linked_author(card, inst, client):
    # Some manually reviewed cards only contain the DOI and university. Resolve
    # those IDs from an exact, unambiguous historical byline, never a name search.
    src = sources(card)
    for w in card.get('results', []):
        doi = next((d for k in w['sources'] if (d := papers.doi_of(src.get(k, {}).get('url', '')))), None)
        if not doi or w.get('grade') not in ('A', 'B'):
            continue
        old = client.api(OA + 'works/https://doi.org/' + doi)
        if (papers.doi_of(old.get('doi')) != doi or papers.key(old.get('title')) != papers.key(w['title'])
                or old.get('is_retracted') is not False):
            return ''
        found = [a for a in old.get('authorships') or [] if papers.key(a.get('raw_author_name')) in names(card)
                 and any(papers.identifier(i.get('id'), 'I') == inst for i in a.get('institutions') or [])]
        return papers.identifier(found[0]['author'].get('id'), 'A') if len(found) == 1 else ''
    return ''


def identify(card, catalog, client):
    home = school(card, catalog)
    group = card.get('paperGroup') or {}
    author = number(card, 'A')
    if not home and not group:
        home = _from_previous_paper(card, catalog, author, client) or _institution_lookup(card, client)
    inst = number(home, 'I') or group.get('unitId', '')
    info = {'inst': '', 'author': '', 'homepage': '', 'orgNames': set(), 'orcid': '', 'blocked': '',
            'direct': bool(home and home.get('id') == card['id'])}
    if re.fullmatch(r'I[1-9]\d*', inst):
        record = client.api(OA + 'institutions/' + inst)
        labels = {papers.key(n) for n in [record.get('display_name'), *(record.get('display_name_alternatives') or [])]}
        expected = names(home) if home else {papers.key(p) for p in group['unit'].split(',')}
        if papers.identifier(record.get('id'), 'I') == inst and expected & labels:
            info.update(inst=inst, homepage=public_url(record.get('homepage_url')), orgNames=expected | labels)
    if card['kind'] == 'person' and not author and info['inst']:
        author = home.get('bylineAuthor') or _linked_author(card, inst, client)
    if author:
        record = client.api(OA + 'authors/' + author)
        if not record:
            return info
        if papers.identifier(record.get('id'), 'A') != author or papers.key(record.get('display_name')) not in names(card):
            info['blocked'] = '作者编号与卡片姓名不一致'
            return info
        oids = {x.split('/')[-1] for x in [record.get('orcid'), card.get('orcid'),
                *((record.get('ids') or {}).get('observed_orcids') or [])] if x}
        if len(oids) > 1:
            info['blocked'] = '个人标识存在冲突'
            return info
        oid = next(iter(oids), '')
        info.update(author=author, orcid=oid if re.fullmatch(r'(?:\d{4}-){3}\d{3}[\dX]', oid) else '')
    return info


def _same_unit(row, info):
    return row['unitId'] == info['inst'] and papers.key(row['organization']) in info['orgNames']


def _unit_part(name):
    return papers.key(re.sub(r'\blab\b', 'laboratory', name, flags=re.I))


def _subunit(card, info, label):
    if card['kind'] == 'person' or info.get('direct') or number(card, 'I') or card.get('paperGroup'):
        return True
    # A whole department or lab name must occupy an affiliation component.
    labels = {_unit_part(n) for n in [card['name'], *card.get('aliases', [])] if len(papers.key(n)) >= 6}
    return bool((labels - info['orgNames']).intersection(_unit_part(s) for s in label.split(',')))


def _possible(card, info, byline):
    if info['author'] and papers.identifier(byline['author'].get('id'), 'A') != info['author']:
        return False
    units = [papers.clean(u.get('display_name')) for u in byline.get('institutions') or []
             if papers.identifier(u.get('id'), 'I') == info['inst']]
    return any(any(n and papers.unit_in_byline(n,label,allow_article=True) for n in units) and _subunit(card, info, label)
               for label in byline.get('raw_affiliation_strings') or [])


def _credit(card, info, paper, raw):
    by = [p for p in paper['people'] if _same_unit(p, info)]
    if card['kind'] == 'person':
        hits = [p for p in by if info['author'] and p['external'] == info['author']
                and papers.key(p['name']) in names(card)]
        if len(hits) != 1:
            return ''
        matches = [a['author'] for a in raw['authorships'] if
                   papers.identifier(a['author'].get('id'), 'A') == info['author']]
        oids = {o.split('/')[-1] for item in matches for o in
                [item.get('orcid'), *(item.get('observed_orcids') or []), info['orcid']] if o}
        if len(oids) > 1:
            return ''
        person = hits[0]
        return person['name'] + ' 署名，发表时单位为 ' + person['unit'] + '。'
    if group := card.get('paperGroup'):
        lead = group['lead']
        known = {(p['external'], papers.key(p['name'])) for p in group['members'] if p['external']}
        by = [p for p in by if (p['external'], papers.key(p['name'])) in known
              and papers.key(p['unit']) == papers.key(group['unit'])]
        if len(by) < 2 or not any(p['external'] == lead and p['first'] for p in by):
            return ''
    elif not number(card, 'I') and not info.get('direct'):
        # An exact extra byline component is required for the unit or team.
        by = [p for p in by if _subunit(card, info, p['unit'])]
    if not by:
        return ''
    return '、'.join(p['name'] for p in by[:3]) + ' 的署名单位列有' + (
        '该作者组对应单位。' if card.get('paperGroup') else card['name'] + '。')


def _query(card, info):
    if not info['inst'] or (card['kind'] == 'person' and not info['author']):
        return ''
    filters = ['authorships.institutions.id:' + info['inst'], 'has_doi:true', 'is_retracted:false',
               'type:article', 'to_publication_date:' + ic_judgment.today().isoformat()]
    args = {}
    aid = info['author'] or (card.get('paperGroup') or {}).get('lead', '')
    if aid and re.fullmatch(r'A[1-9]\d*', aid):
        filters.append('authorships.author.id:' + aid)
    elif not number(card, 'I') and not info.get('direct') and not card.get('paperGroup'):
        labels = [s for s in card.get('aliases', []) if re.fullmatch(r'[A-Za-z &-]{12,85}', s)]
        if not labels:
            return ''
        args['search'] = max(labels, key=len)
    else:
        # Use only technical terms found in previous public research titles.
        words = Counter(m.group().lower() for w in card['results'] for m in TECHNICAL.finditer(w['title']))
        args['search'] = ' '.join(w for w, _ in words.most_common(2)) or 'integrated circuit'
    args.update(filter=','.join(filters), sort='publication_date:desc', select=PUBLIC_FIELDS, per_page=35)
    return OA + 'works?' + urlencode(args)


def _priority(card, work, page_keys):
    title = papers.clean(work.get('title'))
    matches = set(ic_topic_scope.work_topics({'title': title}))
    technical = set(m.group().lower() for m in TECHNICAL.finditer(title))
    close = len(matches.intersection(card['topics']))
    linked = any(papers.key(title) in s for s in page_keys)
    score = 8 * min(2, close) + 2 * min(4, len(technical)) + int(bool(matches))
    return 1 + score + 12 * linked


def candidates(card, info, client, page_keys, stats):
    """Bound the expensive publisher checks. An API hit is never sufficient on its own."""
    stats.update(found=0, checked=0, matched=0)
    if hasattr(client, 'works_for'):
        works = client.works_for(card, info)
    else:
        query = _query(card, info)
        if not query:
            return []
        works = client.api(query).get('results') or []
    src = sources(card)
    seen = {papers.doi_of(s.get('url', '')) for s in src.values()}
    previous = titles(card)
    stats['found'] = len(works)
    ranked = []
    for i, w in enumerate(works[:100]):
        try:
            doi = papers.doi_of(w.get('doi'))
            if (not doi or doi in seen or doi.startswith(('10.48550/', '10.5281/'))
                    or papers.key(w.get('title')) in previous or len(papers.abstract_of(w)) < 80
                    or w.get('is_retracted') is not False or w.get('is_paratext')):
                continue
            if not any(_possible(card, info, a) for a in w.get('authorships') or []):
                continue
            if not subject_field(papers.clean(w.get('title')), papers.abstract_of(w)):
                stats['offTopic'] = stats.get('offTopic', 0) + 1
                continue
            stats['shortlisted'] = stats.get('shortlisted', 0) + 1
            if rank := _priority(card, w, page_keys):
                ranked.append((-rank, i, doi, w))
                seen.add(doi)
        except INVALID:
            continue
    approved = []
    for _, _, doi, work in sorted(ranked)[:6]:
        cross = client.api(papers.crossref_url(doi)).get('message', {})
        if not cross:
            continue
        stats['checked'] += 1
        try:
            item, _ = papers.verify_metadata(work, cross, ic_judgment.today(), domestic=False, target_unit=info['inst'])
            if item and (role := _credit(card, info, item, work)):
                approved.append({**item, 'credit': role})
        except INVALID:
            continue
        if len(approved) >= 4:
            break
    stats['matched'] = len(approved)
    return approved


def save(db, card, report, day):
    """Save a real link to the existing card; never create a new team for an individual."""
    if not subject_field(report['title'], report['abstract']):
        return None, '未确认与集成电路技术直接相关'
    topics = ic_topic_scope.work_topics({'title': report['title']})
    raw = papers._paper(report, '')
    raw.update(topics=topics, verification_note=PROFILE_NOTE + '已核对 DOI、题名、年份和所列署名单位，未核验分工或实验指标。')
    result, reason = papers.save_publication(db, raw, report)
    if not result:
        return None, reason
    keys = []
    for tag, label, url in [('doi', '出版记录', report['url']), ('oa', 'OpenAlex 署名', report['openalex']),
                            ('cr', 'Crossref 交叉核对', papers.crossref_url(report['doi']))]:
        k = 'public-' + tag + '-' + report['doi']
        if k in card.setdefault('sources', {}) and card['sources'][k]['url'] != url:
            raise ValueError('论文来源与已有记录冲突')
        card['sources'][k] = {'url': url, 'title': label, 'reviewedOn': day}
        keys.append(k)
    card['results'].append({'title': report['title'], 'year': int(report['date'][:4]), 'date': report['date'],
        'stage': '已发表论文', 'grade': 'B', 'sources': keys, 'venue': report['venue'], 'topics': topics,
        'verifiedByline': True, 'verifiedAbstract': report['abstract'], 'role': report['credit'],
        'boundary': '只确认发表时署名及论文摘要，个人分工、当前归属和任务指标尚未核实。'})
    return result, ''
