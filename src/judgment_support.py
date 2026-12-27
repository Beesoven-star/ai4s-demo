"""Positive, source-local checks for an indicator, shared by teams and visits.

A recommendation can only keep, never gain, its original strength. The evidence
is a list of cited statements from ONE work. Titles, suggested actions, task
wording, surrounding facts and other indicators are intentionally not inputs.
"""
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import product
import re
from dataclasses import dataclass
import unicodedata

from src import indicator_retrieval, judgment_criteria as criteria, judgment_team_terms as terms, team_metric_scope
from src.judgment_quantities import COMPARISON, grouped_numbers, mentions, outside_limit, quantities, reading_after


# Syntax and evidence posture are shared across fields. Domain aliases may help
# locate an observation, but are never in themselves proof that work was done.
_NONRESULT = re.compile(
    r'尚未|尚无|暂无|没有|并未|从未|未在|未对|未按|未能|未用|未通过|不曾|未予|未作|未依|未于|暂未|未就|不能证明|无法确认|'
    r'未(?:曾|见|做|开展|测|实|报告|公开|提供|完成|进行|验证|给出|评估|比较|比对|核对|对比|记录|观察|涉及|采用)|'
    r'待(?:核|测|验|评估|确认|补充)|计划|预计|拟(?:开展|用|对|测|通过|在|做|实现)|有望|建议|可用于|'
    r'即将|未来|下一步|后续将|目标为|目标是|需要|应当|需进一步|是否|能否|仅署名|仅题名|'
    r'\b(?:not|never|no evidence|without|would|could|future|aims? to|plans? to|will|might|proposed to|to be measured)\b', re.I)
_OBSERVED = re.compile(
    r'(?:实测|测量)(?!对象|条件|目标|计划|方案|方法|设备|需求|工具|装置|配置|能力)|'
    r'测得|观察到|观测到|记录了|报告了|完成|实现了|已实现|已搭建|已运行|复现了|验证了|'
    r'实验表明|结果表明|测试了|进行了|比较了|比对了|对比了|发现了|获得了|开展.{0,10}实验|'
    r'建立了|搭建了|评估了|复核了|'
    r'已(?:独立)?(?:测试|验证|记录|核对|测定|复现|比对|比较|对比|检出)|下降了|提高了|降低了|提升了|'
    r'\b(?:measured|measurements?|observed|achieved|implemented|recorded|evaluated|verified|tested|'
    r'demonstrated|reproduced|compared|deployed|results? (?:show|indicate)|we (?:measure|report|show))\b', re.I)
_ACTION_ONLY = re.compile(r'^(?:提出|计划|目标|将|拟|建议|愿意|可以|尝试|可望|期望)|(?:[?？])$')
_TOKEN = re.compile(r'[a-z0-9]+(?:[.+-][a-z0-9]+)*|[\u3400-\u9fff]+')
_COMPARE_OP = re.compile(r'比对|比较|核对|对比|对照|匹配|一致(?!性)|相符|等价|吻合|'
                         r'\b(?:compar(?:ed|ison|e)|matches|matched|identical|equivalent)\b', re.I)
_BASE_OP = re.compile(r'与.{0,24}(?:基线|对照组).{0,12}(?:相比|对比|比较)|相对(?:于)?(?:原始)?(?:基线|对照)|'
                      r'(?:比较|对比).{0,30}(?:基线|对照组)|(?:相比|比|较)(?:原|基线|对照)|'
                      r'\b(?:relative to|compared (?:with|to)|versus|vs\.?).{0,16}(?:baseline|control)\b', re.I)
_BOUNDARY = re.compile(r'[。；;！\n]|(?<=[.!?])\s+')
_CLAUSE = re.compile(r'[，]|(?<!\d),|,(?!\d)')
# A postposed predicate, with no new operand, belongs to the same operation.
_CONTINUATION = re.compile(r'\s*(?:二者|两者|结果)?逐[例位条项点块次](?:比对|核对|比较)?(?:结果)?'
                           r'(?:完全|均|均为)?(?:一致|不一致|相符|相等|等价|吻合)\s*$')


def _norm(text):
    return unicodedata.normalize('NFKC', text).casefold()


def obligations(label):
    return criteria.parse(label).requirements


# Unlike the topic vocabulary, these are compositional measurement names.
# Translate only a complete phrase, including every modifier in order.
_NAMES = {
    '时延': 'latency', '延迟': 'latency', '响应时间': 'response time', '吞吐量': 'throughput',
    '吞吐率': 'throughput', '带宽': 'bandwidth', '功耗': 'power consumption', '能效': 'energy efficiency',
    '能耗': 'energy consumption', '电流': 'current', '电压': 'voltage', '温度': 'temperature',
    '压力': 'pressure', '速度': 'speed', '位移': 'displacement', '误差': 'error',
}
_MODIFIERS = {
    '平均': ('average', 'mean'), '峰值': ('peak',), '最大': ('maximum',), '最小': ('minimum',),
    '中位': ('median',), '端到端': ('end-to-end',), '有效': ('effective',), '持续': ('sustained',),
    '输入': ('input',), '输出': ('output',), '系统': ('system',), '总': ('total',),
}


def _translated(subject):
    rest = re.sub(r'\s+', '', _norm(subject))
    modifiers = []
    if percentile := re.match(r'p([1-9]\d?)(?![\d.])', rest):
        number = int(percentile[1])
        suffix = 'th' if 10 <= number <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th')
        modifiers.append((percentile[0], f'{number}{suffix} percentile'))
        rest = rest[percentile.end():]
    while rest not in _NAMES and len(modifiers) < 4:
        prefix = next((word for word in _MODIFIERS if rest.startswith(word)), None)
        if not prefix:
            return ()
        modifiers.append(_MODIFIERS[prefix])
        rest = rest[len(prefix):]
    if rest not in _NAMES or not modifiers:
        return ()
    return tuple(' '.join((*parts, _NAMES[rest])) for parts in product(*modifiers))


@lru_cache(maxsize=2048)
def _pattern(subject):
    # Preserve identity, word order and subscripts. Retrieval aliases include
    # adjacent tools and may rank leads, but cannot establish equivalence.
    def token(word):
        if word.isascii():
            return r'(?<![a-z0-9])' + re.escape(word) + r'(?![a-z0-9]|\.\d)'
        return re.escape(word)
    variants = []
    for form in (_norm(subject), *_translated(subject)):
        if tokens := _TOKEN.findall(form):
            variants.append(r'[\s_–-]*'.join(map(token, tokens)))
    return re.compile('|'.join(variants) or r'(?!)', re.I)


def _mentions(subject, clause):
    return _pattern(subject).search(unicodedata.normalize('NFKC', clause))


def _overlap(options, clause):
    """Locate a related *passage* for manual review. Never use overlap for approval."""
    common = []
    for name in options:
        for word in _TOKEN.findall(_norm(name)):
            if word.isascii():
                if match := _mentions(word, clause):
                    common.append(match[0])
                continue
            matcher = SequenceMatcher(None, word, _norm(clause), autojunk=False)
            for start, _, length in matcher.get_matching_blocks():
                if length >= 2:
                    common.append(word[start:start + length])
    return max((v for v in common if v not in terms.NOISE and criteria.meaningful(v)), key=len, default='')


def _trace(options, rows):
    matches = [(index, text, _overlap(options, text)) for index, text in rows
               if _evidence_level(text) != 'unconfirmed']
    matches = [m for m in matches if m[2]]
    if not matches:
        return None
    index, quote, term = max(matches, key=lambda m: (_evidence_level(m[1]) == 'observed', len(m[2])))
    return {'index': index, 'quote': quote, 'term': term}


@dataclass(frozen=True)
class Statement:
    index: int
    clause: str
    # Exact passage including any immediately preceding settings. A different
    # measurement, sentence boundary or source always ends their scope.
    quote: str


def _statements(facts, label):
    for index, fact in enumerate(facts):
        if fact.get('kind') == 'context':
            continue
        text = fact['text']
        title, separator, note = text.partition(' · ')
        if separator and (fact.get('kind') == 'record' or _norm(title.strip()) == _norm(label.strip())):
            text = note
        for sentence in _BOUNDARY.split(text):
            start = left = 0
            ends = [*(m.start() for m in _CLAUSE.finditer(sentence)), len(sentence)]
            for pos, end in enumerate(ends):
                clause = sentence[left:end].strip()
                if (pos + 1 < len(ends) and _COMPARE_OP.search(clause)
                        and _CONTINUATION.fullmatch(sentence[end + 1:ends[pos + 1]])):
                    continue
                if clause:
                    yield Statement(index, clause, sentence[start:end].strip())
                    if (_OBSERVED.search(clause) or _NONRESULT.search(clause)
                            or _ACTION_ONLY.search(clause)):
                        start = end + 1
                left = end + 1


def _evidence_level(clause, readings=()):
    if _NONRESULT.search(clause) or _ACTION_ONLY.search(clause):
        return 'unconfirmed'
    return 'observed' if _OBSERVED.search(clause) or readings else 'mention'


def reviewed_action(text):
    """A task annotation can resolve wording, but cannot supply a missing action."""
    return _evidence_level(text) != 'unconfirmed' and bool(
        _OBSERVED.search(text) or re.search(
            r'搭建.{1,35}(?:环境|平台|装置)|进行.{1,18}(?:证明|评估|校验)|实际执行|在.{1,55}上运行(?:了|真实)|'
            r'(?:在|基于|通过|使用|采用|公开了).{1,100}(?:评估|实验|实测|测量|验证|证明|比对)|'
            r'生成.{1,35}(?:测试|校验|比对).{1,60}(?:比较|复核|验证)', text))


def _observations(options, rows, *, scalars=False):
    for row in rows:
        text = unicodedata.normalize('NFKC', row.clause)
        hits = [m for term in options for m in _pattern(term).finditer(text)]
        if hits:
            readings = {amount for m in hits if (amount := reading_after(text[m.end():], scalars=scalars))}
            yield row, readings


def _settings_match(required, row):
    # A different numeric setting, even with the same unit, cannot satisfy
    # this requirement. Use the nearest explicit condition for this reading.
    if not required:
        return True
    def normalize(value):
        text = grouped_numbers(unicodedata.normalize('NFKC', value))
        return re.sub(r'(?<=\d)\s+(?=[a-zA-Zμ])', '', text)

    text = normalize(row.clause if criteria.setting_prefix(row.clause)[0] else row.quote)

    def present(setting):
        setting = normalize(setting)
        if criteria._SAME.match(setting):
            return False
        hit = _mentions(setting, text)
        if not hit or re.search(r'(?:非|并非|不在|不是|未在|无)$', text[:hit.start()]):
            return False
        return quantities(setting) <= quantities(text)
    return all(any(map(present, criteria.setting_options(setting))) for setting in required)


# The words between the previous reading and this one identify its subject.
# Strip reporting syntax, not qualifiers such as "peak", direction or ordinal.
_REPORT = re.compile(r'(?:实测(?:值)?|测得|已?测量了?|测定了?|记录了|报告了|显示|结果表明|读数为|'
                     r'\b(?:we\s+)?(?:measured|recorded|reported|observed|found)\b)', re.I)
_COPULA = re.compile(r'(?:\s*(?:[:=]|约?为|达到|是|达|约|等于|读数|的|'
                     r'\b(?:was|were|is|at|of|reached|shows?|equal to)\b))+$', re.I)
_JOIN = re.compile(r'^(?:[、,，;:和与及]|以及|同时|并且|\b(?:and|the|a|an)\s+)+', re.I)


def _reading_subject(prefix):
    _, prefix = criteria.setting_prefix(_JOIN.sub('', prefix).strip())
    # "X measured at" and "measured X at" refer to the same X.
    parts = [_COPULA.sub('', _JOIN.sub('', part.strip())).strip() for part in _REPORT.split(prefix)]
    subject = next((part for part in reversed(parts) if part), '')
    return re.sub(r'[\s_]+', '', _norm(subject))


def _readings(row):
    setting, clause = criteria.setting_prefix(row.clause)
    if setting:
        # A numeric setting is also an assertion. Keep the qualifier as
        # its key, and never let the unit bleed into the next subject.
        for head, value in mentions(setting, scalars=True):
            yield ('condition', _reading_subject(head)), value
    for head, value in mentions(clause, scalars=True):
        yield ('reading', _reading_subject(head)), value


def _same_quantity(left, right):
    if left == right:
        return True
    if left[0] != 'reading' or right[0] != 'reading':
        return False
    return any(_reading_subject(form).replace('-', '') == target.replace('-', '')
               for name, target in ((left[1], right[1]), (right[1], left[1]))
               for form in _translated(name))


def grounded_claim(text, facts, labels=()):
    """Every measured assertion needs a matching subject and reading in one cited clause.

    The title, another paper and an unquoted passage cannot lend a value.
    This is a rejection test only. It never approves a role or an outcome.
    """
    if not quantities(text):
        return True
    originals = [f for f in facts if f.get('kind') not in ('summary', 'context', 'condition')]
    observations = []
    for row in _statements(originals, ''):
        if _evidence_level(row.clause) != 'unconfirmed':
            observations.extend((key, value, row) for key, value in _readings(row))
    for claim in _statements([{'text': text}], ''):
        for key, value in _readings(claim):
            kind, subject = key
            if kind == 'reading' and not subject:
                return False
            setting = criteria.setting_prefix(claim.clause)[0] or criteria.setting_prefix(claim.quote)[0]
            # Two readings of the same quantity may belong to two different
            # conditions. Only match one complete condition set per reading.
            scopes = {req.conditions for label in labels for req in obligations(label)
                      if kind == 'reading' and any(_reading_subject(t) == subject for t in req.alternatives)}
            if len(scopes) > 1 and not setting and not any(_settings_match(s, claim) for s in scopes):
                return False
            if not any(value == amount and _same_quantity(name, key) and (not setting or _settings_match([setting], row))
                       and (not scopes or any(_settings_match(s, row) for s in scopes))
                       for name, amount, row in observations):
                return False
    return True


_VARY_BEFORE = re.compile(r'(?:不同|改变|调整|多种|多档|各档|分档|逐级|扫描|随着?|'
                          r'\b(?:varying|varied|different|multiple|increasing|decreasing|swept|as))\s*$', re.I)
_VARY_AFTER = re.compile(r'\s*(?:逐步|逐渐|依次|逐级)?(?:增长|增加|上升|变化|降低|下降|扩大|扩展|增大|减小|升高|减少|改变|扫描|'
                         r'(?:increase|decrease|grow)(?:s|d)?\b)', re.I)


def _varied(factor, text):
    text = unicodedata.normalize('NFKC', text)
    for m in _pattern(factor).finditer(text):
        if _VARY_BEFORE.search(text[:m.start()]) or _VARY_AFTER.match(text[m.end():]):
            return True
    return False


def _relation_matches(target, row):
    if not all(any(_varied(term, row.quote) for term in options) for options in target.factors):
        return False
    if target.relation == 'agreement':
        # Two independently recorded signals are not a comparison. Require
        # the operation and all its operands in one local statement.
        return (_COMPARE_OP.search(row.clause)
                and (not target.granularity or target.granularity in row.clause)
                and all(any(_mentions(term, row.clause) for term in r.alternatives)
                        for r in target.requirements))
    if target.relation == 'baseline':
        return _BASE_OP.search(row.quote)
    return True


def _check(target, requirement, rows):
    # Disjunctions can carry independent bounds with different units.
    if requirement.branches:
        for branch in requirement.branches:
            proof, _ = _check(target, branch, rows)
            if proof:
                return proof, ''
        return None, '未找到任一备选量及其对应条件、读数和单位'
    scalar = bool(requirement.limits and not requirement.units)
    matches = list(_observations(requirement.alternatives, rows, scalars=scalar))
    demonstrated = [(row, readings) for row, readings in matches
                    if _evidence_level(row.clause, readings) == 'observed']
    if not demonstrated:
        return None, '只有提及、计划或待核实的说法' if matches else '未找到对应的原始表述'
    units = {''} if scalar else requirement.units
    compatible = [row for row, readings in demonstrated if units <= {unit for _, unit in readings}]
    if not compatible:
        if scalar:
            return None, '还需核对该项的具体读数和计量口径'
        return None, '未能核对相同的测量单位（' + '、'.join(sorted(requirement.units)) + '）'
    scoped = [r for r in compatible if _settings_match(requirement.conditions, r)]
    if not scoped:
        return None, '还需核对相同试验条件（' + '、'.join(requirement.conditions) + '）'
    related = [r for r in scoped if _relation_matches(target, r)]
    if not related:
        if target.factors or target.relation == 'series':
            return None, '缺少改变指定因素后对该观测量的分档记录'
        return None, ('缺少同一试验的基线对照记录' if target.relation == 'baseline'
                      else '缺少双方输出的' + target.granularity + '比对记录')
    return related[0], ''


def assess(label, facts, *, project=False, byline=False, explain=True, conditions=()):
    """Check support for a proposed role, not whether a target has been met.

    Retrieval uses the same decision with explanations disabled. Approximate
    matches are only used for the user's follow-up question, never for promotion.
    """
    target = criteria.scoped(label, conditions)
    requirements = target.requirements
    # Keep the same rate-family guard for local selection, cached and live
    # model citations and visit planning. An unrelated rate cannot be a proof.
    material = [r for r in _statements(facts, label)
                if indicator_retrieval.compatible_metric(label, r.clause)]
    rows = [r for r in material if facts[r.index].get('kind') not in ('summary', 'condition')]
    # A task annotation can resolve a qualitative paraphrase. It cannot
    # stand in for measurements, specific conditions or comparison operations.
    checked = next((r.index for r in material if facts[r.index].get('kind') == 'summary'
                    and label in facts[r.index].get('reviewedFor', ())
                    and indicator_retrieval.compatible_metric(label, facts[r.index]['text'])
                    and reviewed_action(facts[r.index]['text'])), None)
    can_annotate = (checked is not None and len(requirements) == 1 and not requirements[0].units
                    and len(requirements[0].alternatives) == 1 and not requirements[0].limits and not target.factors
                    and not requirements[0].conditions and not target.relation and not COMPARISON.search(label))
    annotated = False
    issues, witnesses, traces, cautions = [], [], [], []
    for requirement in requirements:
        name = '或'.join(requirement.alternatives)
        row, reason = _check(target, requirement, rows)
        if row is not None:
            quote = row.quote if requirement.conditions or target.factors or target.relation == 'baseline' else row.clause
            witnesses.append({'target': name, 'index': row.index, 'quote': quote})
            if (explain and not target.relation and len(requirement.alternatives) == 1
                    and len(requirement.limits) == 1 and not requirement.branches
                    and not re.search(r'约|大概|近似|[~≈±]|\b(?:about|approximately)\b', quote, re.I)):
                _, readings = next(_observations(requirement.alternatives, [row], scalars=True))
                if warning := outside_limit(name, readings, requirement.limits):
                    cautions.append(warning)
            continue
        if can_annotate:
            witnesses.append({'target': label, 'quote': facts[checked]['text'], 'index': checked})
            annotated = True
            continue
        if explain:
            clue = _trace(requirement.alternatives, [(r.index, r.clause) for r in material])
            if clue:
                traces.append(clue)
                if reason == '未找到对应的原始表述':
                    reason = '仅能定位到“' + clue['term'] + '”相关片段，尚需核对完整测量对象和操作'
        issues.append({'target': name, 'why': reason})
    if project:
        reason = '项目记录只能核实承担关系，请另查实际操作和对照结果。'
    elif byline:
        reason = '署名能确认论文关系，实际分工和资料归属仍需核实。'
    elif not requirements:
        reason = '指标缺少明确的观测对象，需先约定测什么、怎样复查。'
    else:
        relevant = [{'text': w['quote']} for w in witnesses]
        reason = team_metric_scope.gap(label, {'facts': relevant or [{'text': r.clause} for r in material]})
        if not reason and issues:
            reason = ''.join('「' + i['target'] + '」' + i['why'] + '。' for i in issues)
    basis = '已核对本项的成果摘要' if annotated else '资料摘要，需回查原文' if material and not rows else '引用记录'
    return {'supported': not reason, 'reason': reason, 'witnesses': witnesses, 'traces': traces,
            'cautions': list(dict.fromkeys(cautions)), 'annotated': annotated,
            'basisLabel': basis, 'missing': [i['target'] for i in issues], 'ask': inquiry(label) if explain else ''}



def inquiry(label):
    """A useful question is always available, including for unseen measures."""
    return criteria.evidence_question(label, team_metric_scope.inquiry(label))
