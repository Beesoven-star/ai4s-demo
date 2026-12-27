"""Isolate the final topic boost when a work is indexed through several public records."""
import argparse
import os
from pathlib import Path

from .common import artifact_root, load, must, offline, retrieval_input, scope_for, write
from .metrics import domestic
from .snapshot import connect
from .workbench import native, select


def run(snapshot, data):
    manifest, views, _ = retrieval_input(data)
    frozen = connect(snapshot, 'topic-check')
    must(frozen['snapshot'] == manifest['snapshot'], 'Mismatched snapshot')
    os.environ['DNEWS_TEAM_INDEX'] = str(data / 'runtime-cache')
    from src import ic_judgment as store, judgment_team_fit as fit, research_subjects
    (index, suppl, identities), cards = store.evidence_index()
    reverse = store.cards(link_materials=True, material_graph=(index, suppl, dict(reversed(list(identities.items())))))
    original = load(data / 'current.json')
    must(original['dataset'] == manifest['dataset'], 'Wrong control scores')
    catalog = {r['id']:r for r in research_subjects.catalog()}
    jobs = {t['id']:t for t in store.tasks()}
    cases = load(data / 'private.json')
    diffs = {}
    for tid, t in cases.items():
        task = {**jobs[tid], 'topic':t['topic']}
        current = t['records']
        compared = set()
        for credit, card in reverse.items():
            for work in card['results']:
                if len(work.get('materialLinks',())) < 2:
                    continue
                for key, row in current.items():
                    if (row['id'] == credit and row['title'] == work['title'] and
                            row['url'] in {s['url'] for s in work['sources']}):
                        compared.add(key)
        # Compare only topic labels for the exact same team and work. No new links or scores.
        from .prepare import rid
        alternate = {rid(r):r for r in fit._records(task, t['request'], catalog, reverse, index)}
        rows = {k:{**r,'topics':alternate[k]['topics']} if k in compared and k in alternate else r
                for k,r in current.items()}
        changed = [k for k,r in rows.items() if r['topics'] != current[k]['topics']]
        relevant = [k for k in changed if (t['topic'] in rows[k]['topics']) != (t['topic'] in current[k]['topics'])]
        detail = {}
        if relevant:
            profiles = fit._records(task, t['request'], catalog, cards, index, scopes=('person','parent'))
            for qid, code in t['queries'].items():
                ref = original['results'][qid]
                res = native(rows, profiles, catalog, index, scope_for(t['request'], code), t['topic'],
                             views[t['view']], qid, 'current')
                must(res['doc'] == ref['doc'], 'This comparison changed document scores')
                detail[qid] = dict(same=res['rank'] == ref['rank'],
                                   same10=res['rank'][:10] == ref['rank'][:10],
                                   same5=domestic(ref['rank'], current)[:5] == domestic(res['rank'], rows)[:5])
                if code is None:
                    chosen = select(res['actual'], {**t,'records':rows})
                    detail[qid]['reading'] = chosen['reading'] == ref['reading']
        diffs[tid] = dict(checked=len(compared), changed=changed, relevant=relevant, queries=detail)
        print(tid, len(compared), len(changed), len(relevant), list(detail.values()))
    write(data/'source-order.json', dict(dataset=manifest['dataset'], tasks=diffs))


if __name__ == '__main__':
    offline()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('snapshot', type=Path)
    p.add_argument('data', type=Path)
    args = p.parse_args()
    run(args.snapshot, artifact_root(args.data))
