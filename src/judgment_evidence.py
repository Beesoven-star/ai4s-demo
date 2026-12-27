"""Trace where public evidence stops, independently of the paid team shortlist.

A source can be technically informative even when its author, institution or
experiment cannot support a proposed role. Only the same proof used by team
selection can give a domestic team a direct basis. No provider calls or writes.
"""
from collections import defaultdict
from dataclasses import dataclass
import re

from src import experiment_review, ic_judgment as store, ic_topic_scope as scope, judgment_team_fit as fit
from src import indicator_retrieval, judgment_alignment as alignment
from src import judgment_passages as passages, judgment_support as support, research_subjects, task_matching, team_retrieval

TEAM_SCOPES = ('team', 'unit', 'institution')
OWNERS = {
    'team': '国内队伍候选', 'person': '仅个人关联', 'parent': '仅上级机构关联',
    'byline': '仅论文署名', 'external': '境外或地区待核', 'weak': '关联待核', 'none': '尚未关联主体',
}
KINDS = {
    'record': '引用记录', 'annotation': '已核对的定性摘要', 'review': '同项审核线索',
    'method': '方法参考', 'benchmark': '实验口径对照', 'quote': '已定位原句', 'evaluation': '相关评估结果',
    'archive': '历史摘录', 'passage': '相关片段',
}


@dataclass(frozen=True)
class Owner:
    status: str
    name: str = ''
    grade: str = ''
    identity: str = ''


def _owner(subject, work, domestic):
    grade = work.get('grade', '')
    if subject['id'] not in domestic:
        status = 'external'
    elif grade not in ('A', 'B'):
        status = 'weak'
    elif subject.get('paperGroup'):
        status = 'byline'
    elif subject['collaborationScope'] in TEAM_SCOPES:
        status = 'team'
    else:
        status = subject['collaborationScope']
    return Owner(status if status in OWNERS else 'weak', subject['name'], grade, subject['id'])


def _source(owner, title, url, kind, text, boundary='', **fields):
    return {'name': owner.name, 'grade': owner.grade, 'owner': owner.status, 'ownerLabel': OWNERS[owner.status],
            **({'subjectId': owner.identity} if owner.identity else {}),
            'title': title, 'url': url, 'kind': kind, 'basis': KINDS[kind], 'text': text, 'boundary': boundary,
            **fields}


def _source_order(item):
    kind, owner = item['kind'], item['owner']
    return (kind not in ('record', 'annotation'), owner != 'team', list(KINDS).index(kind),
            list(OWNERS).index(owner), not item.get('origin'), not item.get('observation'),
            not support.reviewed_action(item['text']), item['title'], item['url'])


def _dedupe(items):
    seen = set()
    for item in sorted(items, key=_source_order):
        keys = scope.source_keys(item['url'])
        if not keys or seen & keys:
            continue
        seen.update(keys)
        yield item


def _publication(source, cell):
    if cell.get('publicationOnly'):
        source.update(publicationOnly=True, ownerLabel='已审机构署名 · 分工待核')
    return source


def _direct(request, records, entries, links=None):
    for row in records:
        if not row['domestic'] or row['paperGroup']:
            continue
        facts = [fact for fact in fit._citable(row).values() if not team_retrieval._CREDIT.search(fact['text'])]
        for code, label in request['indicators'].items():
            if links is not None and code not in links.get((row['id'], row['url']), {}):
                continue
            cell = (links or {}).get((row['id'], row['url']), {}).get(code, {})
            if cell.get('paper', {}).get('direct') and cell['basisKind'] == 'record':
                origin = Owner('team', row['name'], row['grade'], row['id'])
                source = _source(origin, row['title'], cell['evidence']['url'], 'record', cell['quote'],
                                 cell['value'], paper=cell['paper'], workUrl=row['url'])
                entries[code].append(_publication(source, cell))
                continue
            settings = request.get('conditions', {}).get(code, ())
            proof = support.assess(label, facts, conditions=settings, explain=False)
            if (not proof['supported'] or not proof['witnesses']
                    or any(not indicator_retrieval.compatible_metric(label, w['quote']) for w in proof['witnesses'])):
                continue
            proof = support.assess(label, facts, conditions=settings)
            quotes = list(dict.fromkeys(w['quote'] for w in proof['witnesses']))
            status = 'annotation' if proof['annotated'] else 'record'
            source = _source(Owner('team', row['name'], row['grade'], row['id']), row['title'], row['url'], status,
                             ' … '.join(quotes), '　'.join(v for v in (*proof['cautions'], row['limit']) if v))
            entries[code].append(_publication(source, cell))


def _connected(task_id, labels, work, owner, entries, methods, *, renewed=()):
    """Read independent statements under their own source URL. No joining of quotes."""
    current = work['sources'][0]['url']
    # Preserve the reviewed source for a reconstructed qualitative criterion,
    # including personal and overseas leads. _direct alone awards proof.
    current_labels = fit.reviewed_indicators(work, task_id, labels)
    for code, label in labels.items():
        if code not in current_labels and label not in renewed:
            continue
        candidates = [t for t in (work.get('reason'), work.get('role')) if t and not team_retrieval._CREDIT.search(t)]
        text = max(candidates, key=lambda t: (support.reviewed_action(t), len(t)), default='')
        if text and not team_retrieval._CREDIT.search(text):
            entries[code].append(_source(owner, work['title'], current, 'review', text, work.get('boundary') or ''))
    for method in methods.get((work.get('subjectId'), work.get('id')), ()):
        if (method['indicator'] in labels and fit._public_url(method['url']) and method.get('reviewedOn')
                and any(s.get('url') == method['url'] for s in work['sources'])):
            entries[method['indicator']].append(_source(owner, method['title'], method['url'], 'method',
                                                        method['value'], method.get('help', '')))
    for experiment in work.get('benchmarks', ()):
        source = experiment.get('source') or {}
        if not fit._public_url(source.get('url', '')):
            continue
        refs = experiment.get('taskReferences', {}).get(task_id, {})
        for code, ref in refs.items():
            if code not in labels or not ref.get('value'):
                continue
            entries[code].append(_source(owner, experiment['title'], source['url'], 'benchmark', ref['value'],
                                         experiment.get('boundary') or ref.get('status', ''),
                                         workTitle=work['title']))


def _status(sources):
    if not sources:
        return 'unlocated'
    if sources[0]['kind'] in ('record', 'annotation'):
        return sources[0]['kind']
    if any(s['owner'] == 'team' for s in sources):
        return 'partial'
    if any(s['owner'] not in ('external', 'none') for s in sources):
        return 'attribution'
    return 'reference'


def _index(task_id, labels, catalog, cards, entries, *, request=None):
    by_key = defaultdict(list)
    domestic = store.domestic_subject_ids(catalog)
    methods = defaultdict(list)
    for m in task_matching.review_catalog().get('methods', ()):
        if m['task'] == task_id:
            methods[m['team'], m['work']].append(m)
    for identity, card in cards.items():
        subject = catalog.get(identity)
        if not subject:
            continue
        for work in card['results']:
            if work.get('grade') == 'internal' or not work.get('sources'):
                continue
            url = work['sources'][0].get('url', '')
            if not fit._public_url(url):
                continue
            owner = _owner(subject, work, domestic)
            for key in alignment.work_keys(work):
                by_key[key].append((owner, work))
            if owner.grade in ('A', 'B'):
                renewed = alignment.rechecked_labels(cards, work, request, task_id) if request else ()
                _connected(task_id, labels, work, owner, entries, methods, renewed=renewed)
    return by_key


def _links(keys, by_key):
    return sorted((pair for key in sorted(keys) for pair in by_key.get(key, ())),
                  key=lambda p: (list(OWNERS).index(p[0].status), p[0].name))


def _checked(review, labels, by_key, entries):
    # Never display a stale quote or infer a different source from title similarity.
    for match in (review or {}).get('matches', ()):
        code, quote, source = match['indicator'], match.get('quote'), match['source']
        if (code not in labels or not quote or not fit._public_url(source.get('url', ''))
                or not indicator_retrieval.compatible_metric(labels[code], quote)):
            continue
        links = _links(scope.source_keys(source['url']), by_key)
        for owner, work in links:
            if owner.grade not in ('A', 'B'):
                continue
            passages = (work.get('excerpt'), work.get('verifiedAbstract'), (work.get('experiment') or {}).get('result'))
            if not any(fit._clean(quote) in fit._clean(text) for text in passages if text):
                continue
            notes = [work.get('boundary'), *match.get('conditionGaps', ())]
            entries[code].append(_source(owner, work['title'], source['url'], 'quote', quote,
                                         '　'.join(dict.fromkeys(n for n in notes if n)),
                                         observation=match.get('fit') == 'result'))
            break
        if not links and any(s.get('url') == source['url'] for s in review.get('sources', ())):
            note = '当前库内未找到关联成果卡，需回查原文和实际分工。'
            entries[code].append(_source(Owner('none'), source['title'], source['url'], 'archive', quote,
                                         '　'.join([note, *match.get('conditionGaps', ())])))


def _origins(task, indexed, by_key):
    keys = set()
    for ref in task.get('planning', {}).get('papers', ()):
        if fit._public_url(ref.get('url', '')):
            keys.update(scope.source_keys(ref['url']))
    for paper in indexed.values():
        if paper.get('kind') != 'paper' or not fit._public_url(paper.get('url', '')):
            continue
        aliases = paper.get('keys') or scope.source_keys(paper['url'])
        if not keys.intersection(aliases):
            continue
        links = _links(aliases, by_key)
        owner = links[0][0] if links else Owner('none')
        parts = list(fit.sentences(scope.public_abstract(paper)))
        text = next((p for p in reversed(parts) if re.search(r'\d', p)), parts[-1] if parts else '')
        yield _source(owner, paper['title'], paper['url'], 'passage', text,
                      '仅确认建项出处，实际分工与实验口径须另核。', origin=True)


def _discover(request, indexed, by_key, origins, entries):
    """Search beyond registered links, including papers with no subject card."""
    context = passages.anchors(request)
    origin_keys = {key for s in origins for key in scope.source_keys(s['url'])}
    queries = {code: passages.query(label) for code, label in request['indicators'].items()}
    found = defaultdict(list)

    def consider(owner, title, url, text, limit='', origin=False):
        if not text or (not origin and not passages.has_context(context, title + ' ' + text)):
            return
        for part in fit.sentences(text):
            for code, query in queries.items():
                weight = passages.rank(part, query, origin=origin)
                if (weight and indicator_retrieval.compatible_metric(request['indicators'][code], part)
                        and (origin or context or passages.paired(query, part)
                             or any(rx.search(part) for rx in query.exact))):
                    kind = 'evaluation' if passages.reported(part) else 'passage'
                    entry = _source(owner, title, url, kind, part,
                                    limit or '仅定位到相关表述，需核对实验对象、条件和实际分工。', origin=origin)
                    found[code].append((weight, entry))

    for paper in indexed.values():
        text = scope.public_abstract(paper)
        if not text or not fit._public_url(paper.get('url', '')):
            continue
        keys = paper.get('keys') or scope.source_keys(paper['url'])
        linked = _links(keys, by_key)
        owner = linked[0][0] if linked else Owner('none')
        consider(owner, paper['title'], paper['url'], text, origin=bool(origin_keys & keys))
    # Some reviewed excerpts exist only on a person or parent card. A citation
    # on that card does not authorise its transfer to a more general owner.
    visited = set()
    for links in by_key.values():
        for owner, work in links:
            if owner.grade not in ('A', 'B'):
                continue
            url = work['sources'][0]['url']
            for text in (work.get('excerpt'), work.get('verifiedAbstract'), work.get('role'),
                         (work.get('experiment') or {}).get('result')):
                key = owner, url, text
                if text and key not in visited:
                    visited.add(key)
                    consider(owner, work['title'], url, text, work.get('boundary') or '',
                             bool(origin_keys & scope.source_keys(url)))
    for code, hits in found.items():
        # Within each article keep only the strongest original sentence.
        used = {key for s in entries[code] for key in scope.source_keys(s['url'])}
        count = 0
        for _, entry in sorted(hits, key=lambda pair: (-int(pair[1]['origin']), -pair[0], _source_order(pair[1]))):
            keys = scope.source_keys(entry['url'])
            if keys & used:
                continue
            entries[code].append(entry)
            used.update(keys)
            count += 1
            if count == 3:
                break


def _shared_sources(links, records, entries):
    """Keep a method, an experiment and a verified role distinct across views."""
    for row in records:
        if not row['domestic']:
            continue
        owner = Owner('byline' if row['paperGroup'] else 'team', row['name'], row['grade'], row['id'])
        for code, cell in links.get((row['id'], row['url']), {}).items():
            source = cell['evidence']
            kind = cell['basisKind']
            if kind in ('record', 'annotation'):
                continue  # Only _direct is allowed to award this status.
            kind = {'citation': 'passage', 'measurement': 'quote'}.get(kind, kind)
            entries[code].append(_source(owner, source['title'], source['url'], kind, cell['quote'],
                                          cell['value'], observation=kind == 'quote', workUrl=row['url'], workTitle=row['title'],
                                          **({'paper': cell['paper']} if cell.get('paper') else {})))


def audit(task, config, catalog, cards, indexed, review=None, *, pool=None):
    request = fit._scope(task, config)
    labels = request['indicators']
    entries = defaultdict(list)
    records = pool['records'] if pool is not None else fit._records(task, request, catalog, cards, indexed)
    _direct(request, records, entries, pool['links'] if pool is not None else None)
    by_key = _index(task['id'], labels, catalog, cards, entries,
                    request={**request, 'topic': (config or {}).get('topic') or task.get('topic', '')})
    if pool is not None:
        _shared_sources(pool['links'], records, entries)
    _checked(review, labels, by_key, entries)
    origins = list(_dedupe(_origins(task, indexed, by_key)))
    _discover(request, indexed, by_key, origins, entries)
    # A marked summary may omit the study's results. Keep the result under
    # its own provenance without using it to validate an unrelated statement.
    outcomes = {}
    for record in records:
        for fact in record['facts']:
            if fact['kind'] in ('excerpt', 'experiment') and passages.reported(fact['text']):
                outcomes[record['url'], record['name']] = fact['text']
    rows = []
    for code, label in labels.items():
        sources = list(_dedupe(entries[code]))
        for source in sources:
            if source['kind'] in ('review', 'annotation'):
                quote = outcomes.get((source['url'], source['name']))
                if quote and quote != source['text']:
                    source['relatedResult'] = quote
        rows.append({'id': code, 'label': label, 'status': _status(sources), 'sources': sources,
                     'conditions': request.get('conditions', {}).get(code, []), 'ask': support.inquiry(label)})
    library = getattr(cards, 'papers', None)
    if library and library.docs:
        from src.paper_matching import attach
        attach(library, rows, request, by_key)
    from src import work_attribution
    for row in rows:
        for source in row['sources']:
            work_attribution.attach(cards, source, source.get('subjectId'),
                                    source.get('workUrl') or source['url'])
    experiment_review.enrich(rows, indexed)
    domestic = [row for row in records if row['domestic']]
    return {'taskId': task['id'], 'title': request['title'], 'rows': rows, 'origins': origins,
            **({'paperLibrary': library.stats()} if library else {}),
            'planKey': experiment_review.task_key(task['id'], request),
            'records': len(domestic), 'bylines': sum(r['paperGroup'] for r in domestic),
            'subjects': len({r['id'] for r in domestic}),
            'abstracts': sum(bool(scope.public_abstract(p)) for p in indexed.values())}


def inspect(task):
    catalog = {r['id']: r for r in research_subjects.catalog()}
    (indexed, _, _), cards = store.evidence_index()
    config = store.task_config(task['id'])
    pool = fit.candidate_pool(task, config, catalog, cards, indexed)
    links, _ = fit.comparison_links(task, pool)
    return audit(task, config, catalog, cards, indexed, store.task_review(task), pool={**pool, 'links': links})
