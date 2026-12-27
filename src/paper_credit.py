"""Author lines, affiliations and explicit contribution statements are different claims."""
from __future__ import annotations

from collections import defaultdict
import re

from src.paper_text import author_block, clean, safe, title_key

_ORG = re.compile(r'\b(?:universit(?:y|ies|é|ät|à|a)|univ|institute|institution|laborator(?:y|ies)|labs?|academy|polytechnic|'
                  r'college|research cent(?:er|re)|inc\.?|corp(?:oration)?|school of|department of|dept\.? of|ltd\.?|'
                  r'research group|hospital|national research|technologies)\b|大学|实验室|研究[院所]|'
                  r'科学院|有限公司|技术中心|医院|学院', re.I)
_MARK = r'[0-9¹²³⁴⁵⁶⁷⁸⁹†‡∗*#§]+'
# Short affiliations and collective bylines need a complete header line.
# These suffixes should never turn a word in the middle of a title into an institution.
_ORG_END = re.compile(r'\s(?:Tech|Electronics|Semiconductors?|Cent(?:er|re)|Research|Systems Inc\.?|'
                      r'Team|Consortium|Collaboration|Research Group|Working Group)[.]?$', re.I)
_COLLECTIVE = re.compile(r'(?:\b(?:Team|Consortium|Collaboration|Group)|团队|协作组|课题组)$', re.I)
_CONTACT = re.compile(r'^(?:(?:e-?mail|电子邮箱)[:：]\s*)?[\w.%+\-]+@[\w.\-]+[.,]?$', re.I)
_ORDINAL = re.compile(r'(?m)^[ \t]*\d{1,2}\s*(?:st|nd|rd|th)[ \t]+(?=[A-Z])')
_ALPHA = re.compile(r'^([a-z])(?=[A-Z])')
_NON_ORG = re.compile(r'\b(?:funded|grants?|awards?|supported|operated for|work (?:completed|done|'
                      r'performed)|formerly|when|while|versions? of|future|requires?|will|such as|'
                      r'publisher|copyright|reprinting|submitted|accepted)\b|通讯作者|通信作者|现工作单位|基金资助', re.I)
_SYMBOL = re.compile(r'[†‡∗*#§]')
_DIGITS = re.compile(r'[0-9¹²³⁴⁵⁶⁷⁸⁹]')
_NAME = r"(?:[A-ZÀ-ÖØ-Þ][^\W\d_](?:[^\W\d_]|[’'\-]){0,26}|[A-Z]\.)(?:[ \t]+(?:[A-Z]\.|[A-ZÀ-ÖØ-Þ][^\W\d_](?:[^\W\d_]|[’'\-]){0,26})){1,3}"
_ROLE = re.compile(r'\b(?:conceptuali[sz]ation|methodology|software|validation|formal analysis|investigation|'
                   r'resources|data curation|visuali[sz]ation|supervision|project administration|funding acquisition|'
                   r'writing(?:\s*[-–—]\s*(?:original draft|review (?:and|&) editing))?|'
                   r'design(?:ed)?|perform(?:ed)?|conduct(?:ed)?|analy[sz](?:ed|is)|develop(?:ed)?|'
                   r'implement(?:ed|ation)?|collect(?:ed|ion)?|supervis(?:ed|ion)|carried out|wrote|'
                   r'fabricated|measured|validated|conceived|built|ran|prepared|responsible for|initiated|acquired|'
                   r'contributed to|proposed|carried|provided|led|produced|conceptuali[sz]ed|coordinated|'
                   r'collected|performed|optimized|characteri[sz]ed|edited|reviewed|drafted|interpreted)\b|'
                   r'(?:进行|实施|执行)(?=了?[^。；，,]{0,28}(?:实验|测量|测试|采集|评估|检测|标定|校准|验证|分析|仿真|开发))|'
                   r'提出研究|负责|完成|开展|承担|设计|采集|测量|分析|撰写|审阅|监督|验证|数据整理|软件开发|实验操作', re.I)
_ASSIGNED_TO = re.compile(r'(?P<work>[^，,；。由]{2,70})由(?P<names>[^，,；。]{2,64}?)(?P<verb>负责|完成|实施|承担|执行)')
_NAMED = re.compile(r'\b(?:authors?[’\x27s]*\s+contributions?|authorship contribution statement|'
                    r'credit\s+(?:statements?|roles?))\b|作者贡献(?:声明)?|作者分工', re.I)
_SECTION_NUMBER = (r'(?:(?:\d+(?:\.\d+)*|[IVXLCDM]+)(?:[.、):：]\s*|\s+)|'
                   r'第[一二三四五六七八九十\d]+[章节]\s*)?')
_END_TITLE = (r'(?:references|bibliography|acknowledg[e]?ments?|conflicts? of interests?|'
              r'competing interests?|declarations?|funding(?!\s+acquisition\b)|'
              r'(?:data|code|materials?)(?: and (?:data|code|materials?))? availability|'
              r'ethics (?:statement|approval)|supplementary (?:materials?|information)|appendix|'
              r'参\s*考\s*文\s*献|致谢|利益冲突(?:声明)?|基金项目|数据可用性|附录)(?:\s|[.：:]|$)')
_STOP = re.compile('^' + _SECTION_NUMBER + _END_TITLE, re.I)
_INLINE_STOP = re.compile(r'(?<=[。.!?])\s*' + _SECTION_NUMBER + _END_TITLE, re.I)
_NOT_NAME = re.compile(r'\b(?:based|using|design|study|method|system|model|architecture|analysis|learning|'
                       r'available|performance|email|these|the|for|this|of|research|international|technology|'
                       r'conference|proceedings|engineering|computing|computer|science|abstract|'
                       r'accelerators?|verification|networks?|framework|keywords|contributed|reports?|products?|'
                       r'editorial|journal|volume|section|member|authors?|correspondence|technical)\b', re.I)
_IMPLICIT = re.compile(r'corresponding author|contributed equally|equal contribution|通讯作者|共同一作|'
                       r'\b(?:no|not|never|without|neither|nor|excluded|declined|respectively|thanks?|'
                       r'acknowledge|would|might|will|planned)\b|分别|未(?:曾|能|负责|参与|进行|开展|完成|承担)|'
                       r'不(?:负责|参与|承担|涉及)|没有|并非|无需|致谢|'
                       r'(?:拟|计划|将|未|不)(?:由|负责|进行|执行|实施|完成|承担|开展)', re.I)


def affirmative(quote):
    """Excluded credits cannot become assignments from an older index either."""
    return not _IMPLICIT.search(quote)


def _name_variants(name):
    yield name
    parts = name.split(',')
    if len(parts) == 2:
        yield parts[1].strip() + ' ' + parts[0].strip()


def _ident(text):
    return re.sub(r'[\W_\d]', '', text).lower()


def _people(header, metadata, title):
    known = {}
    for row in metadata:
        for v in _name_variants(row.get('name', '').strip()):
            if len(v) >= 2 and not _COLLECTIVE.search(v) and _ident(v) in _ident(header):
                known[_ident(v)] = (v, row)
    # Additional authors require a complete author-like line before the abstract.
    if metadata:
        return list(known.values())[:80]
    candidates = []
    header = _ORDINAL.sub('', header)
    for line in header.splitlines():
        s = line.strip().strip(' ,，、')
        if (not s or re.search(r'\d\s*年\s*第|第\s*\d+\s*期|^[IVX]+\.\s', s) or not safe(s) or _ORG.search(s) or _NOT_NAME.search(s)
                or _ORG_END.search(s) or title_key(s) in title_key(title) or len(s) > 550):
            continue
        # Exclude numeric text embedded in a word, such as a 3D modifier.
        for m in re.finditer(r'(?<![A-Za-z])(' + _NAME + r'|[\u3400-\u9fff](?:[ \u3000]?[\u3400-\u9fff]){1,3})\s*,?\s*'
                             + _MARK + r'(?=and\b|[^A-Za-z0-9]|$)', s):
            if not _NOT_NAME.search(m[1]) and title_key(m[1]) not in title_key(title):
                candidates.append(clean(m[1]))
        parts = [re.sub(_MARK + r'$', '', p.strip()).strip() for p in
                 re.split(r'\s*(?:,|，|、|\band\b|&|;|；)\s*', s) if p.strip()]
        if not parts or any(not re.fullmatch(_NAME + r'|[\u3400-\u9fff]{2,4}', p) for p in parts if p):
            continue
        if len(parts) == 1 and not (re.search(_MARK, s) or '\n' + s + '\n' in '\n' + header + '\n'):
            continue
        candidates.extend(p for p in parts if p)
    for name in candidates:
        if not re.search(r'[A-Za-zÀ-ÿ]{2}|[\u3400-\u9fff]{2}', name):
            continue
        if _ident(name) not in known:
            known[_ident(name)] = (name, {})
    return list(known.values())[:80]


def _marker(mark):
    return _SYMBOL.sub('', mark) if _DIGITS.search(mark) else mark


def _orgs(header, metadata=(), title=''):
    raw = [clean(t) for t in header.splitlines() if t.strip()]
    labels = {m[1] for line in raw if (m := _ALPHA.match(line)) and _ORG.search(line[1:])}
    if not {'a', 'b'} <= labels:
        labels.clear()
    # Only a separately visible address can be cross-checked with a short
    # organization in the bibliographic metadata. Do not import missing ones.
    verified = {title_key(org) for r in metadata for org in r.get('affiliations', ())
                if isinstance(org, str) and len(title_key(org)) >= 3}
    names = {_ident(v) for r in metadata for v in _name_variants(r.get('name', '')) if _ident(v)}

    def marked(text):
        return (bool(_ORG.search(text)) or title_key(text) in verified or
                bool(_ORG_END.search(text) and len(text) <= 72 and
                     (title_key(text) not in title_key(title)) and
                     not re.search(r'[,;:!?]|\b(?:on|for|in|via|using|based|towards?)\b', text, re.I)))

    lines = []
    for line in raw:
        if lines and re.fullmatch(_MARK, lines[-1]) and marked(line):
            lines[-1] += ' ' + line
        else:
            lines.append(line)
    found = []
    skip = set()
    for i, line in enumerate(lines):
        if i in skip or not safe(line):
            continue
        # ACM articles sometimes print "NAME, Department …" on one line.
        # Require a verified name and an identifiable organization after it.
        first, sep, tail = line.partition(',')
        if sep and _ident(first.removeprefix('and ')) in names and marked(tail.strip()):
            line = tail.strip()
        normalized = re.sub(r'^' + _MARK, '', line)
        if (i+1 < len(lines) and marked(normalized) and safe(lines[i+1]) and
                (line.endswith((' and', ' of', ' for', ',', ' Academy', ' School', ' Science', ' Computer'))
                 or marked(line) and lines[i+1].startswith('of ')) and
                not re.match(r'^(?:\d|[†‡∗])', lines[i+1]) and
                not re.search(r'^[\w-]+,\s+[\w-]+$', lines[i+1]) and
                (_ORG.search(lines[i+1]) or re.match(r'^(?:of|and|Technology|Engineering|Sciences|China)\b', lines[i+1]))):
            line += ' ' + lines[i+1]
            if marked(line) and len(line) <= 340:
                skip.add(i+1)
        if (len(line) > 340 or _NON_ORG.search(line) or
                re.search(r'\b(?:present|current|new|temporary)\s+address\b|现工作单位', line, re.I)):
            continue
        # Require the beginning of a second institution, never just a postal code.
        for piece in re.split(r'(?:\s+|(?<=,))(?=[1-9¹²³⁴⁵⁶⁷⁸⁹†‡∗*]\s*[A-Z\u3400-\u9fff])', line):
            marker = re.match(r'^\s*[\[(（]?(' + _MARK + r')[).、）\]]?\s*', piece)
            if not marker and (letter := _ALPHA.match(piece)) and letter[1] in labels:
                marker = letter
            text = piece[marker.end():] if marker else piece
            if (not marked(text) or len(text) < 3 or title_key(text) in title_key(title)
                    or title_key(text) == 'independent'
                    or re.match(r'^(?:st|nd|rd|th)\s', text)
                    or re.search(r'^(?:and )?[a-z]+ (?:[a-z]+ )?technologies\b', text)):
                continue
            if not re.search(
                    r'\b(?:we|our|is|are|was|were|received|proposed|worked|measure[d]?|used|allows?|'
                    r'provides?|paper|study|demonstrate[ds]?)\b|\[\d+|实验表明|提出了', text, re.I):
                found.append((i, _marker(marker[1]) if marker else '', text, piece))
    return lines, found


def _locate(name, lines, letters='', known=False):
    key = re.escape(name).replace(r'\ ', r'\s+')
    if re.fullmatch(r'[\u3400-\u9fff]{2,4}', name):
        key = r'\s*'.join(name)
    rx = re.compile(r'(?<![A-Za-z])' + key + r'(?![A-Za-z])\s*,?\s*(' +
                    _MARK + r'(?:,\s*[0-9]+)*)?', re.I)
    alpha = None
    if known and letters:
        # Require the full name from the catalogue plus one or more explicit
        # lettered affiliations on this page. Never trim a surname to guess it.
        alpha = re.compile(r'(?<![A-Za-z])(?i:' + key + r')[†‡∗*]*(['+letters+'](?:, ?['+
                           letters+r'])*)(?![A-Za-z])')
    for i, line in enumerate(lines):
        if (not safe(line) or re.search(r'\b(?:19|20)\d{2}\.\s+[A-Z]|how to cite|cite this', line, re.I)
                or (_ORG.search(line) and not (known and _ident(line.partition(',')[0]) == _ident(name)))):
            continue
        if alpha and (m := alpha.search(line)):
            return i, m[1]
        if m := rx.search(line):
            mark = m[1] or ''
            return i, _marker(mark)
    return -1, ''


def _aliases(people, metadata=()):
    possible = defaultdict(set)
    verified = {p['name'] for p in people}
    # A missing coauthor on a broken PDF line can also make initials
    # ambiguous. Unverified metadata participates only as an exclusion.
    absent = {r.get('name', '').strip() for r in metadata} - verified
    for name in sorted(verified | absent):
        if not name:
            continue
        possible[name].add(name)
        tokens = re.findall(r'[A-Za-zÀ-ÿ]+', name)
        if len(tokens) >= 2:
            letters = [s[0].upper() for s in tokens]
            for a in [''.join(s[0] for s in tokens), ''.join(letters), ''.join(s + '.' for s in letters), ' '.join(s + '.' for s in letters),
                      letters[0] + '. ' + tokens[-1]]:
                possible[a].add(name)
            if len(letters) > 2:
                for a in (letters[0]+'.'+letters[-1]+'.', letters[0]+'. '+letters[-1]+'.'):
                    possible[a].add(name)
    return {k: next(iter(v)) for k, v in possible.items()
            if len(v) == 1 and len(k) > 1 and v <= verified}


def _credit_blocks(pages):
    active = False
    for p in pages:
        buf = []
        lines = p.text.splitlines()
        for i, line in enumerate(lines):
            line = line.strip()
            if (i < 2 or i >= len(lines)-2) and re.fullmatch(
                    r'(?:page\s*)?\d{1,4}(?:\s*of\s*\d+)?', line, re.I):
                continue
            if re.fullmatch(_SECTION_NUMBER + r'CONTRIBUTIONS[:.]?', line):
                active = True
                continue
            if _STOP.match(line):
                if buf:
                    yield p.number, clean('\n'.join(buf))
                    buf = []
                active = False
            if len(line) <= 600 and (m := _NAMED.search(line)) and m.start() <= 22:
                active = True
                line = line[m.end():].lstrip(' .:：—-')
                line = re.sub(r'^statement\s*[:.—-]?\s*', '', line, flags=re.I)
            if active and line:
                end = _INLINE_STOP.search(line)
                if end:
                    line = line[:end.start()]
                    active = False
                buf.append(line)
            if len(buf) > 50:
                active = False
        if buf:
            yield p.number, clean('\n'.join(buf))[:2600]


_CREDIT_TERM = re.compile(
    r'^(?:conceptuali[sz]ation|methodology|software|validation|formal analysis|investigation|resources|'
    r'data curation|visuali[sz]ation|supervision|project administration|funding acquisition|'
    r'writing(?:\s*[-–—]\s*(?:original draft|review (?:and|&) editing))?)'
    r'(?:\s*\((?:lead|equal|supporting)\))?\.?$', re.I)
_UNKNOWN_INITIALS = re.compile(r'(?<![A-Za-z])(?:[A-Z][a-z]?\.\s*){2,5}(?![a-z])')


def _join_credit(parts):
    """Keep unnamed CRediT continuations only within a name-colon list."""
    group = ''
    for part in parts:
        if group and not group.endswith('.') and ':' in group and _CREDIT_TERM.fullmatch(part.strip()):
            group += ';' + part
        else:
            if group:
                yield group
            group = part
    if group:
        yield group


def contributions(pages, people, metadata=()):
    mapping = _aliases(people, metadata)
    if not mapping:
        return []
    token = re.compile(r'(?<![a-zA-Z])(?:' + '|'.join(re.escape(n) for n in sorted(mapping, key=len, reverse=True))
                       + r')(?![a-zA-Z])')
    output = []
    for page, block in _credit_blocks(pages):
        # Avoid splitting J. Smith / J.S. but isolate different author clauses.
        block = re.sub(r'^(?:CRediT author statement)\s*[–—:\-]*\s*', '', block, flags=re.I)
        # A floating figure or table may sit between two pages of a
        # contribution statement. Only the intact clause on this page counts.
        block = re.split(r'(?:^|\s)(?=(?:Table|Fig(?:ure)?\.?)\s+(?:[IVX]+|\d+)\b|[表图]\s*\d+)',
                         block, maxsplit=1, flags=re.I)[0].rstrip(' ,，')
        # Locate boundaries outside abbreviated author names.
        spans = [(m.start(), m.end()) for m in token.finditer(block)]
        parts, start = [], 0
        for boundary in re.finditer(r'[;；。]|\.\s+(?=[A-Z])|，', block):
            if any(i <= boundary.start() and boundary.end() < j for i, j in spans):
                continue
            if boundary[0] == '，':
                # Only a fresh, named clause may start a new assignment. Keep
                # "甲，乙共同负责…" together, as well as unnamed qualifications.
                left = block[start:boundary.start()]
                right = re.split(r'[。；;，]', block[boundary.end():].lstrip(), maxsplit=1)[0]
                if not (token.search(left) and _ROLE.search(left) and token.match(right) and _ROLE.search(right)):
                    continue
            parts.append(block[start:boundary.start() + (1 if boundary[0][0] == '.' else 0)])
            start = boundary.end()
        parts.append(block[start:])
        for text in _join_credit(parts):
            text = text.strip()
            if (not safe(text) or not 5 < len(text) <= 460 or not affirmative(text) or not _ROLE.search(text)
                    or re.search(r'\b(?:Table|Fig(?:ure)?\.?)\s+(?:[IVX]+|\d+)\b|[表图]\s*\d+', text, re.I)):
                continue
            if re.search(r'(?:\b\d+(?:\.\d+)?\s+){3,}', text):
                continue
            matches = list(token.finditer(text))
            if not matches:
                continue
            first_role = _ROLE.search(text)
            if passive := _ASSIGNED_TO.fullmatch(text):
                if not _ROLE.search(passive['work']) or token.search(passive['work']):
                    continue
                names = passive['names']
                role = passive['verb'] + passive['work']
            elif re.search(r'\bby\s+', text) and all(m.start() > first_role.start() for m in matches):
                role, names = re.split(r'\bby\s+', text, maxsplit=1)
            elif all(m.end() <= first_role.start() for m in matches):
                names = text[:first_role.start()]
                role = text[first_role.start():]
            elif all(m.start() > first_role.start() for m in matches) and re.search(r'[:：,]', text):
                role, names = re.split(r'[:：,]', text, maxsplit=1)
            else:
                continue
            unresolved = _UNKNOWN_INITIALS.sub('', token.sub('', names))
            if len(matches) > 1:
                unresolved = re.sub(r'共同\s*$', '', unresolved)
            others = re.sub(r'\b(?:and|with|jointly|also|primarily|both|together)\b|[、，,.:：&\s\-及和与]', '', unresolved, flags=re.I)
            if others or not _ROLE.search(role):
                continue
            for name in dict.fromkeys(mapping[m[0]] for m in matches):
                output.append(dict(name=name, role=role.strip(' .:：'), quote=text, page=page))
    return output[:120]


def _same_unit(line, address):
    """Allow address details, not an institution contained in another name."""
    def pieces(text):
        fields = [title_key(s) for s in re.split(r'[,;，；（(]| / ', text)]
        return {s for s in fields if len(s) > 8 and not s.startswith(('departmentof', 'deptof', 'schoolof'))}

    # A complete organization field is necessary. Arbitrary common pieces
    # such as a city or "Department of Physics" are not matches.
    return title_key(line) in pieces(address) or title_key(address) in pieces(line)


def extract(pages, metadata=(), title=''):
    """Only explicit name/marker links or a unique author block pair people with organizations."""
    if not pages or pages[0].number != 1:
        return {'people': [], 'affiliations': [], 'roles': []}
    header = author_block(pages[0].text)
    # Many journals place a complete recommended citation before the byline.
    # Names and page/volume numbers there are not affiliation markers.
    citation = re.compile(r'^\s*(?:引用(?:本文|格式)|建议引用|本文引用格式|how to cite|cite (?:this|as)|'
                          r'recommended citation|to cite this (?:paper|article))\s*[:： ]', re.I)
    lines = header.splitlines()
    if any(citation.search(line) for line in lines):
        start = next((i for i, line in enumerate(lines) if len(title_key(title)) >= 8
                      and title_key(line) == title_key(title)), None)
        if start is not None and any(citation.search(line) for line in lines[:start]):
            lines = lines[start:]
        header = '\n'.join(line for line in lines if not citation.search(line))
    lines, orgs = _orgs(header, metadata, title)
    letters = ''.join(sorted({m for _, m, _, _ in orgs if re.fullmatch('[a-z]', m)}))
    candidates = {title_key(org): (org, raw) for _, _, org, raw in orgs}
    people = []
    for name, source in _people(header, metadata, title):
        i, mark = _locate(name, lines, letters, bool(source))
        if i < 0:
            continue
        marks = {v.strip() for v in mark.split(',') if v.strip()}
        selected = [(m, org, raw) for j, m, org, raw in orgs if m and m in marks]
        if len(selected) > len(marks):
            # Bilingual journals repeat the same numbered byline twice.
            selected = [s for s in selected if bool(re.search('[一-龥]', s[1])) == bool(re.search('[一-龥]', name))]
        matches = [(org, raw) for _, org, raw in selected]
        if matches and (len(matches) != len(marks) or {m for m, _, _ in selected} != marks):
            matches = []
        kind = 'marker'
        # Cross-check repeated organizations by their normalized source
        # text. An unresolved number can also refer to a contribution note,
        # so accept a separately verified match, never an adjacent guess.
        if not matches:
            addresses = [v for v in source.get('affiliations', ())
                         if isinstance(v, str) and len(title_key(v)) >= 3]
            keys = {title_key(v) for v in addresses}
            exact = candidates.keys() & keys
            if len(exact) == 1:
                matches = [candidates[next(iter(exact))]]
                kind = 'metadata'
            if not matches and not (_DIGITS.search(mark) or mark[:1].islower()):
                j = i + 1
                if j < len(lines) and _CONTACT.fullmatch(lines[j]):
                    j += 1
                matches = [(org, raw) for idx, m, org, raw in orgs if idx == j and not m]
                kind = 'adjacent'
            if not matches:
                matches = [pair for pair in candidates.values() if any(
                    _same_unit(pair[0], address) for address in addresses)]
                kind = 'metadata'
            if len(matches) != 1:
                matches = []
            elif selected and any(title_key(t) != title_key(matches[0][0]) for _, t, _ in selected):
                matches = []
        people.append({'name': name, 'line': lines[i][:400], 'page': 1, 'link': kind if matches else 'byline',
                       'affiliation': ' / '.join(m[0] for m in matches),
                       'affiliationLine': ' / '.join(m[1] for m in matches)})
    institutions = list(dict.fromkeys(org for _, _, org, _ in orgs))[:35]
    return dict(people=people, affiliations=institutions, roles=contributions(pages, people, metadata))
