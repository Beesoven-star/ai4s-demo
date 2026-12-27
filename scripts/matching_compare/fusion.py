"""Post-hoc check for complementary rankings. Same shortlist budgets, no learning."""
import argparse
from pathlib import Path

from .common import artifact_root, digest, load, must, offline, retrieval_input, write
from .metrics import METHODS, domestic, first_match, profile, read_labelled


EXTRAS = [('haystack',), ('haystack_domain',), ('expertise',),
          ('expertise', 'haystack'), ('expertise', 'haystack_domain')]


def join(joiner, orders):
    from haystack import Document
    inputs = [[Document(id=key, content=key) for key in order] for order in orders]
    out = joiner.run(documents=inputs)['documents']
    return [d.id for d in out]


def manual(orders):
    """Check the official score normalization and stable sorting using only input positions."""
    votes = {}
    for order in orders:
        for index, key in enumerate(order, 1):
            votes[key] = votes.get(key, 0.) + 1. / (60 + index)
    return sorted(votes, key=lambda k: -votes[k] / (len(orders) / 61))


def run(data):
    from haystack.components.joiners import DocumentJoiner
    manifest, views, queries = retrieval_input(data)
    engines = dict.fromkeys(['current', *(x for e in EXTRAS for x in e)])
    results = {n:read_labelled(data, n, manifest, views, queries) for n in engines}
    joiner = DocumentJoiner(join_mode='reciprocal_rank_fusion')
    ranked = {}
    for extra in EXTRAS:
        methods = ('current', *extra)
        bundle = {}
        for qid in queries:
            orders = [results[n][qid]['rank'] for n in methods]
            fused = join(joiner, orders)
            must(fused == manual(orders), 'Fusion differs from reference calculation')
            bundle[qid] = fused
        ranked['+'.join(methods)] = bundle

    # Assess references only after every list has been fused.
    jobs = load(data/'private.json')
    summary = {}
    for name, ranks in ranked.items():
        scored = {}
        for task in jobs.values():
            rows = task['records']
            tq = next(q for q, key in task['queries'].items() if key is None)
            full = domestic(ranks[tq], rows, distinct=False)
            for qid, key in task['queries'].items():
                if key is None:
                    continue
                ref = task['references'][key]
                order = domestic(ranks[qid], rows)
                scored[qid] = dict(raw=first_match(order, ref, rows), full=first_match(full, ref, rows),
                                   teams=order[:5], works=full[:10])
        measures = dict(raw3=profile(scored.values(), 'raw', 3),
                        raw5=profile(scored.values(), 'raw', 5), full10=profile(scored.values(), 'full', 10))
        summary[name] = dict(label=' ＋ '.join(METHODS[x] for x in name.split('+')),
                             values=measures, indicators=scored, order_digest=digest(ranks))
        print(name, [s['offer_pairs'] for s in measures.values()], measures['raw5']['direct'],
              measures['raw5']['peer'])
    write(data/'fusion.json', dict(dataset=manifest['dataset'], stats=summary,
                                   sources={k:digest(res) for k,res in results.items()}))


if __name__ == '__main__':
    offline()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('data', type=Path)
    run(artifact_root(p.parse_args().data))
