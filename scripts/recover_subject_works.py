"""Supplement thin personal records from known bylines, with the same import checks.

A historical reference may disambiguate a search even if it lacks an abstract.
It can never be admitted as a new paper on those grounds. Crossref must still
match the complete byline and publication metadata of each proposed new work.
"""
import argparse
import asyncio
from collections import Counter
from copy import deepcopy
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlencode

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.enrich_subject_corpus import configure_environment, read, write, event, stamp, selection, file_for
from scripts.extend_subject_evidence import new_batch, has_doi
from src import subject_enrichment as flow, subject_campaign as campaign, research_subjects as store
from src import subject_publications as bib, judgment_publications as pub, ic_judgment
from src.discovery_lock import FileLock
from src.judgment_team_search import PUBLIC_FIELDS


def plain(name):
    return pub.key(re.sub('^the +','',name.strip(),flags=re.I))


def exact_part(name, sequence):
    return len(plain(name))>=6 and any(pub.unit_in_byline(name,r,allow_article=True) for r in sequence)


def anchor(ctx, client):
    card=ctx['card']
    src=bib.sources(card)
    aid=bib.number(card,'A')
    expected=[n for p in ctx['family'].values() for label in (p['name'],*p.get('aliases',[]))
              for n in label.split(',') if len(pub.key(n))>=6]
    source=card.get('affiliation','')+' '+ ' '.join(p['name'] for p in ctx['family'].values())
    # Translation is a routing hint only. Require the named identifier and
    # full institution on the old paper, then check the new byline separately.
    for cn,en in (('中国科学院软件研究所','Institute of Software'),('中科院软件所','Institute of Software'),
                  ('上海科技大学','ShanghaiTech University'),('香港中文大学','Chinese University of Hong Kong'),
                  ('香港科技大学（广州）','The Hong Kong University of Science and Technology (Guangzhou)'),
                  ('南佛罗里达大学','University of South Florida')):
        if cn in source:
            expected.append(en)
    tried=set()
    for item in card.get('results',[]):
        doi=next((d for k in item['sources'] if (d:=pub.doi_of(src.get(k,{}).get('url')))), '')
        if not doi or doi in tried or len(tried)>=2 or not aid and item.get('grade') not in ('A','B'):
            continue
        tried.add(doi)
        old=client.api(bib.OA+'works/https://doi.org/'+doi)
        if (pub.doi_of(old.get('doi'))!=doi or pub.key(item['title'])!=pub.key(old.get('title')) or
                old.get('is_retracted') is not False or old.get('is_paratext')):
            continue
        hits=[a for a in old.get('authorships',[]) if pub.key(a.get('raw_author_name')) in bib.names(card)]
        if len(hits)!=1:
            continue
        by=hits[0]
        author=by['author']
        token=pub.identifier(author.get('id'),'A')
        if (not token or aid and aid!=token or pub.key(author.get('display_name')) not in bib.names(card)
                or len(set(author.get('observed_orcids') or []))>1):
            continue
        raw=by.get('raw_affiliation_strings') or []
        choices={}
        for u in by.get('institutions') or []:
            label=u.get('display_name') or ''
            iid=pub.identifier(u.get('id'),'I')
            if not iid or not exact_part(label,raw):
                continue
            if plain(label) in {plain(n) for n in expected} or pub.key(label) in pub.key(item.get('role')):
                choices[iid]=label
        if len(choices)!=1:
            continue
        unit,name=next(iter(choices.items()))
        if not aid:
            cross=client.api(pub.crossref_url(doi)).get('message',{})
            same=[p for p in cross.get('author',[]) if pub.key(pub._cross_name(p))==pub.key(by['raw_author_name'])]
            if (pub.doi_of(cross.get('DOI'))!=doi or pub.key((cross.get('title') or [''])[0])!=pub.key(item['title'])
                    or cross.get('update-to') or cross.get('updated-by') or len(same)!=1 or not any(
                    pub.key(r) in pub._unit_variants(aff) for aff in same[0].get('affiliation',[]) for r in raw)):
                continue
            oid=(same[0].get('ORCID') or '').split('/')[-1]
            if oid and author.get('orcid') and author['orcid'].split('/')[-1]!=oid:
                continue
        with store.connect() as db:
            if bib.conflict(db,{**card,'externalId':token}) or db.execute(
                    "SELECT 1 FROM subjects WHERE id<>? AND json_extract(payload,'$.externalId')=?",
                    (card['id'],token)).fetchone():
                return {}
        candidate={**card,'externalId':token,'publicationInstitutionId':'unit'}
        data=bib.identify(candidate,{'unit':{'id':'unit','externalId':unit,'kind':'institution','name':name,
                                           'aliases':[]}},client)
        if not data['blocked'] and data['inst']==unit and data['author']==token:
            data['anchor']=doi
            return data
    return {}


class FocusReader(campaign.CampaignReader):
    def works_for(self,card,info):
        filters=['has_doi:true','is_retracted:false','type:article',
                 'to_publication_date:'+ic_judgment.today().isoformat(),
                 'authorships.author.id:'+info['author'],'authorships.institutions.id:'+info['inst']]
        topics=list(dict.fromkeys(t for k in card.get('topics',[]) for t in campaign.TOPICS.get(k,'').split()))
        if not info.get('anchor'):
            filters.append('topics.id:'+'|'.join(topics[:18] or campaign.COMMON.split()))
        query={'filter':','.join(filters),'select':PUBLIC_FIELDS,'sort':'cited_by_count:desc','per_page':100}
        return self.api(bib.OA+'works?'+urlencode(query)).get('results') or []


def investigate(ctx, client, old):
    info={}
    out=new_batch()
    if not old['stats'].get('found'):
        info=anchor(ctx,client)
    else:
        info,issue=flow._identify(ctx,client)
        if issue:
            out['warnings'].append(issue)
            out['blocked']=True
            info={}
    if info and info.get('author') and info.get('inst'):
        out['publications']=bib.candidates(ctx['lookup'],info,client,set(),out['stats'])
        out['anchor']=info.get('anchor','')
    out['network']=client.usage()
    return out


async def collect(root,plan,args):
    pool=campaign.Pool(args.credits)
    counter=Counter()
    for i,row in selection(plan,args):
        name=f'{i:04d}.json'
        out=root/'recovery'/name
        if row['kind']!='person' or out.exists() or (root/'commits'/name).exists():
            continue
        raw=read(file_for(root,i),{})
        old=raw.get('batch',{})
        if not old or old['blocked'] or old['publications']:
            continue
        stats=old['stats']
        if 0<stats['found']<15 or stats.get('matched'):
            continue
        if args.anchor_only and stats['found']:
            continue
        extra=read(root/'extension'/name,{}).get('batch',{})
        if extra.get('publications') or extra.get('blocked'):
            continue
        if ((root/'pause').exists() and not args.metadata_only) or pool.used>=pool.budget:
            break
        ctx=flow._context(row['id'])
        if ('cached' in ctx or ctx['signature']!=raw['signature'] or ctx['locked'] or
                ctx['card']['kind']!='person' or not has_doi(ctx['card'])):
            continue
        if not args.metadata_only and not ctx['service'].get('key_configured'):
            raise ValueError('复核服务未配置')
        client=FocusReader(pool,row)
        try:
            result=investigate(ctx,client,old)
        except bib.INVALID as exc:
            event(root,row,'recoveryError',network=client.usage(),cause=type(exc).__name__)
            counter['failed']+=1
            continue
        event(root,row,'recovery',network=result['network'],stats=result['stats'])
        item={'id':row['id'],'signature':ctx['signature'],'search':deepcopy(result)}
        if args.metadata_only:
            # Retain the evidence for an explicit offline review. The import
            # gate refuses an unfinished entry or a paper with no decision.
            if result['publications']:
                item.update(done=False,awaitingReview=True,finished=stamp())
                write(out,item)
                counter['pending']+=1
                counter['proposals']+=len(result['publications'])
                continue
            result.update(model='',usage={'calls':0})
        else:
            await flow._review(ctx,result)
        if result['usage'].get('calls'):
            event(root,row,'recoveryReview',model=result['model'],usage=result['usage'],failed=bool(result.get('modelError')))
        item.update(done=True,batch=result,finished=stamp())
        write(out,item)
        if result.get('modelError'):
            print('复核服务不可用，已保存进度',flush=True)
            break
        counter['checked']+=1
        counter['resolved']+=int(bool(result.get('anchor')))
        counter['publications']+=len(result['publications'])
        if counter['checked']%10==0:
            print(i,dict(counter),flush=True)
    print('RECOVERY FINISHED',dict(counter),pool.stats(),flush=True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--directory',required=True)
    p.add_argument('--start',type=int,default=1)
    p.add_argument('--end',type=int)
    p.add_argument('--credits',type=int,default=35)
    p.add_argument('--anchor-only',action='store_true')
    p.add_argument('--metadata-only',action='store_true',help='Stage Crossref-verified metadata for offline review only')
    args=p.parse_args()
    os.environ['DNEWS_DISCOVERY_AUTO']='0'
    configure_environment()
    root=(ROOT/'.runtime'/args.directory).resolve()
    if root.parent!=(ROOT/'.runtime').resolve() or not 1<=args.credits<=100:
        p.error('请检查批次目录和检索额度')
    if os.getenv('DNEWS_SUBJECT_ONLINE','1').lower() in ('0','false','off'):
        p.error('未允许联网核对')
    with FileLock(root/'recovery.lock'):
        asyncio.run(collect(root,read(root/'plan.json'),args))


if __name__=='__main__':
    main()
