"""Non-scoring reading aids for public work, shared by comparisons and cards.

Only structured observations and verbatim excerpts are exposed here. Nothing
in this module writes an evaluation, grants a level, or changes an indicator.
"""
import re

from src import ic_visits


CLUES = {
    'bottleneck': re.compile(r'\b(?:bottlenecks?|challenges?|limitations?|prohibitively|constrained by|limited by)\b|瓶颈|难点|受限于|面临.{0,20}挑战', re.I),
    'breadth': re.compile(r'\b(?:benchmarks?|workloads?|datasets?|testbeds?|evaluated on|experiments? on|tested on|fabricated in)\b|数据集|测试集|验证平台|测试平台|负载|基准测试', re.I),
    'enablement': re.compile(r'\b(?:open[- ]sourc\w+|publicly available|publicly released|reusable|code is available|released our)\b|开源|公开发布|可复用|已公布.{0,12}代码', re.I),
}


def _conditions(value):
    if isinstance(value, dict):
        return '，'.join(f'{key} {text}' for key, text in value.items() if text)
    return value if isinstance(value, str) else ''


def reading_aids(work):
    """Give the reviewer a place to look, never treat a general topic as evidence."""
    if work.get('grade') not in ('A', 'B'):
        return {}
    checked = work.get('evaluation') or {}
    missing = {key for key in CLUES if not checked.get(key)}
    if not missing:
        return {}
    hints = {}
    for item in [work.get('experiment') or {}, *(work.get('benchmarks') or ())]:
        source = item.get('source') or {}
        url = item.get('url') or source.get('url')
        if not ic_visits.usable_url(url) or source.get('grade', work['grade']) not in ('A', 'B'):
            continue
        conditions = _conditions(item.get('conditions'))
        if not conditions or not item.get('result'):
            continue
        for key, value, kind in (('bottleneck', item['result'], '实测或实验结果'),
                                 ('breadth', conditions, '已报条件')):
            if key in missing:
                hints.setdefault(key, {'text': value, 'url': url, 'kind': kind})
    sources = work.get('sources') or [work]
    url = next((s['url'] for s in sources if s.get('grade', work['grade']) in ('A', 'B')
                and ic_visits.usable_url(s.get('url'))), None)
    if url:
        for text in (work.get('verifiedAbstract'), work.get('excerpt')):
            if not isinstance(text, str):
                continue
            for sentence in re.split(r'(?<=[.!?])\s+|(?<=[。！？])', ' '.join(text.split())):
                if not 10 <= len(sentence) <= 380:
                    continue
                for key, pattern in CLUES.items():
                    if key in missing and key not in hints and pattern.search(sentence):
                        hints[key] = {'text': sentence, 'url': url, 'kind': '原文摘句'}
                        break
    return hints


def annotated(work):
    hints = reading_aids(work)
    return {**work, 'readingAids': hints} if hints else work


def representative(works):
    """Keep A/B records first and favour reviewed evidence within each tier."""
    def importance(work):
        public = work.get('grade') in ('A', 'B')
        complete = public and all((work.get('evaluation') or {}).get(key) for key in CLUES)
        return public, complete, work.get('date') or '', work.get('grade') == 'A'

    return [annotated(work) for work in sorted(works, key=importance, reverse=True)]
