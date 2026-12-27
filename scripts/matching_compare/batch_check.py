"""Replay official affinities for single submissions, keeping both actual document matrices."""
import argparse
from collections import Counter
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .common import artifact_root, load, must, offline, retrieval_input, sha, write
from .expertise import affinity, archives, embed, paper, verified_backend
from .metrics import domestic, first_match, profile
from .ranks import structural_order


def run(data, repo, weights):
    import numpy as np
    manifest, views, queries = retrieval_input(data)
    cases = load(data/'private.json')
    native = load(data/'expertise.json')
    must(native['dataset'] == manifest['dataset'], 'Wrong source data')
    os.environ['TQDM_DISABLE'] = '1'
    results = {}
    with TemporaryDirectory(dir=data) as work:
        model = verified_backend(repo, weights, Path(work), 6, 8)
        for vid, view in views.items():
            diag = native['meta']['diagnostics'][vid]
            folder = data / 'expertise-work' / vid
            subset = {k:q for k,q in queries.items() if q['view'] == vid}
            docs = {d['id']:d for d in view['docs']}
            archive, dummy = archives(view)
            model.set_archives_dataset(archive)
            predictors = {'specter':model.specter_predictor, 'scincl':model.scincl_predictor}
            vectors = {}
            for name, obj in predictors.items():
                must(embed(obj, name, 'publication', {}, docs, folder, replay=True) ==
                     diag[name]['publication'], 'Unknown document features')
                f = folder / (name+'-submission.npz')
                must(sha(f) == diag[name]['submission'], 'Unknown query features')
                with np.load(f, allow_pickle=False) as z:
                    vectors[name] = dict(zip(z['ids'].tolist(), z['emb'].tolist(), strict=True))
                must(vectors[name].keys() == subset.keys(), 'Missing queries')
            for qid, q in subset.items():
                group = {qid:paper(qid,q)}
                model.set_submissions_dataset(group)
                for name, obj in predictors.items():
                    obj.submission_embeddings = {qid:vectors[name][qid]}
                teams = affinity(model, False, archive, group)[qid]
                papers = affinity(model, True, docs, group)[qid]
                teams.pop(dummy,None)
                results[qid] = structural_order(view, papers, teams)
    changes, rankings = Counter(), {}
    for t in cases.values():
        rows = t['records']
        for qid, cid in t['queries'].items():
            after = domestic(results[qid],rows)
            baseline = domestic(native['results'][qid]['rank'],rows)
            changes['same_top1'] += int(after[:1] == baseline[:1])
            changes['same_top5'] += int(after[:5] == baseline[:5])
            changes['same_set5'] += int(set(after[:5]) == set(baseline[:5]))
            if cid is not None:
                rankings[qid] = dict(raw=first_match(after, t['references'][cid], rows), top=after[:5])
    totals = {f'raw{k}':profile(rankings.values(), 'raw', k) for k in (1,3,5,10)}
    write(data/'batch-check.json', dict(dataset=manifest['dataset'], rankings=rankings, orders=results,
                                         metrics=totals, comparison=changes, queries=len(queries)))
    print('Single-query OpenReview', changes, totals['raw5'])


if __name__ == '__main__':
    offline()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('data', type=Path)
    path = artifact_root(p.parse_args().data)
    run(path, path.parent/'openreview-expertise', path.parent/'weights')
