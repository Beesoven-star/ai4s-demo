"""Supplement missing IC subject pages via the configured provider's public search."""
from collections import Counter
import hashlib
import json
import os
import re
from pathlib import Path
import sys
import argparse
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.enrich_subject_corpus import read, write, stamp, file_for, configure_environment, selection
from src import subject_directory_search as ds, subject_sites as sites, subject_enrichment as flow
from src import subject_publications as bib, subject_network as network, research_subjects as store
from src.discovery_lock import FileLock


def log(root, row, stage, **kwargs):
    data = {'time': stamp(), 'id':row['id'], 'phase':row['phase'], 'stage':stage, **kwargs}
    with (root/'web-events.jsonl').open('a',encoding='utf8') as f:
        f.write(json.dumps(data,ensure_ascii=False,separators=(',',':')) + '\n')


def _school(root, ctx, row):
    card = ctx['lookup']
    family = ctx['family']
    school = bib.school(card, family)
    labels = ds.schools(card, family)
    trusted = []
    for subject in [card, *family.values()]:
        for url in bib.urls(subject):
            if sites.ACADEMIC.search(sites.host(url)):
                trusted.append(sites.campus(url))
            elif sites.host(url) in ('ime.cas.cn', 'www.ime.cas.cn'):
                trusted.append('ime.cas.cn')
    # These local campus hints route a search. A match still requires a
    # previously verified DOI or title and a matching faculty identity.
    portals={'上海交通大学':'sjtu.edu.cn','中国科学技术大学':'ustc.edu.cn','中国科学院微电子研究所':'ime.cas.cn',
             '华中科技大学':'hust.edu.cn','国防科技大学':'nudt.edu.cn','清华大学':'tsinghua.edu.cn',
             '台湾大学':'ntu.edu.tw','香港中文大学':'cuhk.edu.hk','澳门大学':'um.edu.mo',
             '北京航空航天大学':'buaa.edu.cn','北京大学':'pku.edu.cn','浙江大学':'zju.edu.cn'}
    for label in labels:
        for school_name,host in portals.items():
            if label.startswith(school_name):
                trusted.append(host)
    if identifier := bib.number(school, 'I'):
        dest = root/'schools'/(identifier+'.json')
        public = read(dest)
        if public is None:
            client = network.Reader()
            obj = client.api(bib.OA+'institutions/'+identifier)
            public = {k:obj.get(k) for k in ('id','homepage_url','display_name','display_name_alternatives')}
            log(root, row, 'school', network=client.usage())
            if public.get('id'):
                write(dest, public)
        names = [public.get('display_name'), *(public.get('display_name_alternatives') or [])]
        if (bib.papers.identifier(public.get('id'),'I') == identifier and
                {bib.papers.key(n) for n in names} & bib.names(school)):
            labels.extend(n for n in names if n)
            if target := network.public_url(public.get('homepage_url')):
                domain = sites.campus(target)
                if sites.ACADEMIC.search(domain) or re.fullmatch(r'[a-z0-9-]{3,40}\.(?:cn|de|fr|ch|it|nl|org|ca|se|es|fi)',domain):
                    trusted.insert(0, domain)
    return list(dict.fromkeys(trusted)), list(dict.fromkeys(labels))


def run(root, plan, args):
    results = Counter()
    for n,row in selection(plan,args):
        f = root/'web'/f'{n:04d}.json'
        if (root/'pause-web').exists():
            break
        if f.is_file():
            continue
        rec = read(file_for(root,n),{})
        if args.follow and not rec.get('done'):
            # Wait for an already running batch, never launch a new collection.
            deadline=time.monotonic()+270
            while not rec.get('done') and time.monotonic()<deadline:
                if (root/'pause-web').exists() or (root/'pause').exists():
                    return
                if read(root/'progress.json',{}).get('through',0)>=n:
                    break
                time.sleep(4)
                rec=read(file_for(root,n),{})
            if not rec.get('done') and time.monotonic()>=deadline:
                break
        b = rec.get('batch')
        if not rec.get('done') or not b or b['blocked'] or rec.get('applied'):
            continue
        if args.fill and (b['network']['requests'] or b['network'].get('reused')):
            continue
        if b['sites'] and (row['phase']>0 or row['kind']!='person' or
                           any(s['kind']=='实验室官网' for s in b['sites'])):
            continue
        ctx = flow._context(row['id'])
        if 'cached' in ctx or ctx['locked'] or rec['signature'] != ctx['signature']:
            continue
        card = ctx['lookup']
        if not args.fill and not ds.query_for(card,ctx['family']):
            continue
        domains, labels = _school(root, ctx, row)
        if args.fill:
            # Only official navigation hints. Identity remains subject to
            # the page title, full name and source content checks.
            directories={'吉首大学通信与电子工程学院':'jsu.edu.cn','海光信息技术股份有限公司':'hygon.cn',
                         '联发科技股份有限公司':'mediatek.com','壁仞科技':'birentech.com',
                         '江苏长电科技股份有限公司':'jcetglobal.com'}
            if base := directories.get(card['name']):
                domains=list(dict.fromkeys([base,*domains]))
        # A regular organization without a verified domain cannot be identified
        # from a web hit. A full school or lab name can still be matched on edu/ac.
        if (not args.fill and not domains and card['kind'] != 'person' and
                not re.search('大学|高校|实验室|研究院|研究所|学院|研究中心|研究室', card['name'])):
            continue
        domain = domains[0] if domains else ''
        query = ds.source_query(card) if args.fill else ds.query_for(card,ctx['family'],domain)
        if not query:
            continue
        result = ds.search(query)
        log(root,row,'dsSearch',status=result['status'],found=result['count'],unmetered=bool(result.get('incomplete')))
        if result['status'] in (400,401,402,403,429):
            print('Search paused',n,result['status'],flush=True)
            break
        write(f,{**result,'signature':rec['signature'],'domains':domains,'orgNames':labels,
                 'queryHash':hashlib.sha256(query.encode()).hexdigest()})
        results['attempts']+=1
        results['nonEmpty']+=int(bool(result['count']))
        results['candidates']+=len(result['urls'])
        if not result['status'] or result['status']>=500:
            results['errors']+=1
        if results['attempts']%10==0:
            print(n, dict(results), flush=True)
        if results['errors']>=7 or results['attempts']>=args.max_calls:
            break
        time.sleep(.4)
    print('WEB SEARCH FINISHED',dict(results),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',required=True)
    parser.add_argument('--start',type=int,default=1)
    parser.add_argument('--end',type=int)
    parser.add_argument('--max-calls',type=int,default=850)
    parser.add_argument('--follow',action='store_true')
    parser.add_argument('--fill',action='store_true',help='Use cited public titles for cards lacking an academic ID or site')
    args=parser.parse_args()
    os.environ['DNEWS_DISCOVERY_AUTO']='0'
    configure_environment()
    if os.getenv('DNEWS_SUBJECT_ONLINE','1').lower() in ('0','false','off'):
        parser.error('未允许联网核对')
    root=(ROOT/'.runtime'/args.directory).resolve()
    if root.parent!=(ROOT/'.runtime').resolve() or args.max_calls < 1:
        parser.error('使用已有批次和有效额度')
    # A gap pass is restricted to a completed prefix. It does not revisit
    # in-flight card numbers or replace any primary search result.
    if args.fill and (args.follow or not args.end or args.end>read(root/'progress.json',{}).get('through',0)):
        parser.error('补查仅处理已经检索完毕的指定区段')
    with FileLock(root/('web-gaps.lock' if args.fill else 'web.lock')):
        run(root,read(root/'plan.json'),args)


if __name__=='__main__':
    main()
