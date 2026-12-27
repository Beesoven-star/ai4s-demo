"""A result order always consists of unique team-work bindings, never implicit affiliations."""
import math

from .common import must, write


def structural_order(view, doc_scores, team_scores=None):
    pairs = view['pairs']
    must(set(doc_scores) == {doc['id'] for doc in view['docs']}, 'Inconsistent score universe')
    must(all(math.isfinite(x) for x in doc_scores.values()), 'Invalid document score')
    if team_scores is not None:
        must({r['team'] for r in pairs.values()} == set(team_scores), 'Team set mismatch')
        must(all(math.isfinite(x) for x in team_scores.values()), 'Invalid team score')

    def sortkey(key):
        row = pairs[key]
        # The OpenReview ensemble takes each model's maximum separately. To produce a
        # work list, follow team affinity first, then the joint paper score within team.
        return (-(team_scores or {}).get(row['team'], 0), -doc_scores[row['doc']], key)

    return sorted(pairs, key=sortkey)


def save(path, method, manifest, views, queries, results, **meta):
    must(set(results) == set(queries), 'Missing or extra query')
    for qid, output in results.items():
        keys = views[queries[qid]['view']]['pairs']
        must(set(keys) == set(output['rank']) and len(keys) == len(output['rank']), 'Incomplete ranking')
    write(path / (method + '.json'), dict(dataset=manifest['dataset'], method=method,
                                          meta=meta, results=results))


def ranked(view, scores, team_scores=None):
    return dict(rank=structural_order(view, scores, team_scores), doc=scores,
                **({'team': team_scores} if team_scores is not None else {}))
