"""Link a source passage to an indicator. Never import a previous task verdict."""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
import re
import unicodedata

from src import indicator_retrieval as metrics, judgment_criteria as criteria, judgment_passages as passages
from src import judgment_support as support, team_metric_scope
from src import paper_credit, paper_facts, paper_store

# A small, compositional vocabulary for checking qualitative statements in
# either language. Unlike the search vocabulary these are strict equivalents.
# Unknown modifiers are not discarded. They must occur literally.
_ALIASES = (
    ('端到端', 'end-to-end', 'end to end'), ('形式化', '形式', 'formal', 'formally'),
    ('证明', 'proof', 'proofs', 'prove', 'proved', 'proves', 'proving'),
    ('验证', 'verify', 'verified', 'verifies', 'verification', 'validation'),
    ('对照', '比对', 'against', 'compared with', 'compared to', 'versus'),
    ('规范', 'specification', 'specifications', 'spec'), ('黄金模型', 'golden model', 'golden reference'),
    ('参考模型', 'reference model'), ('测试台', 'testbench', 'test bench'),
    ('回归', 'regression'), ('功能', 'functional', 'functionality'), ('工作负载', 'workload', 'workloads'),
    ('处理器', 'processor', 'processors'), ('核级', 'core-level', 'core level'),
    ('大模型', '大语言模型', 'large language model', 'large language models', 'LLM', 'LLMs'),
    ('推理', 'inference'), ('训练', 'training'), ('架构', 'architecture'), ('算法', 'algorithm'),
    ('仿真', 'simulation', 'simulations'), ('实测', 'measured', 'measurements'),
    ('实验', 'experiment', 'experiments', 'experimental'), ('原型', 'prototype'),
    ('复现', 'reproduced', 'reproduction'), ('公开', 'released', 'published', 'open sourced'),
    ('数据集', 'dataset', 'datasets'), ('标定', '校准', 'calibration', 'calibrated'),
    ('光谱', 'spectra', 'spectral', 'spectrum'), ('传感器', 'sensor', 'sensors'),
    ('可靠性', 'reliability'), ('稳定性', 'stability'), ('成像', 'imaging'),
    ('精度', 'accuracy'), ('对比', 'comparison', 'compared'), ('基线', 'baseline'),
)
_TOKENS = {word: group for group in _ALIASES for word in group if not word.isascii()}
_CHUNKS = re.compile('|'.join(map(re.escape, sorted(_TOKENS, key=len, reverse=True))) +
                     r'|[a-zA-Z0-9]+(?:[._+-][a-zA-Z0-9]+)*|[\u3400-\u9fff]')
_RISK = re.compile(r'\b(?:unsuccessful|unsolved|failed?|fails|failure|lack|cannot|unable|unavailable|'
                   r'without|except|unless|not|never|no|neither|nor|but|however|only if|theoretical|projected|outside|partial|preliminary|'
                   r'timeout|timeouts|times? out|despite|beyond|hypothetical)\b|未能|仍未|无法|不支持|不含|缺少|局部|部分|失败|超时|除外', re.I)
_CONDITION = re.compile(r'\s*或(?:者)?\s*|\s+or\s+', re.I)
_SCOPE = re.compile(r'\b(?:assum\w*|excludes?|restricted to|limited to|under the condition|only when)\b|'
                    r'假设|前提|不适用于|仅适用|限于|仅覆盖', re.I)


def _normal(t):
    return unicodedata.normalize('NFKC', t).casefold().replace('‐', '-').replace('–', '-')


@lru_cache(maxsize=2048)
def _parts(phrase):
    parts = []
    for match in _CHUNKS.finditer(phrase):
        token = match[0]
        if token in ('的', '和', '与', '及'):
            continue
        aliases = _TOKENS.get(token)
        if not aliases and not token.isascii():
            if parts and isinstance(parts[-1], str):
                parts[-1] += token
            else:
                parts.append(token)
        else:
            parts.append(aliases or (token,))
    return tuple((part,) if isinstance(part, str) else part for part in parts)


@lru_cache(maxsize=2048)
def _matcher(options):
    return re.compile('|'.join(r'(?<![a-z0-9])' + re.escape(_normal(t)) + r'(?![a-z0-9])'
                               if t.isascii() else re.escape(t) for t in options))


_COMPLETE_ROUTE = re.compile(
    r'\b(?:closes?|closed|completes?|completed|finishes|finished|established|establishes|'
    r'performed|performs?|executed|executes?|passed|passes)\s+(?:all|complete|entire|full)\s+'
    r'(?P<operation>[\w-]+(?:\s+[\w-]+){0,5})\s+'
    r'from\s+(?P<start>[a-z][\w-]*(?:\s+[\w-]+){0,3}?)\s+to\s+(?:the\s+)?'
    r'(?P<end>[a-z][\w-]*(?:\s+[\w-]+){0,3}?)(?=\s+(?:on|for|across|in|of)\b|[.,;]|$)', re.I)
_COMPARATOR = re.compile(r'\b(?:ref(?:erence)?|specification|standard|control|baseline|model)\b|基准|规范|参考|黄金|对照', re.I)


# Require a technical endpoint for an implied end-to-end claim. A time
# span, quantity range, or moving a document between locations is inadequate.
_ENDPOINT = re.compile(
    r'\b(?:input|output|source|target|sink|receiver|transmitter|sensor|detector|signal|hardware|'
    r'circuit|system|device|actuator|application|processor|software|controller|dashboard|display|'
    r'pipeline|interface|client|server|encoder|decoder|channel|gateway|terminal)\b', re.I)
_TIME = re.compile(
    r'\b(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)day\b|'
    r'\b(?:week|day|year|month|hour|morning|noon|afternoon|night|evening|january|february|march|april|'
    r'may|june|july|august|september|october|november|december)\b', re.I)


def _route(text):
    m = _COMPLETE_ROUTE.search(text)
    if (not m or m['start'] == m['end'] or _TIME.search(m[0])
            or not (_ENDPOINT.search(m['end']) or _COMPARATOR.search(m['end']))
            or re.search(r'\b(?:and|but|or|if|while|except)\b', m[0], re.I)
            or re.search(
            r'\b(?:range|increase|decrease|change|reduce|drop|duration|vary|subset|partial|sample|stage)\w*\b',
            m[0], re.I)):
        return None
    return m


def _all(phrase, text):
    parts = _parts(phrase)
    # A one-character leftover or a mathematical expression cannot be
    # satisfied by a bag of words anywhere in an article.
    if not parts or re.search(r'[><≤≥≠=±%/]', phrase):
        return False
    if any(len(p) == 1 and len(p[0]) < 2 for p in parts):
        return False
    hits = [_matcher(p).search(text) for p in parts]
    # In qualitative descriptions a complete operation can be stated with
    # two named endpoints. A range or directional rate is not such an operation.
    if not all(hits) and (route := _route(text)):
        for i, choices in enumerate(parts):
            if not hits[i] and choices[0] == '端到端':
                # The operation itself has to span these endpoints. Do not
                # take a different operation from elsewhere in the sentence.
                op = route['operation']
                if not all(_matcher(p).search(op) for p in parts if p != choices):
                    return False
                head = op.split()[-1]
                if not (any(_matcher(p).fullmatch(head) for p in parts) or
                        re.fullmatch(r'checks?|tests?|runs?|trials?|procedures?|process(?:es)?', head)):
                    return False
                hits[i] = route
            if (not hits[i] and choices[0] == '对照' and _COMPARATOR.search(route['end'])
                    and all(_matcher(other).search(route['end']) for other in parts[i+1:])):
                hits[i] = route
    return all(hits) and max(m.end() for m in hits) - min(m.start() for m in hits) < 135


def _condition(term, text):
    # Do not drop a common verb from the second arm of "compare A or B".
    alternatives = _CONDITION.split(term)
    if len(alternatives) > 1:
        prefix = re.match(r'^(对照|比对|采用|使用|基于)', term)
        if not prefix:
            return _all(term, text)
        return any(_all(prefix[0] + a.removeprefix(prefix[0]), text) for a in alternatives)
    return _all(term, text)


_PERFORMED = re.compile(
    r'\b(?:closed|closes|completed?|completes|performed|conducted|demonstrated?|demonstrates|executed|'
    r'achieved|verified|validated|established|tested|reproduced|proved|passed|calibrated|implemented|'
    r'confirmed|deployed|measured|built|finished)\b|完成|实现|通过了|验证了|复现|测得|实测|执行了', re.I)
_REPORTED_ARTIFACT = re.compile(
    r'\b(?:logs?|reports?|files?|diagrams?|drafts?|summar(?:y|ies)|plans?|proposals?|templates?)\b|'
    r'日志|计划|报告|配置文件|文档|草案|提案|模板', re.I)
# Completing preparation/training for an operation is not evidence of doing it.
# Keep training as a legitimate objective when it is the operation requested.
_PREPARATION = re.compile(
    r'\b(?:training|preparations?|training sessions?|instructions?|tutorials?|rehearsals?|'
    r'checklists?|preparatory work|discussions?|discussed|proposals?|planning|preparing|preparatory tests?)\b|'
    r'\b(?:in preparation for|in order to|preliminary to|to prepare for)\b|'
    r'培训|准备工作|前期准备|演练|研讨|讨论|筹备|可行性分析|前期论证|用于后续', re.I)
_TRAINING = re.compile(r'\btraining\b|训练', re.I)


def qualifies(label, settings, fact):
    """One page-local assertion only. Never take a setting from another result."""
    text = fact['quote']
    kind = fact['kind']
    if (kind not in ('method', 'experiment', 'measured') or _RISK.search(text) or
            paper_facts._FAILURE.search(text) or paper_facts._NOT.search(text) or paper_facts._OTHERS.search(text) or
            not metrics.compatible_metric(label, text) or _SCOPE.search(text)):
        return False
    if paper_facts._SIM.search(text) or _PREPARATION.search(
            _TRAINING.sub('', text) if _TRAINING.search(label) else text):
        return False
    active = criteria.scoped(label, settings)
    numeric = any(req.limits or req.units or req.branches for req in active.requirements)
    if numeric and (kind != 'measured' or fact['comparative'] or len(fact['values']) != 1 or
                    not fact['values'][0].get('observed') or
                    fact['values'][0]['kind'] not in ('amount', 'percent', 'subset')):
        return False
    evidence = [{'text': text, 'kind': 'excerpt'}]
    proof = support.assess(label, evidence, conditions=settings, explain=False)
    if proof['supported'] and proof['witnesses']:
        return True
    if (numeric or active.factors or active.relation or len(active.requirements) != 1 or
            not _PERFORMED.search(text) or
            _REPORTED_ARTIFACT.search(text) and not _REPORTED_ARTIFACT.search(label) or
            not (paper_facts._DONE.search(text) or support._OBSERVED.search(text)) or
            team_metric_scope.gap(label, {'facts': evidence})):
        return False
    req = active.requirements[0]
    # The bilingual fallback is for simple demonstrable operations, never for
    # changing a threshold, converting units or inferring an unreported relation.
    if not any(len(_parts(x)) >= 2 and _all(x, _normal(text)) for x in req.alternatives):
        return False
    return all(_condition(c, _normal(text)) for c in req.conditions)


def _segments(text, direction):
    if not direction or metrics.direction(text) == direction:
        return [text]
    # Direction must be explicit in the same clause as the value. Keep the
    # entire passage in the UI so the comparison and qualifiers remain visible.
    return [part.strip() for part in re.split(r'[;；。]|[,，](?=\s*[A-Za-z])', text)
            if metrics.direction(part) == direction]


def _rank(query, fact):
    text = fact['quote']
    if fact.get('scopeOnly') or fact['kind'] in ('table', 'unsectioned') or not metrics.compatible_metric(query.label, text):
        return 0
    direction = query.pattern.direction
    pieces = _segments(text, direction)
    if not pieces:
        return 0
    if query.scope.relation == 'agreement' and not re.search(
            r'比对|比较|一致|逐[位字块]|不符|差错|错误|校验|bit[- ]exact|mismatch|identical|parity|compared|equivalent', text, re.I):
        return 0
    part = max(passages.rank(s, query.pattern) for s in pieces)
    families = sum(bool(rx.search(text)) for rx in query.pattern.families)
    exact = any(rx.search(text) for rx in query.pattern.exact)
    if not part and paper_facts._DONE.search(text) and families and not query.pattern.percentile:
        part = 5
    # A lone generic keyword should not stand for a multi-part protocol.
    if (len(query.scope.requirements) > 1 and families < 2 and not exact
            and query.scope.relation != 'agreement'):
        return 0
    if any(r.units for r in query.scope.requirements):
        expected = metrics._rates(query.label)
        if expected and not any(metrics._rates(v['text']) & expected for v in fact['values']):
            return 0
        if not fact['values'] or all(v['kind'] in ('percent', 'change', 'ratio') for v in fact['values']) and not re.search(
                r'%|％|百分比|倍|提升率|增长率|比例', query.label):
            return 0
    if (fact['kind'] == 'setup' and not paper_facts._ACTION.search(text)
            and re.search(r'\b(?:[A-Z]{2,}|[0-9]+)\s+(?:[A-Z]{2,}|[0-9]+)\s+(?:[A-Z]{2,}|[0-9]+)\b', text)):
        return 0
    if not part:
        return 0
    if (fact['kind'] == 'setup' and not fact['conditions'] and not paper_facts._ACTION.search(text)
            and not any(rx.search(text) for rx in query.pattern.exact)):
        return 0
    if fact['kind'] == 'method' and not fact['values'] and query.scope.relation and not re.search(
            r'比较|比对|测试|验证|测量|对照|measur|compared|tested|verif|validat|identical|bit[- ]exact', text, re.I):
        return 0
    return (part + 3 * bool(fact['values']) + 2 * bool(fact['conditions']) +
            2 * (fact['kind'] == 'measured') - (fact['kind'] in ('estimate', 'mixed')))


class Query:
    def __init__(self, label, settings):
        self.label = label
        pattern = passages.query(label)
        # A unit prefix is not an equipment identifier. The rate-family and
        # unit comparators below still enforce dimensions and original units.
        units = re.findall(r'(?<![A-Za-z])([A-Z]{2,7})\s*/[A-Za-z]+', label)
        self.pattern = replace(pattern, markers=tuple(rx for rx in pattern.markers
                                                     if not any(rx.fullmatch(unit) for unit in units)))
        self.settings = settings
        self.scope = criteria.scoped(label, settings)

    def pick(self, doc, *, eligible=False):
        candidates = []
        if re.search(r'^(?:a |an |systematic |comprehensive )?(?:review|survey)\b|综述|研究进展', doc['title'], re.I):
            return None
        core = re.split(r'[:：]', doc['title'], maxsplit=1)[0]
        short = core if 4 <= len(core) <= 28 and core != doc['title'] else ''
        names = [short] if short else []
        # Project prefixes often precede the method name in a title. Permit a
        # distinctive mixed-case name, never a generic acronym such as CPU.
        names.extend(x for x in re.split('[-– ]', short) if len(x) >= 6 and re.search(r'[a-z][A-Z]', x))
        for fact in doc['facts']:
            if fact['kind'] in ('table', 'unsectioned'):
                continue
            score = _rank(self, fact)
            own = bool(any(re.search(r'(?<![a-z0-9])' + re.escape(x) + r'(?![a-z0-9])', fact['quote'], re.I)
                           for x in names) or
                       re.search(r'\b(?:we|our|this work)\b|本文|本研究|我们', fact['quote'], re.I))
            if score and own:
                score += 6
            if (not own and short and fact['comparative'] and not fact['conditions']
                    and re.search(r'\b(?:other|competing|baseline|prior work)\b', fact['quote'], re.I)):
                continue
            direct = (eligible and doc['coverage'] == 'full' and (not short or own)
                      and qualifies(self.label, self.settings, fact))
            if direct or score > 0:
                candidates.append((direct, score, fact))
        if not candidates:
            return None
        return max(candidates, key=lambda v: (v[0], v[1], -v[2]['page']))


def _context(doc, request, row=None):
    from src.judgment_alignment import _context as check
    anchor = doc['title']
    if row:
        anchor += ' ' + row['title'] + ' ' + ' '.join(f['text'] for f in row['facts']
                                                     if f['kind'] in ('experiment', 'excerpt', 'summary'))
    if check(request, anchor):
        return True
    # Do not manufacture an intersection by concatenating unrelated experiments.
    return any(check(request, doc['title'] + ' ' + r['quote']) for r in doc['facts']
               if r['kind'] not in ('table', 'estimate', 'unsectioned'))


def scope_witness(doc, fact, request):
    """Show the experimental object separately. It cannot supply a missing value."""
    from src.judgment_alignment import _context as check
    if check(request, fact['quote']):
        return None
    witnesses = [r for r in doc['facts'] if r['kind'] == 'setup' and check(request, r['quote'])]
    if not witnesses:
        return None
    setup = min(witnesses, key=lambda r: (abs(r['page']-fact['page']), r['page'] > fact['page']))
    return {'page': setup['page'], 'location': paper_store.location(doc, setup['page']), 'url': paper_store.page_url(doc, setup['page']),
            'fact': setup['id'], 'quote': setup['quote']}


def limitations(doc):
    return [{**r, 'location': paper_store.location(doc, r['page']), 'url': paper_store.page_url(doc, r['page'])} for r in doc.get('limitations', ())]


def reference(doc, fact, *, direct=False):
    return {'document': doc['id'], 'fact': fact['id'], 'page': fact['page'],
            'mode': paper_facts.LABELS[fact['kind']], 'kind': fact['kind'], 'direct': direct,
            'location': paper_store.location(doc, fact['page']),
            'edition': doc['edition'], 'coverage': doc['coverage'], 'url': paper_store.page_url(doc, fact['page'])}


_EXPERIMENT_ROLE = re.compile(
    r'实验|测试|测量|采集|验证|工程设计|软[硬件]开发|\b(?:experiments?|experimentation|experimental|'
    r'measurements?|tests?|validation|tested|validated|measured|data collection|implementation)\b', re.I)
_NON_EXECUTION = re.compile(
    r'经费|仅撰写|仅指导|仅审核|\b(?:supervis\w*|funding|proofread\w*|editing|advisor)\b', re.I)


def all_roles(doc):
    """Keep each distinct asserted role once, preferring the paginated source."""
    unique = {}
    for item in (*doc['credit']['roles'], *doc.get('declarations', [])):
        key = tuple(' '.join(_normal(item[k]).split()).strip(' .。') for k in ('name', 'role'))
        unique.setdefault(key, item)
    return list(unique.values())


def named_roles(doc, work, row, *, attribution=None):
    """An attributed name must be bound both in the registered work and in the paper.

    The byline alone never gives a subject credit. Automatic assignment is
    limited to a matching institution and an explicit experimental contribution.
    """
    if attribution is not None:
        # Empty is an explicit denial (including ambiguous or withdrawn bindings).
        if not doc.get('id') or attribution.get('document') != doc['id']:
            return []
        return [r for r in attribution.get('roles', ()) if r.get('execution')
                and r.get('teamId') and r['teamId'] == row.get('id')]
    from src.paper_text import title_key
    team = title_key(row['name'])
    if len(team) < 4:
        return []
    authors = {p['name'] for p in doc['credit']['people'] if p['link'] in ('marker', 'metadata')
               and team in title_key(p['affiliation'])
               and re.search(r'(?<![A-Za-z])' + re.escape(p['name']) + r'(?![A-Za-z])', work.get('role') or '', re.I)}
    return [r for r in all_roles(doc) if r['name'] in authors
            # A project statement can be a useful lead, but cannot bind an
            # unrelated document to the authors of a paper.
            and r.get('via', 'pdf') in ('pdf', 'html', 'xml')
            and paper_credit.affirmative(r.get('quote', r['role']))
            and _EXPERIMENT_ROLE.search(r['role']) and not _NON_EXECUTION.search(r['role'])]


_AFFILIATION_ONLY = re.compile(
    r'署名|通讯作者|第一作者|作者单位|共同作者|作者机构|作者列表|\b(?:affiliat\w*|byline|co.?authors?|'
    r'corresponding author|first author|author list)\b', re.I)
_ADDITIONAL_CREDIT = re.compile(
    r'成果目录|研究页|出版目录|项目记录|官网列出|(?:团队|课题组|研究所|实验室)(?:负责|完成|承担|发布|收录)|'
    r'\b(?:project records?|institutional repository|lab(?:oratory)? (?:website|publications?))\b', re.I)


def affiliation_only(work):
    """Reviewing a publication link does not verify the authors' division of work."""
    role = work.get('role') or ''
    return bool(work.get('verifiedByline') or _AFFILIATION_ONLY.search(role) and not _ADDITIONAL_CREDIT.search(role))


def role_covers(role, query):
    """Paper participation does not authorize credit for an unrelated measurement."""
    text = role['role']
    if not role.get('execution') or not metrics.compatible_metric(query.label, text):
        return False
    if re.search(r'全部(?:实验|测量|测试)|所有(?:实验|测量|测试)|'
                 r'\ball (?:the )?(?:experiments|measurements|tests)\b', text, re.I):
        return True
    direction = metrics.direction(query.label)
    if direction and metrics.direction(text) != direction:
        return False
    if query.pattern.families:
        return all(rx.search(text) for rx in query.pattern.families)
    return any(rx.search(text) for rx in query.pattern.exact) or passages.paired(query.pattern, text)


def match_work(doc, work, row, request, *, attribution=None):
    """Reviewed, named entities can receive public evidence. A byline cannot confer a role."""
    from src.judgment_alignment import _cell
    if not doc or not doc['facts'] or not _context(doc, request, row):
        return {}
    named = named_roles(doc, work, row, attribution=attribution)
    result = {}
    for code, label in request['indicators'].items():
        q = Query(label, request.get('conditions', {}).get(code, ()))
        roles = [r for r in named if role_covers(r, q)] if attribution is not None else named
        eligible = bool(not row['paperGroup'] and (work.get('reviewedOn') or roles) and
                        work.get('grade') in ('A', 'B') and row['domestic'] and
                        (not work.get('verifiedByline') or roles))
        selection = q.pick(doc, eligible=eligible)
        if not selection:
            continue
        direct, _, fact = selection
        ref = reference(doc, fact, direct=direct)
        if direct and not roles and affiliation_only(work):
            ref['publicationOnly'] = True
        if direct and (context := scope_witness(doc, fact, request)):
            ref['scope'] = context
        if roles:
            ref['roleRefs'] = [{'name': r['name'], 'page': r.get('page'),
                                'role': r['role'], 'quote': r.get('quote', r['role']),
                                'url': r.get('url') or paper_store.page_url(doc, r['page'])} for r in roles]
        prefix = f"论文{ref['location']} · {ref['mode']}。"
        if direct:
            reason = '原文与指标对应，不能据此认定已验收或由某位作者独立完成。'
            if ref.get('scope'):
                reason += f"实验对象另见{ref['scope']['location']}。"
            if not roles:
                reason += ('仅核到作者署名与机构关联，具体分工待核。' if affiliation_only(work)
                           else '归属沿用已审核的成果关联，具体分工仍待核。')
        elif row['paperGroup'] or work.get('verifiedByline'):
            reason = '署名不能证明实际分工，需核对实验条件及数据归属。'
        else:
            reason = '仅供核对方法和条件，未证实同口径。'
        numeric = any(r.limits or r.units or r.branches for r in q.scope.requirements)
        warnings = []
        if direct and numeric:
            proof = support.assess(label, [{'kind': 'excerpt', 'text': fact['quote']}], conditions=q.settings)
            warnings = proof['cautions']
        detail = prefix + ''.join(warnings) + reason + row['limit']
        cell = _cell(work, 'record' if direct else 'passage', fact['quote'], detail,
                     source={'url': ref['url']}, direct=direct)
        if cell:
            if direct and numeric:
                cell['status'] = '公开结果 · 数值未达要求' if warnings else '公开结果 · 待核对口径'
            if ref.get('publicationOnly'):
                cell.update(status='机构署名 · 分工待核', publicationOnly=True)
            result[code] = {**cell, 'paper': ref}
    return result


def _keys(doc):
    return set().union(*(b['keys'] for b in doc['bindings']))


def _best_owner(doc, by_key, library):
    from src.judgment_evidence import _links, Owner, OWNERS
    for owner, work in _links(_keys(doc), by_key):
        if library.work(work) is doc:
            return owner.name, OWNERS[owner.status]
    references = {r['name'] for r in getattr(library, 'collection', {}).values()
                  for p in r.get('projectPapers', ()) if p.get('document') == doc['id']}
    if references:
        return ('、'.join(sorted(references)[:3]), '项目资料引用 · 论文分工待核')
    return '', OWNERS['none']


_IDENTIFIER = re.compile(r'(?<![A-Za-z0-9])(?:[A-Za-z][A-Za-z0-9]*(?:[.-][A-Za-z0-9]+)*)(?![A-Za-z0-9])')


def _identifiers(text):
    # Only for navigating from an existing reviewed summary to its setup.
    # A named device/model provides no independent attestation of the result.
    return {m[0].casefold() for m in _IDENTIFIER.finditer(text)
            if len(m[0]) >= 5 and re.search(r'[0-9]', m[0]) and len(re.findall(r'[a-zA-Z]', m[0])) >= 3}


def _annotated_setup(doc, text):
    names = _identifiers(text)
    candidates = [(len(names & _identifiers(r['quote'])), r) for r in doc['facts']
                  if r['kind'] == 'setup' and not paper_facts._NOT.search(r['quote'])
                  and paper_facts._SCOPE_SETTING.search(r['quote'])]
    count, setup = max(candidates, key=lambda pair: pair[0], default=(0, None))
    if count:
        return setup
    # A published method can describe the setup by tool names alone. Keep
    # these links navigational, and never match on one generic token.
    named = _review_names(text)
    if len(named) < 2:
        return None
    setups = [r for r in doc['facts'] if r['kind'] in ('setup', 'method')
              and len(named & _review_names(r['quote'])) >= 2 and paper_facts._SETUP.search(r['quote'])
              and not (paper_facts._NOT.search(r['quote']) or paper_facts._OTHERS.search(r['quote']))]
    return max(setups, key=lambda r: (len(named & _review_names(r['quote'])), bool(r['conditions'])),
               default=None)


_GENERIC_MARKER = re.compile(
    r'^(?:method|system|model|result|results|platform|using|used|framework|algorithm|'
    r'analysis|experiment|study|figure|table|measurement|implementation|simulation|'
    r'performance|verification|workload|technology|power|cost|paper|device|from|their|this|that)$', re.I)


def _review_names(text):
    # Distinctive mixed-case tool names, acronyms and model numbers only.
    return {_normal(s) for m in _IDENTIFIER.finditer(text)
            if 3 <= len(s := m[0]) <= 50 and not _GENERIC_MARKER.fullmatch(s)
            and (re.search(r'[A-Za-z]', s) and re.search(r'\d', s)
                 or s.isupper() or re.search(r'[a-z][A-Z]|[A-Z]{2,}[a-z]|[A-Z][a-z]{4,}', s))}


def review_locator(doc, query, excerpt):
    """Navigate from an existing public quotation to the observed experiment.

    This can recover an under-specified direction or one arm of a compound
    indicator. It is deliberately unavailable to proof and team selection.
    The document and public source have already been matched by identity.
    """
    if (not excerpt or len(excerpt) < 14 or query.scope.relation or query.scope.factors
            or query.pattern.percentile or not doc.get('facts')):
        return None
    source = re.sub(r'\s+', '', unicodedata.normalize('NFKC', excerpt))
    names = _review_names(excerpt)
    choices = []
    for f in doc['facts']:
        text = f['quote']
        if (f['kind'] in ('table', 'estimate', 'setup', 'unsectioned') or f.get('scopeOnly')
                or paper_facts._OTHERS.search(text) or paper_facts._NOT.search(text)
                or paper_facts._FAILURE.search(text) or not metrics.compatible_metric(query.label, text)):
            continue
        direction = metrics.direction(text)
        if query.pattern.direction and direction and direction != query.pattern.direction:
            continue
        if not any(rx.search(text) for rx in (*query.pattern.families, *query.pattern.exact)):
            continue
        # Two non-trivial readings (with units) in the actual public quote,
        # or multiple experiment identifiers and an actual completed action.
        # None can fill a missing condition or stand for an unstated direction.
        amounts = {v for item in f['values'] if item.get('unit') and item['kind'] in ('amount', 'percent')
                   and len(v := re.sub(r'\s+', '', unicodedata.normalize('NFKC', item['text']))) >= 4 and
                   re.search(r'(?<![\d.])' + re.escape(v) + r'(?![\d.a-zA-Z/])', source)}
        common = names & _review_names(text)
        rates = metrics._rates(query.label)
        if rates and not rates & metrics._rates(text):
            continue
        if len(amounts) < 2 and (rates or len(common) < 2 or not paper_facts._DONE.search(text)):
            continue
        value = (len(amounts), bool(paper_facts._OBSERVE.search(text)), len(common),
                 bool(f['conditions']), -f['page'])
        choices.append((value, f))
    if not choices:
        return None
    _, result = max(choices, key=lambda item: item[0])
    note = ('原文未确认与指标一致的传输方向，不能按方向拆用读数。'
            if query.pattern.direction and not metrics.direction(result['quote'])
            else '与同一成果的公开说明相符，仍需核对指标要求的全部操作和实验条件。')
    ref = {**reference(doc, result), 'reviewNote': note}
    # Keep the neighboring setup separate, with its own link and literal text.
    peers = []
    for f in doc['facts']:
        text = f['quote']
        if (f['id'] == result['id'] or abs(f['page'] - result['page']) > 1
                or f['kind'] not in ('method', 'setup', 'simulation') or f.get('scopeOnly')
                or paper_facts._OTHERS.search(text) or paper_facts._NOT.search(text)
                or not (paper_facts._SETUP.search(text) or paper_facts._SCOPE_SETTING.search(text))):
            continue
        shared = _review_names(text) & (_review_names(result['quote']) | names)
        if len(shared) >= 2 or shared and f['page'] == result['page'] and f['conditions']:
            peers.append(((len(shared), bool(f['conditions']), f['page'] == result['page']), f))
    if peers:
        setup = max(peers, key=lambda item: item[0])[1]
        ref['scope'] = {**reference(doc, setup), 'quote': setup['quote']}
    return ref


def attach(library, rows, request, by_key):
    """Recover page witnesses even when there is no eligible comparison team.

    These related passages stay outside the coverage count. A first-party
    assignment must be qualified by match_work and the comparison pool.
    """
    from src.ic_topic_scope import source_keys
    relevant = [doc for doc in library.docs.values() if doc['facts'] and _context(doc, request)]
    for row in rows:
        selected = {}
        review = {}
        query = Query(row['label'], row['conditions'])
        for s in row['sources']:
            url = s.get('workUrl') or s['url']
            explicit = s.get('paper', {})
            doc = library.docs.get(explicit.get('document')) or library.resolve(
                source_keys(url), s.get('workTitle') or s['title'], url=url)
            if not doc:
                continue
            s['document'] = doc['id']
            if s['kind'] == 'annotation' and (setup := _annotated_setup(doc, s['text'])):
                s['paper'] = reference(doc, setup)
            elif not explicit and (pick := query.pick(doc)):
                s['paper'] = reference(doc, pick[2])
            elif not explicit and s['kind'] in ('quote', 'review', 'annotation', 'passage'):
                if location := review_locator(doc, query, s.get('text', '')):
                    s['paper'] = location
                    review[doc['id'], location['fact']] = location
            if ref := s.get('paper'):
                match = next((f for f in doc['facts'] if f['id'] == ref['fact']), None)
                if match:
                    # An unverified hit, however highly ranked, is never proof.
                    priority = 2 if ref['direct'] and s['kind'] == 'record' else 1
                    if doc['family'] not in selected or priority > selected[doc['family']][0]:
                        selected[doc['family']] = (priority, 0, doc, match, s['name'], s['ownerLabel'],
                                                   bool(s.get('publicationOnly')))
        for doc in relevant:
            if doc['family'] in selected or not doc.get('default'):
                continue
            if pick := query.pick(doc):
                _, score, fact = pick
                name, kind = _best_owner(doc, by_key, library)
                selected[doc['family']] = (0, score, doc, fact, name, kind, False)
        order = sorted(selected.values(), key=lambda v: (-v[0], -v[1], v[2]['id']))
        row['paperHits'] = []
        for priority, _, doc, fact, name, kind, publication_only in order[:4]:
            hit = {**reference(doc, fact, direct=priority == 2), 'title': doc['title'], 'name': name,
                   'ownerLabel': kind, 'quote': fact['quote'], 'values': fact['values'],
                   'settings': fact['conditions'], 'roleCount': len(all_roles(doc))}
            if publication_only:
                hit['publicationOnly'] = True
            if priority and doc.get('limitations'):
                hit['limitations'] = limitations(doc)
            if fact['kind'] == 'setup':
                hit['mode'] = '实验对象与设置，不能单独证明结果'
            if priority == 1 and (location := review.get((doc['id'], fact['id']))):
                hit['reviewNote'] = location['reviewNote']
                if location.get('scope'):
                    hit['scope'] = location['scope']
            if priority == 2 and (context := scope_witness(doc, fact, request)):
                hit['scope'] = context
            row['paperHits'].append(hit)


def summary(doc):
    from collections import Counter
    return {'id': doc['id'], 'title': doc['title'], 'url': doc['url'], 'edition': doc['edition'],
            'pages': len(doc['pages']), 'total': doc['total'], 'readable': len(doc['readable']),
            'coverage': doc['coverage'], 'origin': doc['origin'], 'roleCount': len(all_roles(doc)),
            'institutionCount': len(doc['credit']['affiliations']),
            'counts': dict(Counter(f['kind'] for f in doc['facts']))}


def search(library, query='', mode='', offset=0, limit=20, *, item=''):
    """Public evidence search only. No user notes or arbitrary file/URL inputs."""
    names = _normal(query).split()
    result = []
    for doc in library.docs.values():
        if item and doc['id'] not in library.items.get(item, set()):
            continue
        if mode == 'roles':
            if not doc['credit']['roles'] and not doc.get('declarations'):
                continue
        elif mode == 'affiliations':
            if not doc['credit']['affiliations']:
                continue
        elif mode == 'conditions':
            if not any(r['conditions'] or r['kind'] == 'setup' for r in doc['facts']):
                continue
        elif mode and not any(r['kind'] == mode for r in doc['facts']):
            continue
        if names:
            parts = [doc['title'], doc['url'], *doc['credit']['affiliations'],
                     *(p['name'] for p in doc['credit']['people']),
                     *(r['quote'] for r in doc['credit']['roles']),
                     *(r['quote'] for r in doc['facts']),
                     *(r['name'] + ' ' + r['role'] for r in doc.get('declarations', []))]
            text = _normal(' '.join(parts))
            if not all(w in text for w in names):
                continue
        result.append(summary(doc))
    result.sort(key=lambda d: (-bool(d['roleCount']), -bool(d['counts'].get('measured')), d['title'], d['edition']))
    return {'stats': library.stats(), 'total': len(result), 'offset': offset,
            'results': result[offset:offset + limit], 'labels': paper_facts.LABELS}


def detail(doc):
    return {**summary(doc), 'credit': doc['credit'], 'identity': doc['identity'], 'digest': doc['sha256'],
            'limitations': limitations(doc),
            'facts': [_detail_fact(doc, f) for f in doc['facts']]}


def _detail_fact(doc, f):
    out = {**f, 'location': paper_store.location(doc, f['page']), 'mode': paper_facts.LABELS[f['kind']],
           'url': paper_store.page_url(doc, f['page'])}
    if context := f.get('simulationContext'):
        out['simulationContext'] = {**context, 'location': paper_store.location(doc, context['page']),
                                    'url': paper_store.page_url(doc, context['page'])}
    return out
