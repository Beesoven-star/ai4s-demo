"""Extract source-local numeric passages for human review.

The quote and each amount are contiguous spans of one sentence. No figures are
borrowed from titles, other sentences, task goals or generated suggestions.
These candidates never enter team qualification or acceptance decisions.
"""
from decimal import Decimal, localcontext
import re

from src import technical_benchmark as benchmark
from src import judgment_support as support


# Share the exact, case-sensitive scales used by the workbench's comparison tool.
_UNITS = {
    **benchmark.UNITS,
    's': ('time', Decimal('1e9')), '秒': ('time', Decimal('1e9')),
    '毫秒': ('time', Decimal('1e6')), '微秒': ('time', Decimal('1e3')), '纳秒': ('time', Decimal(1)),
}
for _unit, _scale in [('kW', '1e3'), ('W', '1'), ('mW', '1e-3'), ('μW', '1e-6'),
                      ('µW', '1e-6'), ('uW', '1e-6'), ('nW', '1e-9'), ('pW', '1e-12')]:
    _UNITS[_unit] = ('power', Decimal(_scale))
# A composite such as GB/s/mm² must not be shortened to GB/s.
_EXTRA = (
    r'(?:[kKMGTP]?i?[bB](?:/s)?|[kMGT]?(?:ops|OPS|FLOPS)(?:/W)?)/mm(?:2|²|\^2)|'
    r'(?:[kMGT]?(?:ops|OPS|FLOPS)|[kMGT]?MACs?|tokens?|frames?)/(?:W|J|s)|'
    r'(?:[afpnμµu]?J|(?:atto|femto|pico|nano|micro)joules?)(?:/(?:conversion-step|op|MAC)|'
    r' +per +(?:bit|(?:synaptic +)?operation|pulse|access|token|inference))|'
    r'dBc/Hz|dB[mci]?|[μµunm]m(?:2|²|\^2)|'
    r'[kMGT]?(?:ops|OPS|FLOPS|Hz)|[kKMGT]?i?[Bb]|[fnpμuµmkM]?[JV]|'
    r'fps|ppm|cycles?|个周期|次写|倍|个百分点|‰|°C|[μµunm]m'
)
_UNIT = '|'.join(map(re.escape, sorted(_UNITS, key=lambda s: (-len(s), s))))
_UNIT = rf'(?:{_EXTRA}|{_UNIT}|\\?%|\\times|×|[xX]|times)'
_SPACE = r'(?:[\s$~]|\\[,!; ]){0,12}'
_NUMBER = r'[+\-−]?(?:\d{1,3}(?:[,\u00a0\u2009\u202f ]\d{3})+|\d{1,18})(?:\.\d{1,14})?(?:[eE][+\-]?\d{1,2})?'
_START = r'(?<![a-zA-Z0-9./_+\-−])'
_END = r'(?![a-zA-Z0-9²³^/·]|[\s$]{0,3}[/·])'
_JOIN = r'(?:[-‐](?=[a-zA-Z]))?'
_AMOUNT = re.compile(rf'{_START}(?P<num>{_NUMBER}){_SPACE}{_JOIN}(?P<unit>{_UNIT}){_END}')
_SEPARATOR = re.compile(r'(?<=[。！？])|(?<=[.!?])\s+(?=[A-Z0-9\u3400-\u9fff])|'
                        r'(?<=[a-z]\.)(?=(?:We|The|Our|This|In|These|Results)\s)|[\r\n]+')
_SEP = r'[\s$]*(?:--?|–|—|~|∼|～|±|至|到|to|\\sim|\\pm)[\s$]*'
_RANGE = re.compile(rf'{_START}{_NUMBER}{_SPACE}(?P<first>{_UNIT})?{_SEP}{_NUMBER}{_SPACE}{_JOIN}(?P<unit>{_UNIT}){_END}')
_RANGE_TAIL = re.compile(_SEP + r'\d')
# A unit followed by another numeric quantity can delimit two results. Do
# not split a composite unit (GB/s/mm²), fraction, or a bare list of digits.
_LIST_SLASH = re.compile(rf'(\d{_SPACE}(?:\\?%|×|\\times|[xX]|dB[mci]?){_SPACE})/(?={_SPACE}{_NUMBER})')
_UNCERTAINTY = re.compile(r'(?:±|\\pm)\s*[$~]?\s*$')
_NON_RESULT = re.compile(
    r'未达|预期|目标(?:值|门槛|设为|达到)|要求|上限设|下限设|门槛|阈值设|预计|有待|预设|拟达|假设|'
    r'\b(?:may|should|expected|target(?:s|ed)?|required|potential(?:ly)?|estimate[sd]?|'
    r'goals? of|goals? (?:is|are)|planned|aiming|intended to|would|'
    r'projection|hypothetical|theoretical|assum(?:e|ed|ing))\b|理论值|[?？]', re.I)
_REPORT = re.compile(
    r'测得|实测|达到|减少|增加|增长|缩短|提升|提高|改善|降至|降[低了]|节省|测试表明|实验结果|结果显示|报告|'
    r'\b(?:achiev\w*|attain\w*|gains?|save[ds]?|saving|yield\w*|improv\w*|decreas\w*|increas\w*|'
    r'outperform\w*|reduc\w*|boost\w*|accelerat(?:es?|ed|ing)|cut(?:s|ting)?|sustain\w*|'
    r'(?:experiments?|evaluations?|results?) (?:show|indicate|reveal|demonstrate)|'
    r'(?:report|obtain|observe|measure)(?:ed|d|s)?|removes?|speedups?|channel was)\b', re.I)
_READING = re.compile(
    r'(?:带宽|吞吐[率量]?|利用率|时延|延迟|覆盖率|能效|功耗|精度|误差|温度|电压|压力|成功率|通过率|速率)'
    r'(?:为|是|约为|达到|[=：:])|'
    r'\b(?:latenc(?:y|ies)|bandwidth|throughput|time|efficiency|power|coverage|accuracy|'
    r'rate|error|speedup|output parity|utili[sz]ation) (?:is|of|was|were|are|reached)\b', re.I)
_RELATIVE = re.compile(
    r'改善|增长|增加|下降|节省|缩短|提升|提高|减少|降低|相对|'
    r'\b(?:improv\w*|increas\w*|reduc\w*|decreas\w*|gain\w*|less|more|faster|lower|higher|'
    r'save[ds]?|saving|outperform\w*|cut(?:s|ting)?)\b', re.I)
_PROCESS = re.compile(r'\b(?:CMOS|FinFET|process|technology|nodes?|fabricat\w*|implemented|foundry|chip)\b|工艺|制程', re.I)
_SUBSET = re.compile(
    r'\bof\s+(?P<total>\d{1,8})\s+[a-z][\w -]{1,55},\s*(?P<part>\d{1,8})\s+'
    r'(?:are|were|passed|failed|showed|met|exhibited)\b[^,.;]{0,44}(?=[,.;]|$)|'
    r'\b(?P<portion>\d{1,8})\s+(?:out\s+)?of\s+(?P<size>\d{1,8})\s+'
    r'(?:test\s+)?(?:families|samples|trials|tests|cases|runs|benchmarks)\b', re.I)
_CONTEXT = re.compile(
    r'(?:配置|容量|时钟|主频|频率|输入|块大小|带宽上限|缓冲区|队列深度|持续|采样间隔|设置为|'
    r'\b(?:set to|configured (?:for|as|at)|using|for|buffer of|clocked at|run for|during))'
    r'(?:为|为约|是|约为|共|[:：=])?\s*$', re.I)
_INTERVAL = re.compile(
    r'^[\s$-]*(?:polling|sampling|timeout|test duration|time budget|clock period|window size|edge time)\b|'
    r'^\s*(?:的)?(?:轮询|采样间隔|超时限制|时钟周期|时间预算)', re.I)
# Preserve the actual nouns rather than assigning a quantity to its nearest
# noun. Coordinated lists can appear in either order, or share a baseline.
_METRIC = re.compile(
    r'\b(?:(?:mean|average|peak|median|total|tail|maximum|minimum|effective|p\d{2})[ -])?'
    r'(?:power[ -]delay product|energy[ -]delay product|energy efficiency|(?:BW|bandwidth) density|'
    r'(?:memory|power) density|(?:bandwidth|memory|GPU|CPU) utili[sz]ation|'
    r'(?:memory|area|CPU|performance|runtime) overhead|(?:energy|power|memory) consumption|'
    r'(?:data|request|error|hit|pass|success) rates?|(?:code|functional|test) coverage|'
    r'(?:classification|prediction) accuracy|(?:execution|response|inference|training) time|'
    r'latenc(?:y|ies)|energy|power|throughput|bandwidth|speedups?|delay|accuracy|area|'
    r'compression ratio|performance loss|runtime|scores?|overhead|pass@\d+|TTFT|TTLT|TPOT|CPI|IPC)\b|'
    r'(?:平均|有效|峰值|最大|最小|总|尾|P\d{2})?(?:带宽利用率|带宽密度|带宽|吞吐[率量]?|'
    r'能效|能耗|功耗|准确率|精度|误差|覆盖率|时延|延迟|请求率|加速比|仿真周期|执行时间|写事务数)', re.I)
_MODE = (('仿真', r'仿真|模拟结果|\bsimulat(?:e[ds]?|ions?|or|ed)\b'),
         ('实测表述', r'实测|板上测试|芯片测试|\b(?:measured|measurements?|on[- ]chip tests?|silicon results?)\b'),
         ('估算表述', r'估计|估算|预测|\b(?:estimat\w*|predict\w*|projected)\b'))
_BASELINE = re.compile(
    r'\b(?:against|compared (?:with|to)|relative to|versus|vs\.?)\s+'
    r'[^,;，。；]{2,135}?(?=(?:[.;,，。；](?:\s|$)|$))|'
    r'\bover\s+(?:(?:[a-z][\w./\-]*)\s+){0,7}(?:baselines?|GPU|CPU|prior work|existing methods)\b|'
    r'\bthe score of [^\n,;]{1,90}?(?= (?:when|while|on|under)\b|[.;,](?:\s|$)|$)|'
    r'(?:相较于?|相比于?|相对(?:于)?|与)[^,，。；;\n]{1,50}?(?:基线|对照组|相比|比较)', re.I)
_LIMIT = re.compile(r'(?:up[ -]to(?: an?)?|at most|at least|less than|more than|over|under|below|above|约为?|最高|高达|至少|约达|[<>≤≥~∼≈]|'
                    r'approximately|about|roughly)\s*[$~]?\s*$', re.I)
_COUNTS = re.compile(
    r'(?<![\da-zA-Z._])(?:\d{1,3}(?:,\d{3})+|\d{1,10})\s+'
    r'(?:of\s+\d{1,8}\s+)?(?:matched\s+|paired\s+|generated\s+|interface-only\s+|full-chip\s+|'
    r'formally\s+|test\s+|independent\s+){0,5}(?:pairs|runs|families|samples|properties|trials|cases|tests|benchmarks)\b|'
    r'(?<![\d.])\d{1,8}\s*(?:对(?:测试|样本|用例)|次(?:运行|独立复测|测试)|个(?:测试样例|样本|用例))', re.I)


def convert(number, unit, target):
    """A unit conversion is never a judgment about workloads or thresholds."""
    if unit == target or unit not in _UNITS or target not in _UNITS:
        return ''
    family, src = _UNITS[unit]
    other, dst = _UNITS[target]
    if family != other:
        return ''
    with localcontext() as ctx:
        ctx.prec = 56
        result = Decimal(number.replace(',', '').replace('−', '-')) * src / dst
        return format(result.normalize(), 'f') + ' ' + target


def _unit(raw):
    if raw in ('×', 'x', 'X', r'\times', '倍', 'times'):
        return '×'
    return re.sub(r' +per +bit$', '/bit', raw.replace(r'\%', '%'))


def _amounts(sentence, target):
    """Never pick an end point of a range or the numerator of a composite."""
    # Preserve string offsets for the exact span check below.
    split = _LIST_SLASH.sub(r'\1 ', sentence) if '/' in sentence else sentence
    ranges = list(_RANGE.finditer(split))
    matches = [m for m in _AMOUNT.finditer(split)
               if not any(r.start() <= m.start() < r.end() for r in ranges)]
    previous = 0
    for m in sorted([*matches, *ranges], key=lambda x: x.start()):
        unit = _unit(m['unit'])
        before, after = sentence[:m.start()], sentence[m.end():]
        lead = sentence[previous:m.start()]
        previous = m.end()
        if sentence[m.start():m.end()] != m[0]:
            continue
        frequency = bool(re.fullmatch('[kMGT]?Hz', unit))
        bandwidth = re.search(r'(?:bandwidth|frequency range|带宽|频率范围)(?: of| from|为|达到)?\s*$', lead, re.I)
        context = (_CONTEXT.search(lead) or re.fullmatch('[kKMGT]?i?[Bb]', unit)
                   or (unit in ('nm', 'um', 'μm', 'µm') and _PROCESS.search(sentence))
                   or (unit.endswith('V') and (re.search(r'\bat\s*$', lead) or
                       re.match(r'[\s-]*(?:rated|(?:[\w-]+\s+){0,3}(?:supply|rail))\b', after, re.I)))
                   or (',' in after and not _REPORT.search(before)
                       and re.search(r'^\s*Under (?:the )?[^,;]{0,140}$', before, re.I))
                   or (unit == 'dB' and re.match(r'[\s-]*(?:bandwidth|compression point|back[- ]off|带宽|压缩点)', after, re.I))
                   or (unit == '°C' and re.search(r'\bat\s*$', lead, re.I))
                   or (_UNITS.get(unit, ('',))[0] == 'time' and _INTERVAL.match(after)))
        if unit == 'dB' and re.search(r'_\{[^}]*$', lead):
            continue
        if m.re is _RANGE:
            first = _unit(m['first'] or unit)
            if first != unit:
                if first not in _UNITS or unit not in _UNITS or _UNITS[first][0] != _UNITS[unit][0]:
                    continue
                unit = first + ' / ' + unit
            kind = 'context' if context or (frequency and not bandwidth) else 'range'
            yield {'text': m[0], 'unit': unit, 'kind': kind}
            continue
        if _RANGE_TAIL.match(after):
            continue
        raw, number = m[0], m['num']
        if unit == '×' and (re.match(r'[\s{$]*[\d^]', after) or
                (m['unit'] == 'times' and not re.search(r'(?:faster|higher|lower|speedup|the score|better|more|less)', after, re.I))):
            continue
        if len(before) > 1 and before[-1] == ',' and before[-2].isdigit():
            continue
        if margin := _UNCERTAINTY.search(lead):
            yield {'text': sentence[m.start()-len(margin[0]):m.end()], 'unit': unit, 'kind': 'range'}
            continue
        if context or (frequency and not bandwidth):
            kind = 'context'
        elif unit == '×':
            kind = 'ratio'
        elif unit in ('%', '‰', '个百分点') and _RELATIVE.search(lead[-48:]):
            kind = 'change'
        elif unit in ('%', '‰', '个百分点'):
            kind = 'percent'
        else:
            kind = 'amount'
        value = {'text': raw, 'unit': unit, 'kind': kind}
        if limit := _LIMIT.search(lead):
            value['qualifier'] = limit[0].strip(' $')
        if target and kind == 'amount' and not re.search(r'\s', number) and (converted := convert(number, unit, target)):
            value['converted'] = converted
        yield value


def _subsets(sentence):
    for m in _SUBSET.finditer(sentence):
        a, b = int(m['part'] or m['portion']), int(m['total'] or m['size'])
        if 0 <= a <= b and b > 0:
            yield {'text': m[0], 'kind': 'subset', 'unit': ''}


def extract(text, target_unit=''):
    """Explore result-like passages only. Counts are context, never experimental outcomes."""
    records = []
    for sentence in _SEPARATOR.split(text or ''):
        sentence = sentence.strip()
        if not 6 <= len(sentence) <= 950:
            continue
        if support._NONRESULT.search(sentence) or _NON_RESULT.search(sentence):
            continue
        subsets = list(_subsets(sentence))
        if not (subsets or _REPORT.search(sentence) or _READING.search(sentence) or support._OBSERVED.search(sentence)):
            continue
        values = [*_amounts(sentence, target_unit), *subsets]
        if not any(v['kind'] != 'context' for v in values):
            continue
        row = {'quote': sentence, 'values': values[:14],
               'metrics': list(dict.fromkeys(m[0] for m in _METRIC.finditer(sentence)))[:8],
               'samples': list(dict.fromkeys(m[0] for m in _COUNTS.finditer(sentence)))[:5],
               'modes': [name for name, pattern in _MODE if re.search(pattern, sentence, re.I)],
               'baselines': list(dict.fromkeys(m[0].strip() for m in _BASELINE.finditer(sentence)))[:3]}
        if len(values) > 14:
            row['more'] = len(values) - 14
        records.append(row)
    return records
