"""Bounded public university directory, lab and personal-page discovery."""
import base64
from concurrent.futures import ThreadPoolExecutor
from ipaddress import ip_address
import re
import socket
import time
from urllib.parse import urljoin, urlsplit, urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request

from bs4 import BeautifulSoup


def _key(value):
    return re.sub(r'[\W_]', '', value.casefold())


def _local(url, domain):
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ''
        return (parsed.scheme == 'https' and parsed.netloc.lower() == host and
                bool(re.fullmatch(r'[a-z0-9.-]+', host)) and
                (host == domain or host.endswith('.' + domain)) and len(url) < 500)
    except ValueError:
        return False


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _read(url, domain):
    if not _local(url, domain):
        return
    try:
        host = urlsplit(url).hostname
        if not all(ip_address(item[4][0]).is_global for item in socket.getaddrinfo(host, 443)):
            return
        request = Request(url, headers={'User-Agent': 'AI4S-Academic-Research/1.0'})
        with build_opener(_NoRedirect).open(request, timeout=5) as response:
            if response.headers.get_content_type() != 'text/html':
                return
            html = response.read(1_200_000)
            charset = response.headers.get_content_charset() or 'utf-8'
        soup = BeautifulSoup(html.decode(charset, 'replace'), 'html.parser')
        for node in soup.select('script, style, noscript, template'):
            node.decompose()
        title = soup.title.get_text(' ', strip=True) if soup.title else ''
        forms = [urljoin(url, f['action']) for f in soup.select('form[action]')
                 if f.select_one('input[name=tsites_search_content]')]
        links = []
        for link in soup.select('a[href]'):
            href = link['href'].strip()
            if href.startswith(('#', 'javascript:', 'mailto:')):
                continue
            target = urljoin(url, href).split('#')[0].replace('http://', 'https://', 1)
            if _local(target, domain) and not re.search(r'login|logout|download|\.(pdf|jpg|zip|docx?)$', target, re.I):
                links.append((link.get_text(' ', strip=True)[:100], target))
        return {'url': url, 'title': title[:180], 'text': soup.get_text(' ', strip=True),
                'links': links, 'search': forms[0] if forms else ''}
    except (OSError, ValueError, LookupError, UnicodeError):
        return


def _variants(name):
    return {name.casefold(), ' '.join(reversed(name.casefold().split()))}


def _inspect(page, row, paper):
    text = page['text']
    names = _variants(row['name'])
    name_pattern = r'(?<![a-z])(?:' + '|'.join(re.escape(n) for n in names) + r')(?![a-z])'
    named = bool(re.search(name_pattern, text, re.I))
    own = bool(re.search(name_pattern, page['title'], re.I))
    doi = re.search(re.escape(paper['doi']) + r'(?![\w/-])', text, re.I)
    full = len(_key(paper['title'])) >= 32 and _key(paper['title']) in _key(text)
    if not named and not (doi or full):
        return
    field = re.search(r'(?:School/Department|Affiliation|Department|所在单位|所在院系|所属院系|单位)\s*[:：]\s*'
                      r'((?:School|College|Department|Institute|Laboratory) of [a-zA-Z &,-]{2,85}?'
                      r'|[a-zA-Z -]{2,32} (?:College|Laboratory) of [a-zA-Z -]{2,55}?'
                      r'|[\u4e00-\u9fff]{2,32}(?:学院|实验室|研究所|课题组|学系))'
                      r'(?=\s+(?:Education|Position|Degree|Title|Business|Research|Contact|Email|Phone|Name|[A-Z][a-z]+:)|[\u4e00-\u9fff]|[。;；|]|$)',
                      text, re.I)
    unit = field[1].strip() if field else ''
    # An index, a coauthor's CV or a cited reference cannot establish membership.
    publications = re.search(r'Publications|Selected Papers|科研成果|发表论文|代表论文|论文成果', text, re.I)
    attributed = any(publications and publications.end() < m.start()
                     and re.search(name_pattern, text[max(publications.end(), m.start()-240):m.start()], re.I)
                     and re.search(re.escape(paper['doi']) + r'(?![\w/-])', text[m.end():m.end()+350], re.I)
                     for m in re.finditer(re.escape(paper['title']), text, re.I))
    # A lab page must identify the person explicitly in a member field.
    member = re.search(r'(?:成员姓名|Member name|Principal Investigator|课题组负责人)\s*[:：]\s*' + name_pattern, text, re.I)
    lab = re.search(r'(?:实验室|课题组|研究组|\blab(?:oratory)?\b)', page['title'], re.I)
    confirmed = bool((own or (member and lab)) and unit and publications and doi and full and attributed and
                     publications.start() < doi.start() and not re.search(r'参考文献|\bReferences\b', text[:doi.start()], re.I))
    if confirmed:
        note = '高校页面明确列出院系、作者、题名及 DOI'
    elif named and not (doi or full):
        note = '姓名相符，页面未见目标论文题名或 DOI，未合并'
    else:
        note = '论文与个人归属缺少直接关联，待核实'
    return {'url': page['url'], 'title': page['title'], 'unit': unit if own or confirmed else '',
            'confirmed': confirmed, 'note': note}


def _crawl(domain, entries):
    root = 'https://www.' + domain + '/'
    faculty = 'https://faculty.' + domain + '/'
    seen, pages, failures = set(), [], []
    deadline = time.monotonic() + 27
    def visit(items):
        chosen = {}
        for kind, url in items:
            if url not in seen and _local(url, domain) and len(seen) < 24:
                seen.add(url)
                chosen[url] = kind
        if not chosen or time.monotonic() >= deadline:
            return
        with ThreadPoolExecutor(max_workers=4) as pool:
            for url, page in zip(chosen, pool.map(lambda u: _read(u, domain), chosen)):
                if page and page['text'] and not re.search('验证码|Access Denied|404 Not Found|页面不存在', page['title'], re.I):
                    pages.append({**page, 'kind': chosen[url]})
                else:
                    failures.append(url)
    visit([('学校官网', root), ('教师门户', faculty)])
    names = sorted({n for _, row in entries for n in _variants(row['name'])})
    words = list(dict.fromkeys(w for paper, _ in entries for w in re.findall(
        r'\b[A-Z][A-Z0-9]{2,10}\b', re.sub(r'\bPCI(?:\s*Express|-?e)\b', 'PCIE', paper['title'], flags=re.I))))
    links = [(label, url) for page in pages for label, url in page['links']]
    dirs = [('院系目录', url) for label, url in links if label in ('学院设置', '科研机构', '院系设置', '院系导航', '实验室')]
    labs = [('实验室与团队', url) for label, url in links if re.search('团队主页|芯片|集成电路|微电子|FPGA', label)
            and re.search('实验室|课题组|团队主页', label)]
    # A romanized path only discovers candidates. It never contributes to identity proof.
    candidates = [('教师个人页', faculty + n.replace(' ', '') + '/en/') for n in names
                  if re.fullmatch('[a-z ]{4,48}', n)]
    queries = []
    for page in pages:
        if page['search'] and page['kind'] == '教师门户':
            for word in [*names[:2], *words[:2]]:
                params = urlencode({'_tsites_search_current_language_': 'zh_CN',
                                    'tsites_search_content': base64.b64encode(word.encode()).decode()})
                queries.append(('校内检索', page['search'] + ('&' if '?' in page['search'] else '?') + params))
    visit(candidates[:4] + list(dict.fromkeys(dirs))[:3] + queries[:4] + list(dict.fromkeys(labs))[:3])
    for _ in range(3):
        ranked = {}
        for page in pages:
            for label, url in page['links']:
                if url in seen:
                    continue
                if (any(n in label.casefold() for n in names)
                        or any(n.replace(' ', '') in url.lower() for n in names)
                        and (label in ('中文', 'English') or page['kind'] == '校内检索')):
                    score, kind = 10, '教师个人页'
                elif any(w in re.sub(r'PCI[\s-]*(?:EXPRESS|E)', 'PCIE', label.upper()) for w in words):
                    score, kind = 9, '成果页'
                elif page['kind'] in ('实验室与团队', '教师个人页') and re.search('论文发表|发表论文|著作论文|Publications|研究成员|课题组成员', label, re.I):
                    score, kind = 6, '团队与成果'
                elif re.search('集成电路设计|集成系统|微电子与|芯片设计|硬件加速', label):
                    score, kind = 9, '实验室与团队'
                elif page['kind'] == '院系目录' and re.search('集成电路|微电子|信息科学|计算机|电子工程|半导体|通信技术|芯片', label) and len(label) < 35:
                    score, kind = (8 if '集成电路' in label or '信息科学' in label else 6), '实验室与团队' if '实验室' in label else '学院与研究院'
                elif label in ('科研团队与导师', '研究室与平台', '科研团队', '科研平台', '导师团队', '实验室'):
                    score, kind = 8, '实验室与团队'
                else:
                    continue
                ranked[url] = (score, kind)
        visit([(kind, url) for url, (_, kind) in sorted(ranked.items(), key=lambda x: -x[1][0])[:4]])
    for paper, row in entries:
        matches = []
        for page in pages:
            if page['kind'] == '校内检索' or not (hit := _inspect(page, row, paper)):
                continue
            if not any(m['url'].removesuffix('index.htm') == hit['url'].removesuffix('index.htm')
                       and m['confirmed'] == hit['confirmed'] for m in matches):
                matches.append(hit)
        row['campus'] = {'domain': domain, 'failed': len(failures), 'matches': matches,
                         'pages': [{'title': p['title'], 'url': p['url'], 'kind': p['kind']} for p in pages]}
        confirmed = [hit for hit in matches if hit['confirmed']]
        if (len(confirmed) == 1 and not row.get('orcidConflict') and
                (not row.get('unitVerified') or _key(confirmed[0]['unit']) in _key(row['unit']))):
            hit = confirmed[0]
            row.update(profile={'url': hit['url'], 'basis': hit['note'], 'affiliation': hit['unit']},
                       campusId=hit['url'], unitVerified=True)
            row.pop('pending', None)
        elif confirmed:
            row['pending'] = '已找到论文与署名，仍需核对作者标识或院系是否一致'
        elif matches:
            row['pending'] = '校内同名或相关页面未能唯一证明作者、院系与论文的关系'
        elif not pages:
            row['pending'] += '；学校网页暂不可用'


def supplement(reports, get_json):
    schools = {}
    for paper in reports:
        if paper.get('pending'):
            continue
        for row in paper['people']:
            if row.get('pending') and row.get('schoolId'):
                schools.setdefault(row['schoolId'], []).append((paper, row))
    def run(pair):
        school_id, entries = pair
        try:
            school = get_json('https://api.openalex.org/institutions/' + school_id)
            host = urlsplit(school['homepage_url']).hostname or ''
            domain = host.removeprefix('www.')
            if (school['country_code'] != 'CN' or not re.fullmatch(r'[a-z0-9-]+\.edu\.cn', domain)
                    or school['id'].split('/')[-1] != school_id):
                raise ValueError()
            valid = [(p, r) for p, r in entries if _key(school['display_name']) in
                     {_key(part) for part in r['unit'].split(',')}]
            if valid:
                _crawl(domain, valid)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            for _, row in entries:
                row['campus'] = {'warning': '无法确认高校官方域名或读取站点', 'pages': [], 'matches': []}
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run, list(schools.items())[:3]))
