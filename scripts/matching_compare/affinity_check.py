"""Recover raw cosine similarities from saved official embeddings and check both affinity matrices."""
import argparse
from collections import defaultdict
from pathlib import Path

from .common import artifact_root, load, must, offline, retrieval_input, sha, write


def check(data, name):
    import numpy as np
    import torch
    torch.set_num_threads(6)
    meta, views, queries = retrieval_input(data)
    result = load(data/(name+'.json'))
    must(meta['dataset'] == result['dataset'], 'Wrong affinity dataset')
    report = {}
    for vid, view in views.items():
        base = data/'expertise-work'/vid
        qfolder = base if name == 'expertise' else data/'expertise-mt-work'/vid
        observed = result['meta']['diagnostics'][vid]
        sample = {k for k, q in queries.items() if q['view'] == vid}
        payload, normalized = {}, []
        for model_name in ['specter', 'scincl']:
            vectors = {}
            for key, folder in [('publication', base), ('submission', qfolder)]:
                p = folder/(model_name + '-' + key + '.npz')
                must(observed[model_name][key] == sha(p), 'Changed embeddings')
                with np.load(p, allow_pickle=False) as values:
                    ids = values['ids'].tolist()
                    if key in payload:
                        must(ids == payload[key], 'Different axes')
                    payload[key] = ids
                    arr = torch.from_numpy(values['emb'])
                    vectors[key] = arr / (torch.linalg.vector_norm(arr, dim=1, keepdim=True)+1e-12)
            cos = vectors['submission'] @ vectors['publication'].T
            payload[model_name + '_cosine'] = cos.numpy()
            span = cos.max() - cos.min()
            norm = (cos - cos.min()) / span if span else cos.clamp(0., 1.)
            normalized.append(torch.round(norm*10000) / 10000)
        must(set(payload['submission']) == sample, 'Missing test query')
        joint = torch.round(sum(normalized)*5000)/10000
        payload['ensemble'] = joint.numpy()
        for j, qid in enumerate(payload['submission']):
            target = result['results'][qid]
            teams = defaultdict(set)
            lookup = {key: i for i, key in enumerate(payload['publication'])}
            must(lookup.keys() == target['doc'].keys(), 'Unexpected document set')
            for row in view['pairs'].values():
                teams[row['team']].add(lookup[row['doc']])
            for did, value in target['doc'].items():
                must(value == float(joint[j, lookup[did]]), f'OpenReview paper mismatch {qid} {did}')
            for team, value in target['team'].items():
                maxima = [v[j, list(teams[team])].max() for v in normalized]
                expected = torch.round(sum(maxima)*5000)/10000
                must(float(expected) == value, f'OpenReview team mismatch {qid} {team}')
        file = qfolder/'raw-cosines.npz'
        np.savez(file, **payload)
        report[vid] = dict(raw=sha(file), observations=joint.numel(), teams=len(teams)*len(sample))
    print(name, sum(r['observations'] for r in report.values()), 'document affinities',
          sum(r['teams'] for r in report.values()), 'team affinities checked')
    return report


if __name__ == '__main__':
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    folder = artifact_root(parser.parse_args().path)
    write(folder/'cosines.json', {name: check(folder, name) for name in ('expertise','expertise_mt')})
