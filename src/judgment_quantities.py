"""Quantity attribution shared by proposed work, team evidence and visit advice.

This checks what was quoted, not whether a proposed target was reached. A value
and its unit are inseparable. We never silently convert units or round values.
"""
import operator
import re
from decimal import Decimal
from typing import NamedTuple
from unicodedata import normalize


# Case matters for units. Do not consume the trailing word in "2025 results".
_UNIT = (r'(?:%|‰|×|倍|个周期|次写|纳秒|微秒|毫秒|秒|毫瓦|瓦|毫焦|焦耳|度|'
         # Keep composite units intact, including units not in the local catalogue.
         r'(?:(?:°[CF]|[A-Za-zμΩ]+)[23]?)(?:[·*/](?:°[CF]|[A-Za-zμΩ]+)[23]?)+(?![a-zA-Z0-9/])|'
         r'°[CF]|(?:[fpnμumckKMGTPE]?i?(?:s|B|b|bit|Hz|W|J|V|A|Ω|F|m|g|Pa|K|ops|OPS|FLOPS)|'
         r'fps|ppm|cycles?|tokens?)[23]?(?![a-zA-Z0-9/])|'
         r'[A-Za-zμΩ]{1,5}[23]?(?=$|[，。；！,;.)\]\u3400-\u9fff]))')
_NUMBER = r'([+\-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+\-]?\d+)?)'
_AMOUNT = _NUMBER + r'(?:\s*(' + _UNIT + r'))?'
_VALUE = re.compile(r'(?<![A-Za-z0-9_.])' + _AMOUNT)
_READING = re.compile(r'\s*(?:(?:[:=约是为]|约为|测得|实测(?:值)?(?:为)?|达到|降至|升至|'
                      r'(?i:\b(?:was|is|at|of|reached|shows?|measured|equal to)\b))\s*){0,2}'
                      + _NUMBER + r'\s*(' + _UNIT + r')')
_SCALAR_CUE = r'(?::|(?<![<>=!])=|(?<![认因作])为|等于|\b(?:was|is|equal to)\b)\s*'
_SCALAR = re.compile(r'\s*' + _SCALAR_CUE + _NUMBER + r'(?![\d.]|\s*' + _UNIT + ')', re.I)
_SCALAR_PREFIX = re.compile(_SCALAR_CUE + '$', re.I)
_OPERATORS = {'≤': '<=', '≥': '>=', '不低于': '>=', '不少于': '>=', '至少': '>=', '不高于': '<=',
              '不超过': '<=', '至多': '<=', '小于': '<', '低于': '<', '大于': '>', '高于': '>', '等于': '=',
              'below': '<', 'above': '>'}
COMPARATORS = {'>': operator.gt, '<': operator.lt, '>=': operator.ge, '<=': operator.le, '=': operator.eq}
_COMPARATOR = r'(?<![<>!=])(' + '|'.join(_OPERATORS) + r'|<=|>=|[<>=]|(?<![认因作])为(?=\s*[+-]?(?:\d|\.\d|零)))'
# A symbolic limit (available capacity, instrument range, agreed budget)
# requires a test plan too, but cannot be evaluated as a numeric bound.
COMPARISON = re.compile(_COMPARATOR, re.I)
_BOUND = re.compile('(?i:' + _COMPARATOR + ')' + r'\s*' + _AMOUNT)
_UNITS = {'微秒': 'μs', '纳秒': 'ns', '毫秒': 'ms', '秒': 's', '瓦': 'W', '毫瓦': 'mW',
          '毫焦': 'mJ', '焦耳': 'J', '个周期': 'cycle', 'cycles': 'cycle', '倍': '×', 'us': 'μs'}


class Bound(NamedTuple):
    operator: str
    value: Decimal
    unit: str


def grouped_numbers(text):
    """Normalise grouped thousands, never a comma between two ordinary values."""
    return re.sub(r'(?<![\d.,])\d{1,3}(?:,\d{3})+(?!\d|,\d)', lambda m: m[0].replace(',', ''), text)


def _normalize(text):
    norm = normalize('NFKC', text).replace(r'\%', '%').replace('−', '-')
    return re.sub(r'(?<=为)零(?=$|[，。；,;\s])', '0', grouped_numbers(norm))


def canonical_unit(unit):
    unit = _normalize(unit)
    return _UNITS.get(unit, unit)


def canonical_operator(symbol):
    if symbol == '为':
        return '='
    return _OPERATORS.get(symbol.casefold(), symbol) if isinstance(symbol, str) else symbol


def bounds(text):
    """Keep each comparison attached to its number, independently of other numerals."""
    return [Bound(canonical_operator(op), Decimal(v), canonical_unit(unit))
            for op, v, unit in _BOUND.findall(_normalize(text))]


def outside_limit(subject, readings, limits):
    """An explicit mismatch is worth flagging. A quoted value never certifies a task."""
    if len(limits) != 1 or len(readings) != 1:
        return ''
    limit, = limits
    value, unit = next(iter(readings))
    if unit != limit.unit or COMPARATORS[limit.operator](Decimal(value), limit.value):
        return ''
    symbol = {'>=': '≥', '<=': '≤'}.get(limit.operator, limit.operator)
    suffix = ' ' + unit if unit else ''
    return f'原文记录的{subject}为 {value}{suffix}，不满足本项数值要求（{symbol} {limit.value}{suffix}）。请按任务条件复测。'


def quantities(text, *, measured_only=False):
    values = set()
    for match in _VALUE.finditer(_normalize(text)):
        value, unit = match[1], match[2] or ''
        if unit or not measured_only:
            values.add((value, _UNITS.get(unit, unit)))
    return values


def mentions(text, *, scalars=False):
    """Yield each individual reading and its own prefix, never a bag of values.

    Callers provide one clause at a time. A prefix stops at the preceding
    reading even in a list without punctuation. Preserve duplicate amounts.
    """
    text = _normalize(text)
    start = 0
    for match in _VALUE.finditer(text):
        prefix = text[start:match.start()].strip()
        if match[2] or scalars and _SCALAR_PREFIX.search(prefix):
            yield prefix, (match[1], canonical_unit(match[2] or ''))
            start = match.end()


def reading_after(subject_tail, *, scalars=False):
    """Return the reading attached to this subject, not a later object's value."""
    tail = _normalize(subject_tail)
    match = _READING.match(tail)
    if match:
        return match[1], canonical_unit(match[2])
    if scalars and (match := _SCALAR.match(tail)):
        return match[1], ''
    return None


def grounded(text, fragments, *, measured_only=False):
    """Read each source passage separately. Do not join a value with the next passage's unit."""
    claims = quantities(text, measured_only=measured_only)
    return not claims or claims <= {q for part in fragments for q in quantities(part, measured_only=measured_only)}
