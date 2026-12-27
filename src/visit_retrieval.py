"""Local, purpose-specific evidence retrieval for research visits.

A visit may concern one transferable method. A paper author is a valid
interviewee, even when the collaboration or team assignment is unknown.
"""
from collections import defaultdict
import re

from src import ic_judgment as store, ic_topic_scope, ic_topics, ic_visits, ic_collaborations
from src import judgment_team_fit as fit, judgment_team_terms as terms, research_subjects
from src import team_retrieval as retrieval

TRACKS = {'ai-for-ic': '用 AI 做芯片研究', 'ic-for-ai': '为 AI 做芯片'}
MAX_READ = 12


def headline_facets(request, proof):
    """Count distinct kinds of overlap, so many synonyms for one topic get only one vote."""
    topic = retrieval._lexical(request['title'])[1]
    material = retrieval._lexical(' '.join([proof['title'], *proof['facts']]))[1]
    return sum(bool(target & source) for target, source in zip(topic, material))


def partial_match(data, item):
    """Separate transferable examples from a direct match to a multi-part open question.

    A specific task deliberately seeks different contributors to different
    indicators. Do not require every such contributor to cover the entire title.
    """
    if data['task']:
        return False
    target = retrieval._lexical(data['request']['title'])[1]
    if sum(map(bool, target)) < 2:
        return False
    return not any(headline_facets(data['request'], proof) >= 2 for proof in item['sources'])


def _purpose(filters, topics, material):
    task = {'id': '', 'planning': {}}
    request = {'title': '', 'goal': '', 'indicators': {}}
    selected = filters.get('indicator')
    if filters.get('task'):
        task = next((t for t in store.tasks() if t['id'] == filters['task']), None)
        if not task:
            raise ValueError('任务已删除或不存在，请重新选择。')
        request = fit._scope(task, store.task_config(task['id']))
    if selected:
        if selected not in request['indicators']:
            raise ValueError('该指标不在当前任务中，请重新选择。')
        request['indicators'] = {selected: request['indicators'][selected]}
        if 'conditions' in request:
            request['conditions'] = {k: v for k, v in request['conditions'].items() if k == selected}
    direction = filters.get('direction', '')
    names = ic_topic_scope.names() | TRACKS | {
        t['id']: t['name'] for t in topics if t['status'] == 'active'}
    if direction and direction not in names:
        raise ValueError('该方向已失效，请重新选择。')
    parts = [filters.get('keyword'), filters.get('capability'), filters.get('question'),
             names.get(direction), material.get('title')]
    extras = list(dict.fromkeys(x.strip() for x in parts if x and x.strip()))
    if not request['title'] and extras:
        request['title'] = extras.pop(0)
    if not request['title']:
        raise ValueError('请先选择研究方向、任务或填写想了解的问题。')
    if extras:
        request['goal'] = '\n'.join(['调研限定条件　' + ' · '.join(extras), request['goal']]).strip()
    return task, request


def _targets(catalog, filters):
    parents = defaultdict(list)
    for key, card in catalog.items():
        if card['collaborationScope'] == 'parent':
            for name in {card['name'], *card.get('aliases', ())}:
                parents[research_subjects.normalize_name(name)].append(key)
    result = {}
    for key in sorted(store.domestic_subject_ids(catalog)):
        card = catalog[key]
        if card['collaborationScope'] == 'parent':
            continue
        cities, unit, related, failed = store.visit_location(card, catalog, parents, filters)
        if failed:
            continue
        result[key] = {
            'id': key, 'name': card['name'], 'scope': card['collaborationScope'],
            'city': card['city'], 'regions': sorted(cities), 'unitType': unit,
            'unit': card.get('affiliation') or catalog.get(card.get('parentId'), {}).get('name', ''),
            'publicationUnit': catalog.get(card.get('publicationInstitutionId'), {}).get('name', ''),
            'organizationIds': [r['id'] for r in related],
        }
    return result


def _in_scope(work, filters, event_links, material, identities, identity):
    """Explicit topic, material and capability constrain the actual work, not its owner's bio."""
    direction = filters.get('direction')
    material_id = filters.get('material')
    links = work.get('materialLinks', ())
    if material_id:
        if identity not in identities:
            return False
        keys = ic_topic_scope.source_keys(material.get('url', ''))
        if not (any(item['id'] == material_id for item in links) or any(
                keys & ic_topic_scope.source_keys(s['url']) for s in work['sources'])):
            return False
    if direction:
        topics = set(work.get('formalTopics', work.get('topics', ())))
        topics.update(ic_visits.cited_topics(work, event_links))
        if 'formalTopics' not in work and work.get('topic'):
            topics.add(work['topic'])
        for link in links:
            if link['kind'] == 'paper' or link['title'] == work['title']:
                topics.update(event_links.get(link['id'], ()))
        chosen = store.TRACKS.get(direction, {direction})
        if material_id:
            topics &= {t['id'] for t in material.get('assignments', ())} | event_links.get(material_id, set())
        if not chosen.intersection(topics):
            return False
        if direction in TRACKS and work.get('visitTrack', direction) != direction:
            return False
    if filters.get('capability'):
        detail = ' '.join(str(work.get(k) or '') for k in
                          ('title', 'route', 'reason', 'stage', 'excerpt', 'verifiedAbstract', 'visitContext'))
        if not store.matches_capability(filters['capability'].casefold(), work, detail.casefold()):
            return False
    return True


def _projects(card, filters):
    capability = filters.get('capability', '').casefold()
    # An award is not evidence of a board/silicon measurement.
    if filters.get('material') or capability in store.CAPABILITY_STAGES:
        return []
    projects = []
    for item in (card.get('publicProfile') or {}).get('projects', ()):
        if not item.get('title') or not item.get('proof') or not item.get('role'):
            continue
        if item['role'] not in {'项目负责人', '主持', '承担', '牵头', '负责人', 'PI', '课题负责人'}:
            continue
        if not retrieval._safe(item.get('source')):
            continue
        if capability and not store.matches_term(capability, item['title'].casefold()):
            continue
        direction = filters.get('direction')
        if direction:
            topics = {x['id'] for x in ic_topic_scope.recommend(item['title']) if x['score'] >= 5}
            if not topics & store.TRACKS.get(direction, {direction}):
                continue
        projects.append(item)
    return projects


def _corpus(task, request, filters, catalog, targets, cards, graph, topics):
    indexed, supplemental, relationships = graph
    material_id = filters.get('material')
    material = indexed.get(material_id) or supplemental.get(material_id) or {}
    event_links = ic_visits.topic_sources(topics, ic_topic_scope.names())
    filtered, with_projects = {}, {}
    for key in targets:
        card = catalog[key]
        # Restrict the record before ranking. Otherwise an unrelated, higher scoring
        # paper by the same author could silently replace the selected publication.
        works = [w for w in ic_collaborations.visit_works(cards[key])
                 if w.get('grade') in ('A', 'B') and w.get('sources')
                 and w['sources'][0].get('grade') in ('A', 'B')
                 and not ic_visits.INTENT.search(w['title'])
                 and _in_scope(w, filters, event_links, material, relationships.get(material_id, {}), key)]
        if works:
            filtered[key] = {'results': works}
    # Score the complete project corpus, including host-only awards. Scoring
    # never makes the host's staff eligible or transfers a grant to a lab.
    for key, card in catalog.items():
        projects = _projects(card, filters)
        if projects:
            with_projects[key] = {'publicProfile': {'projects': projects}}
    records = fit._records(task, request, catalog, filtered, indexed)
    profiles = fit._records(task, request, catalog, filtered, indexed, scopes=('person',))
    profiles = [r for r in profiles if r['attributed']]
    # The paper library contributes abstracts and background. Only exact material
    # links and validated card records can attach a research result to an interviewee.
    return retrieval.corpus(records, profiles, with_projects, indexed)


def _snippets(record, request):
    """Prefer the method and its observations over bylines and generic motivation."""
    terms_in_query = retrieval._lexical(terms.task_text(request))[0]
    choices = {}
    for fact in fit._citable(record).values():
        text = fact['text']
        if (not text or fact.get('kind') == 'condition' or len(text) > 470 or retrieval._CREDIT.search(text)
                or re.search(r'署名|前述|工作人员核对|内部记录|@|https?://', text, re.I)):
            continue
        matches = terms_in_query.keys() & retrieval._lexical(text)[0].keys()
        score = (4 * (fact['kind'] in ('excerpt', 'experiment')) +
                 3 * bool(retrieval._ACTION.search(text)) + 3 * bool(retrieval._operations(text))
                 + sum(2 if w.startswith('@') else 1 for w in matches) - 5 * bool(retrieval._BOUNDARY.search(text)))
        choices[text] = score
    result = []
    for sentence in sorted(choices, key=lambda t: -choices[t]):
        if sum(map(len, result)) + len(sentence) <= 780:
            result.append(sentence)
        if len(result) == 4:
            break
    return result


def _paper(record, request):
    passages = _snippets(record, request)
    summaries = {f['text']: f.get('reviewedFor', []) for f in fit._citable(record).values()
                 if f['kind'] == 'summary' and f['text'] in passages}
    return {
        'title': record['title'], 'url': record['url'], 'kind': 'record', 'grade': record['grade'],
        'date': record['date'], 'facts': passages, **({'summaries': summaries} if summaries else {}),
        'byline': bool(record['paperGroup'] or record.get('attributed')),
        'boundary': record['limit'][:160],
    }


def _grant(doc):
    project = doc.project
    return {
        'title': doc.title, 'url': doc.url, 'kind': 'project',
        'date': project.get('period', ''), 'role': project['role'],
        'facts': [' · '.join(str(project[k]) for k in ('sponsor', 'period', 'grantId', 'role') if project.get(k))],
        'boundary': '项目记录仅说明承担关系，实际方案和测试结果需要另行核实。',
    }


def _relevant(doc, score, explicit):
    if doc.project:
        return retrieval._eligible_project(doc, score) or bool(
            score['bm25'] and explicit and score['score'] >= .5)
    if score['specific'] or score['operation']:
        return True
    reranked = score['cross'] is not None and score['cross'] > 0
    if score['bm25'] and (score['focus'] or score['score'] >= .46 or explicit):
        return True
    # Cross-language matches outside the glossary need confirmation by the cross encoder.
    return reranked and score['dense'] is not None and score['score'] >= .35


def _rank(docs, scores, request, targets, filters):
    extra = filters.get('keyword', '') if filters.get('task') or filters.get('direction') else ''
    extra_words = retrieval._lexical(extra)[0]
    explicit = bool(filters.get('direction') or filters.get('material'))
    records = []
    for doc, score in zip(docs, scores):
        if not _relevant(doc, score, explicit):
            continue
        if extra and not (extra_words.keys() & retrieval._lexical(doc.text())[0].keys()
                          or store.matches_term(extra.casefold(), doc.text().casefold())):
            continue
        for r in ([doc.project] if doc.project else doc.teams + doc.profiles):
            if r['id'] not in targets:
                continue
            weight = (score['score'] + .32 * bool(score['specific']) + .20 * bool(score['projectTitleMatch'])
                      + .08 * bool(r.get('origin')) + .03 * bool(r.get('paperGroup')))
            identity = r['id']
            key = r.get('awardKey') or terms.normalize(doc.title)
            records.append((weight, key, identity, doc, r, score))
    records.sort(key=lambda item: (-item[0], item[1], item[2], item[3].url))
    # A person and institution can document the same award, and a preprint may
    # reappear as a paper. Give each work one vote and each person one place.
    chosen, seen, support = {}, set(), defaultdict(list)
    for weight, key, identity, doc, record, score in records:
        if key in seen:
            continue
        proof = _grant(doc) if doc.project else _paper(record, request)
        if not proof['facts']:
            continue
        if identity in chosen:
            support[identity].append((key, proof))
            continue
        seen.add(key)
        chosen[identity] = {'card': targets[identity], 'sources': [proof],
                            'specific': [c for c, _ in score['specific']], 'weight': round(weight, 5)}
    # Reserve places for a well-supported individual or project, even in a
    # field with many abstracts from prolific institutions.
    ordered = list(chosen)
    keep = set(ordered[:MAX_READ])
    reserved = set()
    for predicate in (lambda v: v['sources'][0]['kind'] == 'project',
                      lambda v: v['card']['scope'] == 'person'):
        key = next((k for k in ordered if predicate(chosen[k])), None)
        if key and key not in keep:
            keep.remove(next(k for k in reversed(ordered) if k in keep - reserved))
            keep.add(key)
        if key:
            reserved.add(key)
    result = []
    for identity in ordered:
        if identity not in keep:
            continue
        item = chosen[identity]
        options = sorted(support[identity], key=lambda pair: pair[1]['kind'] != 'project')
        for key, proof in options:
            if key not in seen:
                item['sources'].append(proof)
                seen.add(key)
                break
        result.append(item)
    return result


def _baseline(task, indexed):
    # An origin paper explains the problem. It can never be cited as another
    # subject's work. Never attach arbitrary papers merely by the same topic.
    links = {key for ref in task.get('planning', {}).get('papers', ())
             for key in ic_topic_scope.source_keys(ref.get('url', ''))}
    for _, paper in sorted(indexed.items()):
        if (paper.get('kind') == 'paper' and paper.get('source_excerpt')
                and links.intersection(paper.get('keys', set())) and retrieval._safe(paper.get('url'))):
            return {'title': paper['title'], 'url': paper['url']}
    return None


def prepare(filters):
    topics = ic_topics.get_topics()
    if filters.get('direction'):
        routes = store.ic_visits.direction_routes(topics)
        filters = {**filters, 'direction': routes.get(filters['direction'], filters['direction'])}
    graph, cards = store.evidence_index()
    indexed, supplemental, _ = graph
    mid = filters.get('material')
    material = indexed.get(mid) or supplemental.get(mid) or {}
    if mid and not material:
        raise ValueError('限定资料已失效，请重新选择。')
    task, request = _purpose(filters, topics, material)
    catalog = {row['id']: row for row in research_subjects.catalog()}
    targets = _targets(catalog, filters)
    docs = _corpus(task, request, filters, catalog, targets, cards, graph, topics)
    # A selected indicator or a short additional question must affect retrieval
    # itself, not merely the prose generated downstream.
    query = dict(request)
    focus = [filters.get('keyword'), filters.get('question')]
    if filters.get('indicator'):
        focus = [*request['indicators'].values(), *focus]
    query['title'] = ' '.join(dict.fromkeys(x for x in [*focus, request['title']] if x))
    scores, unique, votes = retrieval._score_once(docs, query) if docs and targets else ([], [], [])
    candidates = _rank(docs, scores, query, targets, filters)
    stats = {
        'papers': sum(d.paper for d in unique), 'projects': sum(d.project is not None for d in unique),
        'subjects': len(targets),
        'people': len({r['id'] for d in docs for r in d.profiles}),
        'teams': len({r['id'] for d in docs for r in d.teams}),
        'embedding': any(v['dense'] is not None for v in votes),
        'reranked': sum(v['cross'] is not None for v in votes),
        'reviewable': len(candidates),
    }
    return {'request': request, 'candidates': candidates, 'retrieval': stats,
            'origin': _baseline(task, indexed), 'task': task['id']}
