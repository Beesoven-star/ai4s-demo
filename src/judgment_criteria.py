"""Describe what a criterion asks us to test, independently of any project or team.

The same description is used before an experiment, on the task, and when
requesting evidence. These are proposals. No template establishes a fact.
"""
from dataclasses import dataclass, replace
from functools import lru_cache
import re
import unicodedata

from src.judgment_quantities import COMPARISON, Bound, bounds, quantities


_VAGUE = re.compile(r'可接受|合理范围|显著|明显|大幅|略有|适当|可量化|预设(?:容差|阈值)|一定程度|可以接受|足够|'
                    r'\b(?:significant(?:ly)?|acceptable|reasonable|substantial(?:ly)?)\b', re.I)
_DIRECTION = re.compile(r'上升|提升|提高|增加|降低|改善|下降|减少|一致|相等|不变|不超|不得|不少|优于|'
                        r'高于|低于|检出|区分|通过|无新增|不下降|反例|证伪|[<>≤≥=]|为零|不被|'
                        r'不反转|至少|至多|不超过|不劣|不退化|有.{0,5}来源|可复[查核现]|可重复|'
                        r'\b(?:increase|reduce|decrease|improve|match|pass|lower|higher|below|above)\w*\b', re.I)
_COMPARISON = re.compile(r'基线|对照|相比|相对于|提升|提高|下降|减少|变化|差异|降低|优于|不退化|改善|不劣|'
                         r'\b(?:change|reduc\w+|improv\w+|decreas\w+|increas\w+|baseline|versus|vs)\b', re.I)
_AGREEMENT = re.compile(r'一致|等价|相符|相等|逐[例位条项点]|吻合|\b(?:identical|equivalent|agreement|match)\b', re.I)
_CHANGE = r'(?:增长|增加|上升|变化|降低|扩大|扩展|增大|减小|升高|下降|减少|改变)'
_SERIES = re.compile(r'不反转|随.{1,36}' + _CHANGE + '|' + _CHANGE + r'(?:时|后)|'
                     r'\b(?:trend|scaling|scalability|sweep|as .{1,55} (?:increase|decrease|grow)s?)\b', re.I)
_VARY = re.compile(r'^(?:当|随着?)?([^,;:<>≤≥=]{1,56}?)' + _CHANGE + r'(?:时|后|(?=,))\s*,?\s*(.+)$')
_VARY_EN = re.compile(r'^as (.{1,55}?) (?:increase|decrease|grow)s?\s*,?\s+(.+)$', re.I)
_VARY_AFTER = re.compile(r'^(.+?)随着?([^,;:<>≤≥=]{1,56}?)' + _CHANGE + r'.*$')
_REPEATED = re.compile(r'独立复|复跑|复测|重复|多[次轮批]|复现性|波动|方差|置信区间|跨批|\b(?:variance|repeat\w*|replic\w*)\b', re.I)


@dataclass(frozen=True)
class TestMethod:
    name: str
    method: str
    record: str
    question: str


# Select by experimental design, never by task name, indicator ID, team or topic.
_METHODS = (
    (_SERIES, TestMethod('分档对照', '只改变待考察因素，按档位复跑基线和新方案，检查变化趋势与反转点。',
                       '各档参数、原始读数和出现反转的样例', '如何设置档位并识别趋势发生反转的条件？')),
    (_AGREEMENT, TestMethod('逐例比对', '对齐输入与参考输出，逐例核对差异，保留第一个不一致的位置。',
                          '成对输入输出、核对程序和差异样例', '采用什么参考结果，怎样逐例定位差异？')),
    (COMPARISON, TestMethod('阈值核对', '先查明限值和适用条件，统一单位与统计口径，核对临界值两侧的记录。',
                            '限值出处、测量配置、原始读数和计算过程', '限值依据、测量范围和临界值的判定办法是什么？')),
    (_COMPARISON, TestMethod('基线对照', '在同一批输入和同等预算下复现基线，逐对计算改动前后的差值。',
                           '基线与新方案的成对记录、差值和退化样例', '对照组如何设置，改变了什么，怎样排除其他影响？')),
    (_REPEATED, TestMethod('独立复核', '固定版本与操作步骤，独立复跑或交由他人复核，记录波动和失败情况。',
                         '复现步骤、各轮原始记录与异常样例', '如何区分稳定变化与偶然波动？')),
)
_DEFAULT = TestMethod('操作复核', '先用一个最小样例复现所述操作，记录输入、输出和不成立的情形。',
                      '最小样例、实际操作记录和失败样例', '具体观察什么结果，由谁完成操作，怎样复查？')


@lru_cache(maxsize=512)
def method(label):
    return next((value for pattern, value in _METHODS if pattern.search(label)), _DEFAULT)


def criterion_warning(label):
    vague = _VAGUE.search(label)
    if vague:
        return f'先约定“{vague[0]}”的判断依据，写清容差或统计方法。'
    limit = COMPARISON.search(label)
    if limit and not label[limit.end():].strip():
        return '请补充比较对象或限值及其依据。'
    if not limit and not _DIRECTION.search(label):
        return '还需写明怎样判定通过或失败。'
    return ''


def observable_text(label):
    """A judgement about quality is not the thing being observed."""
    return _VAGUE.sub('', label).strip()


# Parse syntax once, independently of source, subject, or indicator IDs.
# A numeric list prefix is layout. Decimal values, ordinals and subscripts are not.
_BULLET = re.compile(r'^(?:[•●▪-]\s+|第\s*(?:\d+|[一二三四五六七八九十]+)\s*项\s*[:、.]?\s*|'
                     r'\((?:\d+|[一二三四五六七八九十]+)\)\s*|(?:\d+|[一二三四五六七八九十]+)[、)]\s*|\d+\.(?!\d)\s*)')
_AND = re.compile(r'以及|并且|同时|[、且;]|(?<!饱)和|(?<!参)与|\band\b', re.I)
_OR = re.compile(r'或者|或是|或|\bor\b', re.I)
_FRONT = re.compile(r'^(?:已有|公开|同一|全部|本次|要求|确保|完成|实现|验证|检测|观察|记录|测量|实测|评估|达到|'
                    r'逐[条项例位点块次]|核对|复核|给出|列出|能否|是否|可在|至少|对照|比较|比对|提供|具备|'
                    r'(?:measure|verify|test|evaluate|compare|record|the|an?)\s+)+', re.I)
_END = re.compile(r'(?:相对(?:于|基线|原)|相比|较原|[较比]基线|在相同|降低|减少|提升|提高|增加|下降|上升|改善|优于|不变|不反转|'
                  r'\b(?:improves?|decreases?|increases?|reduced?|lower than|higher than)\b).*$', re.I)
# Keep nominal heads (data, outputs, counts, differences). Removing them
# would turn a comparison of outputs into a comparison of their durations.
_TAIL = re.compile(r'(?:逐[位条例项点块次]|保持|须|应|可|不|要|需|完全|一致|相符|等价|相等|吻合|有效|达标|通过|'
                   r'案例|实测|能力|评估|测试|测量|指标|'
                   r'\s+(?:agree|match|are identical|are equivalent))$', re.I)
_NO_SUBJECT = {'结果', '记录', '数据', '读数', '差异', '差值', '方法', '变化', '改进', '正确', '实验', '目标', '重复', '样本', '有效', '样例',
               '工作', '使用', '完成', '提升', '质量', '性能', '通过', '可用', '验证', '研究', '技术'}
_BASELINE = re.compile(r'相对(?:于|基线)|相比|[比较](?:原|基线|对照组)|与.{0,16}(?:基线|对照组).{0,8}(?:对比|比较)|'
                       r'\b(?:versus|compared (?:with|to)|relative to|vs\.?)\b', re.I)
_PAIR = re.compile(r'一致(?!性)|相符|相等|等价|吻合|逐[例位条项点块次](?:比对|核对|比较)|'
                   r'\b(?:identical|equivalent|agreement|match)\b', re.I)
_SETTING = re.compile(r'^(?:在|于)?([^,;。:<>≤≥=且]{1,38}?)(?:条件|环境|工况)?下(?![降限落])\s*,?\s*')
_COMMA = re.compile(r'(?<!\d),|,(?!\d)')
_GROUP = re.compile(r'并且|同时|[且;]')


@dataclass(frozen=True)
class Requirement:
    alternatives: tuple[str, ...]
    units: frozenset[str]
    limits: tuple[Bound, ...] = ()
    conditions: tuple[str, ...] = ()
    branches: tuple['Requirement', ...] = ()


@dataclass(frozen=True)
class Criterion:
    text: str
    requirements: tuple[Requirement, ...]
    relation: str
    granularity: str
    factors: tuple[tuple[str, ...], ...] = ()


def setting_prefix(text):
    """Return the local condition and residual clause without conflating units."""
    norm = unicodedata.normalize('NFKC', text).strip()
    match = _SETTING.match(norm)
    return (match[1].strip(), norm[match.end():]) if match else ('', norm)


def meaningful(term):
    return len(term) >= 2 and term not in _NO_SUBJECT


def _subject(raw):
    value = COMPARISON.split(observable_text(raw), maxsplit=1)[0].strip(' :')
    value = _END.sub('', _FRONT.sub('', value)).strip()
    while value and (trimmed := _TAIL.sub('', value).strip()) != value:
        value = trimmed
    return value


_QUALIFIED = re.compile(r'([A-Z][A-Z0-9.+-]{1,20})\s+([\u3400-\u9fff]{2,16})')
_BARE = re.compile(r'[\u3400-\u9fff]{2,12}')


def _parallel_names(options):
    """Resolve shared heads in short coordinated labels with a named technology.

    "红外或 UV 光源" names two light sources, while "UV 光源或探测器"
    constrains both choices to the named technology. Leave independently
    qualified alternatives and statistics alone.
    """
    if len(options) != 2:
        return options
    left, right = options
    if (last := _QUALIFIED.fullmatch(right)) and _BARE.fullmatch(left):
        if not left.endswith(last[2]) and not re.fullmatch(r'P\d+', last[1]):
            return left + last[2], right
    if (first := _QUALIFIED.fullmatch(left)) and _BARE.fullmatch(right):
        if not re.fullmatch(r'P\d+', first[1]):
            return left, first[1] + ' ' + right
    return options


def _requirement(part, local, shared=()):
    setting, part = setting_prefix(part)
    conditions = (setting,) if setting else local
    # In "对照 A 或 B 的 C", A and B are alternatives for the
    # reference, never alternatives for doing C. Keep the qualifier
    # in the same local statement as C.
    reference = re.fullmatch(r'\s*对照\s*(.{1,45}?)的\s*(.{2,})', part)
    if reference and not COMPARISON.search(reference[1]):
        conditions = (*conditions, '对照' + reference[1].strip())
        part = reference[2]
    alternatives = _OR.split(part)
    options = tuple(dict.fromkeys(v for raw in alternatives if meaningful(v := _subject(raw))))
    limits = tuple(bounds(part)) or shared
    units = frozenset(b.unit for b in limits if b.unit) if limits else frozenset(
        u for _, u in quantities(part, measured_only=True))
    branches = ()
    if len(alternatives) > 1 and any(COMPARISON.search(a) for a in alternatives[:-1]):
        branches = tuple(_requirement(a, conditions) for a in alternatives)
    elif not limits and not units:
        options = _parallel_names(options)
    return Requirement(options, units, limits, conditions, branches)


def setting_options(setting):
    """Expand only explicit alternatives within a reference condition."""
    if setting.startswith('对照') and _OR.search(setting):
        return tuple('对照' + value.strip() for value in _OR.split(setting[2:]) if value.strip())
    return (setting,)


def _measurements(text):
    """Keep experimental settings separate from the units of the dependent variable."""
    conditions = []
    heading, sep, detail = text.partition(':')
    if sep and detail.strip() and not COMPARISON.search(heading) and _subject(detail):
        text = detail.strip()
        # Preserve origin/destination in a direction-specific heading even
        # if the body repeats only the measurement name.
        if re.search(r'.(?:到|→|->|\bto\b).', heading, re.I):
            last = _subject(_COMMA.split(text)[-1])
            repeated = next((heading[i:] for i in range(1, len(heading)-1) if last.endswith(heading[i:])), '')
            conditions.append(heading.removesuffix(repeated).strip())
    setting, text = setting_prefix(text)
    if setting:
        conditions.append(setting)
    # A prefix describing the protocol can contain other amounts. Do not
    # interpret them as additional units of the measurement that follows.
    clauses = [s.strip() for s in _COMMA.split(text) if s.strip()]
    if len(clauses) > 1 and COMPARISON.search(clauses[-1]) and not any(
            COMPARISON.search(s) for s in clauses[:-1]) and _subject(clauses[-1]):
        conditions.extend(s.strip() for c in clauses[:-1] for s in re.split('[、。]', c) if s.strip())
        text = clauses[-1]
    elif len(clauses) > 1 and sum(bool(COMPARISON.search(c)) for c in clauses) > 1:
        # A comma after a complete bound ends that measurement. A comma
        # after a condition still belongs to the measurement that follows.
        text = ''.join(c + (';' if COMPARISON.search(_GROUP.split(c)[-1]) else ',')
                       for c in clauses).rstrip(';,')
    elif len(clauses) > 1 and not COMPARISON.search(text):
        # Independent actions separated by punctuation are separate
        # obligations. Do not demand an impossible literal cross-clause name.
        text = ';'.join(clauses)
    rows = []
    for group in _GROUP.split(text):
        setting, group = setting_prefix(group)
        local = (setting,) if setting else tuple(dict.fromkeys(conditions))
        parts = _AND.split(group)
        # A single trailing constraint applies to a coordinated noun phrase.
        # Do not spread it over independently qualified clauses.
        shared = () if any(COMPARISON.search(p) for p in parts[:-1]) else tuple(bounds(parts[-1]))
        for part in parts:
            row = _requirement(part, local, shared)
            if row.alternatives and row not in rows:
                rows.append(row)
    return tuple(rows)


@lru_cache(maxsize=1024)
def parse(label):
    """Preserve the raw label for identity. Only the matching view is normalised."""
    text = _BULLET.sub('', unicodedata.normalize('NFKC', label.strip())).strip(' 。')
    factor, outcome = '', text
    if varying := _VARY.match(text) or _VARY_EN.match(text):
        factor, outcome = varying.groups()
    elif varying := _VARY_AFTER.match(text):
        outcome, factor = varying.groups()
    factors = tuple(r.alternatives for r in _measurements(factor)) if factor else ()
    pair = _PAIR.search(outcome)
    relation = ('agreement' if pair else 'baseline' if _BASELINE.search(outcome)
                else 'series' if factors or _SERIES.search(text) else '')
    granularity = re.search(r'逐[例位条项点块次]', outcome) if pair else None
    return Criterion(text, _measurements(outcome), relation, granularity[0] if granularity else '', factors)


_SAME = re.compile(r'^(?:采用|使用|保持|沿用)?(?:同样|相同)(?:的)?(.+)$')


def _reference(conditions):
    for i, value in enumerate(conditions):
        if match := _SAME.fullmatch(value):
            fields = _AND.split('、'.join((match[1], *conditions[i+1:])))
            return conditions[:i], tuple(name.strip() for name in fields)
    return conditions, ()


def _resolve(fields, candidates):
    result = []
    for name in fields:
        matches = []
        for text in candidates:
            values = quantities(text)
            if len(values) != 1:
                continue
            head = re.split(r'[-+]?\d', text, 1)[0].rstrip(' :=为')
            # A duration is often stated as "连续<操作> n 秒" and later
            # referenced by "<操作>时长". A count is never a duration.
            duration = next(iter(values))[1] in ('s', 'ms', 'μs', 'ns')
            if head == name or (duration and head.removeprefix('连续') + '时长' == name):
                matches.append(text)
        if len(matches) != 1 or matches[0] in result:
            return ()
        result.append(matches[0])
    return tuple(result)


def inherited(label, previous):
    """Only a named, unique setting in the immediately preceding item can transfer."""
    current, prior = parse(label).requirements, parse(previous).requirements
    if len(current) != 1 or len(prior) != 1:
        return ()
    _, fields = _reference(current[0].conditions)
    return _resolve(fields, prior[0].conditions)


def scoped(label, conditions=()):
    """Attach supplied protocol constraints to every affected observation."""
    target = parse(label)
    if not conditions:
        return target

    def constrain(item):
        local, fields = _reference(item.conditions)
        if fields and not _resolve(fields, conditions):
            local = item.conditions
        return replace(item, conditions=tuple(dict.fromkeys((*local, *conditions))),
                       branches=tuple(map(constrain, item.branches)))
    return replace(target, requirements=tuple(map(constrain, target.requirements)))


def evidence_question(label, specialist=''):
    """An explicit experimental relationship takes precedence over topic hints."""
    target = parse(label)
    visible = label.strip().rstrip('。')
    if marker := _BULLET.match(unicodedata.normalize('NFKC', visible)):
        visible = visible[marker.end():].strip()
    prefix = f'针对「{visible}」，' if visible else ''
    if target.factors and target.requirements:
        variables = '和'.join('或'.join(opts) for opts in target.factors)
        outcomes = '和'.join('或'.join(r.alternatives) for r in target.requirements)
        return f'改变{variables}时，能否提供{outcomes}在各档位的原始读数、基线对照和出现反转的样例？'
    if target.relation == 'agreement':
        how = target.granularity or '逐例'
        return prefix + f'能否提供同一输入下的成对输出、{how}比对程序和首个差异位置的记录？'
    if target.relation == 'baseline':
        return prefix + '能否提供同一输入和预算下基线与新方案的成对原始记录、差值算法和退化样例？'
    if specialist:
        scoped = len(target.requirements) > 1 or any(r.conditions for r in target.requirements)
        return (prefix if scoped else '') + specialist
    approach = method(target.text)
    return prefix + approach.question + '能否提供' + approach.record + '，用于独立复核？'


def describe(code, label, proposal=None):
    """Use validated experiment proposals only for the exact original criterion."""
    approach = method(parse(label).text)
    explicit = proposal and proposal.get('criterion') == label
    procedure = proposal['method'] if explicit else approach.method
    record = proposal['record'] if explicit else approach.record
    rule = proposal['rule'] if explicit else label
    warning = criterion_warning(rule) or (criterion_warning(label) if _VAGUE.search(label) else '')
    return {'id': code, 'label': label, 'type': approach.name, 'method': procedure, 'record': record,
            'rule': rule, 'warning': warning, 'proposed': bool(explicit),
            'ask': (approach.question + '能否提供' + record.rstrip('。？?') + '，用于独立复核？'
                    if explicit else evidence_question(label))}


def describe_all(indicators, proposals=(), protocol=None):
    by_label = {item['criterion']: item for item in proposals}
    decisions = re.split(r'[。；，]|并且|且', (protocol or {}).get('decision', ''))
    result = []
    for i in indicators:
        label = i['label']
        target = describe(i['id'], label, by_label.get(label))
        # An older protocol may give the pass condition outside the label.
        # Only use the clause that names this specific observable.
        if not target['proposed'] and target['warning'] and not _VAGUE.search(label):
            rule = next((s for s in decisions if label in s and not criterion_warning(s)), '')
            if rule:
                target.update(rule=rule, warning='')
        result.append(target)
    return result


def plan_descriptions(row):
    return describe_all([{'id': f'criterion-{index}', 'label': label}
                         for index, label in enumerate(row['criteria'], 1)], row.get('measurements', ()), row.get('protocol'))


def first_issue(targets, protocol=None):
    """Check every criterion. A decision about one cannot clear a vague condition on another."""
    protocol = protocol or {}
    for index, target in enumerate(targets, 1):
        if target['warning']:
            return f'第 {index} 项「{target["label"]}」{target["warning"]}'
    return criterion_warning(protocol['decision']) if _VAGUE.search(protocol.get('decision', '')) else ''
