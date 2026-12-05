"""Deterministic links from saved research questions to newly collected material."""

from contextlib import closing
from datetime import datetime, timedelta
import json
import re

from src import discovery
from src.ic_observations import load_catalog
from src.research_analysis import question_sources


LOOKBACK_DAYS = 30
PER_TYPE_LIMIT = 3
EN_WORD = re.compile(r'[A-Za-z][A-Za-z0-9]*')
HAN_RUN = re.compile(r'[\u3400-\u9fff]+')
PHRASE_ENDINGS = frozenset(
    'a an and as at based by design for from in into is new of on or our systems research '
    'study technology the that this to using via was we with'.split()
)
SEPARATORS = re.compile(r'[\s\-‐‑–—]*')


def _phrases(text, *, min_english=2, min_han=5):
    """Return normalized phrases and their original spelling for display."""
    phrases = {}
    tokens = list(EN_WORD.finditer(text))
    for index, first in enumerate(tokens):
        if first[0].lower() in PHRASE_ENDINGS:
            continue
        for length in range(min_english, 4):
            group = tokens[index:index + length]
            if len(group) != length:
                break
            if not all(SEPARATORS.fullmatch(text[left.end():right.start()])
                       for left, right in zip(group, group[1:])):
                break
            if group[-1][0].lower() not in PHRASE_ENDINGS:
                key = ' '.join(token[0].lower() for token in group)
                phrases[key] = text[first.start():group[-1].end()]
    for run in HAN_RUN.findall(text):
        for length in range(min_han, 9):
            for start in range(len(run) - length + 1):
                key = run[start:start + length]
                phrases[key] = key
    return phrases


def _specific(term):
    return len(EN_WORD.findall(term)) >= 2 or bool(re.search(r'[\u3400-\u9fff]{4}', term))


def _profile(question, topics):
    claims = [question['question'], question['motivation']]
    texts = [claim['text'] for claim in claims] + [source['title'] for source in question['sources']]
    for claim in claims:
        texts.extend(evidence['quote'] for evidence in claim['evidence'] if evidence.get('quote'))
    context = '\n'.join(texts)
    rules = [(topic['name'], pattern, any(_specific(term[0]) for term in hits))
             for topic, pattern in topics if (hits := list(pattern.finditer(context)))]
    return rules, set(_phrases(context))


def _available_text(item):
    if item.get('abstract_text'):
        return item['abstract_text'], '原始摘要' if item['content_type'] == 'paper' else '来源简介'
    kind = item.get('summary_kind')
    if kind in ('source', 'human') and item.get('summary'):
        return item['summary'], '人工简述' if kind == 'human' else '来源简介'
    return '', ''


def _match(item, profile):
    rules, phrases = profile
    title = item['title']
    available, basis = _available_text(item)
    reasons = []
    in_title = 0
    focused = False
    for label, pattern, seed_specific in rules:
        if hit := pattern.search(title):
            reasons.append({'topic': label, 'field': '题名', 'term': hit[0]})
            in_title += 1
            focused |= seed_specific and _specific(hit[0])
        elif hit := pattern.search(available):
            reasons.append({'topic': label, 'field': basis, 'term': hit[0]})

    literals = _phrases(title)
    shared = {
        term for term in phrases & literals.keys()
        if not any(reason['term'].casefold() in literals[term].casefold() for reason in reasons)
    }
    if focused or (in_title and len(reasons) >= 2) or (in_title and shared):
        score = (len(reasons), in_title, bool(shared))
    elif strong := (phrases & _phrases(title, min_english=3, min_han=6).keys()):
        shared = strong
        score = (len(reasons), 0, True)
    else:
        return None

    if shared:
        best = max(shared, key=lambda term: (len(term), term))
        reasons.append({'field': '题名', 'term': literals[best]})
    return score, reasons


def _linked_items(db, question):
    report = db.execute('SELECT payload FROM research_analysis_runs WHERE id=?', (question['run_id'],)).fetchone()
    return [*question['sources'], *(json.loads(report[0]).get('sources') or [])] if report else question['sources']


def _top(matches, *, historical):
    # New arrivals stay visible as the list grows. The initial supplement favors topical overlap.
    matches.sort(key=lambda row: ((row[0], row[1]['created_at']) if historical
                                  else (row[1]['created_at'], row[0]), row[1]['id']), reverse=True)
    chosen = []
    for kind in ('paper', 'news'):
        chosen.extend([item for _, item in matches if item['content_type'] == kind][:PER_TYPE_LIMIT])
    return chosen


def _topic_patterns():
    return [(topic, re.compile(topic['pattern'], re.I)) for topic in load_catalog()['topics']
            if topic.get('pattern') and topic['status'] in ('active', 'candidate')]


def public_matches(reports, items):
    topics = _topic_patterns()
    result = {}
    for run in reports:
        question = (run.get('report') or {}).get('research_question')
        if run['status'] != 'success' or not question:
            continue
        sources = run.get('sources') or []
        linked_ids = {source['id'] for source in sources}
        linked_urls = {source['url'] for source in sources if source.get('url')}
        profile = _profile({**question, 'sources': question_sources(question, sources)}, topics)
        matches = []
        for item in items:
            if (item['id'] in linked_ids or item.get('url') in linked_urls
                    or item.get('ic_ai', {}).get('scope') == 'excluded'):
                continue
            if match := _match(item, profile):
                score, reasons = match
                matches.append((score, item['created_at'], item['id'], reasons))
        matches.sort(key=lambda entry: entry[:3], reverse=True)
        result[run['id']] = [{'id': ident, 'reasons': reasons} for _, _, ident, reasons in matches]
    return {'lookback_days': LOOKBACK_DAYS, 'per_type_limit': PER_TYPE_LIMIT, 'matches': result}


def for_questions(db_path, questions):
    if not questions:
        return {}
    topics = _topic_patterns()
    cutoffs = {question['run_id']: (datetime.fromisoformat(question['saved_at']) - timedelta(days=LOOKBACK_DAYS)).isoformat()
               for question in questions}
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN')
        rows = [(json.loads(row['payload']), row['created_at']) for row in db.execute(
            "SELECT payload,created_at FROM discovery_items WHERE created_at>=? AND content_type IN ('paper','news')",
            (min(cutoffs.values()),))]
        linked = {question['run_id']: _linked_items(db, question) for question in questions}

    result = {}
    for question in questions:
        run_id = question['run_id']
        since = question['saved_at']
        linked_ids = {source['id'] for source in linked[run_id]}
        linked_urls = {source['url'] for source in linked[run_id] if source.get('url')}
        profile = _profile(question, topics)
        new, recent = [], []
        new_examined = 0
        for item, created_at in rows:
            if (created_at < cutoffs[run_id] or item['id'] in linked_ids or item.get('url') in linked_urls):
                continue
            is_new = created_at > since
            new_examined += is_new
            if match := _match(item, profile):
                score, reasons = match
                entry = {key: item.get(key) for key in ('id', 'title', 'content_type', 'source', 'url', 'published_at')}
                matches = new if is_new else recent
                matches.append((score, {**entry, 'created_at': created_at, 'reasons': reasons}))
        result[run_id] = {'new': _top(new, historical=False), 'recent': _top(recent, historical=True),
                          'new_examined': new_examined}
    return result
