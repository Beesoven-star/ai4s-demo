"""Exploratory raw rankings. Separate registered flags, expansion and full Haystack component tests."""
import argparse
from collections import Counter
from contextlib import ExitStack
import os
from pathlib import Path
import uuid
from unittest.mock import patch

from .common import artifact_root, load, must, offline, retrieval_input, scope_for, sha, write
from .metrics import TARGETS, domestic, first_match, profile
from .snapshot import connect
from .workbench import native, read_hs


def calculate(frozen, path):
    manifest, views, queries = retrieval_input(path)
    must(manifest['snapshot'] == frozen['snapshot'], 'Different snapshot')
    os.environ['DNEWS_TEAM_INDEX'] = str(path/'runtime-cache')
    from src import ic_judgment as store, judgment_team_fit as fit, research_subjects, team_retrieval as ret
    catalog = {r['id']:r for r in research_subjects.catalog()}
    (indexed,_,_), cards = store.evidence_index()
    tasks = {t['id']:t for t in store.tasks()}
    cases = load(path/'private.json')
    references = load(path/'current.json')
    expanded = load(path/'expanded.json')
    must(expanded['dataset'] == references['dataset'] == manifest['dataset'], 'Different scores')
    out = dict(no_flags={}, or_expanded={}, hs_both={})
    for tid,t in cases.items():
        vid, rows = t['view'], t['records']
        profiles = fit._records({**tasks[tid], 'topic':t['topic']}, t['request'], catalog, cards, indexed,
                                scopes=('person','parent'))
        view = views[vid]
        hs = read_hs(path, vid, view, manifest['dataset'])
        ids = [d['id'] for d in view['docs']]
        texts = [d['text'] for d in view['docs']]
        official = expanded['views'][vid]['phrases']
        table = {s:[item[i] for i in ids] for s,item in official.items()}
        must(set(table) == set(hs['dense']), 'Different expansion set')
        for mode in out:
            recs = ({k:{**v,'origin':False,'registered':False} for k,v in rows.items()}
                    if mode == 'no_flags' else rows)
            for qid,code in t['queries'].items():
                req = scope_for(t['request'], code)
                def swapped(labels, corpus):
                    must(labels == queries[qid]['expanded'] and corpus == texts, 'Query matrix misaligned')
                    matrix = table if mode=='or_expanded' else hs['dense']
                    return [matrix[q] for q in labels]
                with ExitStack() as stack:
                    if mode != 'no_flags':
                        stack.enter_context(patch.object(ret.local, 'similarity', swapped))
                    score = native(recs, profiles, catalog, indexed, req, t['topic'], view, qid,
                                   'hs_keyword' if mode == 'hs_both' else 'current', hs=hs)
                order = score['rank']
                out[mode][qid] = dict(rank=order, work=score['work'], doc=score['doc'])
        print(tid, 'replayed', flush=True)
    stats = {}
    for mode, scores in out.items():
        ranks = {}
        counts = Counter()
        for tid,t in cases.items():
            tq = next(q for q,k in t['queries'].items() if k is None)
            full = domestic(scores[tq]['rank'],t['records'],False)
            for qid,code in t['queries'].items():
                work = scores[qid]['rank']
                base = references['results'][qid]['rank']
                counts['rank'] += work == base
                counts['top10'] += work[:10] == base[:10]
                if code is None:
                    continue
                row = t['references'][code]
                raw = domestic(work,t['records'])
                ranks[qid] = dict(raw=first_match(raw,row,t['records']), full=first_match(full,row,t['records']),
                                  top=raw[:5])
        numbers = {f'raw{k}':profile(ranks.values(), 'raw', k) for k in (1,3,5,10)}
        numbers['full_works10'] = profile(ranks.values(),'full',10)
        stats[mode] = dict(values=numbers, unchanged=counts, ranks=ranks)
        print(mode,numbers['raw5'],numbers['full_works10'],counts)
    write(path/'sensitivity-scores.json',dict(dataset=manifest['dataset'],results=out))
    write(path/'sensitivity.json',dict(dataset=manifest['dataset'],stats=stats,
                                      source=sha(path/'sensitivity-scores.json'), expanded=sha(path/'expanded.json')))


if __name__ == '__main__':
    offline()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('snapshot', type=Path)
    p.add_argument('data', type=Path)
    args = p.parse_args()
    calculate(connect(args.snapshot, 'sensitivity-'+uuid.uuid4().hex[:12]), artifact_root(args.data))
