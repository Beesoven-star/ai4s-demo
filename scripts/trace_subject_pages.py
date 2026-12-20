"""Read and validate public pages behind candidate URLs. No search snippets become evidence."""
import argparse
import asyncio
from collections import Counter
import os
from pathlib import Path
import sys
import re
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.enrich_subject_corpus import read, write, stamp, file_for, configure_environment, selection
from scripts.find_subject_pages import log
from src import subject_sites as sites, subject_enrichment as flow, subject_relevance as relevance
from src import subject_publications as bib, subject_campaign as campaign
from src.discovery_lock import FileLock


class WebReader(campaign.CampaignReader):
    def __init__(self, pool, row):
        super().__init__(pool,row)
        self.grants = []

    def project_evidence(self, page, card):
        # Only on positively identified faculty or linked project pages.
        # No contact details, profile text or search snippets retained.
        for item in page.get('grants', []):
            if (not relevance.SUPPORT.search(item) and not relevance.subject_field(item)):
                continue
            if (sites.EXCLUDE.search(item) or not re.search(r'主持|参与|课题负责人|项目负责人|负责人|'
                    r'(?<!\w)(?:co-)?PI(?!\w)|principal investigator|科研项目|基金|资助', item,re.I)):
                continue
            if not re.search(r'(?:19|20)\d\d\s*(?:(?:[-/.年]\s*\d{1,2}月?)\s*)?[-—~至–]\s*(?:19|20)\d\d', item):
                continue
            if len(self.grants)<10 and not any(r['text']==item for r in self.grants):
                self.grants.append({'source':page['url'], 'text':item})


def follow(ctx, record, web, client):
    card=ctx['lookup']
    info={'inst':'','author':'','homepage':'','orgNames':{bib.papers.key(s) for s in web.get('orgNames', [])},
          'orcid':'','blocked':'','direct':False, 'facultyDomains': web.get('domains', []),
          'publicProfiles': web.get('urls', []),
          'additionalTitles':[bib.papers.key(p['title']) for p in record['batch']['publications']
                              if len(bib.papers.key(p['title']))>=20]}
    old = record['batch']
    # Reuse a verified profile when following a list of projects or members.
    if old['sites']:
        card = {**card, 'publicProfile': {'sites':old['sites']}}
    found, _ = sites.discover(card,info,client)
    results = {'publications':[], 'stats':{'pages':found.pop('pages')}}
    for group in ('sites','projects','notices'):
        def identity(item):
            return item['url'].rstrip('/') if group == 'sites' else bib.papers.key(item['title'])
        known = {identity(s) for s in old[group]}
        results[group]=[s for s in found[group] if identity(s) not in known]
    relevance.prune(results)
    return results


async def run(root, plan, args):
    pool=campaign.Pool(0)
    slots=asyncio.Semaphore(args.workers)
    counter=Counter()
    async def check(n,row):
        web=read(root/'web'/f'{n:04d}.json')
        path=root/'pages'/f'{n:04d}.json'
        if path.exists() or not web and not args.known:
            return
        record=read(file_for(root,n))
        if not record or record.get('applied') or not record.get('batch') or record['batch']['blocked']:
            return
        if not web:
            own = [s for s in record['batch']['sites'] if s['kind']=='个人主页']
            if not own or row['kind']!='person':
                return
            web={'urls':[], 'signature':record['signature'], 'domains':[sites.campus(s['url']) for s in own]}
        eligible = sites.public_candidates(web['urls'], web['domains'],row['kind']=='person')
        if not eligible and not record['batch']['sites']:
            write(path,{'id':row['id'],'skipped':True})
            counter['skipped']+=1
            return
        async with slots:
            ctx=await asyncio.to_thread(flow._context,row['id'])
            if 'cached' in ctx or ctx['locked'] or ctx['signature']!=web['signature']:
                return
            client=WebReader(pool,row)
            try:
                result=await asyncio.to_thread(follow,ctx,record,web,client)
            except Exception as exc:
                log(root,row,'webError',network=client.usage(),cause=type(exc).__name__,
                    line=[(Path(x.filename).name,x.lineno) for x in traceback.extract_tb(exc.__traceback__)[-3:]])
                counter['errors']+=1
                return
            log(root,row,'pages',network=client.usage(), stats=result['stats'])
            write(path,{'id':row['id'],'signature':ctx['signature'],'checked':stamp(),'network':client.usage(),
                        'results':result, 'grants':client.grants})
            counter['checked']+=1
            for k in ('sites','projects','notices'):
                counter[k]+=len(result[k])
            counter['grants']+=len(client.grants)
    todo=[(n,row) for n,row in selection(plan,args) if (args.known or (root/'web'/f'{n:04d}.json').exists()) and
          not (root/'pages'/f'{n:04d}.json').exists()]
    for i in range(0,len(todo),18):
        if (root/'pause-web').exists() or counter['errors'] >= 8:
            break
        chunk=todo[i:i+18]
        await asyncio.gather(*(check(n,row) for n,row in chunk))
        print('verified',chunk[-1][0],dict(counter),flush=True)
    print('PAGES FINISHED',dict(counter),pool.stats(),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',required=True)
    parser.add_argument('--start',type=int,default=1)
    parser.add_argument('--end',type=int)
    parser.add_argument('--workers',type=int,default=5)
    parser.add_argument('--known',action='store_true',help='Also visit verified personal sites to check dated project entries')
    args=parser.parse_args()
    os.environ['DNEWS_DISCOVERY_AUTO']='0'
    configure_environment()
    if os.getenv('DNEWS_SUBJECT_ONLINE','1').lower() in ('0','false','off'):
        parser.error('未允许联网核对')
    root=(ROOT/'.runtime'/args.directory).resolve()
    if root.parent!=(ROOT/'.runtime').resolve() or not 1<=args.workers<=7:
        parser.error('使用已有批次和有效并发数')
    with FileLock(root/'trace.lock'):
        asyncio.run(run(root,read(root/'plan.json'),args))


if __name__=='__main__':
    main()
