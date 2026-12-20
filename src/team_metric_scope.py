"""Conservative checks on full-system and scaling claims in a direct result.

They are negative guards only. A match does not verify the metric or authorize
a team. Open-ended criteria still go through the ordinary evidence review.
"""
import re

from src import judgment_team_terms as terms


# A total measured for a sub-operation cannot stand for the whole workload.
_MEASURES = (
    ('周期', r'cycles?|cycle count|周期(?:数)?'),
    ('时延|延迟', r'latency|delay|时延|延迟'),
    ('时间|耗时', r'runtime|time|耗时|时间'),
    ('能耗|能量', r'energy|能量|能耗'),
    ('功耗', r'power|功耗'),
    ('吞吐量|吞吐率', r'throughput|吞吐[量率]'),
    ('带宽', r'bandwidth|带宽'),
)
_SCOPE = r'(?:端到端|全程|全系统|整体|整机|总体|总)'
_FULL = r'(?:' + _SCOPE + r'|end.to.end|overall|total|full.system|whole.system)'
_TREND = re.compile(r'(?:增加|变化|增大|增长|扩展|升高|降低|下降)时|不反转|随.+(?:变化|增加|增大|降低|上升)|'
                    r'\b(?:as .{1,55} (?:increase|decrease|grow)s?|scalability|parameter sweep)\b', re.I)
_SWEEP = re.compile(r'(?:不同|多种|改变|调整|随|扫描|逐步|逐级).{0,25}(?:大小|负载|长度|数目|数量|规模|参数|变化|增长)|'
                    r'(?:(?:规模|数量|长度|大小|参数|负载).{0,12}(?:变化|改变|扫描|增加|增大|减少|增长))|'
                    r'\b(?:sweeps?|swept|scalability|scaling study|sensitivity analysis|'
                    r'(?:varying|varied|different|multiple|increasing|decreasing|across|as) .{0,38}'
                    r'(?:lengths?|sizes?|counts?|parameters?|workloads?|scales?|increases?|grows?))\b', re.I)


def _scope_gap(label, text):
    for metric, names in _MEASURES:
        match = re.search(r'(' + _SCOPE + r')([\u4e00-\u9fff]{0,7}?)(?:' + metric + ')', label)
        if not match:
            continue
        # Preserve the operation if specified (e.g. "inference", "simulation").
        # English aliases come from the same bilingual vocabulary as retrieval.
        middle = match[2]
        required = terms.concepts(middle, terms.METHODS)
        if required:
            variants = [re.escape(v) for g in terms.METHODS if g[0] in required for v in g]
            middle_pattern = '(?:' + '|'.join(variants) + ')'
        else:
            middle_pattern = r'(?:有效|实测|effective|measured|execution)?'
        pattern = _FULL + r'[\s-]*' + middle_pattern + r'[\s-]*(?:' + names + ')'
        if not re.search(pattern, text, re.I):
            return '公开材料未明确给出“' + match[0] + '”的同口径数据，仍需按完整实验流程补测。'
    return ''


def gap(label, row):
    """Only original statements can substantiate a claim. Exclude generated
    recommendations, the task goal, unverified profiles and attribution notes.
    """
    text = ' '.join(fact['text'] for fact in row['facts'])
    if _TREND.search(label) and not _SWEEP.search(text):
        return '公开材料未明确给出改变条件后的对照结果，仍需分档复测。'
    return _scope_gap(label, text)
