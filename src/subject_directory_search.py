"""Find possible public profile URLs. A search result is not identity evidence."""
from http.client import HTTPException
import json
import re
import unicodedata
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from src import analysis_connection, subject_publications as bib, subject_sites as sites
from src.campus_evidence import _NoRedirect
from src.subject_network import public_url


SERVICE = 'https://api.deepseek.com/v1/tools/search'
TITLE = {
    'rtl': 'RTL RISC-V', 'analog': 'CMOS', 'hbm': 'HBM', 'chiplet': 'chiplet',
    'pim': 'processing-in-memory', 'eda-physical': 'EDA', 'process': 'semiconductor',
    'ai-accelerators': 'accelerator', 'memory-devices': 'memory',
    'optics': 'photonics', 'hardware-security': 'hardware', 'power-thermal': 'chip',
    'sensing-embedded': 'circuits',
}
ACADEMIC = re.compile(r'(?:大学|学院|研究院|研究所|实验室|university|institute|laboratory|college|academy)', re.I)
NOISE = re.compile(r'^(?:[A-Z]\.?\s+)?[a-z]{1,2}$|[\r\n@:/\\#?"<>|=\[\]]|内部|待核|匿名|未公开|保密', re.I)
UNSUITABLE = re.compile(r'(?:(?:news|event|jobs|article|patent|paper|conference|meeting|studentnews)/|/login)|'
                        r'(?:linkedin|facebook|youtube|dblp|scholar\.google|semanticscholar|researchgate|'
                        r'baike|baidu|zhihu|bilibili|dianping|wikipedia|amazon|x|google|acm|arxiv)\.(?:org|com|net)(?:/|$)', re.I)


def _phrase(text):
    out = ' '.join((text or '').strip().split())
    return out if 2 <= len(out) <= 90 and not NOISE.search(out) else ''


def schools(card, family):
    labels = []
    for parent in family.values():
        labels.extend([parent['name'], *parent.get('aliases', [])])
    # Only public school labels or a literal prior publication affiliation.
    for work in card.get('results', []):
        text = work.get('role') or ''
        if m := re.match('论文作者，发表时署名 (.*)', text):
            labels.extend(re.split('[、,]', m[1]))
    affiliation = card.get('affiliation') or ''
    if m := re.match(r'^([\u4e00-\u9fff（）()·]{2,30}?(?:大学(?:（[^）]{1,8}）)?|科学院[^ ·]{2,14}?研究所|研究院|研究所|学院))', affiliation):
        labels.append(m[1])
    labels = [_phrase(label) for label in labels if ACADEMIC.search(label or '')]
    return list(dict.fromkeys(s for s in labels if s and len(bib.papers.key(s)) >= 4))


def query_for(card, family, domain=''):
    name = _phrase(card.get('name'))
    if not name or not (bib.number(card,'A') or bib.number(card,'I') or bib.urls(card) or any(
            bib.papers.doi_of(s.get('url','')) for s in card.get('sources',{}).values())):
        return ''
    technical = next((TITLE[t] for t in card.get('topics', []) if t in TITLE), '')
    if card['kind'] == 'person':
        affiliations = schools(card, family)
        org = next((s for s in affiliations if s.isascii() == name.isascii()), '')
        org = org or next(iter(affiliations), '')
        if domain and re.fullmatch('[a-z0-9-]+(?:[.][a-z0-9-]+)+', domain):
            if name.isascii():
                return f'"{name}" site:{domain} publications'
            return f'"{name}" site:{domain} 研究方向'
        if not org and not technical:
            return ''
        if name.isascii():
            return f'"{name}" {org or technical} publications'.strip()
        return f'"{name}" {org or technical} 个人主页'.strip()
    if card.get('paperGroup') or re.search('项目组|论文团队|论文作者组|对照组|合作团队|个人团队|论文小组', name):
        return ''
    if card['kind'] == 'team' and not re.search('实验室|研究室|研究所|研究中心|学院|laboratory| lab$|研究组', name, re.I):
        return ''
    if card['kind'] not in ('team', 'institution'):
        return ''
    return f'"{name}" {"site:" + domain if domain else "官网"}'.strip()


def source_query(card):
    """Only send public institution names or a title from a cited public work.

    A locally coined project-group name, card description and internal task
    text are never submitted, even when ordinary directory lookup fails.
    """
    sources=bib.sources(card)
    if card.get('kind')=='institution' and card.get('sources'):
        label=_phrase(card.get('name'))
        if label and re.fullmatch(r'[\u4e00-\u9fffA-Za-z（）() .-]{3,78}',label):
            return f'"{label}" 机构官网'
    if card.get('kind')!='team':
        return ''
    for work in card.get('results',[]):
        title=unicodedata.normalize('NFKC',work.get('title','')).strip()
        if (not re.fullmatch(r'[A-Za-z0-9][\w /?+.,():&’–\-]{18,205}',title,re.ASCII)
                or not re.search('[a-zA-Z]{3,}',title)):
            continue
        for k in work.get('sources',[]):
            url=sources.get(k,{}).get('url','')
            if re.match(r'^https://(?:arxiv\.org/(?:abs|html|pdf)/\d{4}\.\d+|doi\.org/10\.|'
                        r'(?:[\w-]+\.)+cern\.ch/)',url):
                return f'"{title}" research group'
    return ''


def _allowed(url):
    return bool(url and sites._eligible(url) and not UNSUITABLE.search(url) and
                not urlsplit(url).query and not re.search(r'\.(?:ppt|doc|pdf|pptx|xls|zip)$',url,re.I))


def search(query):
    cfg, key = analysis_connection.credentials()
    if not key or cfg['base_url'].rstrip('/') not in ('https://api.deepseek.com', 'https://api.deepseek.com/v1'):
        raise ValueError('未配置官方检索连接')
    if not query or len(query)>245:
        raise ValueError('检索线索不符合限制')
    request = Request(SERVICE, data=json.dumps({'query': query, 'count': 12, 'need_content': False}).encode(),
                      headers={'Authorization':'Bearer '+key, 'Content-Type':'application/json',
                               'User-Agent':'AI4S-Academic-Research/1.0'})
    record = {'status': 0, 'count': 0, 'urls': []}
    try:
        with build_opener(_NoRedirect).open(request, timeout=22) as response:
            record['status'] = response.getcode()
            results = json.loads(response.read(2000000)).get('results')
            if not isinstance(results, list):
                raise ValueError()
            record['count'] = len(results)
            # Throw away snippets and raw responses. Only safe public URLs can
            # be followed, with the same checks applied again by the HTML reader.
            for item in results:
                if not isinstance(item, dict):
                    continue
                url = public_url(item.get('url'))
                if _allowed(url) and url not in record['urls']:
                    record['urls'].append(url)
    except HTTPError as exc:
        record['status'] = exc.code
        exc.close()
    except (ValueError, TypeError, AttributeError, OSError, HTTPException):
        record['incomplete'] = True
    return record
