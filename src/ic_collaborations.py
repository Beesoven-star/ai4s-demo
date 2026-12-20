"""Reviewed IC/AI co-publications. A byline alone is only a lead.

The B grade covers a narrow fact: named participants co-authored a public
AI study. It never changes the grade of a hardware result or a task offer.
"""
from datetime import date
from functools import lru_cache
from html import unescape
from itertools import combinations
import hashlib
import json
import re
from urllib.parse import urlsplit

from src import ic_topic_scope, paper_authorship, research_subjects

RESOURCE = research_subjects.ROOT / 'resources/ic_visit_collaborations.json'
BYLINES = RESOURCE.with_name('ic_visit_bylines.json')
TRACKS = {'design': '用 AI 做芯片研究', 'compute': '为 AI 做芯片'}
VERSION = re.compile(r'arxiv\.org/(?:abs|pdf|html)/\d+\.\d+(v\d+)', re.I)


def study_id(url):
    keys = ic_topic_scope.source_keys(url)
    return next((k for k in sorted(keys) if k.startswith(('doi:', 'arxiv:'))), url.split('#')[0].rstrip('/'))


def matches(url, review):
    """An explicitly different arXiv version cannot prove the reviewed byline."""
    if not url:
        return False
    if url.split('#')[0] == review['bylineUrl'].split('#')[0]:
        return True
    if study_id(url) != study_id(review['url']):
        return False
    version, checked = VERSION.search(url), VERSION.search(review['url'])
    return not version or not checked or version[1] == checked[1]


def _normal(value):
    return ''.join(ch for ch in unescape(value).casefold() if ch.isalnum())


def validate(study):
    parties = study['parties']
    if not study['topics'] or study['track'] not in TRACKS or not study['aiUse'].strip() or not study['question'].strip():
        raise ValueError('请标明研究方向、AI 的具体用途和拟核对的问题。')
    if not study_id(study['url']).startswith(('arxiv:', 'doi:')):
        raise ValueError('论文须有可追溯的 DOI 或 arXiv 编号。')
    for url in [study['url'], study['bylineUrl']]:
        if urlsplit(url).scheme != 'https' or not urlsplit(url).hostname:
            raise ValueError('请提供有效的论文和署名链接。')
    if len(parties) < 2:
        raise ValueError('至少需要双方的署名。')
    for field in ('id', 'author', 'affiliation'):
        normalize = paper_authorship.name_key if field == 'author' else _normal
        values = {normalize(p[field]) for p in parties}
        if not all(values) or len(values) != len(parties):
            raise ValueError('请核实双方的不同作者及其署名单位，单人双署名不计作跨单位合作。')
    date.fromisoformat(study['reviewedOn'])


@lru_cache(maxsize=2)
def _read(path, modified):
    records = json.loads(path.read_text(encoding='utf-8'))
    result = {}
    for record in records:
        validate(record)
        key = study_id(record['url'])
        if key in result:
            raise ValueError(f'合作论文重复登记 {key}')
        result[key] = record
    return result


def reviewed():
    return _read(RESOURCE, RESOURCE.stat().st_mtime_ns)


@lru_cache(maxsize=1)
def bylines(path, modified):
    return json.loads(path.read_text(encoding='utf-8'))


def publication_authors(candidate, message):
    """Keep only exact DOI/title matches and public author/affiliation pairs."""
    if ('doi:' + str(message.get('DOI', '')).lower() != candidate['studyId'] or
            not message.get('title') or _normal(message['title'][0]) != _normal(candidate['title']) or
            message.get('update-to') or EXCLUDED.search(message['title'][0])):
        return []
    data = paper_authorship.crossref(message, candidate['bylineUrl'])
    return [{'author': unescape(a['name']), 'affiliation': unescape(org)}
            for a in data.get('authorships', ()) for org in a['affiliations'] if org]


def attribution_allowed(card, entry):
    """A university alone cannot establish a lab or department on that campus."""
    names = [card['name'], *card.get('aliases', ())]
    if card['scope'] == 'person':
        return paper_authorship.name_key(entry['author']) in {paper_authorship.name_key(n) for n in names}
    affiliation = _normal(entry['affiliation'])
    if any(len(key := _normal(n)) >= 4 and key in affiliation for n in names):
        return True
    # Institution order can differ, e.g. "University, Department" versus
    # "Department, University". Require all the identifying components.
    for name in names:
        parts = [_normal(x) for x in re.split('[,，]', name) if len(_normal(x)) > 3]
        if len(parts) > 1 and all(p in affiliation for p in parts):
            return True
    return False


def _separate(a, left, b, right, authors):
    if (paper_authorship.name_key(left['author']) == paper_authorship.name_key(right['author'])
            or _normal(left['affiliation']) == _normal(right['affiliation'])):
        return False
    for card, own, other in ((a, left, right), (b, right, left)):
        if card['scope'] != 'person' and attribution_allowed(card, other):
            return False
        if any(paper_authorship.name_key(entry['author']) == paper_authorship.name_key(own['author'])
               and _normal(entry['affiliation']) == _normal(other['affiliation']) for entry in authors):
            return False
    return True


def _blocker(parties, authors, conflict, raw):
    if conflict:
        return '署名记录有冲突，需先核对原文并更正资料。'
    if authors:
        if sum(bool(p['slots']) for p in parties) < 2:
            return '出版记录无法对应到两张具体卡片，需补充院系署名或核实别名。'
        if not any(_separate(a, authors[i], b, authors[j], authors)
                   for a, b in combinations(parties, 2) for i in a['slots'] for j in b['slots']):
            return '目前只看到同一单位或相互重叠的署名，需补充独立合作方。'
    elif raw and all(p['scope'] == 'person' for p in parties):
        affiliations = [{_normal(org) for entry in raw if attribution_allowed(p, {'author': entry['name']})
                         for org in entry.get('affiliations', [])} for p in parties]
        if all(affiliations) and len(set.union(*affiliations)) == 1:
            return '原文中这些作者仅署名同一单位，需补充独立合作方。'
    return ''


def edges(catalog, records, works=None):
    """Use only installed subjects. Scope task comparisons to the task's own papers."""
    if works is not None:
        urls = {work['url'] for work in works if work.get('url')}
    for key, record in records.items():
        if works is not None and not any(matches(url, record) for url in urls):
            continue
        parties = [{**p, 'name': catalog[p['id']]['name']} for p in record['parties']
                   if p['id'] in catalog and catalog[p['id']].get('collaborationScope') != 'parent']
        if len(parties) < 2:
            continue
        proof = {**record, 'title': ' '.join(record['title'].split()), 'studyId': key, 'grade': 'B', 'parties': parties,
                 'trackName': TRACKS[record['track']]}
        form = 'preprint' if key.startswith('arxiv:') else 'paper'
        for left, right in combinations(parties, 2):
            yield (left['id'], right['id'], form, {**proof, 'id': key, 'topic': record['topics'][0]}, True)


def visit_works(card):
    """Use reviewed paper scope for visits only, retaining original result grades."""
    proofs = {s['studyId']: s for p in card['partners'] for s in p['sources'] if s.get('studyId')}
    if not proofs:
        return card['results']
    rows = []
    for work in card['results']:
        proof = next((p for p in proofs.values() if any(matches(s['url'], p) for s in work['sources'])), None)
        if proof:
            work = {**work, 'formalTopics': proof['topics'], 'visitStudy': proof['studyId'], 'visitTitle': proof['title'],
                    'visitContext': proof['aiUse'], 'visitTrack': 'ai-for-ic' if proof['track'] == 'design' else 'ic-for-ai'}
        rows.append(work)
    return rows

# These expressions can only create a lead. No score or regular expression can
# set the AI cooperation flag. A reviewer must check both the work and byline.
AI_SIGNAL = re.compile(
    r'\b(?:LLMs?|VLMs?|AI|DNNs?|SNNs?|CNNs?|transformers?|BERT|GPT|agentic|machine learning|'
    r'deep learning|reinforcement learning|graph learning|neural[- ]network\w*|'
    r'large language models?|retrieval[- ]augmented generation|diffusion models?)\b|'
    r'人工智能|大模型|智能体|深度学习|机器学习|强化学习|神经网络', re.I)
EXCLUDED = re.compile(r'\b(?:withdrawn|retracted|retraction|errat(?:um|a)|correction to)\b|撤稿|撤回|勘误', re.I)
TABLE = """CREATE TABLE IF NOT EXISTS judgment_collaboration_reviews (
    study TEXT PRIMARY KEY, signature TEXT NOT NULL, payload TEXT NOT NULL
)"""


def discover(graph, catalog, eligible):
    """Group the incoming bibliographic clues by publication, never by author pair."""
    indexed, supplemental, links = graph
    fixed = reviewed()
    deposited = bylines(BYLINES, BYLINES.stat().st_mtime_ns)
    candidates = {}
    for material in [*indexed.values(), *supplemental.values()]:
        if material.get('kind') != 'paper' or not material.get('url') or not material.get('assignments'):
            continue
        key = study_id(material['url'])
        if not key.startswith(('doi:', 'arxiv:')) or key in fixed or key in candidates:
            continue
        title = material['title']
        if EXCLUDED.search(title):
            continue
        signal = AI_SIGNAL.search(title) or AI_SIGNAL.search(material.get('evidence_text') or '')
        if not signal:
            continue
        identities = links.get(material['id'], {})
        # A parent university, one lab and three of its authors do not constitute
        # five independent counterparties. Prefer the specific unit at each site.
        units = {s for s in identities if s in eligible and catalog[s]['collaborationScope'] != 'person'}
        parents = {catalog[s].get('parentId') for s in units}
        chosen = sorted(units - parents)
        represented = set(chosen) | parents
        represented_names = {_normal(catalog[s]['name']) for s in chosen}
        signers = {name for s in chosen for name in identities[s].get('authorKeys', ())}
        for s in sorted(identities):
            if s not in eligible or s in units:
                continue
            row = catalog[s]
            site = row.get('publicationInstitutionId') or row.get('parentId')
            names = [row['name'], *row.get('aliases', [])]
            if (not site or site in represented or _normal(row.get('affiliation') or '') in represented_names
                    or any(paper_authorship.name_key(n) in signers for n in names)
                    or any(_normal(n) in _normal(identities[u].get('role', '')) for u in chosen for n in names
                           if len(_normal(n)) >= 5)):
                continue
            represented.add(site)
            chosen.append(s)
        if len(chosen) < 2:
            continue
        parties = [{'id': s, 'name': catalog[s]['name'], 'scope': catalog[s]['collaborationScope'],
                    'aliases': catalog[s].get('aliases', []),
                    'role': identities[s].get('role', '')[:320]} for s in chosen]
        if key.startswith('doi:'):
            url = 'https://doi.org/' + key[4:]
            byline = 'https://api.crossref.org/works/' + key[4:]
        else:
            url = 'https://arxiv.org/abs/' + key[6:]
            byline = 'https://arxiv.org/html/' + key[6:]
        topics = [t['id'] for t in material['assignments']]
        conflict = any(a.get('affiliation_conflict') or a.get('author_id_conflict')
                       for a in material.get('authorships') or ())
        published = deposited.get(key, {})
        authors = published.get('authors', []) if _normal(published.get('title', '')) == _normal(title) else []
        for party in parties:
            party['slots'] = [i for i, entry in enumerate(authors) if attribution_allowed(party, entry)]
        item = {'studyId': key, 'title': title, 'date': material.get('date') or '', 'url': url,
                'bylineUrl': byline, 'topics': topics, 'parties': parties, 'signal': signal[0],
                'blocker': _blocker(parties, authors, conflict, material.get('authorships')),
                'conflict': conflict, 'materialId': material['id'], 'authors': authors}
        fingerprint = {**item, 'sourceUrl': material['url'], 'abstract': material.get('evidence_text'),
                       'authorships': material.get('authorships')}
        item['signature'] = hashlib.sha256(json.dumps(fingerprint, sort_keys=True, ensure_ascii=False,
                                                     default=str).encode()).hexdigest()
        candidates[key] = item
    return candidates


def saved_reviews(path=None):
    with research_subjects.connect(path) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='judgment_collaboration_reviews'").fetchone():
            return {}
        return {row['study']: (row['signature'], json.loads(row['payload']))
                for row in db.execute('SELECT * FROM judgment_collaboration_reviews')}


def current_reviews(candidates, saved):
    # If the source or its attributions change it has to be checked again.
    return {key: review for key, (signature, review) in saved.items()
            if key in candidates and signature == candidates[key]['signature']}


def decide(candidate, body, today):
    if not candidate or candidate['signature'] != body['signature']:
        raise ValueError('资料或关联卡片已更新，请刷新后重新核对。')
    decision = {'status': body['status'], 'reviewedOn': today.isoformat()}
    if body['status'] != 'confirmed':
        return decision
    if not body['checked'] or candidate['conflict']:
        raise ValueError('请先核清论文署名和 AI 研究内容。存在署名冲突的论文需先更正来源。')
    if candidate.get('blocker'):
        raise ValueError(candidate['blocker'])
    if body['topic'] not in candidate['topics']:
        raise ValueError('所选方向不在该论文的专题范围内。')
    if not AI_SIGNAL.search(body['aiUse']) or EXCLUDED.search(body['aiUse']):
        raise ValueError('请写明所用的 AI 方法或模型，以及共同研究的具体内容。')
    cards = {p['id']: p for p in candidate['parties']}
    parties = body['parties']
    if len(parties) < 2 or any(p['id'] not in cards for p in parties):
        raise ValueError('请从这篇论文的关联卡片中选择至少两方。')
    for p in parties:
        card = cards[p['id']]
        if candidate['authors'] and {'author': p['author'], 'affiliation': p['affiliation']} not in candidate['authors']:
            raise ValueError('作者与单位的对应关系不在本篇出版记录中。')
        if not attribution_allowed(card, p):
            raise ValueError('署名与所选卡片不符。请核对姓名、单位层级和别名。')
        if any('@' in value or '://' in value for value in (p['author'], p['affiliation'])):
            raise ValueError('请只填写公开署名，不填写联系方式或链接。')
    for p, q in combinations(parties, 2):
        if not _separate(cards[p['id']], p, cards[q['id']], q, candidate['authors']):
            raise ValueError('署名存在重叠，请分别选取能独立代表各方的作者。')
    url, byline = candidate['url'], candidate['bylineUrl']
    if candidate['studyId'].startswith('arxiv:'):
        if not body['version']:
            raise ValueError('请填写已核实署名的 arXiv 版本号。')
        url = byline = byline + 'v' + str(body['version'])
    elif not candidate['authors']:
        byline = url
    paper = {'title': candidate['title'], 'date': candidate['date'], 'url': url, 'bylineUrl': byline,
             'topics': [body['topic']], 'reviewedOn': today.isoformat(), 'track': body['track'],
             'aiUse': body['aiUse'], 'question': body['question'], 'parties': parties}
    validate(paper)
    return {**decision, 'paper': paper}


def save_review(candidate, body, today, path=None):
    decision = decide(candidate, body, today)
    with research_subjects.connect(path) as db, db:
        db.execute(TABLE)
        db.execute('BEGIN IMMEDIATE')
        previous = db.execute('SELECT * FROM judgment_collaboration_reviews WHERE study=?',
                              (candidate['studyId'],)).fetchone()
        current = (json.loads(previous['payload'])['status']
                   if previous and previous['signature'] == candidate['signature'] else 'pending')
        if current != body['previous']:
            raise ValueError('核对状态已变更，请先刷新。')
        db.execute('INSERT INTO judgment_collaboration_reviews VALUES (?, ?, ?) ON CONFLICT(study) DO UPDATE SET '
                   'signature=excluded.signature,payload=excluded.payload',
                   (candidate['studyId'], candidate['signature'], research_subjects.encode(decision)))
    return decision

