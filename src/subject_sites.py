"""Find and check public homepages, project listings and lab announcements."""
from functools import lru_cache
import json
import re
import unicodedata
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from src import research_subjects, subject_publications as bibliography
from src.judgment_publications import clean, doi_of, key
from src.subject_network import public_url

ACADEMIC = re.compile(r'([a-z0-9-]+\.(?:(?:edu|ac)\.[a-z]{2}|edu))$')
PROFILE = re.compile(r'教授|研究员|副研|讲师|导师|个人简介|代表论文|研究方向|个人主页|师资队伍|'
                     r'\b(prof(?:essor)?|faculty|researcher|publications|ph\.?d|lecturer|research interests)\b', re.I)
LISTING = re.compile(r'招生简章|任前公示|公告|讲座|新闻|获奖|学术报告|招聘公告|会议通知|新闻动态|news release', re.I)
LAB = re.compile(r'实验室|课题组|研究组|团队主页|研究团队|\blab(?:oratory)?\b|research group', re.I)
PERSON_LINK = re.compile(r'个人网[页站]|个人主[页站]|课题组主页|实验室网[站页]|主页地址|研究组主页|'
                         r'home\s?page|personal (?:site|page|website)|(?:lab|group) website', re.I)
PROJECT = re.compile(r'研究项目|科研项目|在研项目|承担项目|重点项目|立项|课题研究|项目验收|结题验收|项目结题|项目启动|'
                     r'(?<![a-z])(?:projects?|grants?|funded research)(?![a-z])', re.I)
EXCLUDE = re.compile(r'参考文献|招标|申报|公示|开放课题|基金指南|申请表|暂行办法|项目管理|填报|申报通知|'
                     r'教改项目|新工科|教育教学|产教融合|征集|教学改革|申请指南|参考资料|参考书目|致谢|基金致谢|'
                     r'acknowledg|retracted|withdrawn|call for|open positions|(?:未|不再|拟|将)承担|'
                     r'(?:未|拟|将|协助)主持|不详|匿名|保密|待定|待批|[xX×*＊]{2}', re.I)
PUBLICATION = re.compile(r'科研成果|研究成果|论文发表|发表论文|代表论文|学术论文|论文成果|^论文$|'
                         r'publications|selected papers|/yjcg/?$', re.I)
_SITES = ('doi.org', 'openalex.org', 'arxiv.org', 'crossref.org', 'orcid.org', 'ieee.org', 'acm.org',
          'sciencedirect.com', 'springer.com', 'semanticscholar.org', 'scopus.com', 'researchgate.net',
          'scholar.google.com', 'cnki.net', 'weixin.qq.com', 'nature.com')


def host(url):
    return urlsplit(url).hostname or ''


def campus(url):
    value = host(url)
    found = ACADEMIC.search(value)
    return found[1] if found else value.removeprefix('www.')


def scoped(url, domain):
    return bool(domain) and (host(url) == domain or host(url).endswith('.' + domain))


def _eligible(url):
    return url and not any(scoped(url, domain) for domain in _SITES)


def _listed(names, text):
    content = key(text)
    return any(k in content for k in names if len(k) >= 4)


def _named(card, text):
    for name in [card['name'], *card.get('aliases', [])]:
        name = name.strip()
        if len(name) < 2:
            continue
        if not name.isascii() and re.search(r'[\u4e00-\u9fff]', name):
            if card.get('kind') == 'person':
                # Do not accept e.g. 张三 as a match for 张三丰 or 欧阳张三.
                left = r'(?:(?<![\u4e00-\u9fff])|(?<=大学)|(?<=学院)|(?<=姓名)|(?<=教师)|(?<=教授))'
                right = r'(?=$|[^\u4e00-\u9fff]|教授|副教授|研究员|老师|博士|讲师|个人主页|课题组|实验室)'
                if re.search(left + re.escape(name) + right, text):
                    return True
            elif name in text:
                return True
        elif len(key(name)) >= 5 and re.search(r'(?<![A-Za-z])' + re.escape(name) + r'(?![A-Za-z])', text, re.I):
            return True
    return False


def _short(text):
    out = ' '.join(unicodedata.normalize('NFKC', text).split())
    out = re.sub(r'(?<=\d)\s+(?=\d{3}\.)', '', out)
    return re.sub(r'\s*([，,:；;])\s*', r'\1', out)


def parse_page(url, binary):
    soup = BeautifulSoup(binary, 'html.parser')
    for el in soup.select('script,style,noscript,template,iframe,svg,input,textarea'):
        el.decompose()
    title = ' '.join(soup.title.stripped_strings)[:190] if soup.title else ''
    if re.search('验证码|安全验证|Access Denied|Not Found|404|没有找到|登录系统|页面不存在|Web Check', title, re.I):
        return
    txt = ' '.join(soup.stripped_strings)[:220000]
    if not title or len(txt) < 40:
        return
    links = {}
    for a in soup.select('a[href]')[:1200]:
        ref = a.get('href', '').strip()
        if not ref or ref.startswith(('#', 'mailto:', 'tel:', 'javascript:')):
            continue
        try:
            target = public_url(urljoin(url, ref))
        except ValueError:
            continue
        if target and target != url:
            label = ' '.join(a.stripped_strings)[:140] or a.get('title', '')[:140]
            if len(label) > len(links.get(target, '')) or target not in links:
                links[target] = label
    for m in re.finditer(r'https?://[\w.-]+(?:/[a-zA-Z0-9_.?/%~=&+#-]*)?', txt):
        label = txt[max(0, m.start() - 22):m.start()]
        if PERSON_LINK.search(label) and (target := public_url(m[0])):
            links[target] = label
    # Keep entry boundaries for project extraction. Only short, public research
    # records with a grant marker and a year can go to the next stage.
    grant_lines = {}
    if re.search(r'基金|课题|科研项目|funding|grants?|NSFC|Principal investigator', txt, re.I):
        for element in soup.select('li, p, tr, dd')[:1300]:
            line = _short(' '.join(element.stripped_strings))
            if not 16 <= len(line) <= 285 or not re.search(r'\b(?:19|20)\d\d|(?:19|20)\d\d年', line):
                continue
            if (EXCLUDE.search(line) or re.search(r'@|https?://|电话|手机|邮箱|电子邮件|通讯作者|联系人|电话|1[3-9]\d{9}', line)
                    or not re.search(r'基金|重点研发|计划项目|科技计划|科研项目|主持|课题|NSFC|NSF |Grant|funded|principal investigator', line, re.I)):
                continue
            grant_lines[line] = True
    return {'url': url, 'title': title, 'text': _short(txt), 'links': links, 'key': key(txt),
            'grants': list(grant_lines)[:35]}


def _page(client, url):
    origin = host(url)
    for _ in range(3):
        result = client.html(url)
        if isinstance(result, bytes):
            return parse_page(url, result)
        if not result:
            return
        url = public_url(urljoin(url, result))
        if not url or host(url).removeprefix('www.') != origin.removeprefix('www.'):
            return


@lru_cache(maxsize=1)
def _portals():
    return json.loads((research_subjects.ROOT / 'resources/ic_faculty_portals.json').read_text(encoding='utf8'))


def _paths(card, root):
    for name in [card['name'], *card.get('aliases', [])]:
        if not re.fullmatch(r'[A-Za-z-]{2,28} [A-Za-z-]{2,20}', name):
            continue
        given, family = name.replace('-', '').split()
        templates = _portals().get(root, [])
        if not templates and root.endswith('.edu.cn'):
            templates = ['https://faculty.' + root + '/{family}{given}/en/index.htm']
        for template in templates:
            url = public_url(template.format(given=given.lower(), Given=given, family=family.lower()))
            if url and scoped(url, root):
                yield url
        break


def _orcid_links(card, info, client):
    """Follow public ORCID page links only after matching a DOI already filed on this card."""
    oid = info.get('orcid')
    if not oid or not info['inst']:
        return []
    data = client.api('https://pub.orcid.org/v3.0/' + oid + '/record')
    if (data.get('orcid-identifier') or {}).get('path') != oid:
        return []
    person = data.get('person') or {}
    name = person.get('name') or {}
    author = ' '.join((name.get(k) or {}).get('value') or '' for k in ('given-names', 'family-name'))
    if key(author) not in bibliography.names(card):
        return []
    works = (data.get('activities-summary') or {}).get('works') or {}
    linked = {doi_of(e.get('external-id-value')) for g in works.get('group') or []
              for e in (g.get('external-ids') or {}).get('external-id') or [] if e.get('external-id-type') == 'doi'}
    old = {doi_of(s.get('url', '')) for s in card.get('sources', {}).values()}
    if not (linked & old) - {''}:
        return []
    return [url for entry in (person.get('researcher-urls') or {}).get('researcher-url') or []
            if (url := public_url((entry.get('url') or {}).get('value'))) and _eligible(url)][:2]


def _organization(card, page):
    """A lab article quoting the host university is not a university homepage."""
    if re.search(r'/(?:page/\d+|(?:[^/]*mobile/)?list/\d+[-\d]*\.html?|list_\d+[\d_]*\.html?)/?$',
                 urlsplit(page.get('url','')).path, re.I):
        return False
    if (ACADEMIC.search(host(page.get('url',''))) and
            urlsplit(page['url']).path in ('','/','/index.html','/index.htm')):
        whole = re.fullmatch(r'(.{2,20}大学)(?:[\u4e00-\u9fff]{2,10}学部_)?'
                             r'([\u4e00-\u9fff]{2,20}学院)(?:（学部）)?',page['title'])
        if whole and key(whole[1]+whole[2])==key(card['name']):
            return True
    title = key(page['title'])
    labels = {n for n in bibliography.names(card) if len(n) >= 4}
    labels.update(key(t) for t in [re.sub(r'^.{2,9}?大学', '', card['name'])] if len(key(t)) >= 8)
    label = next((n for n in sorted(labels, key=len, reverse=True) if n in title), '')
    rest = title.replace(label, '', 1)
    if not label or LISTING.search(page['title']):
        return False
    if rest != '实验室简介' and re.search(r'实验室|学院|研究中心|课题组|研究组|系主页|laboratory|department|lab$', rest, re.I):
        return False
    if (not rest or re.fullmatch(r'(?:首页|主页|官网|官方网站|欢迎访问|简介|实验室简介|学校简介|'
                                 r'研究所简介|about|homepage|home|overview|introduction|网站首页)', rest)):
        return True
    return len(rest) <= 35 and re.search(r'实验室简介|学院简介|机构简介|公司简介|about us', page['title'], re.I)


def profile_title(card, title, url):
    """An author's name in a paper title or coauthor list is not the profile owner."""
    if not title or len(title)>124 or LISTING.search(title) or re.search(
            r'/(?:lwcg|paper|patent|article|xmcg|researchoutput|publication|publications|papers)/.+'
            r'|/content/\d+\.(?:html?|aspx?)$',urlsplit(url).path,re.I):
        return False
    if re.search(r'[;；]|(?:\w+,\s*){3}|doi\.org|论文详情|成果详情|个人简介列表',title,re.I):
        return False
    owner = re.split(r'--\s*(?:中文主页|英文主页|English Homepage|Home)\s*--',title,flags=re.I)[0]
    return _named(card,owner)


def _identity(card, page, known, info, anchors):
    """An unpublished name or a guessed path by itself never establishes identity."""
    if not profile_title(card, page['title'], page['url']) or not PROFILE.search(page['text']):
        return ''
    if page['url'] in anchors and ACADEMIC.search(host(page['url'])) and card.get('recordBasis') != 'bibliographic':
        return '卡片已有的学校或研究机构来源，页面标题与姓名一致'
    official = any(scoped(page['url'], domain) for domain in info.get('facultyDomains', ()))
    if not (_listed(info['orgNames'], page['text']) or official):
        return ''
    matched = [k for k in known if k in page['key']]
    if matched and (len(matched) > 1 or re.search(r'论文|publications|科研成果|代表作', page['text'], re.I)):
        return '姓名、单位和已有论文题名一致'
    if official:
        records = {doi_of(s.get('url')) for s in card.get('sources',{}).values()} - {''}
        if records.intersection(doi_of(url) for url in page['links']):
            return '所在院校教师页、姓名和已收录论文 DOI 一致'
    return ''


def public_candidates(urls, domains, personal):
    """Search hits are navigation hints. Only accept an independently verifiable host."""
    ranked = {}
    for u in urls:
        url = public_url(u)
        if not url or not _eligible(url) or urlsplit(url).query:
            continue
        official = any(scoped(url, d) for d in domains)
        academic = ACADEMIC.search(host(url))
        if not official and not (academic and not domains) and not (personal and scoped(url,'github.io')):
            continue
        if re.search(r'/(?:news|events|notice|notices|journal|daily|zhaopin|press|article|seminar|blog|xwgg|recruit)/',
                     urlsplit(url).path, re.I):
            continue
        score = 4 * int(official) + 2 * int(bool(academic))
        if re.search(r'faculty|teacher|/people/|/~|/%7e|/member|homepage|profile|/person/', url, re.I):
            score += 7
        if not personal and urlsplit(url).path in ('', '/', '/index.htm', '/index.html'):
            score += 10
        ranked[url] = score
        if personal and re.search(r'/(?:publications?|papers?|research|teaching|projects?)(?:\.[a-z]+)?/?$', url, re.I):
            base = urljoin(url.rstrip('/'), './')
            if host(base) == host(url) and urlsplit(base).path not in ('', '/'):
                ranked[base] = score + 1
    return sorted(ranked, key=ranked.get, reverse=True)[:6]


def _source(page, category, basis, parent=''):
    return {'kind': category, 'url': page['url'], 'title': clean(page['title'])[:130],
            'basis': basis, 'via': parent}


def _home_links(page, roots):
    for url, label in page['links'].items():
        if (any(scoped(url, d) for d in roots) and
                (label in ('首页', '主页', 'Home', '网站首页') or PUBLICATION.search(url) and len(label) < 10)):
            yield url


def structured_grants(items, owner):
    """Read labelled English faculty grant entries only with an explicit PI and period."""
    if owner.get('kind') != 'person':
        return
    dates = r'((?:19|20)\d\d(?:[./]\d{1,2})?)\s*[-—–~]\s*((?:19|20)\d\d(?:[./]\d{1,2})?)'
    for item in items:
        line = item['text']
        if EXCLUDE.search(line) or not 30 < len(line) <= 350:
            continue
        # The first field has no delimiter. Split only at a distinguishable
        # sponsor boundary and title, never at a guessed person's name.
        record = re.fullmatch(
            r'(.{8,120}?(?:Committee|University|Foundation|of Science|China|项目\)))\s+'
            r'(.{10,134}?)\s+Duration\s*(?:&|and)\s*Funding:\s*' + dates +
            r',.{1,55}?\s+Status\s*(?:&|and)\s*Role:\s*[●•]?\s*(?:Completed|Ongoing|Active),'
            r'\s*((?:Co-)?Principal Investigator)\s*\((?:(?:Prof|Dr)\.?\s*)?([^()]{3,65})\)', line, re.I)
        if not record:
            continue
        sponsor, name, start, end, role, person = record.groups()
        if key(person) not in bibliography.names(owner) or not re.search(
                '基金|grant|committee|foundation|science fund', sponsor, re.I):
            continue
        def time_tuple(value):
            parts = re.split(r'[./]',value)
            return (int(parts[0]), int(parts[1]) if len(parts)>1 else 1)
        a, b = time_tuple(start), time_tuple(end)
        if a > b or not 1 <= a[1] <= 12 or not 1 <= b[1] <= 12:
            continue
        yield {'title': name, 'role': '共同负责人' if role.lower().startswith('co-') else '项目负责人',
               'period': start + '–' + end, 'sponsor': sponsor, 'source': item['source'], 'proof': line}


def _projects(page, owner, own_profile):
    """Keep quoted project records, not general funding claims or acknowledgments."""
    text = page['text']
    if own_profile:
        yield from structured_grants(({'source':page['url'], 'text':t} for t in page.get('grants', [])), owner)
        # Require a personal project section. Stop at the next non-research section.
        for hit in re.finditer(r'科研项目|研究项目|主持项目|承担项目', text):
            section = re.split(r'教改项目|教学项目|教学成果|代表论文|论文发表|发表论文|科研奖励|获奖情况|'
                               r'招生信息|人才培养|联系方式|个人简历|版权所有', text[hit.end():hit.end() + 3500])[0]
            dates = r'((?:19|20)\d{2}(?:[./年]\d{1,2}月?)?)\s*[-～~至—–]\s*((?:19|20)\d{2}(?:[./年]\d{1,2}月?)?)'
            for item in re.finditer(dates + r'\s*:\s*([^,;。]{7,90}),([^;。]{3,125}?),(主持|参与|负责|项目负责人|课题负责人)(?=$|[。\s,;|])', section):
                start, end, name, sponsor, role = item.groups()
                if (EXCLUDE.search(item[0]) or int(start[:4]) > int(end[:4]) or
                        not re.search('基金|项目|课题|计划|科技局|科技厅|研究所|实验室|科技部|工信部|经费', sponsor)):
                    continue
                yield {'title': name.strip(), 'role': role, 'period': start + '–' + end,
                       'source': page['url'], 'sponsor': sponsor.strip(), 'proof': item[0]}
        if PROJECT.search(page['title']):
            # Being listed on a faculty page does not prove the person was the PI.
            for link, label in page['links'].items():
                entry = re.fullmatch(r'([^:]{3,55}):([^:]{9,75})\(((?:19|20)\d\d[-—~](?:19|20)\d\d)\)', _short(label))
                if (entry and host(link) == host(page['url']) and not EXCLUDE.search(label)
                        and re.search('基金|项目|课题|计划', entry[1])):
                    yield {'title': entry[2], 'role': '主页列出，分工未说明', 'period': entry[3],
                           'source': page['url'], 'sponsor': entry[1], 'proof': label}
    elif PROJECT.search(page['title']) and not EXCLUDE.search(page['title']):
        # A host lab, university, sponsor and contractor may all be different.
        for m in re.finditer(r'[“《]([^”》]{5,74})[”》]\s*\((?:批准号|项目编号|课题编号):([A-Za-z\d-]{5,24})\)'
                             r'([^。；;]{1,180}?)由([^，,。；;]{4,55}?)(牵头承担|承担|主持)'
                             r'[^。;]{0,18}?((?:19|20)\d{2}年(?:\d{1,2}月)?\s*[-—至]\s*(?:19|20)\d{2}年(?:\d{1,2}月)?)', text):
            if key(m[4]) not in bibliography.names(owner) or EXCLUDE.search(m[0]):
                continue
            yield {'title': m[1], 'role': m[5], 'period': m[6], 'source': page['url'],
                   'sponsor': '批准号 ' + m[2], 'proof': m[0]}


def _lab_news(page, owner, verified_hosts):
    """An institute press release is a source in its own right, not a DOI record."""
    if host(page['url']) not in verified_hosts or not re.search(r'录用|接收|发表', page['title']):
        return []
    body = page['text'].split('字体大小')[-1]
    before = body.split('《')[0][-240:]
    if not _named(owner, before) or not re.search(r'论文|文章', before) or EXCLUDE.search(before):
        return []
    return [{'title': title.strip(), 'source': page['url'],
             'label': page['title'].split('----')[0][:92]}
            for title in re.findall(r'《\s*([A-Za-z][^<>《》]{25,175})\s*》', body)
            if re.search(r'\b(?:RTL|EDA|circuit|chiplet|wafer|FPGA|testability|partitioning|'
                         r'architecture|hardware|accelerator|chip|processor|simulation)\b', title, re.I)]


def discover(card, info, client):
    """Follow outward links in priority order; verification is independent of link ranking."""
    personal = card['kind'] == 'person'
    known = bibliography.titles(card) | set(info.get('additionalTitles', []))
    anchors = [u for u in bibliography.urls(card) if _eligible(u)]
    homepage = info.get('homepage')
    roots = {campus(u) for u in anchors}
    if homepage:
        roots.add(campus(homepage))
    pending, visited, pages = {}, set(), {}
    sites, projects, news = [], {}, {}
    approved, lab_hosts = {}, set()
    via = {}
    profile_roots = set()
    candidates = set()
    portal_domain = campus(homepage) if homepage else ''
    def offer(url, priority, kind, parent=''):
        if (not url or url in visited or not _eligible(url) or
                url in pending and pending[url][0] >= priority):
            return
        pending[url] = (priority, kind, parent)

    def add_site(page, kind, reason, parent=''):
        url = page['url']
        if url in approved:
            return
        approved[url] = kind
        sites.append(_source(page, kind, reason, parent))
        if kind in ('实验室官网', '机构官网', '团队官网'):
            lab_hosts.add(host(url))
        if kind == '个人主页':
            profile_roots.add(host(url))

    for url in anchors[:4]:
        offer(url, 94, '已有来源')
    for idx, url in enumerate(public_candidates(info.get('publicProfiles', ()), info.get('facultyDomains', ()), personal)):
        offer(url, 96 - min(idx, 5), '搜索线索')
    # Revisit earlier discoveries as leads. They must pass the same checks
    # again and do not become manual identity citations.
    for previous in card.get('publicProfile', {}).get('sites', []):
        if personal and previous['kind'] != '个人主页':
            continue
        if url := public_url(previous['url']):
            offer(url, 91, '上次主页')
    if personal:
        if portal_domain:
            for idx, u in enumerate(_paths(card, portal_domain)):
                offer(u, 92 - idx * 8, '教师门户')
        try:
            for url in _orcid_links(card, info, client):
                offer(url, 90, '作者标识')
        except bibliography.INVALID:
            pass
    elif homepage and (bibliography.number(card, 'I') or info.get('direct')):
        offer(homepage, 93, '机构网站')
    if not personal:
        for u in anchors[:3]:
            if ACADEMIC.search(host(u)):
                offer('https://' + host(u) + '/', 90, '官网首页', u)
    if personal and not anchors and homepage:
        offer(homepage, 26, '机构网站')
    while pending and len(visited) < 16 and '网站' not in client.capped and '网站' not in client.limited:
        url = max(pending, key=lambda u: pending[u][0])
        _, kind, parent = pending.pop(url)
        visited.add(url)
        try:
            page = _page(client, url)
        except (ValueError, LookupError, TypeError, AttributeError, RecursionError):
            continue
        if not page:
            continue
        url = page['url']
        if url in pages:
            continue
        visited.add(url)
        pages[url] = page
        via[url] = parent
        if personal:
            reason = _identity(card, page, known, info, anchors)
            if (not reason and kind == '教师页面' and parent in anchors and ACADEMIC.search(host(parent))
                    and card.get('recordBasis') != 'bibliographic' and profile_title(card, page['title'], url)
                    and PROFILE.search(page['text']) and not LISTING.search(page['title'])
                    and campus(url) == campus(parent)):
                reason = '卡片已核实的学校或研究机构成员目录直链，教师页与姓名一致'
            if (not reason and parent in approved and approved[parent] == '个人主页'
                    and host(parent) == host(url) and kind == '科研项目' and _named(card, page['title'])):
                reason = '已核实个人主页的项目清单'
            if reason and kind != '科研项目':
                add_site(page, '个人主页', reason, parent)
            if reason:
                for record in _projects(page, card, True):
                    projects.setdefault(key(record['title']), record)
                if hasattr(client, 'project_evidence'):
                    client.project_evidence(page, card)
            if profile_title(card, page['title'], url) and PROFILE.search(page['text']):
                candidates.add(url)
                for link, label in page['links'].items():
                    if PERSON_LINK.search(label) or LAB.search(label) and len(label) < 85:
                        if (reason or any(scoped(link, d) for d in roots)):
                            offer(link, 100, '主页外链', url)
                    elif reason and PROJECT.search(label) and not EXCLUDE.search(label) and host(link) == host(url):
                        offer(link, 97, '科研项目', url)
                    elif reason and PUBLICATION.search(label) and host(link) == host(url):
                        offer(link, 78, '论文清单', url)
            if kind == '主页外链' and reason and parent in candidates and parent not in approved:
                # The university's directory link and the downstream publications
                # tie the same person to that page, including romanized names.
                if (scoped(parent, portal_domain) or any(scoped(parent,d) for d in info.get('facultyDomains', ()))) and _listed(info['orgNames'], pages[parent]['text']):
                    add_site(pages[parent], '个人主页', '学校教师页直链至已核实的个人主页')
            if kind == '主页外链' and parent in approved and LAB.search(page['title']):
                if _named(card, page['text'][:900]) and _listed(info['orgNames'], page['text']):
                    add_site(page, '实验室官网', '由个人主页链接，实验室页面同时列明姓名和单位', parent)
                else:
                    for link, label in page['links'].items():
                        if host(link) == host(url) and re.fullmatch(r'团队|成员|课题组成员|研究团队|(?:our )?(?:team|people|members)', label, re.I):
                            offer(link, 101, '成员页', url)
            if (kind == '成员页' and parent in pages and via[parent] in approved and
                    _listed(info['orgNames'], pages[parent]['text']) and _named(card, page['text'][:2200]) and
                    re.search('教师|教授|导师|研究员|faculty|principal investigator|professor', page['text'][:2200], re.I)):
                add_site(pages[parent], '实验室官网', '个人主页直链，团队页和成员页核对到院校与本人', via[parent])
                sites[-1]['memberUrl'] = url
            if not profile_roots and (kind in ('机构网站', '院系目录', '教师目录') or url in anchors):
                for link, label in page['links'].items():
                    if not any(scoped(link, d) for d in roots):
                        continue
                    if _named(card, label):
                        offer(link, 89, '教师页面', url)
                    elif re.fullmatch(r'师资队伍|全体教师|教研人员|教师主页|faculty|people|院系设置|学院设置|院系导航', label, re.I):
                        offer(link, 49, '教师目录', url)
                    elif (kind == '教师目录' and re.search(r'微电子|集成电路|计算机|电子工程|电子科学', label) and len(label) < 25):
                        offer(link, 43, '院系目录', url)
                    elif kind == '教师目录' and label in ('下页', '下一页', 'Next'):
                        offer(link, 38, '教师目录', url)
        else:
            if (_organization(card, page) and (url in anchors or _named(card, page['text']) or
                    bibliography.number(card, 'I') and url == homepage)):
                label = '实验室官网' if LAB.search(card['name']) else ('团队官网' if card['kind'] == 'team' else '机构官网')
                add_site(page, label, '核对已有官方出处和页面名称' if url in anchors else '核对机构名称与官网来源', parent)
            if kind != '成果报道':
                for link in _home_links(page, roots):
                    offer(link, 88, '官网栏目', url)
                for link, label in page['links'].items():
                    if not any(scoped(link, d) for d in roots) or EXCLUDE.search(label):
                        continue
                    if key(label) in bibliography.names(card) and urlsplit(link).path in ('', '/', '/index.htm'):
                        offer(link, 99, '机构官网', url)
                    elif PROJECT.search(label):
                        offer(link, 98, '项目公告', url)
                    elif PUBLICATION.search(label) or re.search(r'/yjcg/?$', link) or label in ('科学研究', '科研工作'):
                        offer(link, 87, '成果栏目', url)
                    elif re.search('录用|论文被|成果发表于|科研进展', label):
                        offer(link, 71, '成果报道', url)
                    elif label in ('实验室简介', '机构简介', '学校简介', 'About us'):
                        offer(link, 72, '机构简介', url)
            for record in _projects(page, card, False):
                # A checked card citation can point to a subordinate lab's site.
                if host(url) in {host(anchor) for anchor in anchors} or host(url) in lab_hosts:
                    projects.setdefault(key(record['title']), record)
    if not personal:
        for page in pages.values():
            for notice in _lab_news(page, card, lab_hosts):
                if key(notice['title']) not in known:
                    news.setdefault(key(notice['title']), notice)
    # Prefer a real home page to a redundant "about" subpage on the same site.
    unique = {}
    for item in sorted(sites, key=lambda x: (len(urlsplit(x['url']).path), x['url'])):
        unique.setdefault((item['kind'], host(item['url']).removeprefix('www.')), item)
    facts = [page['key'] for url, page in pages.items() if url in approved or via[url] in approved]
    return {'sites': list(unique.values())[:6], 'projects': list(projects.values())[:8],
            'notices': list(news.values())[:4], 'pages': len(pages)}, facts
