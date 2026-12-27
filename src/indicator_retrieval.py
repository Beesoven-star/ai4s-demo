"""Metric-specific retrieval and conservative local experiment references."""
from functools import lru_cache
import re

# Only controlled vocabulary is ever sent to public search.
METRICS = (
    ('data integrity', r'数据完整性|数据一致性|误码率|data integrity|bit error rate', r'校验|逐块比对|一致性|完整性|丢失|差错|误码|无损|乱序|checksum|\bcrc\b|integrity|mismatch|bit.error|packet loss|lossless|ordering|scoreboard'),
    ('latency', r'时延|延迟|响应时间|latency|delay', r'时延|延迟|时间戳|耗时|响应时间|微秒|纳秒|latenc|timestamp|delay|response time|\d\s*[nµμum]s\b'),
    ('energy efficiency',r'能效|能耗|energy efficiency|energy consumption|ops/w|token/j',r'能效|能耗|energy efficiency|energy consumption|ops\s*/\s*w|tokens?/j'),
    ('power consumption',r'功耗|power consumption',r'功耗|power consumption|power draw|watts?'),
    ('throughput',r'吞吐|带宽|throughput|bandwidth|传输速率|遍历性能|gteps|[kmgt]i?b/s',r'吞吐|带宽|速率|每秒|throughput|bandwidth|(?:transfer|data) rate|[kmgt]i?b(?:ps|/s|it/s)|frames?/s|fps|tokens?/s|gteps'),
    ('coverage',r'覆盖率|coverage',r'覆盖率|coverage'),
    ('pass rate',r'通过率|pass@|pass rate',r'通过率|pass@|pass rate'),
    ('link training',r'链路启动|链路建立|link training',r'链路启动|链路建立|link training|link initialization|link bring.up'),
    ('reset recovery',r'复位恢复|reset recovery',r'复位|reset'),
    ('error recovery',r'传输错误恢复|错误恢复|重传|error recovery',r'重传|错误恢复|错误注入|retransmi|retry|replay|error injection|error recovery'),
)
DIRECTIONS = (('H2C',r'主机到板卡|主机至板卡|h2c|host[ -]to[ -]card'),
              ('C2H',r'板卡到主机|板卡至主机|c2h|card[ -]to[ -]host'))


def metric(label):
    for section in (re.split('[:：]',label,1)[0],label):
        for concept,pattern,evidence in METRICS:
            if re.search(pattern,section,re.I):
                return concept,evidence
    return '', ''


def direction(label):
    hits=[code for code,pattern in DIRECTIONS if re.search(pattern,label,re.I)]
    return hits[0] if len(hits)==1 else ''


# A rate is only comparable to another rate of the same physical quantity.
# This is an exclusion guard, not a unit conversion or a threshold check.
_RATE_UNITS = (
    r'(?<![a-z])[kmgtpe]?i?b(?:its?|ytes?)?(?:ps|/s(?:ec)?)\b',
    r'(?<![a-z])(?:[kmgtpe]?teps|edges?/s)\b',
    r'(?<![a-z])(?:fps|frames?/s(?:ec)?)\b',
    r'(?<![a-z])tokens?/s(?:ec)?\b',
    r'(?<![a-z])[kmgtpe]?(?:flops|ops)(?:/s)?\b(?!/w)',
    r'(?<![a-z])[kmgtpe]?(?:flops|ops)/w\b',
    r'(?<![a-z])tokens?/j\b',
)


@lru_cache(maxsize=4096)
def _rates(text):
    compact = re.sub(r'\s*/\s*', '/', text)
    return frozenset(n for n, rx in enumerate(_RATE_UNITS) if re.search(rx, compact, re.I | re.ASCII))


def compatible_metric(label, statement):
    expected = _rates(label)
    if not expected and re.search(r'带宽|bandwidth', label, re.I):
        expected = {0}
    return not expected or not (actual := _rates(statement)) or bool(expected & actual)


def affinity(label,text):
    concept,pattern=metric(label)
    if not concept or not re.search(pattern,text,re.I):
        return 0
    direct=direction(label)
    return 1 + 2*bool(direct and direction(text)==direct) + bool(re.search(r'\d',text))


def balance(items,indicators,limit):
    """Round-robin useful hits first, retain original ranking as fallback."""
    queues=[]
    for indicator in indicators:
        scores=[(affinity(indicator['label'],x['title']+' '+x.get('text','')),i) for i,x in enumerate(items)]
        queues.append([i for value,i in sorted(scores,key=lambda p:-p[0]) if value])
    picked={}
    for depth in range(3):
        for queue in queues:
            if depth<len(queue):
                picked[queue[depth]]=None
    picked.update(dict.fromkeys(range(len(items))))
    return [items[i] for i in list(picked)[:limit]]


def gaps(label,quote):
    notes=[]
    if direction(label) and direction(quote)!=direction(label):
        notes.append('传输方向未对应')
    if re.search('平均|average',label,re.I) and re.search('峰值|最大|peak|maxim',quote,re.I):
        notes.append('峰值不能替代平均值')
    if re.search(r'P99(?!\d)',label,re.I) and not re.search(r'p99(?!\d)|99th percentile',quote,re.I):
        notes.append('未见 P99')
    if 'GB/s' in label and re.search(r'Gbps|Gb/s|Gbit/s',quote):
        notes.append('原文按比特计速，需换算为字节')
    for pattern,name in ((r'(\d+)\s*([km]i?b)(?!/s)','块大小'),(r'(?:队列深度|qd|queue depth)\s*[:=为]?\s*(\d+)','队列深度'),
                         (r'(\d+)\s*(?:秒|seconds?\b|s\b)','持续时间'),(r'([\d,]+)\s*次','测试次数')):
        expected=re.findall(pattern,label,re.I)
        if expected and not set(expected).intersection(re.findall(pattern,quote,re.I)):
            notes.append(name+'待核')
    return notes


def local_reference(task, indicator, row):
    """No threshold verdict. Use only reviewed public excerpts or measured fields."""
    from src import judgment_task_analysis as analysis
    proof = row.get('experiment')
    quote = proof['result'] if proof else (row.get('excerpt') or row.get('verifiedAbstract') or '')
    if not quote or row.get('grade') not in ('A','B'):
        return
    context = ' '.join((row['title'],row['reason'],quote))
    label = indicator['label']
    platforms = analysis._platforms(task)
    if not platforms:
        # Domain anchors must be shared, even when a task lacks a named hardware platform.
        terms = [('rtl',),('uvm',),('sram',),('dram',),('pim','存内计算','近存计算'),('serdes',),('llm','大模型')]
        platforms = [x for x in terms if analysis._platform_hits(task['title']+' '+task.get('question',''),[x])]
    if not platforms or analysis._platform_hits(context,platforms)!=len(platforms):
        return
    concept, pattern = metric(label)
    if not concept:
        return
    for statement in re.split(r'[;；。]|(?<=\.)\s+',quote):
        if not re.search(pattern,statement,re.I) or not re.search(r'\d+(?:\.\d+)?\s*(?:%|[kmgt]i?b(?:ps|/s)|[numμµ]s\b|GTEPS|[tg]flops/w|tops/w|tokens?/s|×)',statement,re.I):
            continue
        if not compatible_metric(label, statement):
            continue
        ambiguous = direction(label) and direction(statement)!=direction(label)
        if ambiguous and (direction(statement) or not re.search(r'读|写|read|writ',statement,re.I)):
            continue
        if re.search(r'未(?:见|报告|公开|实测)|理论峰值|not measured',statement,re.I):
            continue
        conditions = proof['conditions'] if proof else (row.get('route') or row.get('stage') or '详见原文')
        return dict(indicator=indicator['id'],quote=statement.strip(),fit='method' if ambiguous else 'result',
                    relevance='已核实验条件 · '+conditions+'。'+(row.get('boundary') or ''),
                    conditionGaps=gaps(label,conditions+' '+statement),
                    differentGeneration=analysis.generation_gap(task,context),
                    source=dict(title=row['title'],url=row['url'],date=row['date'],grade=row['grade']))
