"""Build read-only experiment checks from the actual task or saved proposal.

This layer follows evidence adjudication. It never writes to the subject
catalogue, the original proposal, the claims or the model input.
"""
from collections import defaultdict
import hashlib
import json
import re

from src import experiment_readings as readings, ic_topic_scope as scope, indicator_retrieval
from src import judgment_criteria as criteria, judgment_support as support, judgment_team_fit as fit


def _unique(values):
    return list(dict.fromkeys(v for v in values if v))


def _identifier(*values):
    return 'plan-' + hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]


def _requirements(label, settings=()):
    target = criteria.scoped(label, settings)
    conditions = _unique(c for r in target.requirements for c in r.conditions)
    units = _unique(bound.unit for r in target.requirements for bound in r.limits)
    # Only offer arithmetic in the unique, explicitly requested unit. Alternative
    # quantities, disjunctive thresholds and multi-endpoint goals need a choice.
    unit = units[0] if len(units) == 1 and len(target.requirements) == 1 and not target.requirements[0].branches else ''
    factors = _unique(word for branch in target.factors for word in branch)
    names = _unique('或'.join(r.alternatives) for r in target.requirements)
    if target.relation == 'agreement':
        names = [(target.granularity or '逐例') + '比对结果']
    if target.relation not in ('agreement', 'baseline', 'series') and not any(r.limits for r in target.requirements):
        # A list of deliverables is not a list of instrument readings.
        names = [label]
    return {'settings': conditions, 'unit': unit, 'factors': factors, 'observations': names or [label],
            'relation': target.relation}


def plan(code, label, settings=(), *, previous=None):
    meta = _requirements(label, settings)
    method = criteria.describe(code, label)
    # "Gains do not reverse" has no unit of its own. Offer the immediately
    # preceding pair of measured outcomes as separate *worksheet* rows. Never
    # change the task definition, thresholds or the evidence search query.
    if (meta['relation'] == 'series' and meta['factors'] and len(meta['observations']) == 1
            and re.fullmatch(r'(?:收益|增益|改善幅度|改进幅度|gains?|benefits?)', meta['observations'][0], re.I)
            and previous and previous['relation'] == 'baseline' and not previous['factors']
            and not meta['unit'] and not meta['settings']):
        meta['suggestedFrom'] = previous['label']
        meta['observations'] = list(previous['observations'])
    return {'id': code, 'label': label, 'record': method['record'], **meta}


def _targeted_checks(quote, values, label, meta):
    """Explain what the original sentence does not establish, without a verdict."""
    messages = []
    required = meta['unit']
    observed = [v for v in values if v['kind'] not in ('context', 'subset')]
    if required and observed and not any(v['unit'] == required or v.get('converted') for v in observed):
        actual = '、'.join(_unique(v['unit'] for v in observed))
        messages.append(f'原句给出 {actual}，本项需要 {required}。')
    if required and any(v.get('converted') for v in observed):
        messages.append('只换算单位，仍需核实测量对象和实验条件。')
    if re.search(r'平均|均值|\b(?:mean|average)\b', label, re.I) and re.search(
            r'峰值|最大|最高|peak|maximum|up to', quote, re.I):
        messages.append('原句有峰值或上限，须另核同工况均值。')
    if m := re.search(r'(?<![a-z0-9])P(\d{1,2})(?![\d.])', label, re.I):
        if not re.search(rf'(?<![a-z0-9])P{m[1]}(?![\d.])|{m[1]}(?:th|st|nd|rd)[ -]percentile', quote, re.I):
            messages.append(f'原句未明确 P{m[1]} 分位数。')
    direction = indicator_retrieval.direction(label)
    if direction and direction != indicator_retrieval.direction(quote):
        messages.append(f'需核对方向 {direction}，不能只凭读写字样推断。')
    if meta['relation'] == 'series':
        messages.append('单个读数不能说明各档的变化方向。')
    if meta['relation'] == 'agreement':
        messages.append('须核对成对输入、比对粒度和差异记录。')
    if any(v['kind'] == 'range' for v in values):
        messages.append('成对数字须按原文区分区间、变化或不确定度。')
    if any(v['kind'] == 'ratio' for v in values) and not required:
        messages.append('倍数依赖原对照，需回查各组原始读数。')
    return messages


def _missing(quote, settings):
    # Conditions have to occur together in this passage, not across documents.
    row = support.Statement(0, quote, quote)
    def present(setting):
        if any(re.fullmatch(rx, setting, re.I) for _, rx in indicator_retrieval.DIRECTIONS):
            return indicator_retrieval.direction(setting) == indicator_retrieval.direction(quote)
        return support._settings_match([setting], row)
    return [s for s in settings if not present(s)]


def _selected(passages, label, meta, limit):
    """Prefer explicit metrics. Keep the other quantities next to their full context."""
    def order(row):
        exact_unit = any(meta['unit'] and (v['unit'] == meta['unit'] or v.get('converted'))
                         for v in row['values'] if v['kind'] != 'context')
        affinity = indicator_retrieval.affinity(label, row['quote'])
        return (-affinity, -int(exact_unit), -int(bool(row['baselines'])), -int(bool(row['modes'])))
    result = []
    seen = set()
    for row in sorted(passages, key=order):
        quote = row['quote']
        if quote in seen:
            continue
        seen.add(quote)
        result.append({**row, 'checks': _targeted_checks(quote, row['values'], label, meta),
                       'missing': _missing(quote, meta['settings'])})
        if len(result) == limit:
            break
    return result


def _records(text, basis, unit='', url=''):
    for item in readings.extract(text, unit):
        yield {**item, 'basis': basis, 'url': url}


def _public_map(indexed, keys):
    refs = defaultdict(list)
    for p in indexed.values():
        if not scope.public_abstract(p) or not fit._public_url(p.get('url', '')):
            continue
        for key in keys.intersection(p.get('keys') or scope.source_keys(p['url'])):
            refs[key].append(p)
    return refs


def _one_source(refs, url):
    # Title similarity and institutional affiliation cannot resolve a missing DOI.
    candidates = {p['url']: p for key in sorted(scope.source_keys(url)) for p in refs.get(key, ())}
    if len(candidates) == 1:
        return next(iter(candidates.values()))
    return candidates.get(url)


def _follow_up(source, row, examples):
    """Keep the draft local. No raw report or note is placed in a request URL."""
    lines = []
    if source['owner'] != 'team':
        lines.append('请先确认承担实验的团队、成员分工和数据保管方。')
    if examples:
        first = examples[0]
        figures = _unique(v['text'] for v in first['values'] if v['kind'] != 'context')
        numbers = '、'.join(figures[:3])
        if first['url']:
            lines.append(f'同一论文另有“{numbers}”。它与本项有什么关系，能否提供对应实验记录？')
        else:
            lines.append(f'材料中的“{numbers}”对应什么测量对象和对照组？')
        if first['checks']:
            lines.append(first['checks'][0])
        if first['missing']:
            lines.append('请补充说明以下条件是否一致，包括' + '、'.join(first['missing']) + '。')
    lines.append(row['ask'])
    return ''.join(_unique(lines))


def enrich(rows, indexed):
    """Attach a review view only after the strict coverage status has been computed."""
    urls = {s['url'] for row in rows for s in row['sources']}
    refs = _public_map(indexed, {key for url in urls for key in scope.source_keys(url)})
    previous = None
    for row in rows:
        meta = row['plan'] = plan(row['id'], row['label'], row['conditions'], previous=previous)
        previous = meta
        for source in row['sources']:
            values = []
            # Only the original quoted passages, identified experiments and
            # archived readings can supply numbers. Exclude assignment rationales.
            if source['kind'] in ('record', 'quote', 'benchmark', 'archive', 'evaluation', 'passage'):
                values.extend(_records(source['text'], source['basis'], meta['unit']))
            if source.get('relatedResult'):
                values.extend(_records(source['relatedResult'], '同一成果的结果句', meta['unit']))
            examples = _selected(values, row['label'], meta, 2)
            if not examples and (p := _one_source(refs, source['url'])):
                extra = _records(scope.public_abstract(p), '同一论文摘要中的其他读数', meta['unit'], p['url'])
                examples = _selected(extra, row['label'], meta, 1)
            source['readings'] = examples
            source['followUp'] = _follow_up(source, row, examples)


def task_key(task_id, request):
    return _identifier(task_id, request['title'], request['goal'], request['indicators'], request.get('conditions', {}))


def _linked_paper(ref, indexed, *, cited):
    """Check the saved item ID, source and the original quote again at read time."""
    item = indexed.get(ref.get('id'))
    if not item or not fit._public_url(item.get('url', '')) or not fit._public_url(ref.get('url', '')):
        return ''
    if not (scope.source_keys(ref['url']) & (item.get('keys') or scope.source_keys(item['url']))):
        return ''
    text = scope.public_abstract(item)
    def normalize(s):
        return ' '.join((s or '').split())
    if cited:
        snippet = normalize(ref.get('quote'))
        if len(snippet) < 12 or snippet not in normalize(text):
            return ''
    elif normalize(ref.get('title')) != normalize(item.get('title')):
        return ''
    return text


def public_paper(material_id, indexed):
    """Read the collected publication, never a related news or analyst note."""
    doc = indexed.get(material_id)
    abstract = scope.public_abstract(doc)
    if not abstract or not fit._public_url(doc.get('url', '')):
        return None
    return {'id': material_id, 'title': doc['title'], 'url': doc['url'],
            'readings': list(_records(abstract, '公开论文摘要'))}


def visit_links(report, indexed):
    """Resolve the selected source after ranking. Never affect prompts or cached identities."""
    def source(row):
        if 'advice' not in row:
            return row
        if row['advice'].get('kind') == 'record' and row.get('sources'):
            return row['sources'][0]
        return {}

    groups = {key: report[key] for key in ('rows', 'examples') if key in report}
    keys = {k for entries in groups.values() for row in entries
            for k in scope.source_keys(source(row).get('url', ''))}
    if not keys:
        return report
    refs = _public_map(indexed, keys)

    def attach(row):
        citation = source(row)
        doc = _one_source(refs, citation.get('url', ''))
        if doc and ' '.join(doc['title'].split()).casefold() == ' '.join(citation.get('title', '').split()).casefold():
            return {**row, 'paperId': doc['id']}
        return row
    return {**report, **{key: [attach(r) for r in rows] for key, rows in groups.items()}}


def proposal(row, indexed):
    """Inspect the published results alongside, not as part of, the proposed trial."""
    settings = row.get('protocol') or {}
    papers = []
    cited = [r for r in row.get('citations', []) if r.get('kind') == 'paper']
    extra = row.get('resources', [])
    for ref in [*cited, *extra]:
        text = _linked_paper(ref, indexed, cited=ref in cited)
        results = list(_records(text, '公开论文摘要'))
        # Include the entire sentence. Never attach an outcome to a particular
        # component or combine results from two arms of different experiments.
        papers.append({'title': ref['title'], 'url': ref['url'] if fit._public_url(ref.get('url', '')) else '',
                       'readings': results[:5], 'more': max(0, len(results)-5),
                       'state': 'figures' if results else 'noNumbers' if text else 'unverified'})
    checks = []
    for i, label in enumerate(row['criteria']):
        conditions = criteria.inherited(label, row['criteria'][i-1]) if i else ()
        checks.append(plan(str(i+1), label, conditions, previous=checks[-1] if checks else None))
    return {'key': _identifier(row['id'], row['question'], row['baseline'], row['criteria'],
                               row.get('hypothesis'), row.get('steps'), settings),
            'control': settings.get('control') or '', 'baseline': row['baseline'],
            'papers': papers, 'targets': checks}
