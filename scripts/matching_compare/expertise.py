"""Offline adapter for OpenReview Expertise's official SPECTER2 + SciNCL ensemble."""
import argparse
from collections import defaultdict
import importlib.metadata
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter

from . import get_models
from .common import (SOURCE_REV, artifact_root, digest, load, must, offline,
                     retrieval_input, sha, write)
from .ranks import ranked, save


def verified_backend(checkout, weights, work, threads, batch):
    rev = subprocess.check_output(['git', '-C', str(checkout), 'rev-parse', 'HEAD'], text=True).strip()
    must(rev == SOURCE_REV, f'Use OpenReview Expertise revision {SOURCE_REV}')
    must(not subprocess.check_output(['git', '-C', str(checkout), 'status', '--porcelain', '--', 'expertise/models']),
         'Uncommitted changes to official models')
    get_models.check(weights)
    # Import the upstream model package directly. The server, GCP queue and
    # OpenReview API client are unnecessary for local archives and submissions.
    sys.path.insert(0, str(checkout / 'expertise' / 'models'))
    import torch
    from specter2_scincl import EnsembleModel
    torch.set_num_threads(threads)
    torch.manual_seed(0)
    model = EnsembleModel(specter_dir=str(weights), work_dir=str(work),
                          average_score=False, max_score=True, specter_batch_size=batch,
                          merge_alpha=0.5, use_cuda=False, use_redis=False, normalize_scores=True,
                          specter2_hf_dir=str(weights/'specter2_aug2023refresh_base'),
                          specter2_adapter_dir=str(weights/'specter2_aug2023refresh'),
                          scincl_hf_dir=str(weights/'scincl'))
    active = model.specter_predictor.model.active_adapters
    must(active is not None and 'proximity' in active.flatten(), f'Inactive SPECTER2 adapter: {active}')
    must(not model.specter_predictor.model.training and not model.scincl_predictor.model.training,
         'Dropout must be disabled for ranking')
    return model


def paper(id_, node):
    return {'id': id_, 'content': {k: node[k] for k in ('title', 'abstract')}, 'mdate': 1}


def archives(view):
    background = '__unbound_background__'
    profiles = defaultdict(list)
    owners = defaultdict(set)
    for row in view['pairs'].values():
        must(row['team'] != background, 'Reserved team identifier')
        owners[row['doc']].add(row['team'])
    # All engines see each background record. No collective background profile is eligible.
    for d in view['docs']:
        for team in sorted(owners[d['id']] or {background}):
            profiles[team].append(paper(d['id'], d))
    return profiles, background


def affinity(model, papers, reader_ids, qids):
    import torch
    preds = model.specter_predictor, model.scincl_predictor
    for pred in preds:
        pred.compute_paper_paper = papers
    scores = model.all_scores()
    must(set(model.test_id_list) == set(qids) and set(model.reviewer_ids) == set(reader_ids), 'Bad axes')
    must(list(scores.shape) == [len(qids), len(reader_ids)], 'Wrong affinity dimensions')
    for pred in preds:
        must(model.reviewer_ids == pred.reviewer_ids and model.test_id_list == pred.test_id_list,
             'OpenReview component IDs disagree')
    must(torch.isfinite(scores).all().item(), 'Invalid ensemble scores')
    return {qid: dict(zip(model.reviewer_ids, row, strict=True))
            for qid, row in zip(model.test_id_list, scores.tolist(), strict=True)}


def tokenize_stats(tok, items):
    counts = {}
    for key, item in items.items():
        text = item['title'] + tok.sep_token + item['abstract']
        ids = tok(text, add_special_tokens=False, truncation=True, max_length=510)['input_ids']
        counts[key] = dict(tokens=len(ids), unknown=ids.count(tok.unk_token_id))
    return counts


def embed(pred, prefix, tag, memory, expected, cache, replay=False):
    import numpy as np
    category = 'reviewer' if tag == 'publication' else 'submission'
    infile = Path(pred.work_dir) / (prefix + '_' + category + '_paper_data.json')
    meta = load(infile)
    must(set(meta) == set(expected), f'OpenReview skipped documents in {infile}')
    xname = cache / (prefix + '-' + tag + '.npz')
    # Key every reuse to the exact title and abstract consumed by the predictor.
    def key(k):
        return digest([meta[k]['title'], meta[k]['abstract']])
    if replay:
        with np.load(xname, allow_pickle=False) as z:
            must(z['input'].item() == digest(meta), 'OpenReview metadata mismatch')
            embeddings = dict(zip(z['ids'].tolist(), z['emb'].tolist(), strict=True))
    else:
        pred.cached_embeddings = {i: memory[key(i)] for i in meta if key(i) in memory}
        embeddings = pred.embed(infile)
        pred.cached_embeddings = {}
    must(set(embeddings) == set(expected), 'Missing embedding')
    arr = np.asarray(list(embeddings.values()), dtype='<f4')
    must(arr.shape == (len(meta), 768) and np.isfinite(arr).all() and
         (np.linalg.norm(arr, axis=1) > 0).all(), 'Invalid OpenReview embeddings')
    if not replay:
        np.savez(xname, input=digest(meta), ids=list(embeddings), emb=arr)
        memory.update({key(k): v for k, v in embeddings.items()})
    setattr(pred, tag + '_embeddings', embeddings)
    return sha(xname)


def evaluate(data, backend, weights, threads=4, batch=8, replay=False, translated=False):
    started = perf_counter()
    manifest, views, queries = retrieval_input(data)
    native_work = data / 'expertise-work'
    work = data / 'expertise-mt-work' if translated else native_work
    if translated:
        mt = load(data / 'translated.json')
        native = load(data / 'expertise.json')
        must(mt['dataset'] == native['dataset'] == manifest['dataset']
             and mt['queries'].keys() == queries.keys(), 'Translation inputs changed')
        queries = {key: {**q, **mt['queries'][key]} for key, q in queries.items()}
    work.mkdir(exist_ok=True)
    os.environ['TQDM_DISABLE'] = '1'
    model = verified_backend(backend, weights, work, threads, batch)
    versions = {pkg: importlib.metadata.version(pkg) for pkg in ('adapters', 'torch', 'transformers', 'numpy')}
    variants = {'expertise': {}, 'expertise_papers': {}}
    mem = defaultdict(dict)
    diagnostics = {}
    for view_id, view in views.items():
        start = perf_counter()
        cache = work / view_id
        cache.mkdir(exist_ok=True)
        subset = {k: q for k, q in queries.items() if q['view'] == view_id}
        docs = {d['id']: d for d in view['docs']}
        archive, background = archives(view)
        model.set_archives_dataset(archive)
        model.set_submissions_dataset({k: paper(k, q) for k, q in subset.items()})
        details = {}
        for name, pred in [('specter', model.specter_predictor), ('scincl', model.scincl_predictor)]:
            item = {'inputs': tokenize_stats(pred.tokenizer, subset)}
            for role, items in [('publication', docs), ('submission', subset)]:
                reuse = translated and role == 'publication'
                source_cache = native_work/view_id if reuse else cache
                item[role] = embed(pred, name, role, mem[name, role], items, source_cache, replay or reuse)
                if reuse:
                    must(item[role] == native['meta']['diagnostics'][view_id][name][role],
                         'The translated diagnostic must use identical publication vectors')
            details[name] = item
            print(view_id, name, 'completed', round(perf_counter()-start, 2), 's', flush=True)
        teams = affinity(model, False, archive, subset)
        papers = affinity(model, True, docs, subset)
        for qid in subset:
            teams[qid].pop(background, None)
            variants['expertise'][qid] = ranked(view, papers[qid], teams[qid])
            variants['expertise_papers'][qid] = ranked(view, papers[qid])
        diagnostics[view_id] = details
    for key, results in variants.items():
        info = dict(official_commit=SOURCE_REV, models=sha(get_models.LOCK), versions=versions,
                    normalization='upstream minmax per model and view', merge_alpha=0.5,
                    aggregation='max' if key == 'expertise' else 'paper',
                    timings_s=round(perf_counter()-started, 3), threads=threads, batch=batch,
                    diagnostics=diagnostics, replay=replay)
        if translated:
            key += '_mt'
            info['translation'] = sha(data/'translated.json')
        if replay:
            previous = load(data/(key + '.json'))
            must(previous['dataset'] == manifest['dataset'] and previous['results'] == results and
                 previous['meta']['diagnostics'] == diagnostics, f'OpenReview replay drift: {key}')
            print('Exact score replay verified', key, len(results))
        else:
            save(data, key, manifest, views, queries, results, **info)
            print('Scored', key, len(results), info['timings_s'], 's')


if __name__ == '__main__':
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path)
    parser.add_argument('--repo', type=Path)
    parser.add_argument('--weights', type=Path)
    parser.add_argument('--batch', type=int, default=8)
    parser.add_argument('--threads', type=int, default=4)
    parser.add_argument('--replay', action='store_true')
    parser.add_argument('--translated', action='store_true')
    opt = parser.parse_args()
    folder = artifact_root(opt.data)
    evaluate(folder, (opt.repo or folder.parent/'openreview-expertise').resolve(),
             (opt.weights or folder.parent/'weights').resolve(), opt.threads, opt.batch, opt.replay, opt.translated)
