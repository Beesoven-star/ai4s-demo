"""Produce the very same multilingual E5 vectors for native and Haystack search."""
import argparse
import os
from pathlib import Path
from time import perf_counter

from .common import artifact_root, digest, must, offline, retrieval_input, sha, write
from .snapshot import connect


def combined(q):
    return (q['title'] + '\n' + q['abstract']).strip()


def names(queries):
    return list(dict.fromkeys(text for q in queries.values() for text in [combined(q), *q['expanded']]))


def run(snapshot, data):
    import numpy as np
    manifest, views, queries = retrieval_input(data)
    start = perf_counter()
    frozen = connect(snapshot, 'vectors-' + digest(str(data))[:12])
    if (data/'runtime-cache').exists():
        os.environ['DNEWS_TEAM_INDEX'] = str(data/'runtime-cache')
    must(manifest['snapshot'] == frozen['snapshot'], 'Wrong snapshot')
    from src import team_local_rank as local
    from src.team_model_files import MODELS
    path = data/'vectors'
    path.mkdir(exist_ok=True)
    files = {}
    for name, texts in [*((k, [d['text'] for d in view['docs']]) for k, view in views.items()),
                        ('queries', names(queries))]:
        prefix = 'query: ' if name == 'queries' else 'passage: '
        array = local._run('embedding', [(prefix + t,) for t in texts])
        must(array is not None and array.shape == (len(texts), 384), 'Unavailable workbench E5 model')
        must(np.isfinite(array).all() and np.allclose(np.linalg.norm(array, axis=1), 1., atol=1e-5),
             'E5 vectors not unit normalized')
        out = path/(name+'.npy')
        np.save(out, array, allow_pickle=False)
        files[name] = {'sha': sha(out), 'texts': digest(texts)}
        print(name, array.shape)
    write(path/'index.json', dict(dataset=manifest['dataset'], model=MODELS['embedding']['revision'],
                                  files=files, timings_s=round(perf_counter()-start, 3)))


if __name__ == '__main__':
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('data', type=Path)
    args = parser.parse_args()
    run(args.snapshot, artifact_root(args.data))
