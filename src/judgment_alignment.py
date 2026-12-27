"""Source-local links between public work, the current task and its indicators.

Discovery may reuse a method or an observation. A measured verdict, contact,
assignment and private notes are never imported from another task.
"""
from collections import defaultdict, OrderedDict
from functools import lru_cache
import hashlib
import json
import re
from threading import RLock
import unicodedata

from src import ic_topic_scope as scope, indicator_retrieval as ir
from src import judgment_criteria as criteria, judgment_passages as passages
from src import judgment_support as support, judgment_team_terms as terms, team_retrieval as retrieval


def _canonical(value):
    # Keep case, inequality signs, decimal places and units. A display ordinal
    # is not part of the criterion and must not be used as its identity.
    return ' '.join(unicodedata.normalize('NFC', value).split())


def _label(value):
    return re.sub(r'^\s*\d+[、.．)]\s*(?=\D)', '', _canonical(value)).rstrip('。')


class EvidenceCards(dict):
    """An index for one version of the two public data sources.

    Lookup metadata and local rankings are deliberately outside the dictionary
    payload. They are not serialized into a team card or sent to a provider.
    """
    def __init__(self, cards, tasks, methods):
        super().__init__(cards)
        self.definitions = {t['id']: t for t in tasks}
        self.methods = defaultdict(list)
        for method in methods:
            self.methods[method['team'], method['work']].append(method)
        # One publication can be registered for different observations on
        # several tasks. Keep its reviewed bindings apart from document rank.
        self.registrations = defaultdict(list)
        for identity, card in cards.items():
            for work in card['results']:
                if (not work.get('taskId') or not work.get('values') or not work.get('reviewedOn')
                        or work.get('grade') not in ('A', 'B') or not work.get('sources')):
                    continue
                src = work['sources'][0]
                if src.get('grade', work['grade']) in ('A', 'B') and retrieval._safe(src.get('url')):
                    self.registrations[identity, src['url']].append(work)
        self._lock = RLock()
        self._pools = OrderedDict()

    def once(self, key, build):
        # Concurrent HTTP requests for one task must share a single retrieval.
        # The evidence index itself is invalidated on DB/WAL/resource changes.
        with self._lock:
            if key not in self._pools:
                self._pools[key] = build()
                if len(self._pools) > 8:
                    self._pools.popitem(last=False)
            self._pools.move_to_end(key)
            return self._pools[key]


def _review_targets(work):
    if work.get('taskId'):
        return [(work['taskId'], code) for code in work.get('supports', ())]
    return [(task, code) for task, labels in work.get('reviewBindings', {}).items()
            for code in work.get('supports', ()) if code in labels]


def ordered_works(card, current):
    """A historical registration cannot hide a current one at the same URL."""
    return sorted(card['results'], key=lambda work: work.get('taskId') != current)


def _definition(cards, task_id, code):
    task = getattr(cards, 'definitions', {}).get(task_id)
    if not task:
        return None, None
    return task, next((r for r in [*task['criteria'], *task.get('metrics', ())] if r['id'] == code), None)


def _same_scope(task, request):
    return (_canonical(task['title']) == _canonical(request['title'])
            and _canonical(task['question']) == _canonical(request['goal']))


def _protocol_scope(task, config=None):
    config = config or {}
    values = [config.get('title') or task['title'], config.get('goal') or task['question'],
              config.get('topic') or task['topic']]
    return hashlib.sha256(json.dumps(list(map(_canonical, values))).encode()).hexdigest()


def carry_protocol(task, definitions):
    """Recover structured test requirements omitted by a plain-text task form.

    Only use a matching definition with the same scope and all requested
    labels. Do not resolve conflicting protocols by recency, or propagate a
    previously inferred copy. This copies requirements, never measurements.
    """
    stamp = _protocol_scope(task)
    requested = {_label(row['label']) for row in task['criteria']}
    if len(requested) != len(task['criteria']):
        return task
    candidates = []
    for original in definitions:
        if original.get('protocolScope') or _protocol_scope(original) != stamp:
            continue
        rows = [*original['criteria'], *original.get('metrics', ())]
        index = {_label(row['label']): row for row in rows}
        if len(index) == len(rows) and requested <= index.keys():
            candidates.append((index, original.get('relatedTopics', [])))
    if not candidates:
        return task
    restored = []
    for item in task['criteria']:
        label = _label(item['label'])
        versions = [{k: rows[label][k] for k in ('unit', 'threshold', 'conditions') if k in rows[label]}
                    for rows, _ in candidates]
        if versions[0] and all(v == versions[0] for v in versions):
            restored.append({**item, **versions[0]})
        else:
            restored.append(item)
    topics = candidates[0][1]
    related = list(topics) if all(set(t) == set(topics) for _, t in candidates) else []
    if not related and restored == task['criteria']:
        return task
    return {**task, 'criteria': restored, 'relatedTopics': related, 'protocolScope': stamp}


def current_protocol(task, config):
    """A change of objective, topic or object invalidates inherited constraints."""
    if not task.get('protocolScope') or _protocol_scope(task, config) == task['protocolScope']:
        return task
    return {**task, 'protocolScope': '', 'relatedTopics': [],
            'criteria': [{'id': row['id'], 'label': row['label']} for row in task['criteria']]}


def rechecked_labels(cards, work, request, task_id):
    """Recheck a reviewed qualitative explanation under an identical scope.

    A changed objective, protocol, threshold or compound requirement cannot
    inherit an annotation. The normal single-work proof check still applies.
    """
    if not work.get('reviewedOn') or not work.get('reason') or work.get('grade') not in ('A', 'B'):
        return []
    labels = []
    for origin, key in _review_targets(work):
        if origin == task_id:
            continue
        task, item = _definition(cards, origin, key)
        if (not item or item.get('unit') or item.get('conditions') or not _same_scope(task, request)
                or request.get('topic') and request['topic'] != task.get('topic')):
            continue
        if not work.get('taskId') and work['reviewBindings'][origin][key] != item['label']:
            continue
        for code, label in request['indicators'].items():
            if _label(item['label']) == _label(label) and not request.get('conditions', {}).get(code):
                labels.append(label)
    return labels


def work_keys(work):
    """Only a primary URL, an explicit DOI or the verified experiment's aliases."""
    url = work.get('url') or work['sources'][0]['url']
    keys = scope.source_keys(url, doi=work.get('doi') or '')
    if work.get('experiment'):
        for source in work.get('sources', ()):
            if isinstance(source, dict) and source.get('grade', work['grade']) in ('A', 'B'):
                keys.update(scope.source_keys(source['url']))
    return keys


def paper_index(materials):
    result = {}
    for paper in materials.values():
        if paper.get('kind') != 'paper' or not scope.public_abstract(paper) or not retrieval._safe(paper.get('url')):
            continue
        for k in paper.get('keys') or scope.source_keys(paper['url']):
            if k.startswith(('doi:', 'arxiv:', 'work:')):
                # Do not guess between different articles sharing an identifier.
                if k not in result:
                    result[k] = paper
                elif result[k] is not paper:
                    result[k] = None
    return result


def paper_for(work, materials, aliases):
    keys = work_keys(work)
    original = materials.get(work.get('materialId'))
    if original and keys.intersection(original.get('keys', ())):
        return original
    matches = {id(aliases[k]): aliases[k] for k in keys if aliases.get(k)}
    return next(iter(matches.values())) if len(matches) == 1 else None


@lru_cache(maxsize=1024)
def _words(text):
    words = retrieval._lexical(text)[0]
    return frozenset(w for w in words if len(w) > 1 and w not in terms.NOISE and not w.isdigit()
                     and w not in ('@verification', '核对', '完成', '技术', '工作', '开展', '评估', '分析', '试验'))


def _context(request, text):
    anchors = passages.anchors(request)
    if not anchors and terms.concepts(request['goal'], terms.PLATFORM_TERMS):
        # Many user-created tasks use a generic heading and put the actual
        # device or protocol only in the goal.
        anchors = passages.anchors({**request, 'title': ''})
    if anchors:
        return passages.has_context(anchors, text)
    focus = _words(request['title'] + ' ' + request['goal'])
    common = focus & _words(text)
    return len(common) >= 2 or any(w.isascii() and len(w) >= 4 for w in common)


def _corresponds(old, new):
    """For follow-up only. Avoid a match on the old indicator's ID or topic."""
    if ir.direction(old) != ir.direction(new) or not ir.compatible_metric(new, old):
        return False
    if _label(old) == _label(new):
        return True
    left, right = _words(old), _words(new)
    shared = len(left & right)
    return shared >= 3 and shared / max(len(left), len(right)) >= .65


@lru_cache(maxsize=512)
def _related_titles(old, new):
    """Title edits can retain leads, but never a proof or test protocol."""
    left, right = _words(old), _words(new)
    common = left & right
    if len(common) < 3 or len(common) / max(len(left), len(right)) < .6:
        return False

    def anchors(value, words):
        # Keep named platforms, quantities and identifiers even outside the
        # domain vocabulary. A shared goal cannot erase an object change.
        markers = re.findall(r'[A-Za-z]*\d+(?:[.×-]\d+)*[A-Za-z]*|\b[A-Z]{2,}\b', value, re.ASCII)
        return {w for w in words if w.startswith('@')}, {x.casefold() for x in markers}

    return anchors(old, left) == anchors(new, right)


def _related_scope(task, request):
    goal = _canonical(request['goal'])
    if not goal or _canonical(task['question']) != goal:
        return False
    if _canonical(task['title']) == _canonical(request['title']):
        return True
    return len(_words(goal)) >= 3 and _related_titles(task['title'], request['title'])


def _cell(work, kind, text, why, *, source=None, direct=False):
    evidence = {'title': work['title'], 'url': work['sources'][0]['url'], 'date': work.get('date', ''),
                'grade': work['grade']}
    if source:
        evidence.update({k: source[k] for k in ('url', 'title', 'date', 'reviewedOn', 'grade') if source.get(k)})
    if not text or not retrieval._safe(evidence['url']) or evidence['grade'] not in ('A', 'B'):
        return None
    status = '有成果依据' if direct else '方法参考 · 不可直接比较'
    if kind == 'benchmark':
        status = '不可直接比较'
    return {'basisKind': kind, 'status': status, 'quote': text, 'value': why, 'help': why, 'evidence': evidence,
            'workUrl': work['sources'][0]['url'], 'relation': '', 'partnerName': ''}


_BIBLIOGRAPHIC = re.compile(r'论文目录|作者信息|出版目录|收录于|题名.{0,10}作者|作者.{0,10}题名|(?:^|\s)doi\s*[:：]', re.I)


def _review_text(work, row):
    """Prefer the concrete operation over a research aim or author credit."""
    facts = [f['text'] for f in row['facts'] if f['kind'] in ('record', 'summary')
             and not retrieval._CREDIT.search(f['text']) and not _BIBLIOGRAPHIC.search(f['text'])
             and not support._NONRESULT.search(f['text'])]
    if facts:
        return max(facts, key=lambda value: (support.reviewed_action(value), len(value)))
    text = work.get('reason') or work.get('role', '')
    if text and not (retrieval._CREDIT.search(text) or _BIBLIOGRAPHIC.search(text) or support._NONRESULT.search(text)):
        return text
    return ''


def _benchmark_text(bench, label):
    """Keep the experiment's original units, including mismatches to check."""
    result = bench['result']
    _, pattern = ir.metric(label)
    if pattern:
        # Keep adjacent numbers for the same measure, up to a different
        # named measure. Never copy a task-specific comparison verdict.
        parts = re.split(r'(?<=[。！？])|(?<=[.!?])\s+(?=[A-Z])', result)
        selection = []
        for part in parts:
            if re.search(pattern, part, re.I):
                selection.append(part)
            elif selection:
                if ir.metric(part)[0]:
                    break
                selection.append(part)
        if selection:
            return ' '.join(selection)
    settings = bench.get('conditions')
    if not pattern and isinstance(settings, dict) and settings:
        return '　'.join(f'{k} {v}' for k, v in settings.items() if v) or result
    return result


def _measurements(work):
    """A source's raw readings survive changes to task IDs and thresholds."""
    for item in work.get('measurements', ()):
        if not item.get('label') or item.get('value') is None or not item.get('unit'):
            continue
        yield {'result': f"{item['label']}为 {item['value']} {item['unit']}",
               'conditions': item.get('conditions') or {}, 'source': work['sources'][0]}


def _table_links(work, request, current):
    """Find unbound observations without treating a configuration as an outcome."""
    for table in [*work.get('benchmarks', ()), *_measurements(work)]:
        source = table.get('source') or {}
        result = table.get('result')
        if (not source.get('url') or not result or not re.search(r'\d', result)
                or support._NONRESULT.search(result)):
            continue
        settings = table.get('conditions') or {}
        setup = '　'.join(f'{k} {v}' for k, v in settings.items()) if isinstance(settings, dict) else str(settings)
        text = ' '.join([work['title'], table.get('title', ''), setup, result])
        if not _context(request, text):
            continue
        for code, label in request['indicators'].items():
            if (code in table.get('taskReferences', {}).get(current, {})
                    or not ir.compatible_metric(label, result)
                    or ir.direction(label) and ir.direction(label) != ir.direction(result)):
                continue
            # Require an identifiable metric within this result. The old
            # metricId, the platform and the experiment setup cannot supply it.
            proof = support.assess(label, [{'kind': 'experiment', 'text': result}],
                                   conditions=request.get('conditions', {}).get(code, ()), explain=False)
            if not (proof['supported'] and proof['witnesses']):
                continue
            why = '原记录仅供核对，参数配置和实测结果须分开。'
            yield code, _cell(work, 'benchmark', result,
                              '　'.join(filter(None, [why, setup, table.get('boundary')])), source=source)


def _related_sources(cards, work, row, request, current, context):
    """Transfer the public observation from a reviewed source, never its verdict."""
    def targets(origin, old_key, in_scope=context):
        task, item = _definition(cards, origin, old_key)
        if not item or not (in_scope or _related_scope(task, request)):
            return
        for code, label in request['indicators'].items():
            if _corresponds(item['label'], label):
                yield code

    # Only the public description of this registration is reusable. Test its
    # context independently and never merge evaluator values from other tasks.
    for prior in getattr(cards, 'registrations', {}).get((row['id'], row['url']), ()):
        text = prior.get('reason', '')
        if (prior['taskId'] == current or not text or support._NONRESULT.search(text)
                or retrieval._CREDIT.search(text) or _BIBLIOGRAPHIC.search(text)):
            continue
        relevant = _context(request, prior['title'] + ' ' + text)
        for old_key in prior['values']:
            for code in targets(prior['taskId'], old_key, relevant):
                yield code, _cell(prior, 'review', text, '仅复用公开成果说明，请重新核对条件和原始记录。')

    if not work.get('reviewedOn'):
        return
    yield from _table_links(work, request, current)
    for origin, old_key in _review_targets(work):
        for code in targets(origin, old_key):
            if origin == current and code != old_key:
                continue
            text = _review_text(work, row)
            if text:
                yield code, _cell(work, 'review', text, '已有公开成果说明，需核对本任务的适用范围。' + row['limit'])

    for method in getattr(cards, 'methods', {}).get((row['id'], work.get('id')), ()):
        if (method['task'] == current or not method.get('reviewedOn')
                or not any(s['url'] == method['url'] for s in work['sources'])):
            continue
        for code in targets(method['task'], method['indicator']):
            yield code, _cell(work, 'method', method['value'], '已有可借鉴的方法，需确认迁移条件和交付范围。',
                              source={**method, 'grade': 'B'})
    for bench in work.get('benchmarks', ()):
        source = bench.get('source') or {}
        if not source.get('url') or not bench.get('result'):
            continue
        for origin, references in bench.get('taskReferences', {}).items():
            if origin == current:
                continue
            for old_key in references:
                for code in targets(origin, old_key):
                    text = _benchmark_text(bench, request['indicators'][code])
                    yield code, _cell(work, 'benchmark', text,
                                      '原实验条件与本任务需逐项核对。' + bench.get('boundary', ''), source=source)


def _reference_cell(work, match):
    gaps = match.get('conditionGaps', [])
    detail = match['relevance'] + ('（' + '、'.join(gaps) + '）' if gaps else '')
    cell = _cell(work, 'measurement', match['quote'], detail, source=match['source'])
    if cell and match['fit'] == 'result':
        conflict = match.get('differentGeneration') or any(
            '不能' in n or '未对应' in n or '未见 P99' in n for n in gaps)
        cell['status'] = '不可直接比较' if conflict else '公开结果 · 待核对口径'
    return cell


def _observations(work, row, request, context):
    """Assess each indicator independently, with statements from one work only."""
    checked = [f for f in row['facts'] if f['kind'] != 'context' and not retrieval._CREDIT.search(f['text'])]
    if not checked:
        return
    task = {'title': request['title'], 'question': request['goal']}
    primary = work['sources'][0]
    source = {**work, 'url': primary['url'], 'reason': work.get('reason', ''), 'date': row['date']}
    for code, label in request['indicators'].items():
        settings = request.get('conditions', {}).get(code, ())
        proof = support.assess(label, checked, conditions=settings, byline=row['paperGroup'], explain=False)
        if (proof['supported'] and proof['witnesses'] and (context or proof['annotated'] or row['registered'])
                and all(ir.compatible_metric(label, w['quote']) for w in proof['witnesses'])):
            text = ' … '.join(dict.fromkeys(w['quote'] for w in proof['witnesses']))
            measurement = any(r.limits or r.units for r in criteria.scoped(label, settings).requirements)
            if measurement:
                proof = support.assess(label, checked, conditions=settings)
            note = '　'.join(filter(None, [proof['basisLabel'] + '，只说明做过相关工作。', *proof['cautions'], row['limit']]))
            cell = _cell(work, 'annotation' if proof['annotated'] else 'record', text, note, direct=not measurement)
            if cell and measurement:
                cell['status'] = '公开结果 · 待核对口径'
            yield code, cell
            continue
        if not context:
            continue
        found = ir.local_reference(task, {'id': code, 'label': label}, source)
        if found:
            yield code, _reference_cell(work, found)
            continue
        # Broader recall for non-numeric operations and unfamiliar domains.
        # No endorsement from the title, an editorial note or a weak credit.
        query = passages.query(label)
        ranked = [(passages.rank(f['text'], query), f['text']) for f in checked
                  if f['kind'] in ('excerpt', 'experiment', 'record')]
        score, text = max(ranked, default=(0, ''))
        if not score or not (support.reviewed_action(text) or passages.reported(text)):
            continue
        if not ir.compatible_metric(label, text):
            continue
        if not (any(rx.search(text) for rx in query.exact) or passages.paired(query, text)
                or query.families and passages.anchors(request)):
            continue
        note = '仅有相关方法，未确认相同实验条件。'
        if row['paperGroup']:
            note = '仅核实论文署名，需确认实际分工与实验条件。'
        yield code, _cell(work, 'passage', text, note + row['limit'])


def align(task_id, request, records, cards):
    """Return independent (subject, public work) -> indicator evidence.

    Scan the complete eligible pool before budget cuts, so even an otherwise
    unranked second paper can supply a missing role.
    """
    links = {}
    for row in records:
        if not row['domestic']:
            continue
        work = next((w for w in ordered_works(cards[row['id']], task_id) if w.get('sources')
                     and w.get('grade') in ('A', 'B') and w['sources'][0].get('grade', w['grade']) in ('A', 'B')
                     and w['sources'][0].get('url') == row['url']), None)
        if not work:
            continue
        text = row['title'] + ' ' + ' '.join(f['text'] for f in row['facts'] if f['kind'] != 'context')
        context = _context(request, text)
        by_indicator = {}
        for key, cell in _related_sources(cards, work, row, request, task_id, context):
            if cell and (key not in by_indicator or cell['basisKind'] == 'benchmark'
                         or cell['basisKind'] == 'method' and by_indicator[key]['basisKind'] == 'review'):
                by_indicator[key] = cell
        for key, cell in _observations(work, row, request, context):
            if cell and (key not in by_indicator or cell['basisKind'] in ('record', 'annotation')):
                by_indicator[key] = cell
        library = getattr(cards, 'papers', None)
        if library and (article := library.work(work)):
            from src.paper_matching import match_work
            from src import work_attribution
            binding = None
            if getattr(cards, 'attributions', None) is not None:
                binding = work_attribution.for_work(cards, row['id'], row['url']) or {}
            # Keep reviewed measurements and method links. A page can add a
            # missing role or substantiate a previously qualitative account.
            for key, cell in match_work(article, work, row, request, attribution=binding).items():
                old = by_indicator.get(key)
                if (not old or cell['paper']['direct'] or old['basisKind'] == 'passage'):
                    by_indicator[key] = cell
                else:
                    old['paper'] = cell['paper']
        if by_indicator:
            from src.paper_matching import affiliation_only
            if affiliation_only(work):
                for cell in by_indicator.values():
                    paper = cell.get('paper', {})
                    if cell['basisKind'] not in ('annotation', 'record') or (paper.get('direct') and paper.get('roleRefs')):
                        continue
                    # Evidence of the publication is not evidence that a
                    # particular lab performed the operation. Never suggest
                    # an unrestricted assignment on this basis alone.
                    cell.update(status='机构署名 · 分工待核', publicationOnly=True)
                    if not cell.get('paper', {}).get('direct'):
                        cell['value'] = '作者署名与机构有关，实验分工待核。' + cell['value']
                        cell['help'] = cell['value']
            links[row['id'], row['url']] = by_indicator
    return links


_METHOD_DESCRIPTION = re.compile(
    r'提出|实现了|构建了|开发了|采用了|设计了|搭建了|建立了|实测|'
    r'\b(?:we|this (?:paper|work|study))\s+(?:also\s+)?'
    r'(?:propose|introduce|present|implement|develop|build|design|demonstrate)s?\b', re.I)


def related_methods(pool, owners, scope_ids, *, limit=3):
    """Find capabilities worth asking about when no indicator can be linked.

    A shared operation and object in one public passage are required. These
    suggestions are never written into cells, coverage or survey decisions.
    """
    request = pool['request']
    headline = request['title'] + ' ' + request['goal']
    objects, methods, _ = retrieval._lexical(headline)[1]
    found, seen, urls = [], set(owners), set()
    for row in pool['sources'].values():
        if not row['domestic'] or row['id'] in seen or (scope_ids is not None and not scope_ids.intersection(row['topics'])):
            continue
        keys = scope.source_keys(row['url'])
        if keys & urls:
            continue
        options = []
        for fact in row['facts']:
            text = fact['text']
            if (fact['kind'] not in ('record', 'excerpt', 'experiment') or retrieval._CREDIT.search(text)
                    or support._NONRESULT.search(text)):
                continue
            target, process, _ = retrieval._lexical(text)[1]
            common = (methods & process) - {'verification'}
            anchors = (objects & target) - {'chip', 'memory'}
            if not common or not anchors:
                continue
            # Abstract introductions often name the right topic but say
            # nothing about what these authors implemented or observed.
            score = (bool(_METHOD_DESCRIPTION.search(text)), passages.reported(text),
                     support.reviewed_action(text))
            if any(score):
                options.append((score, sorted(anchors) + sorted(common), text))
        if not options:
            continue
        _, terms_used, text = max(options, key=lambda item: item[0])
        found.append({'id': row['id'], 'name': row['name'], 'title': row['title'], 'url': row['url'],
                      'terms': terms_used, 'text': text, 'byline': row['paperGroup']})
        seen.add(row['id'])
        urls.update(keys)
        if len(found) >= limit:
            break
    return found


def merge_recommendations(pool, contributions):
    """Join only revalidated citations. A model's proposed role is not data."""
    links = {pair: dict(values) for pair, values in pool['links'].items()}
    selected = {}
    eligible = {(r['id'], r['url']): r for r in pool['sources'].values() if r['domestic']}
    for work in contributions:
        pair = work['id'], work['source']['url']
        row = eligible.get(pair)
        if not row or work['group'] not in ('priority', 'potential'):
            continue
        for link in work['links']:
            code = link['indicator']
            if not link.get('basis') or code not in pool['request']['indicators']:
                continue
            direct = link['supportType'] == 'direct' and link['proof']['supported']
            selected.setdefault(pair, {})[code] = work['group'] if direct else 'potential'
            if code in links.get(pair, {}):
                continue
            # Unconfirmed proposals stay visible for selection, without
            # generating comparison cells from a recommendation alone.
            proof = link['proof']
            if not proof['supported'] or not proof['witnesses'] or link['supportType'] != 'direct':
                continue
            quotes = list(dict.fromkeys(w['quote'] for w in proof['witnesses']))
            if not all(ir.compatible_metric(pool['request']['indicators'][code], q) for q in quotes):
                continue
            if not _context(pool['request'], row['title'] + ' ' + ' '.join(quotes)):
                continue
            note = '推荐所引的公开记录，需另核对当前实验条件。' + row['limit']
            cell = _cell({**row, 'sources': [row]}, 'citation', ' … '.join(quotes), note)
            if cell:
                links.setdefault(pair, {})[code] = cell
    return links, selected
