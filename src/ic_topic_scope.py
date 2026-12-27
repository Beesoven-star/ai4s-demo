"""Shared IC topic classification and source-backed subject retrieval."""

from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from contextvars import ContextVar
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from urllib.parse import urlsplit

from src import discovery, paper_authorship, research_subjects


RESOURCE = research_subjects.ROOT / 'resources/ic_formal_topics.json'
REVIEW_RESOURCE = RESOURCE.with_name('ic_formal_topic_review.json')
SUBJECT_EVIDENCE = RESOURCE.with_name('ic_formal_subject_evidence.json')
ARXIV = re.compile(r'arxiv\.org/(?:abs|html|pdf)/(\d{4}\.\d+)', re.I)
DOI_PATH = re.compile(r'/CN/(10\.\d{4,9}/[^?#]+)', re.I)
WORK_ID = re.compile(r'openalex\.org/(?:works/)?(W\d+)', re.I)
CITED_TITLE = re.compile(
    r'\b(?:published(?:\s+a\s+technical\s+paper\s+titled)?|(?:paper|study)\s+titled)'
    r'\s+[“"]([^”"\r\n]{24,320})[”"]', re.I
)
EXCLUDED_DIRECTION = re.compile(
    r'^\s*(?:暂时?|当前|目前|本次)?(?:不做|不考虑|不涉及|不关注|不纳入|不评估|不调研|排除|跳过)'
    r'|(?:都|均)?(?:暂时?|本次)?(?:不考虑|不纳入|不开展|不调研)[\s。]*$'
    r'|^\s*(?:exclude|skip)\b|\bout of scope\s*$', re.I
)
RECOMMENDATION_CLAUSE_BREAK = re.compile(
    r'[,;。\n]+|(?:但是|但|不过|而是)\s*(?=要|做|改做|优先|重点|关注|评估|验证|调研)'
    r'|\b(?:but|instead)\s+(?=(?:we\s+)?(?:focus|prioritize|evaluate|verify|study)\b)'
)


def _title_key(value):
    return re.sub(r'[^\w]+', '', unicodedata.normalize('NFKC', value).casefold())


def public_subject_link(subject):
    return {key: value for key, value in subject.items() if key not in ('authorKeys', 'bylineAffiliations')}


def publication_author_links(item, subjects):
    authors = item.get('authorships', [])
    counts = Counter(paper_authorship.name_key(author['name']) for author in authors)
    links = []
    for author in authors:
        name = paper_authorship.name_key(author['name'])
        affiliations = author['affiliations']
        signature = json.dumps([name, sorted(_title_key(label) for label in affiliations)], ensure_ascii=False)
        context_key = hashlib.sha256(signature.encode('utf-8')).hexdigest()[:24]
        row = {**author}
        if counts[name] == 1 and not author.get('author_id_conflict'):
            row['identity_context'] = f"material:{item['id']}:byline:{context_key}"
        if counts[name] == 1 and not author.get('author_id_conflict'):
            matches = [subject['id'] for subject in subjects.values()
                       if subject['scope'] == 'person' and name in subject.get('authorKeys', ())
                       and (not author.get('affiliation_conflict') or subject.get('identityVerified'))]
            if len(matches) == 1:
                row['subject_id'] = matches[0]
            for affiliation in affiliations if not author.get('affiliation_conflict') else ():
                candidates = [subject['id'] for subject in subjects.values()
                              if affiliation in subject.get('bylineAffiliations', {}).get(name, ())]
                if len(candidates) == 1:
                    row.setdefault('affiliation_subjects', {})[affiliation] = candidates[0]
        links.append(row)
    return links


def verified_publication_affiliations(cards, path=None, *, graph=None):
    indexed, _, subjects = graph or material_subject_index(path, cards)
    affiliations = defaultdict(dict)
    for item_id, item in indexed.items():
        related = subjects[item_id]
        if item['kind'] != 'paper' or not any(row.get('authorKeys') for row in related.values()):
            continue
        for author in publication_author_links(item, related):
            if subject_id := author.get('subject_id'):
                for label in author['affiliations']:
                    affiliations[subject_id].setdefault(_title_key(label), label)
    return {identity: list(labels.values()) for identity, labels in affiliations.items()}


@lru_cache(maxsize=2)
def _load_catalog(modified_at):
    data = json.loads(RESOURCE.read_text(encoding='utf-8'))
    for row in data['topics']:
        terms = [row['terms'], *data.get('additional_terms', {}).get(row['id'], ())]
        row['pattern'] = re.compile(r'(?<![a-z0-9])(?:' + '|'.join(terms) + r')(?![a-z0-9])', re.I)
        aliases = data.get('recommendation_terms', {}).get(row['id'], ())
        row['recommendation_pattern'] = re.compile(
            r'(?<![a-z0-9])(?:' + '|'.join([*aliases, *terms]) + r')(?![a-z0-9])', re.I
        )
        exclusions = data.get('term_exclusions', {}).get(row['id'], ())
        if exclusions:
            row['term_exclusions'] = re.compile(r'(?<![a-z0-9])(?:' + '|'.join(exclusions) + r')(?![a-z0-9])', re.I)
        if exclusions := data.get('recommendation_exclusions', {}).get(row['id']):
            row['recommendation_exclusions'] = re.compile(r'(?<![a-z0-9])(?:' + '|'.join(exclusions) + r')(?![a-z0-9])', re.I)
    return data


_batch = ContextVar('ic_topic_batch', default=None)


@contextmanager
def classification_batch():
    """Use one version of the rules and avoid reclassifying shared papers in a single index build."""
    token = _batch.set((catalog(), {}))
    try:
        yield
    finally:
        _batch.reset(token)


def catalog():
    batch = _batch.get()
    return batch[0] if batch else _load_catalog(RESOURCE.stat().st_mtime_ns)


def names():
    return {row['id']: row['name'] for row in catalog()['topics']}


@lru_cache(maxsize=1)
def _load_subject_evidence(modified_at):
    return json.loads(SUBJECT_EVIDENCE.read_text(encoding='utf-8'))


def subject_evidence():
    return _load_subject_evidence(SUBJECT_EVIDENCE.stat().st_mtime_ns)


def reviewed_authorship(item):
    reviews = subject_evidence().get('authorship_reviews', {})
    keys = source_keys(item['url'], item.get('doi'), item.get('arxiv_id'))
    for key in sorted(keys, key=lambda value: (not value.startswith('doi:'), value)):
        if key in reviews:
            return paper_authorship.normalize(reviews[key])
    return {}


def install_reviewed_evidence():
    data = subject_evidence()
    if upgrades := data.get('bibliographic_upgrades'):
        research_subjects.register_collaboration_subjects(upgrades)
    # Some updates target optional review batches absent from a fresh installation.
    # Leave them pending until the corresponding card has been imported.
    known = {row['id'] for row in research_subjects.catalog()}
    known.update(row['id'] for row in data['subjects'])
    evidence = []
    for row in data.get('updates', ()):
        if row['subject'] not in known:
            continue
        key = row['key']
        sources = {key: {'title': row.get('sourceTitle', '原始论文与作者署名'), 'url': row['url']},
                   **row.get('supportingSources', {})}
        result = {field: row[field] for field in ('title', 'date', 'stage', 'role', 'topics')}
        result.update(year=int(row['date'][:4]), grade='B', sources=list(sources))
        evidence.append((row['subject'], sources, result, '2026-12-12'))
    return research_subjects.register_reviewed_subjects(data['subjects'], evidence)


def classify(title, body='', labels=(), explicit=()):
    batch = _batch.get()
    if not batch:
        return _classify(title, body, labels, explicit)
    key = (title, body[:6500], tuple(labels), tuple(explicit))
    cache = batch[1]
    if key not in cache:
        cache[key] = _classify(*key)
    return [{**item, 'terms': list(item['terms'])} for item in cache[key]]


def _classify(title, body, labels, explicit):
    config = catalog()
    mapped = {config['legacy_labels'].get(label, label) for label in labels}
    ranked = []
    normalized_title = title.replace(' ', '').casefold()
    for row in config['topics']:
        key = row['id']
        heading, excerpt = title, body[:6500]
        if exclusions := row.get('term_exclusions'):
            heading, excerpt = exclusions.sub(' ', heading), exclusions.sub(' ', excerpt)
        in_title = list(dict.fromkeys(term.casefold() for term in row['pattern'].findall(heading)))
        in_body = list(dict.fromkeys(term.casefold() for term in row['pattern'].findall(excerpt)))
        canonical = row['name'].replace(' ', '').casefold() in normalized_title
        score = (14 if canonical else 0) + (9 if key in explicit else 0) + (4 if key in mapped else 0)
        score += min(3, len(in_title)) * 5 + min(4, len(in_body)) * 2
        if score >= 4:
            ranked.append({'id': key, 'name': row['name'], 'score': score,
                           'terms': list(dict.fromkeys([*in_title, *in_body]))[:6], 'scope': row['scope']})
    ranked.sort(key=lambda row: -row['score'])
    if not ranked:
        return []
    cutoff = max(4, ranked[0]['score'] // 3)
    return [row for row in ranked if row['score'] >= cutoff][:3]


def save_material_review(item_id, topic_ids, reason, path=None):
    names_by_id = names()
    if len(set(topic_ids)) != len(topic_ids) or any(key not in names_by_id for key in topic_ids):
        raise ValueError('请选择不同的正式技术专题')
    if not reason.strip():
        raise ValueError('请填写归类依据')
    with closing(discovery._connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        item_id = discovery._resolve_item_id(db, item_id)
        if not db.execute('SELECT 1 FROM discovery_items WHERE id=?', (item_id,)).fetchone():
            raise KeyError(item_id)
        db.execute('''CREATE TABLE IF NOT EXISTS ic_formal_topic_reviews (
            item_id TEXT PRIMARY KEY, topics TEXT NOT NULL, reason TEXT NOT NULL)''')
        db.execute('''INSERT INTO ic_formal_topic_reviews VALUES (?, ?, ?)
                      ON CONFLICT(item_id) DO UPDATE SET topics=excluded.topics,reason=excluded.reason''',
                   (item_id, json.dumps(topic_ids), reason))
    _indexed_materials.cache_clear()


def source_keys(url='', doi='', arxiv=''):
    # Consumers may add citation IDs to their own set. Never mutate the cached keys.
    return set(_source_keys(url, doi, arxiv))


@lru_cache(maxsize=16384)
def _source_keys(url, doi, arxiv):
    keys = set()
    if url:
        try:
            normalized = discovery.normalize_url(url.split('#', 1)[0])
        except ValueError:
            normalized = ''
        if normalized:
            keys.add('url:' + normalized)
            parsed = urlsplit(normalized)
            if parsed.hostname in ('doi.org', 'dx.doi.org'):
                doi = doi or parsed.path[1:]
            elif matched := DOI_PATH.search(parsed.path):
                doi = doi or matched[1]
            if matched := ARXIV.search(normalized):
                arxiv = arxiv or matched[1]
            if matched := WORK_ID.search(normalized):
                keys.add('work:' + matched[1].upper())
    if doi and (normal := discovery.normalize_doi(doi)):
        keys.add('doi:' + normal)
    if arxiv and (normal := discovery.normalize_arxiv(arxiv)):
        keys.add('arxiv:' + normal)
    return frozenset(keys)


def work_topics(work):
    labels = work.get('topics', [])
    explicit = [work['topic']] if work.get('topic') else []
    result = list(dict.fromkeys([
        *[value for value in [*explicit, *labels] if value in names()],
        *[row['id'] for row in classify(work['title'], work.get('route', ''), labels, explicit)],
    ]))
    if not result and work.get('verifiedByline') and work.get('verifiedAbstract'):
        return [a['id'] for a in _screened_assignment(work['title'],work['verifiedAbstract'])]
    return result


def _screened_assignment(title,body):
    from src.subject_relevance import topic_evidence
    match=topic_evidence(title,body)
    if match:
        key,term=match
        for topic in catalog()['topics']:
            if topic['id']==key:
                return [{'id':key,'name':topic['name'],'terms':[term],'scope':topic['scope'],'score':4}]
    return []


def _signature(path):
    paths = (path, Path(str(path) + '-wal'))
    return tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in paths)


@lru_cache(maxsize=3)
def _indexed_materials(path, signature, catalog_version):
    from src import ic_topics

    records = {}
    event_topics = defaultdict(set)
    allowed = names()
    if not path.exists():
        return records
    topics = ic_topics.get_topics() if path == discovery._path().resolve() else ic_topics.get_topics(path)
    for topic in topics:
        for event in topic['events']:
            source_ids = [source['id'] for source in event['sources']]
            if topic['id'] in allowed:
                for source_id in source_ids:
                    event_topics[source_id].add(topic['id'])
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='discovery_items'").fetchone():
            return records
        reviews = {key: (row['topics'], row['reason']) for key, row in
                   json.loads(REVIEW_RESOURCE.read_text(encoding='utf-8')).items()}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='ic_formal_topic_reviews'").fetchone():
            reviews.update({key: (json.loads(ids), reason)
                            for key, ids, reason in db.execute('SELECT item_id,topics,reason FROM ic_formal_topic_reviews')})
        for item_id, payload in db.execute('SELECT id,payload FROM discovery_items'):
            item = json.loads(payload)
            body = item.get('abstract_text') or item.get('summary') or ''
            assignments = classify(item['title'], body, item.get('topics', []), event_topics.get(item_id, ()))
            if review := reviews.get(item_id):
                assignments = [{'id': key, 'name': allowed[key], 'terms': [], 'score': 0}
                               for key in review[0] if key in allowed]
            elif not assignments and item['content_type']=='paper':
                from src.subject_relevance import PROFILE_NOTE
                if (item.get('verification_note') or '').startswith(PROFILE_NOTE):
                    assignments = _screened_assignment(item['title'],body)
            public_excerpt = item.get('origin') == 'collected' and item.get('sample_role') == 'live' and \
                bool(item.get('abstract_text') or item.get('summary_kind') == 'source')
            records[item_id] = {
                'id': item_id, 'title': item['title'], 'kind': item['content_type'], 'source': item['source'],
                'date': item.get('published_at'), 'url': item['url'], 'assignments': assignments,
                'evidence_text': body[:1500],
                # Manual notes and demo records are not public model inputs.
                'source_excerpt': public_excerpt,
                # Some public papers lack an abstract. Their indexed publication
                # IDs and authors may still identify a locally held full text.
                **({'public_bibliography': True, 'public_authors': item.get('authors') or [],
                    'public_arxiv_version': item.get('arxiv_version') or ''}
                   if item['content_type'] == 'paper' and item.get('origin') == 'collected'
                   and item.get('sample_role') == 'live' else {}),
                # Keep the bounded preview for existing consumers. Evidence selection
                # needs the end of a public abstract before applying its own budget.
                **({'source_abstract': body} if public_excerpt and item['content_type'] == 'paper'
                    and len(body) > 1500 else {}),
                'keys': source_keys(item['url'], item.get('doi'), item.get('arxiv_id')),
                'authorships': (reviewed_authorship(item) or item).get('authorships', [])
                if item['content_type'] == 'paper' else [],
                'citation_titles': CITED_TITLE.findall(body[:1800]) if item['content_type'] == 'news' else [],
                'review': {'reason': review[1]} if review else None,
            }
    return records


def public_abstract(paper):
    """The collected source only. Never fall back to editorial or demo text."""
    if paper and paper.get('source_excerpt') and paper.get('kind') == 'paper':
        return paper.get('source_abstract') or paper.get('evidence_text') or ''
    return ''


def indexed_materials(path=None):
    path = discovery._path(path).resolve()
    return _indexed_materials(path, _signature(path),
                              (RESOURCE.stat().st_mtime_ns, REVIEW_RESOURCE.stat().st_mtime_ns,
                               SUBJECT_EVIDENCE.stat().st_mtime_ns))


def recommend(title, goal='', capabilities='', path=None):
    hyphens = str.maketrans('‐‑–—', '----')
    fields = []
    for value, weight in ((title, 5), (goal, 6), (capabilities, 5)):
        normalized = unicodedata.normalize('NFKC', value).casefold().translate(hyphens)
        clauses = RECOMMENDATION_CLAUSE_BREAK.split(normalized)
        fields.append((' ; '.join(clause for clause in clauses if not EXCLUDED_DIRECTION.search(clause)), weight))
    field_keys = [_title_key(value) for value, _ in fields]
    generic = {'gpu', 'risc-v', 'fpga', 'asic', 'eda', 'spice', 'cmos devices', '处理器', '晶圆', '供电'}
    ranked = []
    for row in catalog()['topics']:
        weights = {}
        name_key = _title_key(row['name'])
        exact = any(name_key in key for key in field_keys)
        for value, weight in fields:
            if exclusions := row.get('term_exclusions'):
                value = exclusions.sub(' ', value)
            if exclusions := row.get('recommendation_exclusions'):
                value = exclusions.sub(' ', value)
            for term in row['recommendation_pattern'].findall(value):
                contribution = 3 if term in generic else weight
                weights[term] = max(contribution, weights.get(term, 0))
        if not weights and not exact:
            continue
        terms = sorted(weights, key=weights.get, reverse=True)[:4]
        score = sum(weights[term] for term in terms if term not in generic) + 14 * exact
        if not score:
            score = 3
        ranked.append({'id': row['id'], 'name': row['name'], 'score': score, 'terms': terms, 'scope': row['scope']})
    ranked.sort(key=lambda row: -row['score'])
    if not ranked:
        return []
    top_score = ranked[0]['score']
    cutoff = max(5, top_score // 3) if top_score >= 5 else 3
    counts = Counter(row['id'] for material in indexed_materials(path).values() for row in material['assignments'])
    return [{**row, 'materials': counts[row['id']]} for row in ranked[:3] if row['score'] >= cutoff]


def coverage(path=None, *, with_subjects=False, cards=None):
    fields = {'total': 0, 'assigned': 0, 'outOfScope': 0}
    if with_subjects:
        fields.update(linked=0, pendingSubject=0)
        indexed, _, subjects = material_subject_index(path, cards)
    else:
        indexed = indexed_materials(path)
    totals = {kind: dict(fields) for kind in ('paper', 'news')}
    for item in indexed.values():
        row = totals[item['kind']]
        row['total'] += 1
        row['assigned'] += bool(item['assignments'])
        row['outOfScope'] += bool(item['review'] and not item['assignments'])
        if with_subjects and item['assignments']:
            row['linked' if subjects[item['id']] else 'pendingSubject'] += 1
    return totals


def material_subject_index(path=None, cards=None):
    indexed = indexed_materials(path)
    by_key = defaultdict(set)
    for item_id, item in indexed.items():
        for key in item['keys']:
            by_key[key].add(item_id)
    subjects = defaultdict(dict)
    supplemental = {}
    cards = research_subjects.catalog() if cards is None else cards
    seed_sources = json.loads(research_subjects.SEED.read_text(encoding='utf-8'))['sources']
    catalog_by_id = {card['id']: card for card in cards}
    person_ids = Counter(card.get('externalId') for card in cards if card['kind'] == 'person')
    people_by_name = defaultdict(dict)
    for subject in cards:
        if subject['collaborationScope'] == 'parent':
            continue
        if subject['kind'] == 'person':
            for label in [subject['name'], *subject['aliases']]:
                people_by_name[paper_authorship.name_key(label)][subject['id']] = subject
        for work in subject.get('results', []):
            available_sources = seed_sources | subject.get('sources', {})
            links = [available_sources.get(key, {}) for key in work['sources']]
            keys = {key for link in links if '交叉核对' not in link.get('title', '')
                    for key in source_keys(link.get('url', ''))}
            item_ids = {item_id for key in keys for item_id in by_key.get(key, ())
                        if not key.startswith('url:') or len(links) == 1 or indexed[item_id]['title'] == work['title']}
            identity = {'id': subject['id'], 'name': subject['name'],
                        'scope': subject['collaborationScope'], 'role': work['role']}
            for item_id in item_ids:
                subjects[item_id][subject['id']] = identity
            paper_keys = {key for key in keys if not key.startswith('url:')}
            if item_ids or not paper_keys:
                continue
            assignments = [row for row in classify(work['title'], work.get('route', ''), work.get('topics', ()),
                                                  work_topics(work))]
            key = next((key for link in links if '会议版本' not in link.get('title', '') and
                        '交叉核对' not in link.get('title', '') for key in source_keys(link.get('url', ''))
                        if key.startswith('doi:')), min(paper_keys))
            resource = next((link.get('url') for link in links if key in source_keys(link.get('url', ''))), None)
            if not resource:
                continue
            entry = supplemental.setdefault(key, {'id': key, 'title': work['title'], 'kind': 'paper',
                                                   'source': work.get('venue') or '主体论文依据', 'url': resource,
                                                   'date': work.get('date') or str(work['year']),
                                                   'assignments': assignments})
            if work.get('verifiedAbstract'):
                entry['evidence_text'] = work['verifiedAbstract'][:1500]
            subjects[entry['id']][subject['id']] = identity
    subject_ids = {row['externalId']: row for row in cards
                   if row.get('externalId') and row['collaborationScope'] != 'parent'}
    reviewed_evidence = subject_evidence()
    reviewed_units = [
        (catalog_by_id[identity], [tuple(_title_key(term) for term in signature) for signature in signatures])
        for identity, signatures in reviewed_evidence.get('affiliation_links', {}).items()
        if identity in catalog_by_id and catalog_by_id[identity]['collaborationScope'] in ('institution', 'unit', 'team')
    ]
    reviewed_byline = reviewed_evidence.get('publication_author_affiliations', {})
    confirmed_authors = reviewed_evidence.get('publication_verified_authors', {})
    subject_db = research_subjects.database_path().resolve()
    conflicted_ids = set()
    if subject_ids and subject_db.exists():
        with research_subjects.connect(subject_db) as db:
            conflicted_ids = {row['lead_id'] for row in db.execute('SELECT lead_id FROM subject_lead_conflicts')}
            lead_rows = db.execute('''SELECT e.lead_id,e.payload FROM subject_lead_evidence e
                JOIN subjects s ON s.lead_id=e.lead_id
                LEFT JOIN subject_lead_conflicts c ON c.lead_id=e.lead_id
                WHERE c.lead_id IS NULL''')
            for indexed_work in lead_rows:
                subject = subject_ids.get(indexed_work['lead_id'])
                if not subject:
                    continue
                work = json.loads(indexed_work['payload'])
                keys = source_keys(doi=work.get('doi'))
                for item_id in {item_id for key in keys for item_id in by_key.get(key, ())}:
                    if indexed[item_id]['kind'] != 'paper':
                        continue
                    affiliations = work.get('affiliations', [])
                    role = 'OpenAlex 论文署名' + ('：' + '、'.join(affiliations) if affiliations else '')
                    subjects[item_id].setdefault(subject['id'], {'id': subject['id'], 'name': subject['name'],
                                                                 'scope': subject['collaborationScope'], 'role': role})
    for item in indexed.values():
        paper_byline = {}
        confirmed_people = set()
        if item['kind'] == 'paper':
            for key in item['keys']:
                paper_byline.update(reviewed_byline.get(key, {}))
                confirmed_people.update(confirmed_authors.get(key, ()))
        author_counts = Counter(paper_authorship.name_key(author['name']) for author in item['authorships'])
        author_ids = Counter(author.get('openalex_author_id') for author in item['authorships'])
        for author in item['authorships']:
            name = paper_authorship.name_key(author['name'])
            if not author.get('affiliation_conflict'):
                for affiliation in author['affiliations']:
                    label = _title_key(affiliation)
                    for unit, signatures in reviewed_units:
                        if any(all(term in label for term in signature) for signature in signatures):
                            related = subjects[item['id']].setdefault(unit['id'], {
                                'id': unit['id'], 'name': unit['name'], 'scope': unit['collaborationScope'],
                                'role': '论文逐作者署名：' + affiliation,
                            })
                            if author_counts[name] == 1 and not author.get('author_id_conflict'):
                                authors = related.setdefault('authorKeys', [])
                                if name not in authors:
                                    authors.append(name)
                                labels = related.setdefault('bylineAffiliations', {}).setdefault(name, [])
                                if affiliation not in labels:
                                    labels.append(affiliation)
            external_id = author.get('openalex_author_id')
            if (author_counts[name] != 1 or author.get('author_id_conflict') or
                    (external_id and author_ids[external_id] != 1)):
                continue
            matches = people_by_name.get(name, {})
            proven = [identity for identity in matches.keys() & confirmed_people & subjects[item['id']].keys()
                      if (claimed := matches[identity].get('externalId')) not in conflicted_ids
                      and (not external_id or not claimed or external_id == claimed)]
            if len(proven) == 1:
                # A reviewed publication can establish the person without
                # supplying missing publication affiliations.
                related = subjects[item['id']][proven[0]]
                related.update(authorKeys=[name], identityVerified=True)
                continue
            if author.get('affiliation_conflict') or not author['affiliations']:
                continue
            if len(matches) != 1:
                continue
            subject = next(iter(matches.values()))
            organization = catalog_by_id.get(subject.get('publicationInstitutionId') or subject.get('parentId'), {})
            affiliations = {paper_authorship.name_key(label) for label in author['affiliations']}
            known = {paper_authorship.name_key(label) for label in
                     [subject.get('affiliation', ''), organization.get('name', ''), *organization.get('aliases', ())] if label}
            if subject['id'] in subjects[item['id']]:
                known.update(paper_authorship.name_key(label) for label in paper_byline.get(subject['id'], ()))
            claimed_id = subject.get('externalId')
            if claimed_id in conflicted_ids or (external_id and claimed_id and external_id != claimed_id):
                continue
            identity_match = bool(external_id and external_id == claimed_id and person_ids[external_id] == 1)
            if identity_match or affiliations & known:
                related = subjects[item['id']].setdefault(subject['id'], {
                    'id': subject['id'], 'name': subject['name'], 'scope': 'person',
                    'role': '论文署名：' + '、'.join(author['affiliations']),
                })
                related['authorKeys'] = [name]
    for item_id, reviewed_links in reviewed_evidence['links'].items():
        if item_id not in indexed:
            continue
        links = reviewed_links if isinstance(reviewed_links, list) else [reviewed_links]
        for link in links:
            subject = catalog_by_id.get(link['id'])
            if subject and subject['collaborationScope'] != 'parent':
                # A reviewed description augments the byline. It should not erase
                # distinct, conflict-checked author identities on the same paper.
                prior = subjects[item_id].get(subject['id'], {})
                subjects[item_id][subject['id']] = {
                    **{k: prior[k] for k in ('authorKeys', 'bylineAffiliations', 'identityVerified') if k in prior},
                    'id': subject['id'], 'name': subject['name'], 'role': link['role'],
                    'scope': subject['collaborationScope'],
                    **({'evidenceUrl': link['evidenceUrl']} if link.get('evidenceUrl') else {}),
                    **({'topicIds': link['topicIds']} if 'topicIds' in link else {}),
                }
    by_title = defaultdict(list)
    cited_publications = reviewed_evidence.get('publication_citations', {})
    citation_keys = {key for keys in cited_publications.values() for key in keys}
    cited_by_key = defaultdict(list)
    for paper in [*indexed.values(), *supplemental.values()]:
        if paper['kind'] == 'paper':
            by_title[_title_key(paper['title'])].append(paper)
            for key in (paper.get('keys') or source_keys(paper['url'])) & citation_keys:
                cited_by_key[key].append(paper)
    for item in indexed.values():
        if item['kind'] != 'news':
            continue
        citations = [cited_by_key[key] for key in cited_publications.get(item['id'], ())]
        citations.extend(by_title[_title_key(title)] for title in item['citation_titles'])
        for matches in citations:
            if len(matches) != 1:
                continue
            paper = matches[0]
            # News reports can inherit publication attribution, never unverified names from the article.
            for subject in subjects[paper['id']].values():
                link = subjects[item['id']].setdefault(subject['id'], {
                    **public_subject_link(subject),
                    'role': f"报道明确引用该主体署名的论文《{paper['title']}》。{subject['role']}",
                })
                citation = {'title': paper['title'], 'url': paper['url'],
                            'topicIds': [topic['id'] for topic in paper['assignments']],
                            'materialId': paper['id'] if paper['id'] in indexed else None}
                linked_papers = link.setdefault('citedPapers', [])
                if citation not in linked_papers:
                    linked_papers.append(citation)
                link.setdefault('citedPaper', citation)
    return indexed, supplemental, subjects


def topic_materials(topic_id, cards=None, path=None, kind=None, offset=0, limit=20, query='', subject_status=None):
    if topic_id not in names() and topic_id not in ('assigned', 'unassigned'):
        raise KeyError(topic_id)
    indexed, supplemental, subjects = material_subject_index(path, cards)
    rows = []
    subject_coverage = {'linked': 0, 'pending': 0}
    terms = query.casefold().split()
    candidates = indexed.values() if topic_id in ('assigned', 'unassigned') else [*indexed.values(), *supplemental.values()]
    for item in candidates:
        if kind and item['kind'] != kind:
            continue
        assignments = item['assignments']
        if topic_id == 'unassigned':
            matches_topic = not assignments and not item.get('review')
        elif topic_id == 'assigned':
            matches_topic = bool(assignments)
        else:
            matches_topic = any(a['id'] == topic_id for a in assignments)
        if not matches_topic:
            continue
        related = [public_subject_link(subject) for subject in subjects[item['id']].values()]
        if terms:
            text = ' '.join([item['title'], item['source'], *(s['name'] for s in related)]).casefold()
            if not all(term in text for term in terms):
                continue
        status = 'linked' if related else 'pending'
        subject_coverage[status] += 1
        if subject_status and status != subject_status:
            continue
        rows.append({**{key: value for key, value in item.items() if key not in ('keys', 'authorships', 'citation_titles')},
                     'subjects': related, 'inLibrary': item['id'] in indexed})
    rows.sort(key=lambda row: (row['date'] or '', row['id']), reverse=True)
    return {'total': len(rows), 'items': rows[offset:offset + limit],
            'subjects': len({s['id'] for row in rows for s in row['subjects']}), 'subjectCoverage': subject_coverage}
