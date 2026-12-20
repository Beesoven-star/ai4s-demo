"""Check local IC leads against corresponding OpenAlex, Crossref and ROR records.

The public metadata is keyed by work, institution and ROR ID. Never infer a
person's current employment or identify someone from a name match alone.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from html import unescape
import json
from pathlib import Path
import re
import sqlite3
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import research_subjects as store
from scripts.backfill_research_subjects import VENUES
from scripts.build_ic_subject_bibliography import topics_for

JOURNALS = {'JSSC': 'IEEE Journal of Solid-State Circuits',
            'TCAD': 'IEEE Transactions on Computer-Aided Design of Integrated Circuits and Systems',
            'ISSCC': 'IEEE International Solid-State Circuits Conference'}


def key(text):
    text = re.sub(r'</?(?:i|sup|sub)>', '', text or '', flags=re.I)
    text = unicodedata.normalize('NFKC', unescape(text)).casefold()
    return ''.join(char for char in text if char.isalnum())


def last(url):
    return (url or '').rstrip('/').rsplit('/', 1)[-1]


def doi(value):
    return (value or '').lower().split('doi.org/')[-1]


def authorship_name(row):
    return ' '.join(filter(None, (row.get('given'), row.get('family')))) or row.get('name') or ''


def orcid(value):
    raw = last(value).upper()
    digits = raw.replace('-', '')
    if not re.fullmatch(r'\d{4}-\d{4}-\d{4}-\d{3}[\dX]', raw):
        return ''
    check = 0
    for digit in digits[:-1]:
        check = (check + int(digit)) * 2
    return raw if '0123456789X'[(12 - check % 11) % 11] == digits[-1] else ''


def name_keys(name):
    return {key(name), key(' '.join(reversed(name.split())))}


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def institution_record(iid, name, organizations, registry):
    org = organizations.get(iid) or {}
    ror = org.get('ror') or ''
    record = registry.get(ror) or {}
    labels = [n['value'] for n in record.get('names') or [] if 'acronym' not in n['types']]
    chinese = [label for label in labels if re.search(r'[\u4e00-\u9fff]', label)]
    cleaned = re.sub(r' \(China\)$', '', name)
    approved = (org.get('id') == 'https://openalex.org/' + iid and key(org.get('display_name')) == key(name)
                and org.get('country_code') == 'CN' and record.get('id') == ror
                and record.get('status') == 'active' and re.fullmatch(r'https://ror.org/[0-9a-z]{9}', ror)
                and any((loc.get('geonames_details') or {}).get('country_code') == 'CN'
                        for loc in record.get('locations') or [])
                and {key(cleaned), key(name)} & {key(x) for x in labels})
    # Short unqualified acronyms are not sufficient to identify a lab.
    equivalents = {key(re.sub(r' \(China\)$', '', label))
                   for label in [name, *labels] if len(key(label)) >= 7 or key(label) == key(name)}
    return {'name': name, 'ror': ror, 'cn': chinese, 'active': bool(approved), 'aliases': equivalents,
            'type': org.get('type')}


def literal_affiliation(org, text):
    text = unescape(text)
    pieces = [s.strip() for s in re.split(r'[,;，]', text)]
    # A registered label can contain commas ("..., Shenzhen"), legal
    # suffixes, or a parenthesised campus. Preserve geographic qualifiers.
    components = set()
    for i, piece in enumerate(pieces):
        for raw in [piece, ', '.join(pieces[i:i + 2])]:
            raw = re.sub(r'^(?:and\s+)?(?:the\s+)?', '', raw, flags=re.I)
            components.add(key(raw))
            components.add(key(re.sub(r'\s*\((?:[A-Z][A-Z0-9]{1,10}|BNRist|SUSTech)\)$', '', raw)))
    normalized = key(text)
    if org['name'] == 'Chinese Academy of Sciences' and 'cas' in components:
        return True
    if org['name'] == 'University of Chinese Academy of Sciences' and 'universityofcas' in components:
        return True
    for label in org['aliases']:
        base = label.removeprefix('the')
        if not base:
            continue
        if base in components:
            return True
        # The institute and its parent can be joined in one line.
        if len(base) >= 14 and (base + 'ofthechineseacademyofsciences' in normalized
                               or base + 'chineseacademyofsciences' in normalized
                               or base + 'ofchineseacademyofsciences' in normalized
                               or (base == 'chineseacademyofsciences' and
                                   re.search(r'(?:institute|laboratory|technology|microelectronics|semiconductors|software)of(?:the)?chineseacademyofsciences', normalized))):
            return True
    return False


def crossref_affiliations(author):
    result = {}
    for aff in author.get('affiliation') or []:
        name = (aff.get('name') or '').strip()
        if name:
            label = unescape(', '.join([name, *(aff.get('place') or [])]))
            result[key(label)] = label
            result[key(name)] = label
    return result


def compare_work(local, oa, cr, organizations):
    """Index a work by exact byline. Never combine two authors' affiliations."""
    wid, venue = local['id'], local['venue']
    oid = doi(local.get('doi'))
    title = key(local['title'])
    source = (oa.get('primary_location') or {}).get('source') or {}
    if not (re.fullmatch(r'W[1-9]\d*', wid) and oa.get('id') == 'https://openalex.org/' + wid
            and re.fullmatch(r'10\.1109/(?:jssc|tcad|isscc\d*)\.20\d\d\.\d+', oid)
            and doi(oa.get('doi')) == doi(cr.get('DOI')) == oid
            and title and title == key(oa.get('display_name')) and title in {key(t) for t in cr.get('title', [])}
            and venue in JOURNALS and last(source.get('id')) == VENUES[venue]
            and any(key(JOURNALS[venue]) in key(t) for t in cr.get('container-title') or [])
            and not oa.get('is_retracted') and not cr.get('update-to')):
        return {'issue': '需核对 DOI、题名、会刊或撤稿信息'}
    authors, indexed = cr.get('author', []), oa.get('authorships', [])
    by_name = defaultdict(list)
    for entry in authors:
        by_name[key(authorship_name(entry))].append(entry)
    raw_names = Counter(key(entry.get('raw_author_name')) for entry in indexed)
    people = defaultdict(list)
    units = defaultdict(list)
    examples = {}
    for pos, entry in enumerate(indexed):
        profile = entry.get('author') or {}
        aid = last(profile.get('id'))
        raw = entry.get('raw_author_name') or ''
        match = by_name.get(key(raw), [])
        unique = key(raw) and raw_names[key(raw)] == len(match) == 1
        registered = match[0] if unique else {}
        rid = orcid(registered.get('ORCID'))
        source_id = orcid(entry.get('raw_orcid'))
        profile_id = orcid(profile.get('orcid'))
        observed = set(filter(None, map(orcid, profile.get('observed_orcids') or [])))
        affs = crossref_affiliations(registered)
        proof = {'name': authorship_name(registered) or raw, 'profile': profile.get('display_name') or '',
                 'observed': observed, 'profileId': profile_id,
                 'orcid': rid, 'orcidMatch': bool(rid and rid == source_id == profile_id),
                 'units': {}, 'issue': '', 'risk': ''}
        if not unique:
            proof['issue'] = '同篇论文的作者署名无法唯一对应'
            # A position can help display a discrepancy, never establish identity.
            if len(indexed) == len(authors) and key(raw):
                other = authorship_name(authors[pos])
                if other and key(other) != key(raw):
                    proof['issue'] += f'（OpenAlex 为 {raw}，出版记录同一位置为 {other}）'
                proof['name'] = ''
        elif key(raw) != key(proof['profile']):
            proof['issue'] = '出版署名与作者档案姓名不一致'
        if (len({x for x in (source_id, profile_id, rid) if x}) > 1
                or (registered.get('ORCID') and not rid)):
            proof['risk'] = '论文与作者档案的 ORCID 不一致'
        elif len(observed) > 1:
            proof['risk'] = '同一作者档案关联多个 ORCID'
        ids = {last(x['id']): x for x in entry.get('institutions') or [] if x.get('country_code') == 'CN'}
        if unique and affs:
            for iid in ids:
                examples.setdefault(iid, (proof['name'], list(dict.fromkeys(affs.values()))))
        for affiliation in entry.get('affiliations') or []:
            line = affs.get(key(affiliation.get('raw_affiliation_string')))
            if not line:
                continue
            for url in affiliation.get('institution_ids') or []:
                iid = last(url)
                org = organizations.get(iid)
                if not (org and org['active'] and iid in ids and org['ror'] == ids[iid].get('ror')
                        and literal_affiliation(org, line)):
                    continue
                proof['units'][iid] = line
                units[iid].append((proof['name'], line))
        proof['byline'] = list(dict.fromkeys(affs.values()))
        people[aid].append(proof)
    return {'people': people, 'units': units, 'examples': examples}


def check_pair(lead, work, index, organizations, ids_by_name):
    iid = lead['id']
    result = {'id': work['id'], 'name': '', 'affiliations': [], 'units': [], 'orcid': '', 'issue': '', 'risk': ''}
    if index.get('issue'):
        result['issue'] = index['issue']
    elif lead['kind'] == 'institution':
        if not organizations[iid]['active']:
            result['issue'] = '机构注册名称、地区或状态待核'
        elif not index['units'].get(iid):
            result['issue'] = '出版署名未确认该机构全称或归属'
            if example := index.get('examples', {}).get(iid):
                result.update(name=example[0], affiliations=example[1])
        else:
            result['name'], line = index['units'][iid][0]
            result.update(affiliations=[line], units=[iid])
    else:
        found = index['people'].get(iid, [])
        if len(found) != 1:
            result['issue'] = '论文中的作者编号缺失或重复'
            return result
        proof = found[0]
        result.update(name=proof['name'], orcid=proof['orcid'], orcidMatch=proof['orcidMatch'], risk=proof['risk'])
        if proof['risk']:
            result.update(profileId=proof['profileId'], observed=sorted(proof['observed']))
        expected = [ids_by_name.get(key(name)) for name in work['affiliations']]
        result['units'] = [i for i in expected if i in proof['units']]
        result['affiliations'] = proof['byline']
        if proof['issue']:
            result['issue'] = proof['issue']
        elif key(lead['name']) != key(proof['name']):
            result['issue'] = '本地姓名与论文署名不一致'
        elif not expected or not result['units']:
            result['issue'] = '本人署名单位未能与机构编号对应'
        elif len(result['units']) != len(expected):
            result['issue'] = '部分署名单位未能与机构编号对应'
    return result


def load_leads(db):
    cards = {row['id']: json.loads(row['payload']) for row in db.execute('SELECT id, payload FROM subjects')}
    leads = {row['id']: dict(row) for row in db.execute("""
        SELECT l.id,l.kind,l.name,s.id AS card,c.note AS conflict
        FROM subject_leads l LEFT JOIN subjects s ON s.lead_id = l.id
        LEFT JOIN subject_lead_conflicts c ON c.lead_id = l.id
        WHERE s.id IS NULL OR json_extract(s.payload,'$.recordBasis') = 'bibliographic'
        ORDER BY l.id
    """)}
    publications = {}
    for row in db.execute('SELECT lead_id,work_id,payload FROM subject_lead_evidence ORDER BY published DESC,work_id'):
        if row['lead_id'] not in leads:
            continue
        work = json.loads(row['payload'])
        core = {k: work[k] for k in ('id', 'doi', 'title', 'date', 'venue')}
        if (row['work_id'] != work['id'] or publications.setdefault(work['id'], core) != core):
            raise ValueError(f"同一论文的本地记录不一致 {row['work_id']}")
        leads[row['lead_id']].setdefault('works', []).append(work)
    labels = dict(db.execute("SELECT id, name FROM subject_leads WHERE kind='institution'"))
    variants = defaultdict(set)
    for lid, name in db.execute("SELECT id, name FROM subject_leads WHERE kind='person'"):
        for token in name_keys(name):
            variants[token].add(lid)
    for lid, label in db.execute("SELECT lead_id, normalized FROM subject_lead_names WHERE lead_id LIKE 'A%'"):
        variants[key(label)].add(lid)
    return leads, publications, labels, variants, cards


def reason(lead, proofs, duplicate_ids, has_namesake, near_cards):
    if lead['conflict']:
        return '署名冲突', lead['conflict']
    if not proofs:
        return '缺少论文', '没有可核对的论文记录。'
    problem = next((p for p in proofs if p['issue'] and '姓名' in p['issue']), None)
    if problem:
        return '署名冲突', f"论文署名为 {problem['name']}，与索引姓名不同。需核实作者归属。"
    if lead['kind'] == 'person':
        identifiers = {p['orcid'] for p in proofs if p['orcid']}
        if len(identifiers) > 1:
            return '作者编号冲突', '不同论文的作者 ORCID 不同，需核实是否为同名作者或重复登记。'
        if identifiers & duplicate_ids:
            return '疑似重复', '同一个 ORCID 出现在不同作者编号下，需核对是否重复。'
        if risk := next((p['risk'] for p in proofs if p['risk']), ''):
            return '作者编号冲突', risk + '，需用个人主页或论文原文核实。'
    if pending := next((p['issue'] for p in proofs if p['issue']), ''):
        return ('单位待核' if '单位' in pending or '机构' in pending else '题录待核'), pending + '。'
    if near_cards:
        return '同名卡片', '已有同名或近似名称的卡片，需核实是否为同一对象。'
    if lead['kind'] == 'person':
        if has_namesake and not all(p.get('orcidMatch') for p in proofs):
            return '同名待辨', '另有同名作者，缺少足以区分每篇论文的作者标识。'
        shared = set.intersection(*(set(p['units']) for p in proofs))
        if len(proofs) > 1 and not shared and not all(p.get('orcidMatch') for p in proofs):
            return '跨单位待辨', '多篇论文没有共同的署名机构，需核实是否为同一人。'
    return '', ''


def audit(db, folder):
    leads, publications, labels, variants, cards = load_leads(db)
    oa, cr, org, registry = (read_json(folder / f'{name}.json') for name in ('oa', 'cr', 'org', 'ror'))
    if not publications.keys() <= oa.keys() & cr.keys():
        raise ValueError('论文元数据不全，请先补齐再运行。')
    organizations = {i: institution_record(i, n, org, registry) for i, n in labels.items()}
    ids_by_name = {key(n): i for i, n in labels.items()}
    if len(ids_by_name) != len(labels):
        raise ValueError('索引中有同名机构，请先核实机构编号。')
    indexes = {wid: compare_work(info, oa[wid], cr[wid], organizations) for wid, info in publications.items()}
    orcids = defaultdict(set)
    for idx in indexes.values():
        for aid, bylines in idx.get('people', {}).items():
            for byline in bylines:
                if aid and byline['orcid']:
                    orcids[byline['orcid']].add(aid)
    duplicated = {r for r, ids in orcids.items() if len(ids) > 1}
    current = defaultdict(set)
    for sid, card in cards.items():
        for label in [card['name'], *card['aliases']]:
            for canonical in (name_keys(label) if card['kind'] == 'person' else [key(label)]):
                if canonical:
                    current[canonical].add(sid)
    result = {}
    for iid, lead in leads.items():
        papers = [check_pair(lead, w, indexes[w['id']], organizations, ids_by_name) for w in lead.get('works', [])]
        keys = name_keys(lead['name']) if lead['kind'] == 'person' else {
            key(label) for label in [lead['name'], *organizations[iid]['cn']]}
        namesakes = set().union(*(variants[k] for k in keys)) - {iid}
        same_name = bool(namesakes)
        similar = set().union(*(current[k] for k in keys)) - {lead['card']}
        category, note = reason(lead, papers, duplicated, same_name, similar)
        result[iid] = {'kind': lead['kind'], 'name': lead['name'], 'subject': lead['card'],
                       'detail': papers, 'issue': category, 'note': note,
                       'namesake': same_name, 'candidates': sorted(similar)}
        if category == '同名待辨':
            result[iid]['related'] = sorted(namesakes)
        if category in ('疑似重复', '署名冲突'):
            others = {x for p in papers for x in orcids.get(p['orcid'], ()) if x != iid}
            if others:
                result[iid]['related'] = sorted(others)
    return result, leads, cards, organizations

# Institutions with new bilingual matches. Names are publication aliases, not
# an assertion that all labs or campuses represent their parent university.
LOCATIONS = {
    'I109935558': ('宁波', '浙江'), 'I1328775524': ('杭州', '浙江'), 'I153473198': ('北京', '北京'),
    'I194450716': ('长春', '吉林'), 'I199305430': ('南通', '江苏'), 'I200845125': ('南京', '江苏'),
    'I205237279': ('天津', '天津'), 'I2722730': ('呼和浩特', '内蒙古'), 'I3018263800': ('湖州', '浙江'),
    'I3133055985': ('杭州', '浙江'), 'I37802460': ('西安', '陕西'), 'I4610292': ('湘潭', '湖南'),
    'I92403157': ('北京', '北京'), 'I2800372957': ('北京', '北京'), 'I4210112150': ('北京', '北京'),
    'I4391767659': ('成都', '四川'), 'I4405270328': ('杭州', '浙江'),
}
OFFICIAL_NAMES = {
    'I4210112150': ('中国科学院自动化研究所', 'https://ia.cas.cn/yjsjy/zs/bszs/202511/t20251104_8006012.html'),
    'I2800372957': ('中国电子科技集团有限公司', 'https://en.cetc.com.cn/'),
    'I4391767659': ('电子薄膜与集成器件全国重点实验室', 'https://etfid.uestc.edu.cn/sysgk/sysjj.htm'),
    'I4405270328': ('蚂蚁集团', 'https://www.antgroup.com/'),
}


def linked_institution(card, org):
    """Require both the registered Chinese label and a checked byline."""
    same_lab = (card['kind'] == 'team' and key(card.get('affiliation')) == key(org['name'])
                and org['type'] == 'facility' and org['name'] in card.get('aliases', []))
    return (org['active'] and (card['kind'] == 'institution' or same_lab)
            and not card.get('externalId') and card['name'] in org['cn'])


def same_author(card, row, lead):
    """A name alone cannot attach a lead to a previously reviewed person."""
    if card['kind'] != 'person' or card.get('externalId') or row['namesake']:
        return False
    if key(row['name']) not in {key(n) for n in [card['name'], *card['aliases']]}:
        return False
    published = {doi(source['url']) for source in card.get('sources', {}).values()
                 if source['url'].startswith('https://doi.org/')}
    return (all(p.get('orcidMatch') and not p['issue'] and not p['risk'] for p in row['detail'])
            and len({p['orcid'] for p in row['detail']}) == 1
            and any(doi(work['doi']) in published for work in lead['works']))


def new_card(iid, row, lead, orgs, as_of, *, parent=None):
    """Publication-only evidence stays at grade C. Never overwrite a reviewed card."""
    person = row['kind'] == 'person'
    links = {iid: {'title': 'OpenAlex 署名索引', 'url': 'https://openalex.org/' + iid}}
    name = row['name']
    aliases = []
    extra = {}
    if person:
        pid = next(p['orcid'] for p in row['detail'] if p.get('listed'))
        links['orcid'] = {'title': 'ORCID 公开成果清单', 'url': 'https://orcid.org/' + pid}
        extra['publicationInstitutionId'] = parent
    else:
        org = orgs[iid]
        name = org['cn'][0]
        if iid in OFFICIAL_NAMES:
            name, url = OFFICIAL_NAMES[iid]
            links['official'] = {'title': '机构官网及名称依据', 'url': url}
        links['ror'] = {'title': 'ROR 机构登记', 'url': org['ror']}
        aliases = list(dict.fromkeys(x for x in [row['name'], *org['cn']] if x != name and x != '自动化研究所'))
        city, province = LOCATIONS[iid]
        extra.update(city=city, province=province, country='CN',
                     unitType={'education': 'university', 'company': 'company'}.get(org['type'], 'institute'))
        if parent:
            extra['parentId'] = parent
    card = {'id': 'biblio-' + iid, 'externalId': iid, 'kind': row['kind'], 'name': name,
            'aliases': aliases, 'city': '', 'recordBasis': 'bibliographic', 'indexedThrough': as_of,
            'bylineCheckedOn': as_of,
            'identitySources': list(links), 'sources': links, 'summary': '', 'topics': [], 'results': [], **extra}
    # Keep the same three-paper footprint as the original byline directory.
    # All papers remain in the review log, including those not shown on a card.
    papers = {w['id']: w for w in lead['works']}
    ranked = sorted(row['detail'], key=lambda p: (bool(p.get('listed')), bool(p.get('orcidMatch')),
                                                   papers[p['id']]['date']), reverse=True)
    # Retain at least two author anchors, and show a relevant paper when possible.
    keep = 2 if person else 0
    strongest = ranked[:keep] + sorted(ranked[keep:], key=lambda p: bool(topics_for(papers[p['id']])),
                                        reverse=True)[:3 - keep]
    for proof in strongest:
        wid = proof['id']
        work = papers[wid]
        if proof['issue'] or proof['risk'] or work['date'] > as_of:
            raise ValueError(f'不可建档的论文 {iid} / {wid}')
        resources = {
            wid: {'title': 'OpenAlex 逐作者署名', 'url': 'https://openalex.org/' + wid},
            wid + '-doi': {'title': '论文 DOI', 'url': work['doi']},
            wid + '-cr': {'title': 'Crossref 出版记录', 'url': 'https://api.crossref.org/works/' + doi(work['doi'])},
        }
        links.update(resources)
        topics = topics_for(work)
        role = ('论文作者' if person else '论文署名机构') + '，发表时署名 ' + '、'.join(work['affiliations'])
        card['results'].append({'title': work['title'], 'date': work['date'], 'year': int(work['date'][:4]),
                                'role': role, 'stage': '已发表论文', 'venue': work['venue'], 'grade': 'C',
                                'sources': list(resources), 'topics': topics})
        card['topics'] = list(dict.fromkeys([*card['topics'], *topics]))
    return card


def resolve_bylines(results, leads, profiles, checks):
    """Clear only the specific bylines proved by an ORCID record, never merge profiles.

    An author can have two OpenAlex IDs, or an OpenAlex profile can combine
    several people's publications. A verified subset must not become a card.
    """
    if not checks:
        return
    groups = defaultdict(set)
    for iid, row in results.items():
        if row['kind'] != 'person' or row['issue'] not in ('作者编号冲突', '署名冲突', '疑似重复'):
            continue
        if leads[iid]['conflict'] or row['subject'] or row['candidates']:
            continue
        papers = row['detail']
        oid = papers[0]['orcid']
        personal = checks.get('personal-details', {}).get(oid, {})
        if not oid or personal.get('status') != 'ok':
            continue
        names = {k for name in personal['names'] for k in name_keys(name)}
        if key(row['name']) not in names or not all(
                p.get('orcidMatch') and p['orcid'] == oid and p.get('listed') and key(p['name']) in names
                and p['units'] and len(p['units']) == len(work['affiliations'])
                for p, work in zip(papers, leads[iid]['works'], strict=True)):
            continue
        if row['issue'] == '疑似重复':
            if not any(p['issue'] or p['risk'] for p in papers):
                groups[oid].add(iid)
            continue
        if row['issue'] == '署名冲突':
            if row.get('related') or any(p['risk'] or (p['issue'] and '姓名' not in p['issue']) for p in papers):
                continue
            text = f'公开署名可核对为 {papers[0]["name"]}。姓名写法有差异，本批论文均列于同一 ORCID。'
        else:
            warning = '同一作者档案关联多个 ORCID'
            if any(p['issue'] or p['risk'] not in ('', warning) for p in papers):
                continue
            others = {x for p in papers for x in p.get('observed', []) if x != oid}
            alternatives = [profiles.get(o) or checks.get('works', {}).get(o, {}) for o in sorted(others)]
            known = {p['id'] for p in papers}
            if not others or any(r.get('successor') != oid and
                                 (r.get('status') != 'ok' or known.intersection(r['works'])) for r in alternatives):
                continue
            text = ('旧 ORCID 已合并到本论文使用的编号，公开成果相符。'
                    if all(r.get('successor') == oid for r in alternatives) else
                    '索引关联多个作者编号。本批论文的署名和公开成果均与同一 ORCID 相符，其他编号未列出这些论文。')
        for p in papers:
            if p['issue'] or p['risk']:
                p['resolved'] = p['issue'] or p['risk']
                p.update(issue='', risk='')
        row.update(issue='', resolution=text + '仅核对本批论文，不合并作者档案。', locked=True)
    for oid, ids in groups.items():
        if len(ids) < 2 or any(set(results[i].get('related', [])) != ids - {i} for i in ids):
            continue
        proofs = [p for i in ids for p in results[i]['detail']]
        if (len({key(results[i]['name']) for i in ids}) != 1 or len({p['id'] for p in proofs}) != len(proofs)
                or not set.intersection(*(set(p['units']) for p in proofs))):
            continue
        for i in ids:
            results[i].update(issue='', locked=True, resolution=(
                f'同一公开 ORCID 收录了这 {len(ids)} 个索引编号下的全部 {len(proofs)} 篇论文。'
                '署名一致且有共同单位，保留原编号，不重复建卡。'))


def prepare(db, folder, as_of):
    results, leads, cards, orgs = audit(db, folder)
    profiles = read_json(folder / 'orcid.json')
    new_cards = {}
    org_cards = {c['externalId']: sid for sid, c in cards.items() if c['kind'] == 'institution' and c.get('externalId')}
    for iid, row in results.items():
        if row['kind'] != 'institution':
            continue
        org = orgs[iid]
        row['ror'] = org['ror']
        if not row['subject'] and len(row['candidates']) == 1:
            sid = row['candidates'][0]
            if linked_institution(cards[sid], org) and any(not p['issue'] for p in row['detail']):
                row['subject'] = org_cards[iid] = sid
                if row['issue'] == '同名卡片':
                    row.update(issue='', note='')
        if (iid in LOCATIONS and not row['subject'] and not row['issue'] and org['cn']
                and len({doi(w['doi']) for w in leads[iid]['works']}) >= 3):
            parent = org_cards.get('I150229711') if iid == 'I4391767659' else None
            card = new_card(iid, row, leads[iid], orgs, as_of, parent=parent)
            row['subject'] = org_cards[iid] = card['id']
            new_cards[iid] = card
    for iid, row in results.items():
        if row['kind'] != 'person':
            continue
        papers = row['detail']
        for p in papers:
            profile = profiles.get(p['orcid'], {})
            p['listed'] = profile.get('status') == 'ok' and p['id'] in profile.get('works', [])
            if successor := profile.get('successor'):
                p['successor'] = successor
                p['risk'] = f'论文所列 ORCID {p["orcid"]} 已合并至 {successor}'
                if not row['issue'] or row['issue'] == '同名卡片':
                    row.update(issue='作者编号冲突', note=p['risk'] + '，需核实新旧编号对应的论文。')
    checks = folder / 'orcid-checks.json'
    resolve_bylines(results, leads, profiles, read_json(checks) if checks.exists() else {})
    for iid, row in results.items():
        if row['kind'] != 'person' or row.get('locked'):
            continue
        papers = row['detail']
        if not row['subject'] and row['issue'] == '同名卡片' and len(row['candidates']) == 1:
            sid = row['candidates'][0]
            if same_author(cards[sid], row, leads[iid]):
                row.update(subject=sid, issue='', note='')
        if row['issue'] or row['subject'] or row['namesake'] or len(papers) < 3:
            continue
        works = leads[iid]['works']
        if (len({doi(w['doi']) for w in works}) < 3 or max(w['date'] for w in works) < '2025-01-01'
                or len(row['name'].split()) < 2 or sum(p.get('orcidMatch', False) for p in papers) < 2
                or not any(p['listed'] and p.get('orcidMatch') for p in papers)):
            continue
        # Do not choose a person's main affiliation arbitrarily.
        anchors = set.intersection(*(set(p['units']) for p in papers))
        if len(anchors) != 1 or next(iter(anchors)) not in org_cards:
            continue
        parent = org_cards[next(iter(anchors))]
        card = new_card(iid, row, leads[iid], orgs, as_of, parent=parent)
        new_cards[iid] = card
        row['subject'] = card['id']
    for iid, row in results.items():
        if iid in new_cards or (not row['issue'] and cards.get(row['subject'], {}).get('bylineCheckedOn') == as_of):
            row['outcome'] = '新增署名卡'
            row['note'] = ('多篇论文署名和单位一致，作者编号及公开成果已交叉核对。'
                           if row['kind'] == 'person' else '机构登记与至少三篇论文的单位署名一致。')
        elif row['issue']:
            row['outcome'] = '待核对'
        elif row['subject']:
            row['outcome'] = '关联已有卡'
            row['note'] = '署名与已有卡片相符，未重复建档。'
        else:
            row['outcome'] = '已核署名'
            row['note'] = row.get('resolution') or ('已核对论文上的姓名和发表时单位，保留为署名线索。'
                            if row['kind'] == 'person' else '机构登记与论文署名相符，保留为署名线索。')
        if row['subject'] and row['outcome'] == '待核对':
            row['note'] += '已有卡片，存疑论文未作为新依据写入。'
    return results, new_cards, leads, cards


def save(db, checked_on, results, new_cards):
    """Run inside one transaction. No updates of existing subjects or evidence."""
    for iid, card in new_cards.items():
        db.execute('INSERT INTO subjects(id, lead_id, payload) VALUES (?,?,?)',
                   (card['id'], iid, store.encode(card)))
    for iid, row in results.items():
        details = {'works': row['detail'], 'ror': row.get('ror', ''), 'candidates': row['candidates'],
                   'locked': bool(row.get('locked') or (row['candidates'] and row['issue'])),
                   'related': row.get('related', [])}
        db.execute('''INSERT INTO subject_lead_reviews(lead_id,checked_on,subject_id,issue,note,details)
            VALUES (?,?,?,?,?,?) ON CONFLICT(lead_id) DO UPDATE SET checked_on=excluded.checked_on,
                subject_id=excluded.subject_id, issue=excluded.issue, note=excluded.note, details=excluded.details
            WHERE (checked_on, subject_id, issue, note, details) IS NOT
                  (excluded.checked_on, excluded.subject_id, excluded.issue, excluded.note, excluded.details)''',
                   (iid, checked_on, row['subject'], row['issue'], row['note'], store.encode(details)))


def backup(database, folder):
    path = folder / ('before-apply-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.sqlite')
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as src, \
            closing(sqlite3.connect(path)) as snapshot:
        src.backup(snapshot)
        if snapshot.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('备份校验失败')
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=store.database_path())
    parser.add_argument('--metadata', required=True, type=Path, help='Folder with oa, cr, org, ror and orcid JSON mappings')
    parser.add_argument('--as-of', type=date.fromisoformat, required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    as_of = args.as_of.isoformat()
    if args.apply:
        print('Backup', backup(args.database, args.metadata))
        context = store.connect(args.database)
    else:
        context = closing(sqlite3.connect(args.database.resolve().as_uri() + '?mode=ro', uri=True))
    with context as db, db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN IMMEDIATE' if args.apply else 'BEGIN')
        results, new_cards, leads, cards = prepare(db, args.metadata, as_of)
        if args.apply:
            save(db, as_of, results, new_cards)
            if db.execute('PRAGMA foreign_key_check').fetchone():
                raise RuntimeError('关联校验失败')
    print('Applied' if args.apply else 'Dry run', len(results), 'pairs', sum(len(r['detail']) for r in results.values()))
    print(Counter((r['outcome'],r['kind']) for r in results.values()))
    print(Counter(r['issue'] for r in results.values() if r['issue']))
    if args.report:
        args.report.write_text(store.encode({'asOf': as_of, 'results': results, 'newCards': new_cards}), encoding='utf-8')


if __name__ == '__main__':
    main()
