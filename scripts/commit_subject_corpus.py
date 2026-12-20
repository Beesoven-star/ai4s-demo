"""Publish a named, validated snapshot without making any network calls.

Run --trial NAME in an isolated copy, inspect the report, then --commit NAME.
The same selection and decisions must be present. Each card and all its new
publications share a database transaction and a receipt for crash recovery.
"""
import argparse
from collections import Counter
from contextlib import closing
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.enrich_subject_corpus import read, write, file_for, configure_environment, selection
from scripts.audit_subject_imports import decisions, identifier, excerpts, LABELS
from src import discovery, research_subjects as store, subject_enrichment as flow
from src import subject_publications as bib, subject_sites as sites, subject_relevance as relevance
from src.subject_network import public_url
from src.discovery_lock import FileLock


def digest(record):
    return hashlib.sha256(json.dumps(record,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def combine_network(items):
    out = {}
    for key in ('failed','requests','reused','issues'):
        count = Counter()
        for item in items:
            count.update(item.get(key, {}))
        out[key] = dict(count)
    for key in ('limit','capped'):
        out[key]=sorted({v for item in items for v in item.get(key,[])})
    out['openAlexUsd']=round(sum(x.get('openAlexUsd',0) for x in items),6)
    out['unpriced']=sum(x.get('unpriced',0) for x in items)
    return out


def eligible(work, verdict, deny):
    if not relevance.subject_field(work['title'],work['abstract']):
        return False
    if work['doi'] in deny.get('dois',{}):
        return False
    if not verdict:
        raise ValueError('尚未完成独立复核')
    return (verdict['accepted'] is True and verdict['field'] in LABELS[1:]
            and type(verdict['sentence']) is int and 0<=verdict['sentence']<len(excerpts(work)))


def homepage(card,site,deny):
    url=site['url']
    if url in deny.get('urls',{}) or public_url(url)!=url or not sites._eligible(url):
        return False
    if re.search(r'/page/\d+/?$',urlsplit(url).path):
        return False
    if site['kind']=='个人主页':
        return card['kind']=='person' and sites.profile_title(card,site['title'],url)
    if site['kind'] not in ('实验室官网','机构官网','团队官网'):
        return False
    if card['kind']=='person':
        return bool(site.get('via') and sites.LAB.search(site['title']))
    return sites._organization(card,site)


def reviewed_offline(record,receipt,card,reviews):
    """Require a separate, exact decision for each pending item, never a blanket pass."""
    raw=record['search']
    if (not receipt or receipt.get('id')!=record['id'] or receipt.get('signature')!=record['signature']
            or not receipt.get('checked') or receipt.get('hash')!=digest(raw) or raw.get('blocked')
            or raw.get('projects') or raw.get('notices') or raw.get('sites') or card['kind']!='person'):
        raise ValueError('没有匹配原始证据的离线复核记录')
    choices=receipt.get('decisions',{})
    expected={identifier(p) for p in raw['publications']}
    if set(choices)!=expected or len(expected)!=len(raw['publications']):
        raise ValueError('离线复核没有逐条覆盖该卡片')
    selected=[]
    for item in raw['publications']:
        uid=identifier(item)
        choice=choices[uid]
        if choice in ('scope','insufficient','limit'):
            continue
        if choice!='include' or not eligible(item,reviews.get(uid),{}):
            raise ValueError('缺少论文技术贡献证据')
        matches=[a for a in item['people'] if a.get('external')==bib.number(card,'A')
                 and a.get('external') and bib.papers.key(a['name']) in bib.names(card)]
        if len(matches)!=1 or not matches[0].get('unit') or not matches[0].get('unitId'):
            raise ValueError('补查的作者或单位有歧义')
        selected.append(item)
    if len(selected)>3:
        raise ValueError('单卡收录数量过多')
    b=deepcopy(raw)
    b.update(publications=selected,reviewedOffline=True,model=record.get('batch',{}).get('model',''),
             usage=record.get('batch',{}).get('usage',{'calls':0}))
    b['stats']['offTopic']=b['stats'].get('offTopic',0)+sum(c=='scope' for c in choices.values())
    return b


def assemble(card, batches, networks, reviews, deny):
    main = batches[0]
    result = deepcopy(main)
    result['network']=combine_network(networks)
    stats, usage = Counter(), Counter()
    warnings=[]
    for b in batches:
        usage.update(b.get('usage',{}))
        stats.update(b.get('stats',{}))
        warnings.extend(b.get('warnings', []))
    result['usage'] = dict(usage)
    result['stats'] = dict(stats)
    result['blocked'] = any(b.get('blocked') for b in batches)
    result['model'] = next((b['model'] for b in batches if b.get('model')), '')
    if any(b.get('reviewedOffline') for b in batches):
        result['reviewedOffline']=True
    if any(b.get('modelError') for b in batches):
        raise ValueError('本卡的模型复核仍待重试')
    decisions = {}
    rejected=Counter()
    old_urls = {s.get('url','').rstrip('/') for s in bib.sources(card).values()}
    old_titles = bib.titles(card)
    accepted = {'sites':{},'publications':{},'notices':{},'projects':{}}
    bad_sources = set(deny.get('urls',{}))
    for batch in batches if not result['blocked'] else []:
        for s in batch.get('sites',[]):
            if not homepage(card,s,deny):
                rejected['wrongPage']+=1
                bad_sources.add(s['url'])
                continue
            k=(s['kind'], sites.host(s['url']).removeprefix('www.'))
            accepted['sites'].setdefault(k,s)
        for w in batch['publications']:
            uid=identifier(w)
            v=reviews.get(uid)
            if not eligible(w,v,deny):
                rejected['offTopic']+=1
                continue
            if (not w.get('people') or not w.get('credit') or w['url']!='https://doi.org/'+w['doi'] or
                    bib.papers.doi_of(w['url'])!=w['doi'] or not bib.papers.identifier(w['openalex'],'W')):
                raise ValueError('论文来源或署名不完整')
            if not batch.get('usage',{}).get('calls') and not batch.get('reviewedOffline'):
                raise ValueError('论文缺少首轮复核')
            if w['url'].rstrip('/') in old_urls or bib.papers.key(w['title']) in old_titles:
                rejected['alreadyLinked']+=1
                continue
            if w['doi'] in accepted['publications'] and uid!=identifier(accepted['publications'][w['doi']]):
                raise ValueError('同一 DOI 存在不同内容')
            accepted['publications'][w['doi']]=w
            decisions[w['doi']]={'field':v['field'],'key':uid,'sentence':v['sentence']}
    if card['kind']=='person':
        for k,s in list(accepted['sites'].items()):
            if s['kind']!='个人主页' and s.get('via') not in {r['url'] for r in accepted['sites'].values() if r['kind']=='个人主页'}:
                rejected['wrongPage']+=1
                del accepted['sites'][k]
    for batch in batches if not result['blocked'] else []:
        for group in ('projects','notices'):
            for row in batch[group]:
                if not batch.get('usage',{}).get('calls'):
                    raise ValueError('项目或公告缺少复核')
                if row['source'] in bad_sources or public_url(row['source'])!=row['source']:
                    rejected['wrongPage']+=1
                    continue
                if not relevance.subject_field(row['title']) or row['title'] in deny.get('titles',{}):
                    rejected['offTopic']+=1
                    continue
                if group=='projects' and not all(row.get(k) for k in ('proof','sponsor','period','role')):
                    raise ValueError('科研项目缺少原文、来源、时间或角色')
                accepted[group].setdefault(bib.papers.key(row['title']),row)
    for k,v in accepted.items():
        result[k]=list(v.values())
    if result['sites']:
        warnings=[s for s in warnings if s!='未核实到对应主页']
    if result['stats'].get('found'):
        warnings=[s for s in warnings if s!='没有检索到可归属的论文候选']
    if result['network']['requests'] or result['network']['reused']:
        warnings=[s for s in warnings if not s.startswith('还没有可用于')]
    if rejected.get('offTopic'):
        result['stats']['offTopic']=stats.get('offTopic',0)+rejected['offTopic']
    if not result['blocked'] and not any(result[k] for k in accepted):
        warnings.append('本次没有可确认归属且与集成电路直接相关的新增资料')
    result['warnings']=list(dict.fromkeys(warnings))
    return result,decisions,dict(rejected)


def stage(root,n,row,card,reviews,deny,search_events):
    name=f'{n:04d}.json'
    main=read(file_for(root,n),{})
    if not main.get('done') or not main.get('batch') or main['id']!=row['id'] or row['id']!=card['id']:
        raise ValueError('尚未完成检索或映射有变动')
    parts=[main['batch']]
    networks=[main['batch']['network']]
    for part in ('extension','recovery','page-review','extra-review'):
        r=read(root/part/name)
        if not r:
            continue
        if r['id']!=main['id'] or r['signature']!=main['signature']:
            raise ValueError('补充证据的来源已变化')
        if part=='recovery' and (r.get('awaitingReview') or r.get('batch',{}).get('modelError')):
            b=reviewed_offline(r,read(root/'offline'/name),card,reviews)
        elif r.get('done'):
            b=r['batch']
        else:
            raise ValueError('补充证据仍在核对')
        parts.append(b)
        if part!='page-review':
            networks.append(b['network'])
    page=read(root/'pages'/name)
    if (root/'web'/name).exists() and not page:
        raise ValueError('仍有网页待核对')
    if page and not page.get('skipped'):
        if page['id']!=main['id'] or page['signature']!=main['signature']:
            raise ValueError('网页的来源已变化')
        networks.append(page['network'])
        if not (root/'page-review'/name).exists():
            if page.get('grants') or any(page['results'].get(k) for k in ('sites','notices','projects')):
                raise ValueError('仍有官网材料待复核')
            parts[0]=deepcopy(parts[0])
            parts[0]['stats']['pages']+=page['results']['stats']['pages']
    networks.extend(search_events.get(row['id'],[]))
    b, labels, rejected=assemble(card,parts,networks,reviews,deny)
    key=digest([root.name,n,row['id'],main['signature'],b,labels])
    b['campaignId']=key
    return {'id':row['id'],'phase':row['phase'],'signature':main['signature'],
            'batch':b,'labels':labels,'excluded':rejected,'campaignId':key}


def search_history(root):
    records={}
    for path in ('events.jsonl','web-events.jsonl'):
        if not (root/path).exists():
            continue
        for line in (root/path).read_text(encoding='utf8').splitlines():
            if not line:
                continue
            item=json.loads(line)
            if item['stage']=='dsSearch':
                info={'requests':{'DeepSeek 搜索':1}}
                if item['status']!=200:
                    info['failed']={'DeepSeek 搜索':1}
            elif item['stage'] in ('school','webError','failedSearch','bylineError','diagnostic','recoveryError'):
                info=item['network']
            else:
                continue
            records.setdefault(item['id'],[]).append(info)
    return records


def isolated(root,trial):
    for env,src in [('DNEWS_DISCOVERY_DB',discovery._path()),('DNEWS_RESEARCH_SUBJECTS_DB',store.database_path())]:
        before=root/'before'/src.name
        if not before.is_file():
            raise ValueError('首次备份不完整')
        dest=trial/src.name
        if not dest.exists():
            # Include previously published tranches and use SQLite's backup
            # API for the live WAL, leaving the original before-copy untouched.
            if (root/'commits').is_dir():
                with closing(sqlite3.connect(src.resolve().as_uri()+'?mode=ro',uri=True,timeout=30)) as original, \
                     closing(sqlite3.connect(dest)) as scratch:
                    original.backup(scratch)
            else:
                shutil.copyfile(before,dest)
        os.environ[env]=str(dest.resolve())
    if not (discovery._path().resolve().parent == store.database_path().resolve().parent == trial):
        raise RuntimeError('未切换到校验库')


def verify_databases():
    for p in (discovery._path(),store.database_path()):
        with closing(sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True,timeout=30)) as db:
            if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':
                raise RuntimeError('数据库完整性校验未通过')


def run(root,plan,args):
    name=args.trial or args.commit
    trial=(root/'simulations'/name).resolve()
    if trial.parent != root/'simulations':
        raise ValueError('请使用独立的验证名称')
    if args.trial:
        trial.mkdir(exist_ok=True,parents=True)
        isolated(root,trial)
    if not (root/'before'/store.database_path().name).is_file():
        raise ValueError('缺少主体库快照')
    reviews=decisions(root)
    deny=read(root/'exclude.json',{})
    history=search_history(root)
    registry=flow.latest()
    with closing(sqlite3.connect((root/'before'/store.database_path().name).resolve().as_uri()+'?mode=ro',uri=True)) as db:
        original={k:json.loads(v) for k,v in db.execute('SELECT id,payload FROM subjects')}
    records=[]
    counts=Counter()
    # Resolve the whole tranche before writing its first card.
    for n,row in selection(plan,args):
        filename=f'{n:04d}.json'
        try:
            package=stage(root,n,row,original[row['id']],reviews,deny,history)
            before=read(trial/'results'/filename,{})
            if args.commit and (before.get('campaignId')!=package['campaignId'] or not before.get('report')):
                raise ValueError('待写入内容与试写不一致')
            old=registry.get(row['id'])
            if old and old.get('campaignId')==package['campaignId']:
                ctx=None
            else:
                ctx=flow._context(row['id'])
                if 'cached' in ctx or ctx['signature']!=package['signature']:
                    raise flow.Changed('卡片发生变化，需单独复核')
            records.append((n,row,ctx,package,before))
        except (ValueError,KeyError) as e:
            counts['pending']+=1
            print('PENDING',n,str(e),flush=True)
    if counts['pending']:
        raise ValueError('本段仍有待处理信息，已停止写入')
    if args.commit:
        validated=read(trial/'verified.json',{})
        if not records or validated.get('hash')!=digest([r[3]['campaignId'] for r in records]):
            raise ValueError('该范围尚未通过试写验证')
    for n,row,ctx,package,before in records:
        if ctx is None:
            report=registry[row['id']]
            counts['reused']+=1
        else:
            res=flow._apply(ctx,package['batch'])
            report=res['report']
        if report.get('campaignId')!=package['campaignId']:
            raise flow.Changed('本轮核对期间有其他写入')
        stats=report['stats']
        if len(report['linkedWorks'])!=stats['papers'] or stats['papers']>len(package['labels']):
            raise ValueError('署名关联数量异常')
        if args.commit and before['report']['linkedWorks']!=report['linkedWorks']:
            print('RECHECK',n,'实际论文库有变化',flush=True)
        dest=(trial/'results' if args.trial else root/'commits')/f'{n:04d}.json'
        info={k:v for k,v in package.items() if k!='batch'}
        write(dest,{**info,'report':report,'pages':package['batch']['sites'],
                    'projects':package['batch']['projects'],'notices':package['batch']['notices']})
        counts['done']+=1
        counts['blocked']+=int(report['blocked'])
        counts['changed']+=int(any(stats[k] for k in ('newSites','projects','papers','notices')))
        for k in ('papers','inserted','sites','newSites','projects','notices'):
            counts[k]+=stats[k]
        if counts['done']%100==0:
            print(n,dict(counts),flush=True)
    verify_databases()
    if args.trial:
        write(trial/'verified.json',{'hash':digest([r[3]['campaignId'] for r in records]),'counts':dict(counts)})
    print('TRIAL' if args.trial else 'PUBLISHED',dict(counts),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',required=True)
    parser.add_argument('--start',type=int,default=1)
    parser.add_argument('--end',type=int)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--trial')
    mode.add_argument('--commit')
    args=parser.parse_args()
    os.environ['DNEWS_DISCOVERY_AUTO']='0'
    configure_environment()
    root=(ROOT/'.runtime'/args.directory).resolve()
    if (root.parent!=(ROOT/'.runtime').resolve() or not re.fullmatch(r'[A-Za-z0-9_-]+',args.trial or args.commit)
            or not root.is_dir() or args.start<1 or args.end and args.end<args.start):
        parser.error('请检查已有批次、试写名称和范围')
    with FileLock(root/'commit.lock'):
        run(root,read(root/'plan.json'),args)


if __name__=='__main__':
    main()
