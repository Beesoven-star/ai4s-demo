"""Extract review candidates from public award registers. No write access to cards.

Run after collect_ic_project_funding.py. Without --fetch, reuse cached documents only.
Out-of-domain, incomplete and unconfirmed candidates are never importable as awards.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.collect_ic_project_funding import read, save, public_get
from scripts.ic_preview_server import configure_environment
from src import research_subjects as store, subject_projects as projects

NMDC = 'https://www.nmdc.ac.cn/dcs/front/project/list'
RGC = 'https://www.ugc.edu.hk/eng/rgc/funding_opport/{}/funded_research.html'
AWARD = re.compile(r'(?:^|/)funded_research/list_award_e(20\d\d)\.html$')
DETAIL = re.compile(r'/dcs/front/project/view\?id=[0-9a-f]{32}$')
CIRCUITS = re.compile(
    r'芯[片粒]|集成电路|射频前端|逻辑电路|数字电路|加速器设计|光电集成|集成光|微电子|纳米电子|功率器件|'
    r'片上|芯上|硅光|存储器|存算|忆阻|阻变|处理器|硬件|晶圆|封装|晶体管|光刻|硅片|集成器件|'
    r'近似计算|计算架构|电子器件|半导体|设计自动化|异质集成|光子集成|光互连|神经形态计算|'
    r'\b(?:VLSI|SoC|CMOS|EDA|ASIC|HBM|SRAM|DRAM|FPGA|RTL|GPU|RISC.?V|MOSFET|FinFET)\b|'
    r'semiconductor|integrated circuits?|electronic design|chiplet|on[- ]chip|silicon photonic|'
    r'chip[- ]scale|microprocessor|in.memory computing|hardware accelerat|circuit (?:design|synthesis)', re.I)
NOT_IC = re.compile(r'液滴芯片|细胞芯片|芯片实验室|疾病|芯片.*试剂|芯片.*测序|微阵列|细胞阵列芯片|干细胞分化|'
                    r'\bbiochip|lab.on.a.chip|microfluid|基因芯片|细胞培养', re.I)


def related(text):
    return bool(CIRCUITS.search(text) and not (NOT_IC.search(text) or projects.OTHER_CHIP.search(text)))


class Documents:
    """Use fixed public endpoints, TLS, no redirects, no login, and local SHA receipts."""

    def __init__(self, folder, fetch):
        self.folder, self.fetch = folder, fetch
        self.blocked = set()
        self.last = {}
        self.counts = Counter()

    def get(self, url, group):
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.netloc not in ('www.nmdc.ac.cn', 'www.ugc.edu.hk')
                or parsed.fragment or not parsed.path.startswith(('/dcs/front/project/', '/eng/rgc/', '/chs/rgc/'))):
            raise ValueError('只允许公开名录或项目详情页')
        file = self.folder / 'docs' / sha256(url.encode()).hexdigest()
        if file.is_file():
            self.counts['cached'] += 1
            return BeautifulSoup(file.read_bytes().decode('utf-8', 'replace'), 'html.parser')
        if not self.fetch or parsed.netloc in self.blocked or (self.folder / 'pause-lists').exists():
            self.counts['not_checked'] += 1
            return None
        delay = self.last.get(parsed.netloc, 0) + 1.1 - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        record = dict(url=url, group=group, timestamp=datetime.now().isoformat(timespec='seconds'),
                      status=-1, bytes=0, sha='', note='')
        body = b''
        try:
            status, _, response = public_get(url)
            record['status'] = status
            if status == 200:
                if b'<html' not in response.lower():
                    raise ValueError('非 HTML 名录')
                body = response
            elif status in (401, 403, 429) or status >= 500:
                self.blocked.add(parsed.netloc)
        except (ValueError, OSError) as err:
            record.update(status=-1, note=type(err).__name__)
            self.blocked.add(parsed.netloc)
        self.last[parsed.netloc] = time.monotonic()
        if body:
            file.parent.mkdir(exist_ok=True, parents=True)
            temp = file.with_suffix('.part')
            temp.write_bytes(body)
            temp.replace(file)
            record.update(bytes=len(body), sha=sha256(body).hexdigest())
        self.counts[str(record['status'])] += 1
        with (self.folder / 'docs.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps(record, ensure_ascii=False) + '\n')
        return BeautifulSoup(body.decode('utf-8', 'replace'), 'html.parser') if body else None


def compact(value):
    return re.sub(r'\s+', '', value)


def joint_rows(page):
    if page:
        for row in page.select('tr'):
            cells = [cell.get_text(' ', strip=True) for cell in row.select('td,th')]
            if len(cells) >= 4 and re.fullmatch(projects.SCHEMES['joint'], compact(cells[0])):
                yield [compact(cells[0]), *cells[1:]]


def joint(docs):
    for program in ('nsfc', 'nsfc_crs'):
        base = RGC.format(program)
        index = docs.get(base, '研资局索引')
        if not index:
            continue
        pages = {urljoin(base, a['href']) for a in index.select('a[href]') if AWARD.search(a['href'])}
        for url in sorted(pages, reverse=True):
            if not url.startswith(base.removesuffix('.html') + '/'):
                continue
            year = AWARD.search(url)[1]
            en = {r[0]: r[1] for r in joint_rows(docs.get(url, '联合基金'))}
            cn = url.replace('/eng/', '/chs/')
            for row in joint_rows(docs.get(cn, '联合基金中文')):
                docs.counts['jointEntries'] += 1
                gid, title = row[0], compact(row[1])
                if not related(title + ' ' + en.get(gid, '')):
                    continue
                for side, col in [('内地', 4 if program == 'nsfc_crs' else 3), ('香港', 2)]:
                    if col >= len(row):
                        continue
                    who = re.split('[/／]', compact(row[col]))
                    if len(who) != 2 or not who[1]:
                        docs.counts['missingHost'] += 1
                        continue
                    pi = re.sub(r'(副教授|教授|博士|医生|院士|研究员|先生|女士|工程师)$', '', who[0])
                    yield dict(decision='candidate', program='joint', grantId=gid, title=title,
                               org=who[1], pi=pi, side=side, source=cn, year=int(year),
                               english=en.get(gid, ''), evidence=' | '.join(row[:max(col + 1, 4)]))


def nmdc_row(page, url):
    if not page:
        return
    text = ' '.join(page.stripped_strings)
    m = re.search(r'项目名称：\s*(.*?) 项目编号：\s*(\S+) 项目类别：\s*(.*?) 项目负责人：\s*(.*?) '
                  r'项目承担单位：\s*(.*?) 实施周期：\s*(\d{4}-\d\d 至 \d{4}-\d\d)', text)
    if not m or not re.fullmatch(projects.SCHEMES['nkrd'], m[2]):
        return
    title, gid, category, pi, host, period = m.groups()
    # A specific IC deliverable can establish relevance even if the parent title is broad.
    if related(title) or (not (NOT_IC.search(title) or projects.OTHER_CHIP.search(title))
                          and related(text.partition('成果信息')[2][:650])):
        return dict(decision='candidate', program='nkrd', grantId=gid, title=title,
                    pi=pi, org=host, source=url, period=period, category=category, evidence=' | '.join(m.groups()))


def nmdc(docs, names):
    first = docs.get(NMDC, '计量公开目录')
    if not first:
        return
    count = re.search(r'共\s*(\d+)\s*条', ' '.join(first.stripped_strings))
    per_page = len(first.select('a[href*="project/view"]')) or 30
    pages = (int(count[1]) + per_page - 1) // per_page if count else 1
    if not count or pages > 100:
        docs.counts['paginationIncomplete'] += 1
    selected = {}
    for page_no in range(1, min(pages, 100) + 1):
        page = first if page_no == 1 else docs.get(
            NMDC + f'?pageNo={page_no}&pageSize={per_page}', '计量公开目录')
        if not page:
            continue
        for a in page.select('a[href*="project/view"]'):
            if not DETAIL.fullmatch(a['href']):
                continue
            docs.counts['nmdcEntries'] += 1
            url = urljoin(NMDC, a['href'])
            fields = ' '.join(a.parent.stripped_strings)
            people = re.search(r'项目负责人：\s*(.*?) 项目承担单位：\s*(.*?) 实施周期：', fields)
            rank = min((names.get(projects.norm(x), 3) for x in people.groups()), default=3) if people else 3
            if related(fields) or rank == 0 or (docs.folder / 'docs' / sha256(url.encode()).hexdigest()).exists():
                selected[url] = rank
    for url in sorted(selected, key=selected.get):
        item = nmdc_row(docs.get(url, '计量数据中心'), url)
        if item:
            yield item


def shortlist(folder, catalog, fetch=False):
    data = read(folder / 'funding-plan.json')
    phase = {sid: rank[0] for rank, sid in data['plan']}
    names = defaultdict(set)
    for c in catalog:
        for name in projects._names(c):
            names[name].add(c['id'])
    priority = {name: min(phase.get(k, 2) for k in ids) for name, ids in names.items()}
    numbers = {(r['program'], r['grantId']) for r in read(folder / 'paper-funding.json')['mentions']}
    entries = []
    docs = Documents(folder, fetch)
    for item in [*joint(docs), *nmdc(docs, priority)]:
        ids = names[projects.norm(item['org'])] | names[projects.norm(item['pi'])]
        paper = (item['program'], item['grantId']) in numbers
        if not ids and not paper:
            continue
        entries.append(dict(item, possibleCards=sorted(ids), mentioned=paper,
                            phase=min((phase.get(s, 2) for s in ids), default=2)))
    entries.sort(key=lambda x: (x['phase'], not x['mentioned'], x['grantId'], x.get('side', '')))
    result = {'counts': dict(docs.counts), 'candidates': entries}
    save(folder / 'register-candidates.json', result)
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--folder', required=True, type=Path)
    cli.add_argument('--fetch', action='store_true')
    args = cli.parse_args()
    directory = args.folder.resolve()
    if not directory.is_relative_to(ROOT / '.runtime'):
        cli.error('请使用 .runtime 下的项目批次')
    os.environ['DNEWS_DISCOVERY_AUTO'] = '0'
    configure_environment()
    result = shortlist(directory, store.catalog(), args.fetch)
    print('复核线索', len(result['candidates']), result['counts'])
