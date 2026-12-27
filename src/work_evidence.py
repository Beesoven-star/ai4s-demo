"""Read-only view of acquisition status. Public files, not server cache paths."""
from __future__ import annotations

from urllib.parse import urlsplit

from src import paper_text
from src.work_fetch import clean_url
from src.work_inventory import GRADES

_METHODS = {
    'existing': '与资料库里已有的论文版本一致',
    'structured': '出版标识与题名一致，按期刊原始章节定位',
    'title': '题名与论文首页一致',
    'publisher_title': '采用出版方登记题名核对原文',
    'doi_authors': 'PDF 字形差异，已交叉核对出版编号和作者',
    'subtitle_authors': '题名存在版本差异，长副题一致且已核对至少两位署名作者',
}

_NAMES = {
    'local': '已有公开题录，未重复外查', 'project_unverified': '论文未找到项目标识',
    'citation_conflict': '报道引用的标识与题名不一致', 'title_unverified': '正文题名未核准', 'doi_conflict': '标识不一致', 'xml_unverified': '结构化版本身份待核',
    'authors_unverified': '作者未核准', 'edition_mismatch': '版本不一致', 'title_conflict': '题名冲突',
    'digest_mismatch': '校验值不一致', 'identity_unverified': '身份待核', 'program': '议程或目录',
    'bad_archive': '压缩包未通过检查', 'restricted': '来源不在允许范围', 'redirect_blocked': '跳转地址未通过检查',
    'http_401': '需登录', 'http_403': '访问受限', 'http_404': '未找到页面', 'http_429': '访问频率受限',
    'http_202': '未返回文件', 'challenge': '需交互验证', 'throttled': '稍后重试', 'network': '连接失败',
    'timeout': '访问超时', 'tls': '站点证书未通过验证', 'dns': '域名暂不可达', 'empty': '页面无可读正文',
    'oversize': '超过自动下载上限', 'uncached': '待联网核对', 'incomplete': '页数不足',
    'deferred': '下批继续', 'ok': '已取得', 'unreadable': '文件无法解析', 'unsupported': '文件类型暂不支持',
    'no_body': '未识别可核实的正文片段', 'not_article': '缺论文正文结构', 'unclassified': '材料类型待核',
    'truncated': '文件不完整', 'encoding': '编码暂不支持', 'redirect_loop': '跳转过多',
}


def assets(r, kind):
    return [a for a in r.get('assets', ()) if a['kind'] == kind and a.get('state') == 'verified']


def status(r):
    if r['grade'] == 'profile':
        candidates = sum(a['kind'] == 'candidate' for a in r['assets'])
        return 'profile', (f'{candidates} 条候选论文，团队归属待核' if candidates else '暂未发现可核实的候选论文')
    if r.get('withdrawn'):
        return 'hold', '登记信息显示撤回，暂停采用'
    if r.get('stale') or r.get('error'):
        return 'retry', '材料待重新核验'
    if r.get('ambiguous'):
        return 'conflict', '存在多份可能的正文，需要核对'
    if r.get('document'):
        if r.get('coverage') != 'full':
            return 'partial', '仅部分页面可读'
        return 'full', {'base': '原库已关联', 'acquired': '采集并核验正文', 'alias': '核验后复用已有正文'}.get(
            r.get('origin'), '已关联正文')
    issues = {x.get('issue') or x['state'] for x in r.get('attempts', ())}
    for reason in ('citation_conflict', 'doi_conflict', 'identifier_mismatch', 'edition_mismatch', 'title_conflict', 'title_unverified',
                   'authors_unverified', 'xml_unverified', 'unreadable', 'no_body', 'digest_mismatch'):
        if reason in issues:
            return 'conflict', _NAMES.get(reason, '正文身份待核')
    if any(a.get('full') for a in assets(r, 'structured')):
        return 'structured', '取得结构化正文，尚无可逐页引用的版本'
    main = [a for a in r['attempts'] if a['via'] in ('source', 'publisher', 'publisher_pdf', 'openalex',
                                                       'preprint', 'citation', 's2', 'pmc', 'public_title')]
    for label in ('challenge', 'http_401', 'http_403', 'timeout', 'tls', 'http_429', 'http_202',
                  'redirect_blocked', 'network', 'http_503', 'http_404', 'oversize', 'deferred', 'uncached'):
        if any((a.get('issue') or a['state']) == label for a in main):
            # Missing bibliography metadata is not a publisher access failure.
            if label in ('http_404', 'http_202', 'http_403') and not any(
                    a['via'] != 'openalex' and a['state'] == label for a in main):
                continue
            return 'retry', _NAMES.get(label, '来源暂不可读') + '，未核到正文'
    if r.get('identifiers'):
        return 'metadata', '已核出版记录，未发现可核验的开放正文'
    if any(a['kind'] in ('code', 'reproduction') for a in r['assets']):
        return 'resource', '找到代码或复现入口，未核到论文正文'
    return 'source', '现有来源未指向可核验的单篇正文'


def summary(r):
    state, reason = status(r)
    return {**{k: r.get(k) for k in ('key', 'name', 'title', 'url', 'domestic', 'grade', 'document',
            'coverage', 'origin', 'checked', 'next', 'retained', 'articleUrl')},
            'state': state, 'reason': reason, 'files': len(assets(r, 'supplement')),
            'identifiers': r.get('identifiers', []),
            'projectPapers': r.get('projectPapers', []), 'contributionIndex': r.get('contributionIndex', []),
            'leads': sum(a['kind'] == 'candidate' for a in r.get('assets', ())),
            'acceptance': len(assets(r, 'acceptance')), 'roles': len({v['name'] for v in r.get('credits', [])}),
            'resources': sum(a['kind'] in ('code', 'reproduction') for a in r.get('assets', [])),
            'attemptCount': len(r.get('attempts', []))}


def tally(rows):
    return dict(total=len(rows), teams=len({r['subject'] for r in rows}),
                full=sum(r.get('coverage') == 'full' for r in rows),
                linked=sum(bool(r.get('document')) for r in rows),
                missing=sum(not r.get('document') for r in rows),
                missingWithId=sum(not r.get('document') and bool(r.get('identifiers')) for r in rows),
                leads=sum(a['kind'] == 'candidate' for r in rows for a in r.get('assets', ())),
                withLeads=sum(any(a['kind'] == 'candidate' for a in r.get('assets', ())) for r in rows),
                acquired=sum(r.get('origin') == 'acquired' for r in rows),
                alias=sum(r.get('origin') == 'alias' for r in rows),
                files=sum(bool(assets(r, 'supplement')) for r in rows),
                distinctFiles=len({a['sha'] for r in rows for a in assets(r, 'supplement')}),
                acceptance=sum(bool(assets(r, 'acceptance')) for r in rows),
                projectWorks=sum(bool(r.get('projectPapers')) for r in rows),
                projectTexts=len({p['document'] for r in rows for p in r.get('projectPapers', ()) if p['document']}),
                previewWorks=sum(bool(r.get('contributionIndex')) for r in rows),
                roles=sum(bool(r.get('credits')) for r in rows),
                resources=sum(any(a['kind'] in ('code', 'reproduction') for a in r['assets']) for r in rows))


def _scope(r, area):
    if area == 'profiles':
        return r['grade'] == 'profile'
    return r['grade'] in GRADES and (area == 'all' or r['domestic'])


def search(lib, query='', mode='', area='domestic', offset=0, limit=12):
    items = [v for v in lib.collection.values() if _scope(v, area)]
    stats = tally(items)
    needles = [paper_text.title_key(v) for v in query.split() if v][:8]
    results = []
    for row in items:
        if needles:
            doc = lib.docs.get(row.get('document'), {})
            index = paper_text.title_key(' '.join([row['name'], row['title'], row['url'], doc.get('title', ''),
                *row.get('identifiers', []), *(s['name'] for s in row.get('credits', [])),
                *(s['name'] for s in doc.get('credit', {}).get('people', [])),
                *(p['title'] + ' ' + p['doi'] for p in row.get('projectPapers', [])),
                *(a['doi'] + ' ' + ' '.join(f['name'] for f in a['files'])
                  for p in row.get('projectPapers', []) for a in p.get('archives', [])),
                *(v['name'] for p in row.get('contributionIndex', []) for v in p['people']),
                *(s.get('title', '') for s in row.get('assets', [])),
                *(s.get('source', '') for s in row.get('assets', []) if s['kind'] == 'candidate'),
                *(v['name'] for a in assets(row, 'supplement') for v in a.get('entries', []))]))
            if not all(n in index for n in needles):
                continue
        item = summary(row)
        if mode == 'missing' and item['document'] or mode == 'full' and item['coverage'] != 'full':
            continue
        if mode in ('numbered', 'unresolved') and (
                item['document'] or bool(item['identifiers']) != (mode == 'numbered')):
            continue
        if mode in ('roles', 'files', 'acceptance', 'resources', 'leads') and not item[mode]:
            continue
        if mode == 'project' and not item['projectPapers'] or mode == 'preview' and not item['contributionIndex']:
            continue
        if mode == 'added' and item['origin'] not in ('alias', 'acquired'):
            continue
        results.append(item)
    results.sort(key=lambda v: (not v['files'], not v['roles'], not v['document'], v['name'], v['title']))
    if area == 'profiles':
        results.sort(key=lambda item: -item['leads'])
    from src.work_sync import enabled
    meta = lib.collection_info
    return dict(stats=stats, total=len(results), offset=offset, results=results[offset:offset+limit],
                state=meta.get('state', 'pending'), updated=meta.get('updated'), automatic=enabled(),
                remaining=max(0, int(meta.get('registered', 0))-len(lib.collection)))


def _public_asset(asset):
    return {k: v for k, v in asset.items() if k in (
        'kind', 'sha', 'size', 'format', 'checked', 'state', 'source', 'title', 'package', 'files', 'entries', 'sheets',
        'range', 'publicationUrl',
        'dataFiles', 'roleCount', 'conclusion', 'full', 'via', 'url', 'authorCount', 'excerpt', 'excerpts', 'characters')
        and (k not in ('source', 'url', 'publicationUrl') or clean_url(v))}


def detail(row):
    attempts = []
    for a in row['attempts']:
        if not clean_url(a.get('url')):
            continue
        state = a.get('issue') or a['state']
        attempts.append(dict(host=urlsplit(a['url']).hostname, via=a['via'], url=a['url'],
                             label=_NAMES.get(state, '未成功获取' + (' · ' + state[5:] if state.startswith('http_') else '')),
                             state=state, checked=a.get('checked')))
    return {**summary(row), 'attempts': attempts,
            'method': _METHODS.get(row.get('method'), ''), 'citations': row.get('citations', []),
            'credits': row.get('credits', []), 'assets': [_public_asset(a) for a in row['assets']]}


def article_extras(lib, doc):
    objects = {}
    roles = {}
    for entry in lib.collection.values():
        if entry.get('document') != doc['id']:
            continue
        for a in entry['assets']:
            if a.get('state') == 'verified' and a['kind'] not in ('structured',):
                objects[a['sha']] = _public_asset(a)
        for v in entry.get('credits', []):
            if v['via'] != 'pdf':
                roles.setdefault((v['name'], v['role']), v)
    return dict(materials=list(objects.values()), declarations=list(roles.values()))
