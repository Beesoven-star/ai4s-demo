"""Score all pre-existing multilingual query expansions through OpenReview, unchanged."""
import argparse
import os
from pathlib import Path

from .common import artifact_root, digest, load, must, offline, retrieval_input, sha, write
from .expertise import affinity, archives, embed, paper, tokenize_stats, verified_backend


def run(data, repo, weights, threads=6):
    manifest, views, queries = retrieval_input(data)
    native = load(data/'expertise.json')
    must(native['dataset'] == manifest['dataset'], 'Unmatched corpus')
    work = data/'expertise-expanded-work'
    work.mkdir(exist_ok=True)
    os.environ['TQDM_DISABLE'] = '1'
    model = verified_backend(repo, weights, work, threads, 8)
    result = {}
    for vid, view in views.items():
        phrases = list(dict.fromkeys(p for q in queries.values() if q['view'] == vid for p in q['expanded']))
        subset = {'e'+digest(phrase)[:24]:dict(title=phrase, abstract='') for phrase in phrases}
        docs = {d['id']:d for d in view['docs']}
        cache = work / vid
        cache.mkdir(exist_ok=True)
        ar, _ = archives(view)
        model.set_archives_dataset(ar)
        model.set_submissions_dataset({key:paper(key, item) for key,item in subset.items()})
        diag = {}
        for name, pred in [('specter', model.specter_predictor), ('scincl', model.scincl_predictor)]:
            pub = embed(pred, name, 'publication', {}, docs, data/'expertise-work'/vid, replay=True)
            must(pub == native['meta']['diagnostics'][vid][name]['publication'], 'Document matrix changed')
            query = embed(pred, name, 'submission', {}, subset, cache)
            diag[name] = dict(publication=pub, submission=query, inputs=tokenize_stats(pred.tokenizer, subset))
        values = affinity(model, True, docs, subset)
        result[vid] = dict(phrases={subset[k]['title']:r for k,r in values.items()}, diagnostics=diag)
    write(data/'expanded.json', dict(dataset=manifest['dataset'], official_commit=native['meta']['official_commit'],
                                     views=result))
    print('OpenReview expanded', sum(len(v['phrases']) for v in result.values()), 'phrase-view pairs')


if __name__ == '__main__':
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path)
    parser.add_argument('--repo', type=Path)
    parser.add_argument('--weights', type=Path)
    args = parser.parse_args()
    data = artifact_root(args.data)
    run(data, (args.repo or data.parent/'openreview-expertise').resolve(), (args.weights or data.parent/'weights').resolve())
