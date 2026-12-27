"""Warm CPU microbenchmark for the dense-only substitution. No input to rankings."""
import argparse
from contextlib import closing
from itertools import permutations
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .common import artifact_root, load, must, offline, retrieval_input, write
from .haystack_local import get_vectors, pipeline, scores


def evaluate(path, repeats=6):
    import numpy as np
    import haystack
    from src import team_local_rank as local
    from src.team_model_files import MODELS
    must(repeats > 0, 'Provide at least one repeat')
    manifest, views, requests = retrieval_input(path)
    meta = load(path / 'vectors' / 'index.json')
    must(meta['dataset'] == manifest['dataset'] and meta['model'] == MODELS['embedding']['revision'],
         'Wrong vectors')
    orderings = list(permutations(['workbench', 'haystack', 'matrix']))
    observations, setup = [], {}
    worst = 0.
    with TemporaryDirectory(dir=path) as scratch:
        os.environ['DNEWS_TEAM_INDEX'] = scratch
        src = path / 'runtime-cache' / 'features.sqlite'
        with closing(sqlite3.connect(src.resolve().as_uri()+'?mode=ro', uri=True)) as r, \
                closing(sqlite3.connect(Path(scratch)/'features.sqlite')) as w:
            r.backup(w)
        for vid, view in views.items():
            ids = [d['id'] for d in view['docs']]
            texts = [d['text'] for d in view['docs']]
            embeddings = get_vectors(path / 'vectors', vid, texts, meta['files'])
            start = perf_counter_ns()
            _, dense, store = pipeline(view, embeddings, False)
            setup[vid] = (perf_counter_ns() - start) / 1e6

            def measure(name, phrases):
                if name == 'workbench':
                    return local.similarity(phrases, texts)
                # Both pre-indexed versions pay for the same workbench query feature lookup.
                q = local._run('embedding', [('query: ' + p,) for p in phrases])
                if name == 'matrix':
                    return (q @ embeddings.T).tolist()
                output = []
                for vector in q:
                    docs = dense.run(query_embedding=vector.tolist())['documents']
                    mapping = scores(docs)
                    output.append([mapping[i] for i in ids])
                return output

            subset = [(key, r['expanded']) for key, r in requests.items() if r['view'] == vid]
            try:
                for repeat in range(-1, repeats):
                    for k, (key, phrases) in enumerate(subset):
                        calls = orderings[(k + repeat) % len(orderings)]
                        durations, results = {}, {}
                        for name in calls:
                            start = perf_counter_ns()
                            results[name] = measure(name, phrases)
                            durations[name] = (perf_counter_ns() - start) / 1e6
                        for name in ['matrix', 'haystack']:
                            diff = np.max(np.abs(np.asarray(results[name])-np.asarray(results['workbench'])))
                            must(np.isfinite(diff) and diff < 1e-5, 'Substitution drift')
                            worst = max(worst, float(diff))
                        if repeat >= 0:
                            observations.append(dict(qid=key, repeat=repeat, phrases=len(phrases),
                                                     calls=calls, times_ms=durations))
            finally:
                store.shutdown()
            print(vid, len(subset), 'queries x', repeats)
    summary = {}
    for name in orderings[0]:
        ms = [r['times_ms'][name] for r in observations]
        summary[name] = dict(median=float(np.median(ms)), p90=float(np.percentile(ms, 90)))
    record = dict(dataset=manifest['dataset'], n=len(requests), repeats=repeats, models=meta['model'],
                  env=dict(haystack=haystack.__version__, numpy=np.__version__),
                  warmup=1, maximum_delta=worst, summary_ms=summary, index_ms=setup, samples=observations)
    write(path / 'latency.json', record)
    print('Warm lookup only', summary, 'Max delta', worst)


if __name__ == '__main__':
    offline()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('data', type=Path)
    p.add_argument('--repeats', type=int, default=6)
    args = p.parse_args()
    evaluate(artifact_root(args.data), args.repeats)
