"""Export linked files for offline review. Notes are optional post-run data, never algorithm inputs."""
import argparse
import json
from pathlib import Path

from .common import ROOT, artifact_root, digest, load, must, offline, retrieval_input, sha, write
from .metrics import METHODS, PRIMARY, domestic, hit
from .prepare import rid


def source_item(doc):
    return {k: doc[k] for k in ('id', 'title', 'url', 'bucket')}


def publication(path, notes_file=None):
    manifest, views, queries = retrieval_input(path)
    cases, ev, checks = [load(path/(x+'.json')) for x in ('private','evaluation','validation')]
    notes = load(notes_file) if notes_file else {}
    must(manifest['dataset'] == ev['dataset'] == checks['dataset'] ==
         notes.get('dataset', manifest['dataset']), 'Inconsistent datasets')
    must(sha(path/'evaluation.json') == checks['evaluation'], 'Re-run verification after changed totals')
    must(ev['methods'].keys() == checks['verified'].keys(), 'Missing verification')
    if ev.get('controls'):
        must(sha(path/'controls.json') == ev['controls']['sha'], 'Control result drift')
    for method, fingerprint in ev['inputs'].items():
        must(sha(path/(method+'.json')) == fingerprint, f'Modified scores {method}')
    extras = {e['qid']: e for e in notes.get('examples', [])}
    rows, tasks, totals, bindings, pool = [], [], {}, {}, {}
    for tid, t in cases.items():
        v = views[t['view']]
        documents = {d['id']: d for d in v['docs']}
        records = t['records']
        tasks.append(dict(id=tid, name=t['title'], goal=t['request']['goal'],
                          metrics=len(t['references']), registered=sum(r['registered'] for r in records.values()),
                          domestic=sum(r['domestic'] for r in records.values()),
                          reference=len([r for r in records.values() if not r['domestic']]),
                          candidates=len(records), documents=len(documents),
                          persons=t['stats']['people'], projects=t['stats']['projects']))
        for k,r in records.items():
            bindings[k] = {x:r[x] for x in ('name','title','url','domestic','paperGroup')}
        for qid, cid in t['queries'].items():
            if cid is None:
                continue
            ref = t['references'][cid]
            note = notes.get('notes', {}).get(qid)
            if note:
                must(note['query'] == digest(queries[qid]) and note['anchor'] in documents[note['source']]['text'],
                     'Note needs another source check')
                note = {**note, 'source':source_item(documents[note['source']])}
            evidence = []
            for p in ref['proof']:
                k = rid({'id': p['subjectId'], 'url':p.get('workUrl') or p['url']})
                evidence.append(dict(rid=k, title=p['title'], url=p['url'], quote=p['text'],
                                     matchedText=p['text'] in documents[v['pairs'][k]['doc']]['text'],
                                     kind=p['kind'], attribution=bool(p.get('publicationOnly')),
                                     peer=k in ref['peer'], assigned=p['subjectId'] in t['owners']))
            by_engine = {}
            for n in METHODS:
                md = ev['methods'][n]['tasks'][tid]['indicators'][cid]
                sources = list(md['sources'].items())
                top = md['top'][:5]
                by_engine[n] = dict(lead=md['raw']['offer_pairs'], direct=md['raw']['direct'],
                                    peer=md['raw']['peer'], team=md['raw']['offer_teams'],
                                    full=md['full_works']['offer_pairs'], fullTeam=md['full']['offer_pairs'],
                                    protected=md['reading']['offer_pairs'], fixed=md['priority']['offer_pairs'],
                                    proof_read=md['reading']['direct'], peer_read=md['reading']['peer'],
                                    sourceRank=sources[0][1] if sources else None,
                                    source=source_item(documents[sources[0][0]]) if sources else None, top=top)
                if n in PRIMARY:
                    for key in top:
                        d = documents[v['pairs'][key]['doc']]
                        pool[qid,key] = dict(id=digest([qid,key]), title=t['title'], label=ref['label'],
                                             conditions=ref['conditions'], document=d['text'], url=d['url'])
            sample = extras.get(qid)
            if sample:
                key = sample['rid']
                must(sample['anchor'] in documents[v['pairs'][key]['doc']]['text'], 'Review anchor missing')
                must(key not in ref['offer_pairs'], 'Duplicate outreach example')
                sample = {**sample, 'reading':key in t['original_reading'], 'rank':{}}
            fields = {k: ref[k] for k in ('label','conditions','status','direct','peer','offer_pairs')}
            rows.append(dict(id=qid, task=tid, number=len(rows)+1, key=cid, evidence=evidence,
                             note=note, example=sample, ranks=by_engine, ask=ref['ask'], **fields))
    for n, method in ev['methods'].items():
        scores = load(path/(n+'.json'))
        compared = list(method['compared'].values())
        for r in rows:
            if r['example']:
                ranked = domestic(scores['results'][r['id']]['rank'], cases[r['task']]['records'])
                key = r['example']['rid']
                r['example']['rank'][n] = ranked.index(key)+1 if key in ranked else None
        same_reading = [t['reading'] == cases[tid]['original_reading'] for tid,t in method['tasks'].items()]
        same_sets = [set(t['reading']) == set(cases[tid]['original_reading']) for tid,t in method['tasks'].items()]
        totals[n] = dict(label=METHODS[n], metrics=method['counts'],
                         sameRank=sum(x['identical'] for x in compared), same10=sum(x['top10'] for x in compared),
                         same5=sum(x['team5'] for x in compared), sameRead=sum(same_reading), sameSets=sum(same_sets),
                         fullDocs=sum(hit(r['ranks'][n]['sourceRank'],10) for r in rows),
                         scoreCount=sum(x.get('n',0) for x in compared),
                         delta=max((x.get('max_delta',0) for x in compared), default=0))
    must(len(rows) == manifest['indicators'], 'Unmatched row count')
    selected = set(k for r in rows for s in r['ranks'].values() for k in s['top'])
    selected.update(k for r in rows for key in ('direct','peer','offer_pairs') for k in r[key])
    selected.update(r['example']['rid'] for r in rows if r['example'])
    write(path/'reading-pool.json', sorted(pool.values(), key=lambda item:item['id']))
    side = None
    if (path/'sensitivity.json').exists():
        side = load(path/'sensitivity.json')
        must(side['dataset'] == manifest['dataset'] and side['source'] == sha(path/'sensitivity-scores.json')
             and side['expanded'] == sha(path/'expanded.json'), 'Changed diagnostic scores')
        side = side['stats']
    all_proofs = [s for row in rows for s in row['evidence']]
    occurrences = [k for row in rows for k in row['offer_pairs']]
    forensic = dict(proofs=len(all_proofs), annotations=sum(s['kind']=='annotation' for s in all_proofs),
                    overlap=sum(s['kind']=='annotation' and s['matchedText'] for s in all_proofs),
                    recorded=sum(any(s['kind']=='record' for s in row['evidence']) for row in rows),
                    strict=sum(any(s['kind']=='record' and s['peer'] for s in row['evidence']) for row in rows),
                    offers=len(occurrences), works=len(set(occurrences)),
                    noRef=sum(not any(x['sourceRank'] for x in row['ranks'].values()) for row in rows))
    return dict(forensic=forensic, sensitivity=side, dataset=manifest['dataset'], snapshot=manifest['snapshot'], primary=PRIMARY, tasks=tasks, rows=rows,
                available=ev['available'], totals=totals, controls=ev.get('controls'), checks=checks,
                candidates={k:bindings[k] for k in sorted(selected)}, queries=len(queries), pool=len(pool),
                report=notes.get('report', {}), benchmark='synthetic_proxy')


def output(data, to, notes=None, build_html=True):
    payload = publication(data, notes)
    write(data/'published.json', payload)
    if build_html:
        to.mkdir(parents=True,exist_ok=True)
        raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        raw = raw.replace('<', r'\u003c').replace('>', r'\u003e').replace('&',r'\u0026')
        template = Path(__file__).with_name('report.html').read_text('utf-8')
        must(template.count('__MATCH_DATA__') == 1, 'Unexpected HTML placeholder')
        (to/'匹配方案对照.html').write_text(template.replace('__MATCH_DATA__', raw), encoding='utf-8')
    print('Published', len(payload['rows']), 'rows,', len(payload['totals']), 'configurations,',
          payload['pool'], 'query-work pairs for source review')


if __name__ == '__main__':
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--notes', type=Path)
    parser.add_argument('--data-only', action='store_true')
    args = parser.parse_args()
    output(artifact_root(args.path),args.out,args.notes,not args.data_only)
