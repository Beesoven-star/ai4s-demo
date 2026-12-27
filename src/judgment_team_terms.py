"""Public search phrases and reproducible evidence ranking for free-form tasks."""
from collections import Counter
from functools import lru_cache
import math
import re
import unicodedata

from src.judgment_task_analysis import PLATFORM_TERMS, TECHNICAL_TERMS, _terms


# Only public technical expressions go to a search index. Local scoring also uses
# arbitrary words / Chinese character pairs, including ones not in this glossary.
OBJECTS = (
    ('RTL', '寄存器传输级', 'register transfer level', 'verilator', 'systemverilog'),
    *PLATFORM_TERMS,
    ('SoC', 'system on chip', '片上系统', '片上芯片', '全芯片'),
    ('DRAM', '动态随机存储器'), ('SRAM', '静态随机存储器'), ('PIM', '存内计算', '存算一体'),
    ('NoC', '片上网络'), ('UVM',), ('SerDes', '串行器'), ('ASIC',), ('EDA', '电子设计自动化'),
    ('LLM', '大模型', '语言模型', 'large language model'), ('KV cache', 'kv缓存', '键值缓存'),
    ('3D integration', '三维集成', '3d ic', '3d-ic'), ('silicon photonics', '硅光'),
    ('advanced packaging', '先进封装'), ('lithography', '光刻'), ('wafer', '晶圆'),
    ('processor', 'cpu', '处理器'), ('memory', '内存', '存储器'), ('chip', '芯片'),
)
METHODS = (
    ('simulation', '仿真', 'simulator', 'simulators', 'simulations', 'co-simulation', 'verilator'),
    ('verification', '验证', 'verify'), ('inference', '推理'), ('scheduling', '调度'),
    ('routing', '路由', '布线'), ('quantization', '量化'), ('placement', '布局'),
    ('interconnect', '互连'), ('thermal management', '散热', '热管理', '冷却', '温升'),
    ('defect detection', '缺陷检测'), ('fabrication', '制造工艺'), ('debugging', '调试'),
    ('formal verification', '形式验证', '形式化验证'), ('training', '模型训练', '训练'),
)
DETAILS = (
    ('logging', '日志', 'printf', '打印', 'log messages', 'log output'),
    ('MMIO', 'memory mapped io', '内存映射输入输出'),
    ('host', '主机侧', 'host side', 'host cpu'), ('cycle accurate', '周期精确', '周期准确', '周期级'),
    ('full chip', '全芯片'), ('testbench', '测试台', '测试平台', 'test bench'),
    ('stimulus', '激励', 'stimuli'), ('tracing', 'trace', 'traces', '追踪', '跟踪'),
    ('instrumentation', '插桩'), ('bus', '总线'), ('tokenization', '令牌', 'tokenized'),
    ('acceleration', '加速', 'accelerating', 'accelerated', '降低耗时', 'speedup'),
    ('cycle', '周期', 'cycles'), ('synchronization', '同步'), ('compression', '压缩'),
    ('data movement', '数据搬运'), ('workload', '负载'), ('long context', '长上下文'),
    ('cache', '缓存'), ('fault injection', '故障注入'), ('power', '功率', '功耗'),
    ('temperature', '温度'), ('heat dissipation', '热耗散'), ('signal integrity', '信号完整性'),
    ('yield', '良率'), ('metrology', '量测'), ('packaging', '封装'),
    *((next(t for t in group if t.isascii()), *group) for group in TECHNICAL_TERMS),
)
NOISE = frozenset('the and for with from using based design system method model by of new fast performance '
                  'approach study evaluation analysis application high efficient low towards large via data '
                  'into are was for can use how this that our their have under'.split()) | {
    '实验', '结果', '方法', '研究', '分别', '数据', '原始', '已有', '重复', '能否', '条件', '进行',
    '方案', '增加', '下降', '保持', '提供', '参数', '对比', '记录', '不同', '对照', '输出', '数量',
    '采用', '同一', '系统', '实现', '支持', '一项', '指标', '提升', '任务', '情况', '现有', '是否',
}


def normalize(value):
    value = unicodedata.normalize('NFKC', value).casefold()
    return re.sub(r'[-‐‑–\s]+', ' ', value)


@lru_cache(maxsize=256)
def _pattern(terms):
    return re.compile('|'.join(('(?<![a-z0-9])' + re.escape(normalize(v)) + '(?![a-z0-9])')
                               if v.isascii() else re.escape(v) for v in terms))


def concepts(text, groups):
    text = normalize(text)
    return tuple(dict.fromkeys(g[0] for g in groups if _pattern(g).search(text)))


def task_text(request):
    return ' '.join([request['title'], request['goal'], *request['indicators'].values()])


def phrases(request, public_titles=()):
    """Never forward an input string, an unknown identifier or a person's name."""
    text = task_text(request)
    objects, methods, details = (list(concepts(text, groups)) for groups in (OBJECTS, METHODS, DETAILS))
    # A previously unknown public technical acronym can be used when it occurs
    # in multiple distinct publications. Exclude private alphanumeric codes.
    acronyms = set(re.findall(r'(?<![a-zA-Z0-9_])[A-Z]{3,9}(?![a-zA-Z0-9_])', text))
    if acronyms:
        occurrences = Counter(word for title in sorted(set(public_titles))
                              for word in set(re.findall(r'\b[A-Z]{3,9}\b', title)) & acronyms)
        known = {v.upper() for group in (*OBJECTS, *METHODS, *DETAILS) for v in group}
        objects.extend(w for w in sorted(acronyms) if occurrences[w] >= 2 and w not in known and w.lower() not in NOISE)
    # Keep both the narrow question and the surrounding method. A missing measurement
    # in a title must not exclude a paper describing the equipment to test it.
    if not objects and methods and len(methods) == 1 and len(details) < 2 and ' ' not in methods[0]:
        return []
    if not objects and not methods:
        if len(details) < 2:
            return []
        objects.append(details.pop(0))
    core = list(dict.fromkeys([*objects[:1], *methods[:1]]))
    tail = list(dict.fromkeys([*details[:3], *objects[1:2], *methods[1:2], *details[3:]]))
    if len(core) < 2 and tail:
        core.append(tail.pop(0))
    if len(core) < 2 and ' ' not in core[0]:
        return []
    return list(dict.fromkeys([' '.join(core), *(' '.join([*core, word]) for word in tail if word not in core)]))[:4]


def _words(text):
    return _terms(text) - NOISE


def _content(record):
    return record['title'] + ' ' + ' '.join(f['text'] for f in record['facts'])


def rank(records, request, topic):
    """Return one fixed order, prioritising concrete methods over topic labels."""
    text = task_text(request)
    query = _words(text)
    title = _words(request['title'])
    targets = [set(concepts(text, groups)) for groups in (OBJECTS, METHODS, DETAILS)]
    corpus = [_words(_content(r)) & query for r in records]
    frequency = Counter(w for words in corpus for w in words)
    weights = {w: (1 + math.log((1 + len(records)) / (n + 1))) * (1.5 if w in title else 1)
               for w, n in frequency.items()}

    def score(i):
        row = records[i]
        body = _content(row)
        hits = [target.intersection(concepts(body, groups))
                for target, groups in zip(targets, (OBJECTS, METHODS, DETAILS))]
        shared = sum(weights[w] for w in sorted(corpus[i]))
        words = _words(row['title']) & query
        specific = (bool(hits[0]) + bool(hits[1]) + bool(hits[2]))
        value = (5 * specific + 3 * min(5, len(hits[2])) + 2 * min(4, len(words)) +
                 min(38, shared) + (topic in row['topics']))
        return (-int(row['registered']), -value, row['id'], row['url'])

    return [records[i] for i in sorted(range(len(records)), key=score)]


def relevance(request, query, title, abstract):
    """A search engine hit alone never qualifies an item for a registry write."""
    if not query or len(abstract) < 80:
        return 0
    text = task_text(request)
    body = normalize(title + ' ' + abstract)
    focus = normalize(title)
    keys = set(normalize(query).split())
    hits = set(re.findall(r'[a-z0-9]+', body))
    if not keys <= hits and not all(
            w in hits or any(normalize(g[0]) == w and _pattern(g).search(body) for g in (*OBJECTS, *METHODS, *DETAILS))
            for w in keys):
        return 0
    title_hits = keys.intersection(re.findall(r'[a-z0-9]+', focus))
    if not title_hits:
        return 0
    wanted = set(concepts(text, DETAILS))
    overlap = wanted.intersection(concepts(body, DETAILS))
    specific = overlap - {'cycle', 'bus', 'power', 'temperature', 'acceleration', 'workload'}
    if (wanted and not overlap) or (len(wanted) >= 3 and not specific and len(overlap) < 2):
        return 0
    if len(keys) > 1 and len(title_hits) == 1 and not specific and normalize(query) not in body:
        return 0
    return (5 * len(overlap) + 3 * len(title_hits) + 4 * len(specific) +
            3 * len(wanted.intersection(concepts(title, DETAILS))) +
            min(6, len(_words(text) & _words(title))) + 2 * (normalize(query) in body))
