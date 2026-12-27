"""Page-preserving paper extraction. No task text, assignments or model output."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import unicodedata

MAX_PAGES = 180
MAX_CHARS = 65_000
MAX_LENGTH = 680
_EMAIL = re.compile(r'[\w.%+\-{},~]+@[\w.\-]+|(?:e-?mail|电子邮箱)\s*[:：].*', re.I)
_CJK = r'[\u3400-\u9fff]'
_HYPHEN = re.compile(r'(?<=[a-z])[-‐]\s*\n\s*(?=[a-z])')
_EXTRAS = str.maketrans({'ﬁ': 'fi', 'ﬂ': 'fl', 'ﬀ': 'ff', 'ﬃ': 'ffi', 'ﬄ': 'ffl',
                          '\x02': '', '\xad': '', '\u200b': '', '\ufeff': '', '\u00a0': ' '})
_END = re.compile(r'(?:^|\s)(?:references|bibliography|参\s*考\s*文\s*献|文献索引|参考资料)\s*[:：]?\s*$', re.I)
_PREFIX = re.compile(r'^(?:(?:[IVXLCDM]{1,7}[.)]|[A-Z][.)、]|\d{1,2}(?:\.\d{1,2})*[.)、]?)\s+|第[一二三四五六七八九十百\d]{1,6}[章节]\s*)')
_CAPTION = re.compile(r'^(?:fig(?:ure)?s?\.?|tab(?:le)?\.?|algorithm|图|表)\s*(?:[A-Z]?\d+|[IVXL]+)\b', re.I)
_FOOT = re.compile(r'^(?:arxiv\s*:|https?://|doi[: ]|copyright|permission to make|©|received\b|'
                   r'published (?:on|by)|\[\d+\]\s+.{0,60}\b[A-Z]\.|基金项目|收稿日期)', re.I)
_INSTRUCTION = re.compile(r'ignore (?:any |all )?(?:previous|prior|above)|system (?:message|prompt)|'
                          r'忽略.{0,8}(指令|提示)|<\s*/?\s*(?:script|system|assistant)\b', re.I)
_ABSTRACT = re.compile(r'^(?:abstract\b|摘\s*要(?:[：:\s]|$))', re.I)
_FRONT_END = re.compile(r'^(?:key[\s-]?words?\b|index terms\b|关\s*键\s*词|introduction\b|引言|绪论)', re.I)
_START = re.compile(r'^(?:abstract|摘\s*要|keywords?|index terms|introduction|引言|绪论)\b', re.I)
_SECTIONS = (
    ('contributions', r'(?:credit\s+)?(?:authors?[’\x27s]*\s+)?contributions?(?:\s+statement)?|'
                      r'(?:credit\s+)?authorship contribution statement|作者贡献(?:声明)?|作者分工'),
    ('skip', r'abstract|摘\s*要|introduction|引言|绪论|acknowledg[e]?ments?|致谢|related\s+works?|'
             r'background(?: and motivation)?|prior work|preliminaries|literature review|'
             r'研究背景|相关工作|limitations(?: and future work)?|future work|展望|discussion of prior work'),
    ('setup', r'(?:experiment(?:al)?|evaluation|test|simulation|benchmark(?:ing)?)\s+(?:setup|settings?|configuration|'
              r'environment|platform|methodology)|materials and methods|methods?|methodology|实验(?:装置|环境|设置|方法|条件|平台)|测试环境'),
    ('simulation', r'(?:simulation|modeling)(?:\s+(?:results?|study|and analysis))?|仿真(?:结果|分析|实验)?'),
    ('results', r'(?:experimental?|evaluation|measurement|performance|numerical|experimental evaluation)\s+'
                r'(?:evaluation|results?|analysis|study|comparison|validation|measurements?)|experiments?|'
                r'(?:main |primary )?results?(?:\s+and\s+discussion)?|evaluation|validation|measurements?|discussion|'
                r'实验(?:结果|评估|分析|验证)?|测试结果|实测结果|结果与分析|性能(?:测试|评估|分析)'),
    ('body', r'design|implementation|overview|approach|appendix(?: [A-Z])?|conclusion[s]?|方法|系统设计|设计|实现|结论|附录'),
)
_PARTS = [(k, re.compile('(?:' + v + r')\s*[:：.]?$', re.I)) for k, v in _SECTIONS]
_DOTS = re.compile(r'\b(?:e\.g|i\.e|et al|Fig|Figs|vs|Sec|Tab|Eq|Dr|Prof|no|ref)\.$', re.I)
_BOUNDARY = re.compile(r'(?<=[。！？])|(?<=[.!?])\s+(?=[A-Z0-9“(‘•\u3400-\u9fff]|[a-z]\)\s)')


@dataclass(frozen=True)
class Page:
    number: int
    text: str


def pdf_pages(file: Path):
    """PDFium is optional for the web process. Free each native page promptly."""
    import pypdfium2 as pdf
    pages = []
    with pdf.PdfDocument(file) as doc:
        total = len(doc)
        for n in range(min(total, MAX_PAGES)):
            page = doc[n]
            try:
                text = page.get_textpage()
                try:
                    body = text.get_text_bounded()[:MAX_CHARS]
                finally:
                    text.close()
            finally:
                page.close()
            pages.append(Page(n + 1, body))
    return pages, total


def clean(text):
    text = unicodedata.normalize('NFC', text.translate(_EXTRAS)).replace('\r', '')
    text = _HYPHEN.sub('', text)
    text = re.sub(rf'(?<={_CJK})[ \t\n\u3000]+(?={_CJK})', '', text)
    return ' '.join(text.split())


def fingerprint(text):
    return hashlib.sha256(clean(text).encode()).hexdigest()


def title_key(text):
    value = unicodedata.normalize('NFKD', clean(text)).casefold()
    return re.sub(r'[\W_]+', '', ''.join(c for c in value if not unicodedata.combining(c)))


def title_matches(title, page):
    key = title_key(title)
    return len(key) >= 8 and key in title_key(page[:1800])


def safe(text):
    return not (_EMAIL.search(text) or _INSTRUCTION.search(text) or '\ufffd' in text
                or re.search(r'[\x00-\x08\x0e-\x1f]', text))


def author_block(page):
    lines = []
    for line in page[:4500].splitlines():
        if re.match(r'^\s*(?:[IVX]+\.|\d+\.?)\s*(?:INTRODUCTION|引言|绪论)\b', line, re.I):
            break
        if _START.match(line.lstrip()) or re.search(r'摘\s*要[:：]|Abstract\s*[—–:.-]', line, re.I):
            break
        if not _FOOT.match(line):
            lines.append(line)
    # Some journals print a numbered byline address below the abstract.
    for line in page[:4200].splitlines():
        if (line not in lines and re.match(r'^\s*\d{1,2}[)）.、]?\s+.{0,65}(大学|学院|研究所|研究院|实验室|公司)', line)
                and len(line) < 160 and not re.search(r'[。；:：]', line)):
            lines.append(line)
    return '\n'.join(lines)[:3200]


def sentences(block):
    start = 0
    for m in _BOUNDARY.finditer(block):
        if (_DOTS.search(block[max(start, m.start()-12):m.start()]) or
                re.search(r'(?:^|\s)[A-Z]\.$', block[max(start, m.start()-4):m.start()])
                and not re.search(r'\d\s?[A-Z]\.$', block[:m.start()])):
            continue
        yield block[start:m.start()].strip()
        start = m.end()
    if start < len(block):
        yield block[start:].strip()


def _heading(line):
    if len(line) > 92:
        return ''
    name = _PREFIX.sub('', line)
    for section, rule in _PARTS:
        if rule.fullmatch(name):
            return section
    if (name != line and len(name) < 74 and re.match(r'^[A-Z\u3400-\u9fff]', name)
            and not re.match(r'^(?:[KMGT]?i?[Bb]|[kMGT]?Hz|[mnpu]?s|[mu]?W)\b', name)
            and not re.search(r'[!?。；;,，=%]|[a-z]\.$', name) and len(name.split()) < 10):
        return 'sub'
    return ''


def _is_table(line):
    # Preserve uncertain number grids for review, never join axes or cells to prose.
    numeric = re.findall(r'(?<![A-Za-z])\d+(?:\.\d+)?[%×]?', line)
    return (len(numeric) >= 3 and len(numeric) >= len(line.split()) * .43
            and not re.search(r'[\u3400-\u9fff]{3,}', line))


def blocks(pages):
    """Isolate headings, body text, possible grids and back matter on one page."""
    edges = Counter()
    for p in pages:
        ls = [s.strip() for s in p.text.splitlines() if s.strip()]
        for text in set(ls[:2] + ls[-2:]):
            edges[re.sub(r'\b\d+\b', '#', text)] += 1
    section, heading = 'skip', ''
    in_abstract = False
    for p in pages:
        lines = [s.strip().translate(_EXTRAS) for s in p.text.splitlines() if s.strip()]
        usable = []
        references = False
        for n, line in enumerate(lines):
            if (n < 2 or n >= len(lines)-2) and (
                    re.fullmatch(r'(?:page\s*)?\d{1,4}(?:\s*of\s*\d+)?', line, re.I)
                    or edges[re.sub(r'\b\d+\b', '#', line)] >= 3):
                continue
            if len(line) < 60 and _END.fullmatch(_PREFIX.sub('', line)):
                references = True
                break
            usable.append(line)
        paragraph = []
        skip_caption = False
        for line in [*usable, '']:
            label = _heading(line)
            name = _PREFIX.sub('', line)
            if _ABSTRACT.match(name):
                in_abstract, label = True, 'skip'
            elif _FRONT_END.match(name):
                in_abstract, label = False, 'skip'
            elif in_abstract:
                # An exponent (e.g. a wrapped square-micrometre unit)
                # followed by a capital can look like a numbered heading.
                # Wait for a recognized section, not an arbitrary short line.
                if label and label not in ('skip', 'sub'):
                    in_abstract = False
                else:
                    label = ''
            if label == 'sub' and section == 'skip' and (re.match(r'^[A-Z][.)]\s', line) or
                    re.fullmatch(r'\d+\s+[A-Z]{2,12}', line)):
                label = 'skip'
            grid = _is_table(line) and not re.search(r'\b(?:was|were|which|show|with|evidence|we|from|of)\b', line, re.I)
            caption = bool(_CAPTION.match(line))
            rejected = (not line or len(line) > 2600 or not safe(line) or _FOOT.search(line)
                        or re.match(r'^\[\d{1,4}\]\s', line))
            if label or rejected or caption or grid or skip_caption:
                if paragraph:
                    yield p.number, section, heading, clean('\n'.join(paragraph))
                    paragraph = []
                if label:
                    heading = line
                    section = label if label != 'sub' else (
                        section if section in ('results', 'setup', 'simulation') else 'body')
                    skip_caption = False
                elif grid and not rejected and section not in ('skip', 'contributions'):
                    yield p.number, 'grid', heading, clean(line)
                    skip_caption = False
                elif caption or skip_caption:
                    skip_caption = not re.search(r'[.。!?]$', line) and len(line) > 32
                continue
            paragraph.append(line)
        if references:
            return
