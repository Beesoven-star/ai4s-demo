"""Local IC subject cards, published authorship records, and OpenAlex leads."""

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import unicodedata
from uuid import uuid4

from src import paper_authorship


ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / 'web/src/data/research-subjects.json'
BIBLIOGRAPHY = ROOT / 'resources/ic_subject_bibliography.json'
SCHEMA = """
CREATE TABLE IF NOT EXISTS subjects (
    id TEXT PRIMARY KEY,
    lead_id TEXT UNIQUE,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS subject_leads (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS subject_lead_names (
    lead_id TEXT NOT NULL REFERENCES subject_leads(id),
    normalized TEXT NOT NULL,
    PRIMARY KEY (lead_id, normalized)
);
CREATE INDEX IF NOT EXISTS subject_lead_names_lookup ON subject_lead_names(normalized);
CREATE TABLE IF NOT EXISTS subject_lead_evidence (
    lead_id TEXT NOT NULL REFERENCES subject_leads(id),
    work_id TEXT NOT NULL,
    published TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (lead_id, work_id)
);
CREATE INDEX IF NOT EXISTS subject_lead_evidence_date
    ON subject_lead_evidence(lead_id, published DESC, work_id);
"""
CONFLICT_SCHEMA = """CREATE TABLE IF NOT EXISTS subject_lead_conflicts (
    lead_id TEXT PRIMARY KEY REFERENCES subject_leads(id),
    note TEXT NOT NULL,
    url TEXT NOT NULL
)"""
REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS subject_lead_reviews (
    lead_id TEXT PRIMARY KEY REFERENCES subject_leads(id) ON DELETE CASCADE,
    checked_on TEXT NOT NULL,
    subject_id TEXT REFERENCES subjects(id),
    issue TEXT NOT NULL,
    note TEXT NOT NULL,
    details TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS lead_review_card ON subject_lead_reviews(subject_id);
CREATE TRIGGER IF NOT EXISTS invalidate_lead_name AFTER UPDATE OF name,kind ON subject_leads
WHEN NEW.name <> OLD.name OR NEW.kind <> OLD.kind
BEGIN DELETE FROM subject_lead_reviews WHERE lead_id=NEW.id; END;
CREATE TRIGGER IF NOT EXISTS invalidate_new_byline AFTER INSERT ON subject_lead_evidence
BEGIN DELETE FROM subject_lead_reviews WHERE lead_id=NEW.lead_id; END;
CREATE TRIGGER IF NOT EXISTS invalidate_changed_byline AFTER UPDATE ON subject_lead_evidence
WHEN OLD.payload <> NEW.payload OR OLD.published <> NEW.published OR OLD.work_id <> NEW.work_id
     OR OLD.lead_id <> NEW.lead_id
BEGIN DELETE FROM subject_lead_reviews WHERE lead_id IN (NEW.lead_id, OLD.lead_id); END;
CREATE TRIGGER IF NOT EXISTS invalidate_removed_byline AFTER DELETE ON subject_lead_evidence
BEGIN DELETE FROM subject_lead_reviews WHERE lead_id=OLD.lead_id; END;
"""


class SubjectLeadConflict(ValueError):
    """The lead must be reconciled before confirmation."""


IDENTITY_CONFLICTS = ('署名冲突', '作者编号冲突', '疑似重复', '同名卡片')


def _review_locked(review, details):
    return bool(details.get('locked') or review['issue'] in IDENTITY_CONFLICTS)


def linked_lead_reviews(path=None):
    """Enrich the directory without rewriting an existing card or its evidence."""
    with connect(path) as db:
        rows = db.execute('''
            SELECT r.subject_id, r.issue, r.checked_on, l.name, l.kind
            FROM subject_lead_reviews r JOIN subject_leads l ON l.id=r.lead_id
            WHERE r.subject_id IS NOT NULL
        ''')
        return {r['subject_id']: {'name': r['name'], 'kind': r['kind'], 'issue': r['issue'],
                                  'checkedOn': r['checked_on']} for r in rows}


def database_path():
    if path := os.environ.get('DNEWS_RESEARCH_SUBJECTS_DB'):
        return Path(path)
    discovery = os.environ.get('DNEWS_DISCOVERY_DB')
    return (Path(discovery).parent if discovery else ROOT / 'news-data') / 'research-subjects.sqlite'


def encode(value):
    return json.dumps(value, ensure_ascii=False)


def normalize_name(name):
    return ''.join(char for char in unicodedata.normalize('NFKC', name).lower()
                   if not char.isspace() and char not in ',，.·-')


@contextmanager
def connect(path=None):
    path = Path(path or database_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        if db.execute('PRAGMA user_version').fetchone()[0] == 0:
            seed = json.loads(SEED.read_text(encoding='utf-8'))
            db.executescript(SCHEMA)
            with db:
                db.executemany('INSERT OR IGNORE INTO subjects(id, payload) VALUES (?, ?)', [
                    (subject['id'], encode({**subject, 'reviewedOn': seed['reviewedOn']}))
                    for subject in seed['subjects']
                ])
                db.execute('PRAGMA user_version = 1')
        if db.execute('PRAGMA user_version').fetchone()[0] < 2:
            with db:
                db.execute(CONFLICT_SCHEMA)
                db.execute('PRAGMA user_version = 2')
        if db.execute('PRAGMA user_version').fetchone()[0] < 3:
            db.executescript('BEGIN IMMEDIATE;\n' + REVIEW_SCHEMA + '\nPRAGMA user_version = 3; COMMIT;')
        yield db


def catalog(path=None):
    with connect(path) as db:
        subjects = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM subjects ORDER BY rowid')]
    return [{**subject, 'city': subject.get('city') or '', 'collaborationScope': collaboration_scope(subject)}
            for subject in subjects]


def collaboration_scope(subject):
    kind = subject['kind']
    if kind in ('person', 'team'):
        return kind
    name = subject['name']
    if (name == '中国科学院' or re.search(r'大学(?:[（(][^）)]+[）)])?$', name)
            or (subject.get('recordBasis') == 'bibliographic' and subject.get('unitType') == 'university')
            or re.search(r'\bUniversity(?:\s*\([^)]*\))?$', name, re.I)):
        return 'parent'
    if subject.get('parentId') or re.search(r'(?:学院|学部|学域|研究中心|实验室)(?:[（(][^）)]+[）)])?$', name):
        return 'unit'
    return 'institution'


def register_collaboration_subjects(cards, path=None):
    with connect(path) as db, db:
        db.execute('BEGIN IMMEDIATE')
        for card in cards:
            row = db.execute('SELECT payload FROM subjects WHERE id=?', (card['id'],)).fetchone()
            if not row:
                db.execute('INSERT INTO subjects VALUES (?, NULL, ?)', (card['id'], encode(card)))
                continue
            current = json.loads(row['payload'])
            # Upgrade the exact indexed author once. User-confirmed names and
            # attached evidence remain intact on all subsequent startups.
            if current.get('recordBasis') != 'bibliographic':
                continue
            updated = {**current, **card,
                       'aliases': list(dict.fromkeys([*card['aliases'], current['name'], *current['aliases']])),
                       'topics': list(dict.fromkeys([*card['topics'], *current['topics']])),
                       'sources': {**current['sources'], **card['sources']},
                       'identitySources': list(dict.fromkeys([*card['identitySources'], *current['identitySources']])),
                       'results': [*card['results'], *current['results']]}
            updated.pop('recordBasis', None)
            updated.pop('indexedThrough', None)
            db.execute('UPDATE subjects SET payload=? WHERE id=?', (encode(updated), card['id']))


def register_reviewed_subjects(subjects, card_evidence, path=None, *, card_topics=None):
    """Add reviewed cards, results and evidence-backed topic links in one transaction."""
    with connect(path) as db, db:
        db.execute('BEGIN IMMEDIATE')
        start = db.total_changes
        db.executemany('INSERT OR IGNORE INTO subjects(id, payload) VALUES (?, ?)',
                       ((subject['id'], encode(subject)) for subject in subjects))
        added = db.total_changes - start
        for subject_id, sources, result, reviewed_on in card_evidence:
            row = db.execute('SELECT payload FROM subjects WHERE id = ?', (subject_id,)).fetchone()
            if not row:
                raise KeyError(subject_id)
            card = json.loads(row['payload'])
            if all(source_id in card.get('sources', {}) for source_id in sources):
                continue
            card.setdefault('sources', {}).update(sources)
            card['results'].insert(0, result)
            card['reviewedOn'] = max(card.get('reviewedOn') or '', reviewed_on)
            db.execute('UPDATE subjects SET payload = ? WHERE id = ?', (encode(card), subject_id))
        for subject_id, topics in (card_topics or {}).items():
            row = db.execute('SELECT payload FROM subjects WHERE id = ?', (subject_id,)).fetchone()
            if not row:
                raise KeyError(subject_id)
            card = json.loads(row['payload'])
            updated_topics = list(dict.fromkeys([*card['topics'], *topics]))
            if updated_topics != card['topics']:
                card['topics'] = updated_topics
                db.execute('UPDATE subjects SET payload = ? WHERE id = ?', (encode(card), subject_id))
        return added


def install_bibliography(path=None, *, bibliography=BIBLIOGRAPHY):
    """Install publication-only cards while preserving manually reviewed records and IDs."""
    data = json.loads(bibliography.read_text(encoding='utf-8'))
    with connect(path) as db, db:
        db.execute('BEGIN IMMEDIATE')
        existing = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM subjects')]
        conflicts = {row['lead_id'] for row in db.execute('SELECT lead_id FROM subject_lead_conflicts')}
        external_ids = {card['externalId']: card for card in existing if card.get('externalId')}
        names = {}
        for card in existing:
            for label in [card['name'], *card['aliases']]:
                names.setdefault((card['kind'], normalize_name(label)), []).append(card)

        def locate(entry):
            if card := external_ids.get(entry['id']):
                return card
            matches = {card['id']: card for label in [entry['name'], *entry['aliases']]
                       for card in names.get((entry['kind'], normalize_name(label)), [])}
            return next(iter(matches.values())) if len(matches) == 1 else None

        institutions = {}
        added = 0
        for entry in sorted(data['subjects'], key=lambda row: row['kind'] != 'institution'):
            identity = entry['id']
            if identity in conflicts:
                continue
            kind = entry['kind']
            card = locate(entry)
            proposed_id = 'biblio-' + identity
            if card:
                if kind == 'institution':
                    institutions[identity] = card['id']
                continue
            if any(names.get((kind, normalize_name(label))) for label in [entry['name'], *entry['aliases']]):
                continue
            if kind == 'institution':
                institutions[identity] = proposed_id
            elif entry['publicationInstitution'] not in institutions:
                continue
            sources = {identity: {'title': 'OpenAlex 署名索引', 'url': 'https://openalex.org/' + identity}}
            results = []
            accession_topics = []
            for result in entry['works']:
                work = data['publications'][result['work']]
                resources = {work['id']: {'title': 'OpenAlex 论文题录', 'url': 'https://openalex.org/' + work['id']},
                             work['id'] + '-doi': {'title': 'DOI 出版记录', 'url': work['doi']}}
                sources.update(resources)
                affiliation = '、'.join(result['affiliations'])
                role = ('论文作者' if kind == 'person' else '论文署名机构') + '，发表时署名 ' + affiliation
                results.append({'title': work['title'], 'year': int(work['date'][:4]), 'date': work['date'],
                                'role': role, 'stage': '已发表论文', 'sources': list(resources),
                                'venue': work['venue'], 'topics': result['topics']})
                accession_topics.extend(result['topics'])
            card = {
                'id': proposed_id, 'externalId': identity, 'kind': kind, 'name': entry['name'],
                'aliases': entry['aliases'], 'city': entry.get('city', ''),
                'province': entry.get('province', ''), 'unitType': entry.get('unitType', ''),
                'recordBasis': 'bibliographic', 'indexedThrough': data['asOf'],
                'publicationInstitutionId': institutions.get(entry.get('publicationInstitution')),
                'summary': '', 'topics': list(dict.fromkeys(accession_topics)),
                'identitySources': [identity], 'sources': sources, 'results': results,
            }
            db.execute('INSERT INTO subjects VALUES (?, ?, ?)', (proposed_id, identity, encode(card)))
            added += 1
        return added


def import_leads(records, path=None):
    count = 0
    with connect(path) as db, db:
        for lead_id, kind, name, aliases, evidence in records:
            db.execute('INSERT INTO subject_leads VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET name=excluded.name',
                       (lead_id, kind, name))
            known_names = {normalize_name(label) for label in (name, *aliases)} - {''}
            db.executemany('INSERT OR IGNORE INTO subject_lead_names VALUES (?, ?)',
                           ((lead_id, label) for label in known_names))
            db.execute('''INSERT INTO subject_lead_evidence VALUES (?, ?, ?, ?)
                          ON CONFLICT(lead_id, work_id) DO UPDATE SET published=excluded.published, payload=excluded.payload''',
                       (lead_id, evidence['id'], evidence['date'], encode(evidence)))
            count += 1
    return count


def search_leads(query, path=None):
    return browse_leads(query, '', 1, path=path, page_size=12, status='open' if query.strip() else 'pending')['items']


def browse_leads(query, kind, page, path=None, *, page_size=20, status='pending', issue=''):
    """Keep verified bylines searchable without turning them into pending tasks."""
    value = normalize_name(query)
    name_variant = paper_authorship.name_key(query) if unicodedata.normalize('NFKC', query).count(',') == 1 else ''
    counts = {'pending': 0, 'verified': 0, 'linked': 0, 'all': 0}
    issues = {}
    if query.strip() and len(value) < 2:
        return {'items': [], 'total': 0, 'page': 1, 'pageSize': page_size, 'counts': counts, 'issues': issues}
    with connect(path) as db:
        db.execute('BEGIN')
        matched = '''
            WITH matched AS (
              SELECT l.id, l.name, l.kind, COALESCE(r.subject_id,s.id) AS card_id,
                CASE WHEN c.lead_id IS NOT NULL OR r.lead_id IS NULL OR r.issue <> '' THEN 'pending'
                     WHEN COALESCE(r.subject_id,s.id) IS NULL THEN 'verified' ELSE 'linked' END AS state,
                CASE WHEN c.lead_id IS NOT NULL THEN '署名冲突'
                     WHEN r.lead_id IS NULL THEN '未核对' ELSE r.issue END AS reason
              FROM subject_leads l LEFT JOIN subjects s ON s.lead_id=l.id
              LEFT JOIN subject_lead_conflicts c ON c.lead_id=l.id
              LEFT JOIN subject_lead_reviews r ON r.lead_id=l.id
              WHERE (s.id IS NULL OR json_extract(s.payload,'$.recordBasis')='bibliographic')
              AND (? = '' OR l.kind = ?)
              AND (? = '' OR l.id = ? OR EXISTS (SELECT 1 FROM subject_lead_names n
                         WHERE n.lead_id = l.id AND (instr(n.normalized, ?) > 0
                           OR (l.kind = 'person' AND n.normalized = ?))))
            )
        '''
        args = (kind, kind, value, value.upper(), value, name_variant)
        for state, reason, count in db.execute(matched + '''
                SELECT state, reason, COUNT(*) FROM matched GROUP BY state, reason ORDER BY COUNT(*) DESC, reason
            ''', args):
            counts[state] += count
            counts['all'] += count
            if state == 'pending':
                issues[reason] = count
        if issue:
            status, total = 'pending', issues.get(issue, 0)
        elif status == 'open':
            total = counts['all'] - counts['linked']
        else:
            total = counts[status]
        page = min(page, max(1, (total + page_size - 1) // page_size))
        rows = db.execute(matched + '''
            SELECT m.*, (? <> '' AND EXISTS(SELECT 1 FROM subject_lead_names n
                   WHERE n.lead_id = m.id AND (n.normalized = ? OR
                         (m.kind = 'person' AND n.normalized = ?)))) AS exact,
              (SELECT e.published FROM subject_lead_evidence e
                WHERE e.lead_id = m.id ORDER BY e.published DESC LIMIT 1) AS latest
            FROM matched m
            WHERE (? = 'all' OR m.state = ? OR (? = 'open' AND m.state <> 'linked'))
              AND (? = '' OR m.reason = ?)
            ORDER BY exact DESC, CASE WHEN ? = '' THEN latest END DESC, m.name, m.id
            LIMIT ? OFFSET ?
        ''', (*args, value, value, name_variant, status, status, status, issue, issue, value,
              page_size, (page - 1) * page_size)).fetchall()
        items = []
        for row in rows:
            identity = row['id']
            conflict = db.execute('SELECT note,url FROM subject_lead_conflicts WHERE lead_id=?', (identity,)).fetchone()
            review = db.execute('SELECT * FROM subject_lead_reviews WHERE lead_id=?', (identity,)).fetchone()
            item = {
                'id': identity, 'name': row['name'], 'kind': row['kind'], 'status': row['state'],
                'subjectId': row['card_id'], 'issue': row['reason'],
                'suggestedAlias': query.strip() if row['exact'] and value != normalize_name(row['name']) else '',
            }
            if conflict:
                item['conflict'] = dict(conflict)
            checks = {}
            if review:
                details = json.loads(review['details'])
                checks = {entry['id']: entry for entry in details['works']}
                item['review'] = {'checkedOn': review['checked_on'], 'note': review['note'],
                                  'checked': len(checks), 'matched': sum(not v['issue'] for v in checks.values()),
                                  'ror': details.get('ror', ''), 'candidates': details.get('candidates', []),
                                  'related': details.get('related', []), 'locked': _review_locked(review, details)}
            # Keep the full evidence in storage. Show the disputed works first,
            # then the latest matches, with the same bounded payload as before.
            works = [json.loads(payload) for payload, in db.execute('''
                SELECT payload FROM subject_lead_evidence WHERE lead_id=? ORDER BY published DESC,work_id
            ''', (identity,))]
            if row['state'] == 'pending' and checks:
                works.sort(key=lambda work: (not checks.get(work['id'], {}).get('issue'),
                                             not checks.get(work['id'], {}).get('risk')))
            item['evidence'] = works[:6]
            item['checks'] = {w['id']: checks[w['id']] for w in works[:6] if w['id'] in checks}
            items.append(item)
    return {'items': items, 'total': total, 'page': page, 'pageSize': page_size, 'counts': counts, 'issues': issues}


def confirm(lead_id, reviewed_work, name, alias, path=None):
    work_id = reviewed_work['id']
    with connect(path) as db, db:
        db.execute('BEGIN IMMEDIATE')
        conflict = db.execute('SELECT note FROM subject_lead_conflicts WHERE lead_id = ?', (lead_id,)).fetchone()
        if conflict:
            raise SubjectLeadConflict(conflict['note'])
        review = db.execute('SELECT * FROM subject_lead_reviews WHERE lead_id=?', (lead_id,)).fetchone()
        if review:
            if review['subject_id'] and not db.execute(
                'SELECT 1 FROM subjects WHERE id=? AND lead_id=?', (review['subject_id'], lead_id)
            ).fetchone():
                raise SubjectLeadConflict('已关联现有卡片，请打开已有卡片。')
            details = json.loads(review['details'])
            if _review_locked(review, details):
                raise SubjectLeadConflict(review['note'])
            check = next((entry for entry in details['works'] if entry['id'] == work_id), None)
            if check and (check['issue'] or check.get('risk')):
                raise SubjectLeadConflict((check['issue'] or check['risk']) + '，请先核对原始署名。')
        row = db.execute('SELECT payload FROM subjects WHERE lead_id = ?', (lead_id,)).fetchone()
        existing = json.loads(row['payload']) if row else None
        if existing and existing.get('recordBasis') != 'bibliographic':
            return existing
        record = db.execute('''
            SELECT l.kind, l.name, e.payload FROM subject_leads l
            JOIN subject_lead_evidence e ON e.lead_id = l.id
            WHERE l.id = ? AND e.work_id = ?
        ''', (lead_id, work_id)).fetchone()
        if not record:
            raise KeyError('线索或所选论文不存在')
        work = json.loads(record['payload'])
        if work != reviewed_work:
            raise ValueError('论文线索已更新，请重新查询后核对')
        labels = dict.fromkeys((name, record['name'], alias, *(existing['aliases'] if existing else [])))
        labels.pop(name)
        labels.pop('', None)
        role = ('论文作者' if record['kind'] == 'person' else '论文署名机构')
        if work['affiliations']:
            role += '，发表时国内署名：' + '、'.join(work['affiliations'])
        links = {work['id']: {'title': 'OpenAlex 论文题录', 'url': f'https://openalex.org/{work_id}'}}
        if work['doi']:
            links[f'{work_id}-doi'] = {'title': '打开 DOI 原始出处', 'url': work['doi']}
        subject = {
            'id': existing['id'] if existing else uuid4().hex, 'kind': record['kind'], 'name': name,
            'aliases': list(labels), 'city': '', 'topics': [], 'identitySources': [],
            'reviewedOn': datetime.now(timezone(timedelta(hours=8))).date().isoformat(),
            'summary': '', 'sources': links, 'externalId': lead_id,
            'results': [{'title': work['title'], 'year': int(work['date'][:4]), 'role': role,
                         'stage': '已发表论文', 'sources': list(links), 'venue': work['venue'], 'date': work['date']}],
        }
        if existing:
            preserved = {key: value for key, value in existing.items() if key not in ('recordBasis', 'indexedThrough')}
            subject = {**preserved, **subject, 'city': existing['city'], 'topics': existing['topics'],
                       'sources': {**existing['sources'], **subject['sources']},
                       'identitySources': existing['identitySources'],
                       'results': [*subject['results'], *(result for result in existing['results']
                                                         if work_id not in result['sources'])]}
            db.execute('UPDATE subjects SET payload=? WHERE lead_id=?', (encode(subject), lead_id))
        else:
            db.execute('INSERT INTO subjects VALUES (?, ?, ?)', (subject['id'], lead_id, encode(subject)))
        db.execute('DELETE FROM subject_lead_reviews WHERE lead_id=?', (lead_id,))
        return subject
