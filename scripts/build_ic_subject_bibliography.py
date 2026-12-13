"""Build a bounded public authorship directory from the local OpenAlex lead index."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import research_subjects as store


# Institution IDs are the ones attached to the indexed Chinese paper affiliations.
# City is the institution's main location, never a person's current workplace.
ORGANIZATIONS = """
I99065089|清华大学|北京|北京|university
I24943067|复旦大学|上海|上海|university
I19820366|中国科学院||北京|institute
I183067930|上海交通大学|上海|上海|university
I20231570|北京大学|北京|北京|university
I76569877|东南大学|南京|江苏|university
I76130692|浙江大学|杭州|浙江|university
I150229711|电子科技大学|成都|四川|university
I126520041|中国科学技术大学|合肥|安徽|university
I3045169105|南方科技大学|深圳|广东|university
I47720641|华中科技大学|武汉|湖北|university
I149594827|西安电子科技大学|西安|陕西|university
I4210090176|中国科学院计算技术研究所|北京|北京|institute
I157773358|中山大学|广州|广东|university
I82880672|北京航空航天大学|北京|北京|university
I2250955327|华为技术有限公司|深圳|广东|company
I16609230|湖南大学|长沙|湖南|university
I4210165038|中国科学院大学|北京|北京|university
I4210119392|中国科学院微电子研究所|北京|北京|institute
I66867065|华东师范大学|上海|上海|university
I4210116924|香港中文大学（深圳）|深圳|广东|university
I30809798|上海科技大学|上海|上海|university
I125839683|北京理工大学|北京|北京|university
I881766915|南京大学|南京|江苏|university
I162868743|天津大学|天津|天津|university
I4405271667|北京信息科学与技术国家研究中心|北京|北京|platform
I158842170|重庆大学|重庆|重庆|university
I17145004|西北工业大学|西安|陕西|university
I90610280|华南理工大学|广州|广东|university
I4210138186|武汉光电国家研究中心|武汉|湖北|platform
I50760025|杭州电子科技大学|杭州|浙江|university
I87445476|西安交通大学|西安|陕西|university
I80947539|福州大学|福州|福建|university
I204983213|哈尔滨工业大学|哈尔滨|黑龙江|university
I180726961|深圳大学|深圳|广东|university
I154099455|山东大学|济南|山东|university
I143868143|安徽大学|合肥|安徽|university
I139759216|北京邮电大学|北京|北京|university
I139024713|广东工业大学|广州|广东|university
I4405261251|香港科技大学（广州）|广州|广东|university
I139660479|中南大学|长沙|湖南|university
I9842412|南京航空航天大学|南京|江苏|university
I16365422|合肥工业大学|合肥|安徽|university
I36399199|南京理工大学|南京|江苏|university
I116953780|同济大学|上海|上海|university
I4210149211|中国科学院半导体研究所|北京|北京|institute
I4210128818|中国科学院软件研究所|北京|北京|institute
I41198531|南京邮电大学|南京|江苏|university
I37461747|武汉大学|武汉|湖北|university
I4210136793|鹏城实验室|深圳|广东|platform
I196699116|武汉理工大学|武汉|湖北|university
I159948400|暨南大学|广州|广东|university
I142108993|西南大学|重庆|重庆|university
I4210155350|紫金山实验室|南京|江苏|platform
I113940042|上海大学|上海|上海|university
I191208505|厦门大学|厦门|福建|university
I4800084|西南交通大学|成都|四川|university
I4405281272|阿里巴巴达摩院||浙江|institute
I21193070|北京交通大学|北京|北京|university
I10535382|重庆邮电大学|重庆|重庆|university
I27357992|大连理工大学|大连|辽宁|university
I4210156404|中国科学院信息工程研究所|北京|北京|institute
I4391012619|上海人工智能实验室|上海|上海|platform
I55712492|浙江工业大学|杭州|浙江|university
I4401726770|寒武纪|北京|北京|company
I43313876|大连海事大学|大连|辽宁|university
I29739308|广西师范大学|桂林|广西|university
I74525822|湖北工业大学|武汉|湖北|university
I4210144143|浪潮集团|济南|山东|company
I4210123185|之江实验室|杭州|浙江|platform
I56934997|长沙理工大学|长沙|湖南|university
I119454577|南京农业大学|南京|江苏|university
I9224756|东北大学|沈阳|辽宁|university
I187400657|华南师范大学|广州|广东|university
I13591777|宁波诺丁汉大学|宁波|浙江|university
I70908550|安徽工程大学|芜湖|安徽|university
I78675632|北京信息科技大学|北京|北京|university
I96852419|首都师范大学|北京|北京|university
I20942203|海南大学|海口|海南|university
I173759888|湖南师范大学|长沙|湖南|university
"""
KEYWORDS = {
    'hbm': r'\bHBM\d*[Ee]?\b|\bhigh[- ]bandwidth memor',
    'pim': r'\b(?:comput\w*|processing)[- ](?:in|near)[- ]memory\b|\b(?:in|near)[- ]memory comput',
    'chiplet': r'\bchiplets?\b|\b(?:3D[- ](?:IC|stacking)|through[- ]silicon via|die.to.die|hybrid bonding)\b',
    'rtl': r'(?=.*\b(?:LLM|AI|language model|machine learning)\b)(?=.*\b(?:RTL|Verilog)\b)',
    'analog': r'(?=.*\b(?:LLM|AI|language model|machine learning)\b)(?=.*\b(?:analog|RF)\b)',
    'optics': r'\b(?:co.packaged optics|optical interconnects?|silicon photonics)\b',
    'power-thermal': r'\b(?:power delivery network|thermal management|liquid cooling|stacked.+thermal)\b',
}
PATTERNS = {key: re.compile(pattern, re.I) for key, pattern in KEYWORDS.items()}
DOI = re.compile(r'https://doi\.org/10\.1109/(?:jssc|tcad|isscc\d*)\.[a-z0-9.]+', re.I)


def read_index(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        catalog = db.execute("""SELECT lead_id,payload FROM subjects
                                WHERE COALESCE(json_extract(payload,'$.recordBasis'),'') != 'bibliographic'""").fetchall()
        confirmed = [json.loads(payload) for _, payload in catalog]
        existing_ids = {lead_id or card.get('externalId') for (lead_id, _), card in zip(catalog, confirmed)}
        existing_names = {
            store.normalize_name(name) for card in confirmed for name in [card['name'], *card['aliases']]
        }
        conflicts = {row[0] for row in db.execute('SELECT lead_id FROM subject_lead_conflicts')}
        names = defaultdict(set)
        for identity, alias in db.execute("""SELECT n.lead_id,n.normalized FROM subject_lead_names n
                                              JOIN subject_leads l ON l.id=n.lead_id WHERE l.kind='person'"""):
            names[alias].add(identity)
        works = defaultdict(dict)
        labels = dict()
        for identity, kind, name, payload in db.execute('''
            SELECT l.id,l.kind,l.name,e.payload FROM subject_leads l
            JOIN subject_lead_evidence e ON e.lead_id=l.id ORDER BY e.published DESC, e.work_id
        '''):
            work = json.loads(payload)
            if not DOI.fullmatch(work.get('doi') or '') or not re.fullmatch(r'W[1-9][0-9]*', work.get('id', '')):
                continue
            labels[identity] = (kind, name)
            works[identity].setdefault(work['doi'].lower(), work)
        return works, labels, names, existing_ids, existing_names, conflicts


def topics_for(work):
    return [identity for identity, pattern in PATTERNS.items() if pattern.search(work['title'])]


def bibliography(path, as_of, people_count):
    works, labels, names, existing_ids, existing_names, conflicts = read_index(path)
    roster = {}
    for line in ORGANIZATIONS.strip().splitlines():
        identity, name, city, province, unit_type = line.split('|')
        if identity in labels:
            roster[identity] = (name, city, province, unit_type)
    org_ids = {store.normalize_name(labels[key][1]): key for key in roster}

    def dated(work):
        return date.fromisoformat(work['date']) <= as_of

    def order(work):
        return (work['date'][:4], bool(topics_for(work)), work['date'], work['id'])

    candidates = []
    for identity, (kind, name) in sorted(labels.items()):
        if kind != 'person' or identity in conflicts or identity in existing_ids:
            continue
        words = name.split()
        variant = store.normalize_name(' '.join(reversed(words)))
        norm = store.normalize_name(name)
        if (norm in existing_names or variant in existing_names or
                len(names[norm] | names[variant] | {identity}) > 1):
            continue
        # Do not combine affiliations across authors. Only the institutions on
        # the exact authorship record can support a person's publication history.
        by_org = defaultdict(list)
        for work in works[identity].values():
            if dated(work):
                for org in set(work['affiliations']):
                    if key := org_ids.get(store.normalize_name(org)):
                        by_org[key].append(work)
        if not by_org:
            continue
        anchor, supporting = max(by_org.items(), key=lambda row: (len(row[1]), row[0]))
        if len(supporting) < 3 or max(work['date'] for work in supporting) < '2025-01-01':
            continue
        supporting.sort(key=order, reverse=True)
        direct = sum(bool(topics_for(work)) for work in supporting)
        candidates.append(((bool(direct), min(direct, 4), len({work['venue'] for work in supporting}),
                            min(len(supporting), 10), supporting[0]['date'], identity), name, anchor, supporting))

    records = []
    publication_index = {}
    seen = set(existing_names)

    def add(identity, name, aliases, kind, works, info):
        items = sorted(works, key=order, reverse=True)[:3]
        fields = {'id': identity, 'name': name, 'aliases': aliases, 'kind': kind, **info}
        results = []
        for work in items:
            publication_index[work['id']] = {key: work[key] for key in ('id', 'title', 'date', 'doi', 'venue')}
            results.append({'work': work['id'], 'affiliations': work['affiliations'],
                            'topics': topics_for(work)})
        records.append({**fields, 'works': results})

    for identity, (name, city, province, kind) in roster.items():
        alias = labels[identity][1]
        keys = {store.normalize_name(name), store.normalize_name(alias)}
        eligible = [work for work in works[identity].values() if dated(work)]
        if identity not in conflicts and len(eligible) >= 3:
            add(identity, name, [alias], 'institution', eligible,
                {'city': city, 'province': province, 'unitType': kind})
            seen.update(keys)

    count = Counter()
    chosen = 0
    for rank, name, anchor, supporting in sorted(candidates, reverse=True):
        norm = store.normalize_name(name)
        variant = store.normalize_name(' '.join(reversed(name.split())))
        if count[anchor] >= 10 or norm in seen or variant in seen:
            continue
        add(rank[-1], name, [], 'person', supporting, {'publicationInstitution': anchor})
        seen.update((norm, variant))
        count[anchor] += 1
        chosen += 1
        if chosen == people_count:
            break
    if chosen < people_count:
        raise ValueError(f'Only {chosen} people passed the publication and deduplication checks')
    return {'asOf': as_of.isoformat(), 'subjects': records, 'publications': publication_index}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=store.database_path())
    parser.add_argument('--as-of', type=date.fromisoformat, required=True)
    parser.add_argument('--people', type=int, default=220)
    parser.add_argument('--output', type=Path, default=store.ROOT / 'resources/ic_subject_bibliography.json')
    args = parser.parse_args()
    if args.people < 1:
        parser.error('--people must be positive')
    data = bibliography(args.database, args.as_of, args.people)
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(dict(Counter(row['kind'] for row in data['subjects'])), 'publications:', len(data['publications']))


if __name__ == '__main__':
    main()
