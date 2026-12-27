"""Local discovery of passages to inspect. Text similarity never awards a role."""
from dataclasses import dataclass
from functools import lru_cache
import re

from src import indicator_retrieval, judgment_criteria as criteria, judgment_support as support
from src import judgment_task_analysis as analysis, judgment_team_terms as terms, team_retrieval
from src.judgment_quantities import reading_after


# Broad families are useful for *finding* a passage. A family hit never equates
# a rate to a latency, a component to a system or an average to a percentile.
_FAMILIES = (
    ('agreement', r'一致(?!性)|相符|相等|等价|比对|agreement|equivalence',
     r'逐[例条字位项块].{0,8}(?:一致|比对|相符)|(?:output|result) parity|bit[- ]exact|bitwise identical|mismatch'),
    ('protocol', r'协议|protocol', r'协议|protocol'),
    ('routing', r'路由|routing', r'路由|routing'),
    ('topology', r'拓扑|链路预算|布局|topology|layout|placement|link budget',
     r'拓扑|布局|链路预算|topolog\w*|layout|placement|link budget'),
    ('recovery', r'重传|重试|retransmi|repeat request', r'重传|重试|retransmi|repeat request|\bARQ\b'),
    ('traffic', r'流量|负载扫描|拥塞|饱和|traffic|saturation',
     r'流量|负载扫描|拥塞|饱和|traffic|saturat\w+|congestion|offered load'),
    ('bottleneck', r'瓶颈|bottleneck', r'瓶颈|bottleneck'),
    ('count', r'计数|次数|事务数|周期|counter|cycles?|transaction count',
     r'计数|次数|事务|周期|counter|cycles|transactions'),
    ('experiment', r'测试台|回归|testbench|regression', r'测试台|回归|test ?bench|regression'),
    ('proof', r'形式(?:化)?证明|formal proof', r'形式(?:化)?(?:证明|验证)|theorem prov|formal(?:ly)? (?:proof|verif)'),
    *indicator_retrieval.METRICS,
)


@dataclass(frozen=True)
class Query:
    exact: tuple
    families: tuple
    markers: tuple
    series: bool
    direction: str
    percentile: str
    concepts: tuple


def _concept(group):
    # Acronyms in source abstracts often include a series number or a family
    # wildcard. These matches are for discovery only, never protocol equality.
    family = [re.escape(terms.normalize(name)) for name in group if name.isascii() and name.isalpha()
              and 2 <= len(name) <= 6]
    pattern = terms._pattern(group).pattern
    if family:
        pattern += r'|(?<![a-z0-9])(?:' + '|'.join(family) + r')(?:x|\d{1,2}[a-z]?)(?![a-z0-9])'
    return re.compile(pattern)


@lru_cache(maxsize=512)
def query(label):
    target = criteria.parse(label)
    # Empty or vague fragments cannot bring a document into consideration.
    exact = tuple(support._pattern(name) for r in target.requirements for name in r.alternatives
                  if len(name) >= 3 and name not in terms.NOISE)
    families = tuple(re.compile(pattern, re.I) for _, scope, pattern in _FAMILIES if re.search(scope, label, re.I))
    markers = tuple(re.compile(r'(?<![a-z0-9])' + re.escape(s) + r'(?![a-z0-9])', re.I)
                    for s in re.findall(r'(?<![a-zA-Z0-9])[A-Z]{2,}[0-9]*(?![a-zA-Z0-9])', label))
    percentile = re.search(r'(?<![a-z0-9])p(\d{1,2})(?!\d|\.\d)', label, re.I)
    groups = (*terms.OBJECTS, *terms.METHODS)
    # Find the object and operation *inside one branch*. Combining two
    # alternatives would invent a new request and retrieve irrelevant papers.
    concepts = [] if target.relation else [terms.concepts(name, groups)
                for req in target.requirements if not req.limits and not req.conditions
                for name in req.alternatives]
    return Query(exact, families, markers, bool(target.factors or target.relation == 'series'),
                 indicator_retrieval.direction(label), percentile[1] if percentile else '',
                 tuple(tuple(_concept(g) for g in groups if g[0] in branch)
                       for branch in concepts if len(branch) >= 2))


def anchors(request):
    headline = request['title'] or request['goal']
    platforms = terms.concepts(headline, terms.PLATFORM_TERMS)
    # Generic measures like "power" cannot anchor an experiment by themselves.
    focus = platforms or terms.concepts(headline, terms.DETAILS)[:2]
    return tuple(_concept(group) for group in (*terms.PLATFORM_TERMS, *terms.DETAILS)
                 if group[0] in focus)


def has_context(patterns, text):
    if not patterns:
        return True
    value = terms.normalize(text)
    return all(p.search(value) for p in patterns)


def paired(query, text):
    return any(has_context(branch, text) for branch in query.concepts)


_EVALUATION = re.compile(r'实测|测得|(?:实验|评估|验证|测试)(?:结果)?(?:显示|表明)|'
                         r'\b(?:evaluation[s]?|results?|experiments?) (?:show|indicate|demonstrate|reveal)|'
                         r'\b(?:measured|achiev(?:ed|ing)|evaluated|improv(?:es|ed)|accelerates)\b', re.I)
_OUTCOME = re.compile(r'\d\s*(?:%|×|倍|x\b|\\times|[KMGTP]?OPS|[munμ]?s\b|[kmgt]?b/s\b|[mun]?w\b)', re.I)


def reported(text):
    """Evidence of a reported outcome, not of satisfying any specific indicator."""
    return bool(_EVALUATION.search(text) and _OUTCOME.search(text)
                and not support._NONRESULT.search(text) and not team_retrieval._CREDIT.search(text))


def rank(part, target, *, origin=False):
    """Prefer a literal subject or a scoped, experimental observation. No titles."""
    if support._NONRESULT.search(part) or team_retrieval._CREDIT.search(part):
        return 0
    if target.direction and indicator_retrieval.direction(part) != target.direction:
        return 0
    if target.series and not any(p.search(part) for p in target.exact):
        return 0
    matches = [m for p in target.exact if (m := p.search(part))]
    exact = len(matches)
    similar = sum(bool(p.search(part)) for p in target.families)
    combination = paired(target, part)
    if not exact and not similar and not combination:
        return 0
    anchors = sum(bool(p.search(part)) for p in target.markers)
    observation = bool(analysis.RESULT_TEXT.search(part) or support._OBSERVED.search(part)
                       or any(reading_after(part[m.end():]) for m in matches))
    action = bool(team_retrieval._ACTION.search(part))
    if not (observation or (origin or exact) and action or combination):
        return 0
    # Shared words outside their named object are a common source of noise.
    if target.markers and not (anchors or exact or origin or combination):
        return 0
    if target.percentile and not re.search(
            rf'(?<![a-z0-9])(?:p{target.percentile}(?!\d|\.\d)|{target.percentile}(?:th|%)?[ -]?(?:percentile|分位))',
            part, re.I) and not (origin and (exact or similar > 1)):
        return 0
    return 6 * exact + 2 * similar + 2 * anchors + 4 * observation + 3 * combination + int(action) + int(bool(re.search(r'\d', part)))
