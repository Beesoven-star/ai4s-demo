"""Replay the workbench, substituting only one search component at a time in this process."""
import argparse
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
import uuid

from .common import (artifact_root, digest, load, must, offline, retrieval_input, scope_for, sha, write)
from .prepare import export_corpus, rid, unique_docs
from .ranks import save
from .snapshot import connect

MODES = ('current', 'hs_dense', 'hs_keyword', 'or_dense')


def read_hs(path, viewid, view, dataset):
    import numpy as np
    p = path/'hs-modules'
    meta = load(p/'index.json')
    file = p/(viewid + '.npz')
    must(meta['dataset'] == dataset and sha(file) == meta['statistics'][viewid]['file'],
         'Inconsistent Haystack module inputs')
    with np.load(file, allow_pickle=False) as f:
        must(f['docs'].tolist() == [d['id'] for d in view['docs']], 'Haystack document order mismatch')
        return {'dense': dict(zip(f['phrases'].tolist(), f['vectors'].tolist(), strict=True)),
                'sparse': dict(zip(f['qids'].tolist(), f['bm25'].tolist(), strict=True))}


def apply_priority(order, rows):
    # team_retrieval.retrieve uses these two leading stable sort keys.
    return sorted(order, key=lambda k: (-int(rows[k]['registered']), -int(rows[k]['origin'])))


def native(records, profiles, catalog, indexed, request, topic, view, qid, mode, hs=None, expertise=None):
    """Delegate every decision downstream of the swapped component to the original functions."""
    import numpy as np
    from src import team_retrieval as ret
    capture = {}
    normalized = [d['text'] for d in view['docs']]
    ids = [d['id'] for d in view['docs']]
    score_once, background, similarity, bm25 = ret._score_once, ret._background, ret.local.similarity, ret._bm25

    def first(docs, req):
        full, short, votes = score_once(docs, req)
        must([d.text() for d in short] == normalized, 'Scored a different corpus')
        capture.update(docs=docs, full=full, votes=votes)
        return full, short, votes

    def second(docs, scores, catalog):
        result = background(docs, scores, catalog)
        capture['boost'] = result[0]
        return result

    def use_dense(questions, texts):
        must(texts == normalized and questions == ret.query_texts(request), 'Vector table alignment')
        if mode == 'or_dense':
            vectors = expertise['results'][qid]['doc']
            return [[vectors[i] for i in ids]]
        new = [hs['dense'][s] for s in questions]
        old = similarity(questions, texts)
        must(old is not None, 'E5 baseline unavailable')
        delta = np.abs(np.asarray(old) - np.asarray(new))
        capture.update(max_delta=float(delta.max()), n=delta.size)
        return new

    def use_sparse(docs, texts, req):
        must(texts == normalized and req == request, 'BM25 table alignment')
        # Preserve concept coverage. Only replace the Okapi score column.
        _, coverage = bm25(docs, texts, req)
        return hs['sparse'][qid], coverage

    with ExitStack() as stack:
        stack.enter_context(patch.object(ret, '_score_once', first))
        stack.enter_context(patch.object(ret, '_background', second))
        if mode in ('hs_dense', 'or_dense'):
            stack.enter_context(patch.object(ret.local, 'similarity', use_dense))
        if mode == 'hs_keyword':
            stack.enter_context(patch.object(ret, '_bm25', use_sparse))
        actual, info, _ = ret.retrieve(list(records.values()), profiles, catalog, indexed, request, topic)
    must(info['embedding'] and info['reranked'] > 0, 'Local model missing. No degraded fallback allowed.')
    # Recover scores immediately before the stable registration/source priority.
    weights = {}
    for doc, sc in zip(capture['docs'], capture['full'], strict=True):
        for r in doc.teams:
            b = capture['boost'].get((r['id'], r['url']), 0)
            weights[rid(r)] = sc['score'] + b + .01 * (topic in r['topics'])
    must(weights.keys() == records.keys(), 'Missing score for a bound work')
    order = sorted(records, key=lambda k: (-weights[k], -int(records[k]['paperGroup']),
                                         records[k]['id'], records[k]['url']))
    must([rid(r) for r in actual] == apply_priority(order, records), 'Workbench order reconstruction drift')
    return dict(rank=order, work=weights, doc={i: s['score'] for i, s in zip(ids, capture['votes'], strict=True)},
                actual=[rid(r) for r in actual], reranked=info['reranked'],
                **{k: capture[k] for k in ('max_delta', 'n') if k in capture})


def select(runtime_order, task):
    from src import judgment_team_fit as fit
    records, req = task['records'], task['request']
    ranked = [records[r] for r in runtime_order]
    all_fit = all(sum(r['domestic'] == domestic for r in ranked) <= limit
                  for domestic, limit in fit.SCREEN_LIMITS.items())
    links = {(records[r]['id'], records[r]['url']): cells for r, cells in task['links'].items()}
    chosen = fit._inventory(list(records.values()) if all_fit else ranked,
                            None if all_fit else req, links=links)
    pool = {'sources': {str(i): row for i, row in enumerate(chosen, 1)}, 'retrieval': {}}
    reading = [rid(pool['sources'][k]) for k in fit.reading_set(pool)]
    return dict(inventory=[rid(r) for r in chosen], reading=reading)


def run(snapshot, data, modes):
    import os
    import shutil
    started = perf_counter()
    manifest, views, queries = retrieval_input(data)
    cases = load(data/'private.json')
    frozen = connect(snapshot, 'replay-' + uuid.uuid4().hex[:12])
    must(frozen['snapshot'] == manifest['snapshot'], 'Inconsistent snapshot')
    cache = data/'runtime-cache'
    if not cache.exists():
        shutil.copytree(os.environ['DNEWS_TEAM_INDEX'], cache)
    os.environ['DNEWS_TEAM_INDEX'] = str(cache)
    from src import ic_judgment as store, judgment_team_fit as fit, research_subjects, team_retrieval as ret
    catalog = {r['id']: r for r in research_subjects.catalog()}
    (indexed, _, _), cards = store.evidence_index()
    tasks = {t['id']: t for t in store.tasks()}
    profiles = {}
    for tid, task in cases.items():
        p = fit._records({**tasks[tid], 'topic': task['topic']}, task['request'], catalog,
                         cards, indexed, scopes=('person', 'parent'))
        docs = list(unique_docs(ret.corpus(list(task['records'].values()), p, catalog, indexed)))
        must(export_corpus(docs, task['records']) == views[task['view']], 'Workbench corpus mismatch')
        profiles[tid] = p
    inputs = {}
    for mode in modes:
        start = perf_counter()
        scores = {}
        or_input = None
        if mode == 'or_dense':
            or_input = load(data/'expertise_papers.json')
            must(or_input['dataset'] == manifest['dataset'], 'Wrong OpenReview dataset')
        for tid, t in cases.items():
            vid = t['view']
            view = views[vid]
            if mode.startswith('hs_') and vid not in inputs:
                inputs[vid] = read_hs(data, vid, view, manifest['dataset'])
            for qid, key in t['queries'].items():
                req = scope_for(t['request'], key)
                row = native(t['records'], profiles[tid], catalog, indexed, req, t['topic'],
                             view, qid, mode, inputs.get(vid), or_input)
                if key is None:
                    row.update(select(row['actual'], t))
                    if mode == 'current':
                        for label in ('inventory', 'reading'):
                            must(row[label] == t['original_' + label], f'Live shortlist differed: {tid} {label}')
                scores[qid] = row
            print(mode, tid, len(scores), 'queries', round(perf_counter()-start, 2), 's', flush=True)
        save(data, mode, manifest, views, queries, scores, source=frozen['snapshot'],
             timings_s=round(perf_counter()-start, 3))
    print('Workbench time', round(perf_counter()-started, 3), 's')


if __name__ == '__main__':
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('path', type=Path)
    parser.add_argument('--mode', nargs='+', choices=MODES, default=MODES)
    args = parser.parse_args()
    run(args.snapshot, artifact_root(args.path), args.mode)
