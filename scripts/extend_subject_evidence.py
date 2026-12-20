"""Follow unresolved historical bylines and assess verified web evidence in a single run."""
import argparse
import asyncio
from collections import Counter
from copy import deepcopy
import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.enrich_subject_corpus import read, write, stamp, event, file_for, configure_environment, selection
from src import subject_sites as sites, subject_enrichment as flow, subject_campaign as campaign
from src import subject_relevance as relevance, subject_publications as bib
from src.discovery_lock import FileLock


def new_batch():
    return {'sites': [], 'projects': [], 'notices': [], 'publications': [], 'stats': {}, 'warnings': [],
            'blocked': False, 'network': {}}


def byline(ctx, client):
    b = new_batch()
    info, reason = flow._identify(ctx, client)
    if reason:
        b['warnings'].append(reason)
        b['blocked'] = True
    elif info['inst'] and (ctx['card']['kind'] != 'person' or info['author']):
        b['publications'] = bib.candidates(ctx['lookup'], info, client, set(), b['stats'])
    b['network'] = client.usage()
    return b


def page_results(ctx, verification, original):
    b = new_batch()
    extra = verification['results']
    b['sites'] = deepcopy(extra['sites'])
    b['stats'] = deepcopy(extra['stats'])
    b['network'] = deepcopy(verification['network'])
    valid_sites = {s['url'] for s in b['sites'] + original['sites'] if s['kind']=='个人主页'}
    more = sites.structured_grants(
        (g for g in verification.get('grants', []) if g['source'] in valid_sites), ctx['card'])
    for kind in ('projects','notices'):
        seen = {bib.papers.key(r['title']) for r in original[kind]}
        items = [*extra[kind], *(more if kind=='projects' else [])]
        for r in items:
            k = bib.papers.key(r['title'])
            if k not in seen:
                b[kind].append(r)
                seen.add(k)
    relevance.prune(b)
    return b


def has_doi(card):
    sources = bib.sources(card)
    return any(bib.papers.doi_of(sources.get(k,{}).get('url',''))
               for r in card.get('results',[]) for k in r.get('sources',[]))


async def collect(root, plan, args):
    dest = 'extension' if args.byline else 'page-review'
    pool = campaign.Pool(args.credits)
    count = Counter()
    for n, row in selection(plan, args):
        out = root / dest / f'{n:04d}.json'
        record = read(file_for(root, n), {})
        if out.exists() or not record.get('done') or not record.get('batch') or record['batch']['blocked']:
            continue
        if record['id']!=row['id']:
            raise ValueError('队列有变动')
        b = record['batch']
        if args.byline and b['stats'].get('found'):
            continue
        if not args.byline:
            page = read(root/'pages'/f'{n:04d}.json',{})
            if not page.get('results') or not (page.get('grants') or any(
                    page['results'].get(k) for k in ('sites','projects','notices'))):
                continue
            if page['id'] != row['id'] or page['signature']!=record['signature']:
                raise ValueError('网页核对的归属已变化')
        ctx = flow._context(row['id'])
        if 'cached' in ctx or ctx['locked'] or ctx['signature'] != record['signature']:
            continue
        if not ctx['service'].get('key_configured'):
            raise ValueError('未配置复核服务')
        if args.byline and not has_doi(ctx['card']):
            continue
        if (root/'pause').exists():
            break
        client = campaign.CampaignReader(pool, row)
        if args.byline:
            try:
                result = byline(ctx, client)
            except Exception as e:
                event(root,row,'bylineError',cause=type(e).__name__,network=client.usage(),
                      line=[(Path(x.filename).name,x.lineno) for x in traceback.extract_tb(e.__traceback__)[-3:]])
                count['errors']+=1
                continue
            event(root,row,'byline',network=result['network'],stats=result['stats'])
        else:
            result = page_results(ctx, page, b)
        stage = {'id': row['id'], 'signature': ctx['signature'], 'search': deepcopy(result)}
        await flow._review(ctx, result)
        if result['usage'].get('calls'):
            event(root,row,dest+'Review',model=result['model'],usage=result['usage'],
                  failed=bool(result.get('modelError')))
        stage.update(batch=result,finished=stamp(),done=True)
        write(out, stage)
        count['checked']+=1
        count['blocked']+=int(result['blocked'])
        for k in ('sites','projects','notices','publications'):
            count[k]+=len(result[k])
        if count['checked']%10==0:
            print(n,dict(count),flush=True)
    print('EXTENSION FINISHED',dict(count),pool.stats(),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',required=True)
    parser.add_argument('--start',type=int,default=1)
    parser.add_argument('--end',type=int)
    parser.add_argument('--credits',type=int,default=24)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--byline',action='store_true')
    mode.add_argument('--pages',action='store_true')
    args=parser.parse_args()
    os.environ['DNEWS_DISCOVERY_AUTO']='0'
    configure_environment()
    root=(ROOT/'.runtime'/args.directory).resolve()
    if root.parent!=(ROOT/'.runtime').resolve() or not 0<=args.credits<=150:
        parser.error('批次目录或检索额度无效')
    if os.getenv('DNEWS_SUBJECT_ONLINE','1').lower() in ('0','false','off'):
        parser.error('未允许联网核对')
    with FileLock(root/'extend.lock'):
        asyncio.run(collect(root,read(root/'plan.json'),args))


if __name__ == '__main__':
    main()
