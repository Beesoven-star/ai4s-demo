"""Link reviewed public grants to the named awardee and/or investigator.

A DOI acknowledgment is kept in a separate ledger. It cannot establish a role.
This module does not fetch URLs or call a model. Review a list once, compare
it against the whole catalogue, then persist matches in small transactions.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
import hashlib
import json
import re
import unicodedata
from urllib.parse import urlsplit

from src import research_subjects as store, subject_publications as bib


SCHEMA = """
CREATE TABLE IF NOT EXISTS research_project_awards (
    award_key TEXT PRIMARY KEY, program TEXT NOT NULL, record_key TEXT NOT NULL,
    title TEXT NOT NULL, checked_on TEXT NOT NULL, grant_id TEXT,
    UNIQUE(program, record_key)
);
CREATE TABLE IF NOT EXISTS research_project_attributions (
    award_key TEXT NOT NULL REFERENCES research_project_awards(award_key),
    host TEXT NOT NULL, principal TEXT NOT NULL, evidence TEXT NOT NULL,
    PRIMARY KEY(award_key, host, principal)
);
CREATE TABLE IF NOT EXISTS research_project_links (
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    award_key TEXT NOT NULL REFERENCES research_project_awards(award_key),
    role TEXT NOT NULL, host TEXT NOT NULL, principal TEXT NOT NULL,
    checked_on TEXT NOT NULL,
    PRIMARY KEY(subject_id, award_key),
    FOREIGN KEY(award_key,host,principal)
      REFERENCES research_project_attributions(award_key,host,principal)
);
CREATE TABLE IF NOT EXISTS research_project_mentions (
    program TEXT NOT NULL, grant_id TEXT NOT NULL, doi TEXT NOT NULL, paper_title TEXT NOT NULL,
    PRIMARY KEY(program, grant_id, doi)
);
CREATE TABLE IF NOT EXISTS research_project_checks (
    campaign TEXT NOT NULL, subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    phase INTEGER NOT NULL, checked_on TEXT NOT NULL, details TEXT NOT NULL,
    PRIMARY KEY(campaign, subject_id)
);
"""

# These are identifiers of funding schemes, not a list of research topics.
SCHEMES = {
    'nsfc': r'(?:[1-9]\d{7,10}|[A-Z]\d[A-Z0-9]{5,9})',
    'nkrd': r'20\d\dYF[A-Z]\d{7}',
    'joint': r'(?:N|CRS)_[A-Za-z0-9]+/\d{2}',
    'rgc': r'\d{8}',
    'itc': r'[A-Z]{2,6}/\d{2,4}/\d{2}[A-Z]?',
    'sh': r'[A-Z0-9]{9,14}',
    'nsf': r'\d{7}',
    'regional': r'[A-Za-z0-9][A-Za-z0-9/._()-]{5,60}',
}
NEGATIVE = re.compile(r'拟立项|拟资助|拟支持|拟批准|申请中|申请指南|申报指南|待立项|候选名单|'
                      r'\b(?:proposed|pending|application for funding)\b', re.I)
OTHER_CHIP = re.compile(r'微流控|基因芯片|器官芯片|质谱芯片|蛋白芯片|生物芯片|organs?-on-(?:a-)?chip', re.I)
PROOF_TYPES = {'official', 'host', 'corroborated'}


def norm(value):
    text = ''.join(c for c in unicodedata.normalize('NFKD', value or '') if not unicodedata.combining(c)).casefold().translate(str.maketrans('鋒強備', '锋强备'))
    return re.sub(r'[\s,，·.\-]+', '', text)


def _location(url):
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower()
    if (parsed.scheme != 'https' or not re.fullmatch(r'[a-z0-9.-]+\.[a-z]{2,}', host)
            or parsed.username or parsed.password or parsed.port not in (None, 443)
            or host.endswith(('.local', '.internal')) or any(c.isspace() for c in url)):
        raise ValueError('项目需要可追溯的公开 HTTPS 来源')
    return host


def award_key(item):
    if item.get('grantId'):
        return item['program'] + ':' + item['grantId'].upper()
    # A local identity for a named, documented project is not a funding number.
    text = '|'.join(norm(item[k]) for k in ('program', 'title', 'pi', 'period'))
    return 'named:' + hashlib.sha256(text.encode()).hexdigest()[:32]


def _campus_record(row, host, extras):
    """A university award notice or research register may omit the grant number.

    Only an explicit PI in the named unit, with a dated award and a second
    supporting document, qualifies. A staff publication list cannot substitute.
    """
    kind = row.get('campusRecord')
    if (row['authority'] != 'host' or not row['pi'] or not row['org']
            or row.get('grantId') or row.get('personOnly') or row.get('hostOnly')
            or row['period'] not in row['evidence'] or row['sponsor'] not in row['evidence']
            or not re.fullmatch(r'20\d\d\.(?:0[1-9]|1[0-2])–20\d\d\.(?:0[1-9]|1[0-2])', row['period'])
            or row['period'][:7] > row['period'][-7:]):
        raise ValueError('校方项目档案缺少明确的负责人、资助方或起止时间')
    if kind == 'project':
        # The university registry publishes PI names family-name first.
        byline = row.get('byline', '').split(', ')
        if (host != 'research.cuhk.edu.hk' or row['org'] != '香港中文大学'
                or row['program'] not in ('rgc', 'itc')
                or not re.fullmatch(r'/en/projects/[a-z0-9-]+/', urlsplit(row['source']).path)
                or len(byline) != 2 or norm(' '.join(reversed(byline))) != norm(row['pi'])
                or row['byline'] + ' (PI)' not in row['evidence']
                or not any(_location(u) == host and urlsplit(u).path.startswith('/en/persons/')
                           for u in row.get('other', []))):
            raise ValueError('需核实校方项目登记页、署名和 PI 角色')
    elif kind == 'approval':
        if (row['program'] != 'nsfc' or not host.endswith('.edu.cn') or '获批' not in row['evidence']
                or '负责人' not in row['evidence'] or not row.get('identityProof')
                or not any(h.endswith('.' + '.'.join(host.split('.')[-3:])) for h in extras - {host})):
            raise ValueError('需核实立项公告、负责人和独立的校方材料')
    else:
        raise ValueError('未知的校方立项来源')


def validate(row):
    """An explicit, positively reviewed assignment is required for every side."""
    required = ('program', 'title', 'period', 'sponsor',
                'source', 'basis', 'evidence', 'scope', 'authority', 'decision')
    if row.get('personOnly') and row.get('hostOnly'):
        raise ValueError('承担对象不明确')
    required += (('org', 'pi') if row.get('campusRecord') else
                 ('pi',) if row.get('personOnly') else
                 ('org', 'grantId') if row.get('hostOnly') else ('pi', 'org', 'grantId'))
    if not all(isinstance(row.get(k), str) and row[k].strip() for k in required):
        raise ValueError('项目缺少负责人、承担单位、编号、相关性或出处')
    if row['decision'] != 'awarded' or row['authority'] not in PROOF_TYPES:
        raise ValueError('未确认承担关系')
    if row['program'] not in SCHEMES or (row.get('grantId') and
                                         not re.fullmatch(SCHEMES[row['program']], row['grantId'])):
        raise ValueError('批准号或计划类别无法核对')
    if any(not isinstance(row.get(name), str) for name in ('grantId', 'org', 'pi')):
        raise ValueError('项目归属字段缺失')
    if row.get('hostOnly') and (row['pi'] or row['authority'] == 'corroborated'):
        raise ValueError('仅确认单位时需要正式公开来源，不能推断负责人')
    if NEGATIVE.search(' '.join(row[k] for k in ('basis', 'title', 'evidence'))):
        raise ValueError('公示、申报不能当作已批准项目')
    if (OTHER_CHIP.search(row['title']) or '...' in row['title'] or '…' in row['title']
            or len(norm(row['scope'])) < 3):
        raise ValueError('课题领域或完整题名待核')
    proof = norm(row['evidence'])
    for field in ('grantId', 'title', 'pi', 'org'):
        if not row[field] and field not in required:
            continue
        if not norm(row[field]) or norm(row[field]) not in proof:
            raise ValueError('来源记录缺少' + field + ' ' + row['grantId'])
    primary = _location(row['source'])
    extras = {_location(link) for link in row.get('other', [])}
    if row['authority'] == 'official':
        if not primary.endswith(('.gov.cn', '.gov', '.ugc.edu.hk')) and primary not in (
                'ugc.edu.hk', 'www.nmdc.ac.cn'):
            raise ValueError('资助机构来源有误')
    if row['authority'] == 'host' and not primary.endswith(('.edu.cn', '.ac.cn', '.edu.hk', '.edu')):
        raise ValueError('需核对承担单位正式记录')
    if row.get('campusRecord'):
        _campus_record(row, primary, extras)
    if row['authority'] == 'corroborated' and not (extras - {primary}):
        raise ValueError('第三方索引须有不同来源交叉核对')
    if row.get('personOnly') and (row['org'] or row['authority'] != 'host'
                                 or not row.get('identityProof') or not (extras - {primary})):
        raise ValueError('仅确认个人角色时须用两份材料核对同一人的项目经历')
    if row['program'] == 'joint' and row.get('side') not in ('内地', '香港'):
        raise ValueError('联合项目必须明确负责人所在一方')
    if bridge := row.get('identityProof'):
        # An independently reviewed cross-language name, tied to this exact
        # author identifier. A transliteration by itself is never accepted.
        if (not re.fullmatch(r'A\d+', bridge.get('authorId', ''))
                or not norm(bridge.get('byline'))
                or bridge.get('principal') != row['pi'] or bridge.get('host') != row['org']
                or not bridge.get('basis')
                or not _location(bridge['source']).endswith(('.edu.cn', '.edu.hk', '.ac.cn'))):
            raise ValueError('跨语言署名需要核实姓名、作者标识和对应单位')
        if unit := bridge.get('parentInstitution'):
            if (row.get('campusRecord') != 'approval' or not unit.endswith('大学')
                    or not _same_host(unit, row['org']) or not row['org'].endswith('学院')
                    or _location(bridge['source']) != primary):
                raise ValueError('需核实公告中院系与所在学校的关系')
        if row.get('personOnly') or bridge.get('differentHost'):
            # Both institutional bios must explicitly give *this same*
            # project, the dates and a role. A change of employer does not
            # move an award. Only link the verified author at the new place.
            statements = bridge.get('statements', [])
            units = {s['unit'] for s in statements}
            if (len(units) != 2 or not bridge.get('currentUnit') or bridge['currentUnit'] not in units
                    or (row['org'] and row['org'] not in units)
                    or len({'.'.join(_location(s['source']).split('.')[-3:]) for s in statements}) != 2):
                raise ValueError('缺少两校关于原项目的对应记录')
            for bio in statements:
                if (not _location(bio['source']).endswith(('.edu.cn', '.ac.cn'))
                        or any(norm(row[field]) not in norm(bio['quote']) for field in ('title', 'pi', 'period'))
                        or not re.search('主持|负责人', bio['quote'])):
                    raise ValueError('项目题名、角色、人员或起止时间不一致')
    return award_key(row)


def validate_list(rows):
    seen, assignments = {}, {}
    for row in rows:
        key = validate(row)
        if norm(row['title']) != seen.setdefault(key, norm(row['title'])):
            raise ValueError('项目号存在不同题名 ' + key)
        part = (key, row.get('side', ''))
        identity = (norm(row['pi']), norm(row['org']))
        if assignments.setdefault(part, identity) != identity:
            raise ValueError('同一批次对同一项目归属有冲突 ' + key)


def affiliation_names(card, catalog):
    """Explicit affiliation and reviewed parent edges, never incidental coauthors."""
    result = []
    if card.get('affiliation'):
        result.append(card['affiliation'])
    # Some older curated profiles store the primary unit at the start of summary.
    summary = re.split('[，。；]', card.get('summary', ''), maxsplit=1)[0]
    if not card.get('recordBasis') and re.match(r'^[\u4e00-\u9fff]{2,16}大学', summary):
        result.append(summary)
    current = card
    for _ in range(5):
        current = catalog.get(current.get('parentId') or current.get('publicationInstitutionId'))
        if not current:
            break
        result.append(current['name'])
    return list(dict.fromkeys(result))


# Official English awardee names and the corresponding directory spellings.
HOSTS = {
    'University of South Florida': '南佛罗里达大学',
    'Georgia Tech Research Corporation': '佐治亚理工学院',
    'Georgia Tech Research Corporation - GA Institute of Technology': '佐治亚理工学院',
    'Harvard University': '哈佛大学',
    'Harvard University School of Engineering and Applied Sciences': '哈佛大学',
}


def _same_host(name, affiliation):
    target, listed = norm(name), norm(affiliation)
    if name in HOSTS and listed.startswith(norm(HOSTS[name])):
        target = norm(HOSTS[name])
    if not target or not listed.startswith(target):
        return False
    suffix = listed[len(target):]
    # A named campus is not an alias for its parent; an ordinary department is.
    if suffix.startswith(('(', '（', '医学院附属', '附属', '深圳', '珠海', '广州', '苏州', '中山学院')):
        return False
    return not suffix or bool(re.search(
        r'^seas|学院|研究所|研究室|研究院|研究中心|国家实验室|实验室|工程系|科学系|学系|学部|中心|^·|^[/／]', suffix))


def _names(card):
    # Only controlled names. Exclude ambiguous acronyms, coauthor strings and pinyin guesses.
    names = [card['name'], *card.get('aliases', [])] if card['kind'] == 'person' else [card['name']]
    return {norm(n) for n in names if n and len(norm(n)) >= 2}


def _bindings(row, card, catalog):
    if card['kind'] == 'person':
        if row.get('hostOnly'):
            return False
        bridge = row.get('identityProof') or {}
        bilingual = (bridge.get('authorId') and card.get('externalId') == bridge['authorId']
                     and norm(bridge.get('byline')) in _names(card))
        if row.get('personOnly') or bridge.get('differentHost'):
            return bool(bilingual and norm(row['pi']) in _names(card)
                        and any(_same_host(bridge['currentUnit'], unit)
                                for unit in affiliation_names(card, catalog)))
        if bilingual and bridge.get('parentInstitution') in affiliation_names(card, catalog):
            return True
        return ((norm(row['pi']) in _names(card) or bilingual) and
                any(_same_host(row['org'], unit) for unit in affiliation_names(card, catalog)))
    return not row.get('personOnly') and norm(row['org']) == norm(card['name'])


def fingerprint(card):
    fields = ('id', 'kind', 'name', 'aliases', 'affiliation', 'parentId', 'publicationInstitutionId',
              'externalId', 'summary')
    return hashlib.sha256(store.encode([card.get(k) for k in fields]).encode()).hexdigest()


def match(rows, catalog, locked=()):
    """Resolve each side independently, preserving ambiguity as a review reason."""
    validate_list(rows)
    blocked = set(locked)
    by_name = defaultdict(list)
    people = defaultdict(list)
    for sid, card in catalog.items():
        index = people if card['kind'] == 'person' else by_name
        for name in _names(card):
            index[name].append(sid)
    accepted, issues = defaultdict(list), defaultdict(list)
    seen = set()
    for row in rows:
        key = award_key(row)
        person_ids = list(people[norm(row['pi'])])
        if proof := row.get('identityProof'):
            person_ids.extend(sid for sid in people[norm(proof['byline'])]
                              if sid not in person_ids and catalog[sid].get('externalId') == proof['authorId'])
        for is_person, possible in [(True, person_ids), (False, by_name[norm(row['org'])])]:
            candidates = [sid for sid in possible if _bindings(row, catalog[sid], catalog)]
            for sid in possible:
                reason = ('单位不符或未核实' if sid not in candidates else
                          '同名同单位仍待区分' if len(candidates) > 1 else
                          '身份待核' if sid in blocked else '')
                if reason:
                    issues[sid].append([key, reason])
                    continue
                if (sid, key) in seen:
                    continue
                role = '项目负责人' if is_person else '承担'
                accepted[sid].append((role, row))
                seen.add((sid, key))
    return accepted, issues


def project_item(row, role, day):
    project = {k: row[k] for k in ('title', 'period', 'sponsor', 'grantId', 'source', 'program',
                                  'side', 'leadRole', 'basis', 'authority', 'scope') if row.get(k)}
    if role == '项目负责人' and row.get('identityProof'):
        project['nameSource'] = row['identityProof']['source']
    # Only an explicitly documented approval year can accompany an independently
    # confirmed implementation period. Never use the year of a subsidy or audit.
    proof = row.get('identityProof') or {}
    approval = str(row.get('year') or '')
    if (row['authority'] == 'corroborated' and proof.get('differentHost')
            and re.fullmatch(r'(?:19|20)\d\d', approval)
            and approval in [s.strip() for s in row['evidence'].split('|')]
            and re.fullmatch(r'20\d\d/\d\d-20\d\d/\d\d', row['period'])
            and approval <= row['period'][:4]):
        project['approvedYear'] = int(approval)
    return {**project, 'awardKey': award_key(row), 'principal': row['pi'], 'host': row['org'],
            'proof': row['evidence'], 'role': role, 'checkedOn': day,
            'otherSources': list(dict.fromkeys(row.get('other', [])))}


def _attach(card, item):
    """Preserve pre-existing narrative and provenance when adding an identifier."""
    profile = card.setdefault('publicProfile', {})
    for prop in ('sites', 'notices', 'papers', 'projects'):
        profile.setdefault(prop, [])
    entries = profile['projects']
    for old in entries:
        if old.get('awardKey'):
            if old['awardKey'] != item['awardKey']:
                continue
            if any(norm(old.get(k)) != norm(item[k]) for k in ('title', 'host', 'principal', 'role')):
                raise ValueError('已存项目归属不一致，保留原记录 ' + item['awardKey'])
            sources = list(old.get('otherSources', []))
            for link in [item['source'], *item['otherSources']]:
                if link not in sources and link != old['source']:
                    sources.append(link)
            update = {}
            if year := item.get('approvedYear'):
                if (old.get('period') in (item['period'], f'{year} 年批准')
                        and old.get('approvedYear') in (None, year)):
                    update = {'approvedYear': year, 'period': item['period']}
            if sources == old.get('otherSources', []) and all(old.get(k) == v for k, v in update.items()):
                return 'unchanged'
            old.update(otherSources=sources, checkedOn=item['checkedOn'], **update)
            return 'augmented'
        if old.get('grantId') and old['grantId'] != item.get('grantId'):
            continue
        if norm(old['title']) == norm(item['title']):
            if old.get('role') not in ('项目负责人', 'PI', '主持', '牵头', '承担', '负责人',
                                       '主页列出，分工未说明', item['role']):
                raise ValueError('原始项目角色需复核 ' + item['awardKey'])
            previous = dict(old)
            old.update(item, previousRecord=previous)
            if previous.get('source') and previous['source'] not in [item['source'], *old['otherSources']]:
                old['otherSources'].append(previous['source'])
            return 'augmented'
    entries.append(item)
    return 'added'


def _register(db, row, day):
    key = award_key(row)
    stored = db.execute('SELECT title FROM research_project_awards WHERE award_key=?', (key,)).fetchone()
    if stored and norm(stored[0]) != norm(row['title']):
        raise ValueError('同编号题名冲突 ' + key)
    db.execute('''INSERT OR IGNORE INTO research_project_awards
                  (award_key,program,record_key,title,checked_on,grant_id) VALUES (?,?,?,?,?,?)''',
               (key, row['program'], row['grantId'] or key, row['title'], day, row['grantId'] or None))
    db.execute('''INSERT INTO research_project_attributions VALUES (?,?,?,?)
                  ON CONFLICT(award_key,host,principal) DO UPDATE SET evidence=excluded.evidence
                  WHERE evidence<>excluded.evidence AND json_extract(excluded.evidence,'$.identityProof') IS NOT NULL
                  AND json_extract(evidence,'$.identityProof') IS NULL''',
               (key, row['org'], row['pi'], store.encode(row)))


def _plan(catalog, ordering):
    phases = {sid: i for i, sid in ordering}
    if len(phases) != len(ordering) or any(i not in (0, 1, 2) for i in phases.values()):
        raise ValueError('批次编号或人员重复')
    plan = [(phase, sid) for phase, sid in ordering if sid in catalog]
    plan.extend((2, sid) for sid in catalog if sid not in phases)
    return sorted(plan, key=lambda entry: entry[0])


def _paper_only(db, card):
    """A disputed external paper edge is not an agency's direct award to a school.

    Only allow an independently checked exact institution, with no external
    identifier reused. Never releases, reassigns or uses the disputed edge.
    """
    if (card['kind'] != 'institution' or card.get('externalId')
            or not card['name'].endswith('大学')):
        return False
    checks = db.execute('SELECT issue, details FROM subject_lead_reviews WHERE subject_id=?',
                        (card['id'],)).fetchall()
    return bool(checks) and all(r['issue'] == '单位待核' and json.loads(r['details']).get('works')
                                for r in checks)


def _independent(db, card, row):
    verification = row.get('hostVerification') or {}
    return (row['authority'] == 'official' and row['org'] == card['name']
            and verification.get('name') == card['name']
            and verification.get('alias') in card.get('aliases', [])
            and _location(verification['source']).endswith('.edu.cn')
            and _paper_only(db, card))


def _conflicts(db, catalog):
    counts = Counter(p['externalId'] for p in catalog.values() if p.get('externalId'))
    return {sid for sid, c in catalog.items() if
            counts[c.get('externalId')] > 1 or bib.conflict(db, c)}


def campaign(rows, ordering, campaign_id, *, path=None, mentions=(), batch_size=32, last_phase=2,
             day=None, report=None):
    """Commit one ordered batch at a time. Re-running a campaign is safe.

    Review and network work happen before a write lock. Concurrent profile
    edits are merged from the latest payload. Changed identities are skipped.
    """
    if not campaign_id or batch_size < 1 or last_phase not in (0, 1, 2):
        raise ValueError('请选择有效批次')
    day = day or date.today().isoformat()
    validate_list(rows)
    catalog = {c['id']: c for c in store.catalog(path)}
    ordering = _plan(catalog, ordering)
    stats, output, eligible = Counter(), [], set()
    with store.connect(path) as db:
        locked = _conflicts(db, catalog)
        accepted, issues = match(rows, catalog)
        for sid in locked:
            approved = []
            for role, row in accepted[sid]:
                if _independent(db, catalog[sid], row):
                    approved.append((role, row))
                else:
                    issues[sid].append([award_key(row), '身份待核'])
            accepted[sid] = approved
        db.executescript(SCHEMA)
        with db:
            # The first batch only held numbered awards. Preserve existing
            # identifiers and all relationships when adding nullable numbers.
            db.execute('BEGIN IMMEDIATE')
            columns = {c[1] for c in db.execute('PRAGMA table_info(research_project_awards)')}
            if 'record_key' not in columns:
                db.execute('ALTER TABLE research_project_awards RENAME COLUMN grant_id TO record_key')
                db.execute('ALTER TABLE research_project_awards ADD COLUMN grant_id TEXT')
                db.execute('UPDATE research_project_awards SET grant_id=record_key')
        by_subject = defaultdict(set)
        with db:
            for ref in mentions:
                kind, gid, doi = ref['program'], ref['grantId'], ref['doi']
                if kind not in ('nkrd', 'nsfc') or not re.fullmatch(SCHEMES[kind], gid):
                    continue
                if not re.fullmatch(r'10\.\d{4,9}/[^\s?\\#]+', doi):
                    continue
                db.execute('INSERT OR IGNORE INTO research_project_mentions VALUES(?,?,?,?)',
                           (kind, gid, doi, ref['title']))
                for sid in ref['subjects']:
                    by_subject[sid].add(kind + ':' + gid)
        for phase in range(last_phase + 1):
            ids = [sid for n, sid in ordering if phase == n]
            for start in range(0, len(ids), batch_size):
                part = ids[start:start + batch_size]
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    for sid in part:
                        status = {'id': sid, 'phase': phase, 'name': catalog[sid]['name'], 'links': [],
                                  'paperNumbers': len(by_subject[sid]), 'issues': issues[sid]}
                        before = catalog[sid]
                        found = db.execute('SELECT payload FROM subjects WHERE id=?', (sid,)).fetchone()
                        if not found:
                            raise ValueError('核验期间卡片已删除，请重新核查')
                        current = json.loads(found[0])
                        stale = fingerprint(before) != fingerprint(current)
                        if accepted[sid]:
                            # An affiliation may itself be a referenced card.
                            node = before
                            for _ in range(5):
                                pid = node.get('parentId') or node.get('publicationInstitutionId')
                                if pid not in catalog:
                                    break
                                node = catalog[pid]
                                parent = db.execute('SELECT payload FROM subjects WHERE id=?', (pid,)).fetchone()
                                stale |= not parent or fingerprint(node) != fingerprint(json.loads(parent[0]))
                        pending = accepted[sid] and bib.conflict(db, current)
                        if stale or (pending and not all(_independent(db, current, row)
                                                         for _, row in accepted[sid])):
                            status['issues'].append(['', '核验期间身份变更，暂停归属'])
                        else:
                            for role, row in accepted[sid]:
                                item = project_item(row, role, day)
                                effect = _attach(current, item)
                                _register(db, row, day)
                                db.execute('INSERT OR IGNORE INTO research_project_links VALUES(?,?,?,?,?,?)',
                                           (sid, item['awardKey'], role, row['org'], row['pi'], day))
                                status['links'].append([item['awardKey'], role, effect])
                                eligible.add(item['awardKey'])
                                stats[effect] += 1
                        changed = any(x[2] != 'unchanged' for x in status['links'])
                        if changed:
                            current['reviewedOn'] = max(current.get('reviewedOn') or '', day)
                            db.execute('UPDATE subjects SET payload=? WHERE id=?', (store.encode(current), sid))
                            stats['changed'] += 1
                        db.execute('INSERT OR IGNORE INTO research_project_checks VALUES(?,?,?,?,?)',
                                   (campaign_id, sid, phase, day, store.encode(status)))
                        output.append(status)
                        stats['checked'] += 1
                if report:
                    report(phase, len(output), dict(stats))
    return {'tallies': {**stats, 'awards': len(eligible)}, 'cards': output}
