"""Evaluate exact cited works, independent comparison targets and protected shortlists."""
import argparse
from collections import Counter
from pathlib import Path
import os
import random
import statistics

from .common import artifact_root, digest, load, must, offline, retrieval_input, sha, write
from .workbench import apply_priority, select

METHODS = {
    'current': '现有算法',
    'expertise': 'OpenReview Expertise',
    'haystack': 'Haystack 混合检索',
    'haystack_domain': 'Haystack ＋现有分词',
    'expertise_papers': 'OpenReview 仅按论文',
    'e5': '仅 E5 向量',
    'hs_dense': '仅换 Haystack 向量检索',
    'hs_keyword': '仅换 Haystack 关键词分数',
    'or_dense': '仅换 OpenReview 语义分数',
    'expertise_mt': 'OpenReview ＋自动英译'
}
PRIMARY = ('current', 'expertise', 'haystack')
TARGETS = ('offer_pairs', 'direct', 'peer', 'linked', 'offer_teams')


def domestic(order, rows, distinct=True):
    seen, result = set(), []
    for key in order:
        row = rows[key]
        if not row['domestic'] or (distinct and row['id'] in seen):
            continue
        result.append(key)
        seen.add(row['id'])
    return result


def first_match(order, ref, rows):
    ranks = {}
    for target in TARGETS:
        ranks[target] = next((n for n, k in enumerate(order, 1)
                              if (rows[k]['id'] if target == 'offer_teams' else k) in ref[target]), None)
    return ranks


def hit(value, k=None):
    return int(value is not None and (k is None or value <= k))


def profile(rows, field, at=None):
    return {target: sum(hit(row[field][target], at) for row in rows) for target in TARGETS}


def read_labelled(data, method, manifest, views, queries):
    item = load(data / (method+'.json'))
    must(item['dataset'] == manifest['dataset'] and item['method'] == method, 'Incompatible scores')
    results = item['results']
    must(set(results) == set(queries), 'Query mismatch')
    for qid, q in queries.items():
        row = results[qid]
        allowed = views[q['view']]['pairs']
        must(Counter(row['rank']) == Counter(allowed.keys()), f'Candidate mismatch {method} {qid}')
        must(row['doc'].keys() == {d['id'] for d in views[q['view']]['docs']}, 'Document mismatch')
    return results


def linked_document_ids(ref, view, index):
    from src import team_retrieval as ret
    targets = {view['pairs'][rid]['doc'] for rid in ref['direct'] + ref['offer_pairs']}
    for s in ref['sources']:
        for u in [s.get('workUrl'), s.get('url')]:
            if u and s.get('title'):
                targets.update(index.get(ret._key(u, s['title']), ()))
    return targets


def evaluate(method, results, cases, views):
    totals, tasks = [], {}
    for tid, t in cases.items():
        from src import team_retrieval as ret
        rows = t['records']
        view = views[t['view']]
        index = {}
        for d in view['docs']:
            index.setdefault(ret._key(d['url'], d['title']), set()).add(d['id'])
        full = next(k for k, code in t['queries'].items() if code is None)
        task_rank = results[full]['rank']
        priority = apply_priority(task_rank, rows)
        selected = select(priority, t)
        if method == 'current':
            must(selected['inventory'] == t['original_inventory'] and selected['reading'] == t['original_reading'],
                 'Current shortlist differs from workbench')
        if 'actual' in results[full]:
            must(priority == results[full]['actual'] and selected['reading'] == results[full]['reading'],
                 'Priority/shortlist mismatch')
        task_teams = domestic(task_rank, rows)
        task_works = domestic(task_rank, rows, False)
        priority_works = domestic(priority, rows, False)
        metrics = {}
        for qid, key in t['queries'].items():
            if key is None:
                continue
            ref = t['references'][key]
            order = results[qid]['rank']
            raw_teams = domestic(order, rows)
            raw_works = domestic(order, rows, False)
            pinned_teams = domestic(apply_priority(order, rows), rows)
            orders = dict(raw=raw_teams, works=raw_works, priority=pinned_teams,
                          full=task_teams, full_works=task_works, full_priority=priority_works,
                          reading=domestic(selected['reading'], rows, False))
            detail = {name: first_match(keys, ref, rows) for name, keys in orders.items()}
            detail.update(qid=qid, top=raw_teams[:10], work_top=raw_works[:10], priority_top=pinned_teams[:10])
            docs = results[qid]['doc']
            ranked_ids = sorted(docs, key=lambda docid: (-docs[docid], docid))
            matches = linked_document_ids(ref, view, index)
            detail['sources'] = {d: n for n, d in enumerate(ranked_ids, 1) if d in matches}
            detail['docs'] = ranked_ids[:10]
            metrics[key] = detail
            totals.append(detail)
        tasks[tid] = dict(task_query=full, indicators=metrics, team_top=task_teams[:10],
                          work_top=task_works[:10], priority_top=priority_works[:10], **selected)
    counts = {name + str(k): profile(totals, name, k)
              for name in ('raw', 'works', 'priority', 'full', 'full_works', 'full_priority')
              for k in (1, 3, 5, 10)}
    counts['reading'] = profile(totals, 'reading')
    return dict(counts=counts, tasks=tasks)


def controls(cases, repeats):
    """Negative control. Randomize ranking only; every evidence and priority rule stays enabled."""
    out = []
    for seed in range(repeats):
        rng = random.Random(seed)
        checks, payload = [], {}
        for tid, t in cases.items():
            rows = t['records']
            rand = sorted(rows)
            rng.shuffle(rand)
            protected = select(apply_priority(rand, rows), t)['reading']
            payload[tid] = protected
            for ref in t['references'].values():
                checks.append(dict(reading=first_match(domestic(protected, rows, False), ref, rows),
                                   raw=first_match(domestic(rand, rows, False), ref, rows)))
        out.append(dict(seed=seed, selected=payload, reading=profile(checks, 'reading'), raw=profile(checks, 'raw', 10)))
        if seed % 10 == 0:
            print('Randomized control', seed+1, 'of', repeats, flush=True)
    stats = {}
    for stage in ('raw', 'reading'):
        stats[stage] = {}
        for target in TARGETS:
            values = [item[stage][target] for item in out]
            stats[stage][target] = dict(lo=min(values), hi=max(values), mean=statistics.mean(values))
    return dict(statistics=stats, runs=out)


def compare(reference, other, cases):
    results = {}
    for tid, t in cases.items():
        for qid, key in t['queries'].items():
            left, right = reference[qid], other[qid]
            a, b = left['rank'], right['rank']
            teams_left = domestic(a, t['records'])[:5]
            teams_right = domestic(b, t['records'])[:5]
            results[qid] = dict(task=tid, code=key, identical=a == b, top10=a[:10] == b[:10],
                                team5=teams_left == teams_right, common5=len(set(teams_left) & set(teams_right)),
                                first_diff=next((i for i, (x, y) in enumerate(zip(a,b), 1) if x != y), None),
                                **{field: right[field] for field in ('max_delta','n') if field in right})
    return results


def summarize(data, repeats, methods):
    os.environ['DNEWS_TEAM_INDEX'] = str(data/'runtime-cache')
    manifest, views, queries = retrieval_input(data)
    cases = load(data/'private.json')
    rows = [r for t in cases.values() for r in t['references'].values()]
    total = {key: sum(bool(r[key]) for r in rows) for key in TARGETS}
    must(len(rows) == manifest['indicators'], 'Unexpected metric count')
    meta = {'dataset': manifest['dataset'], 'available': total, 'methods': {}, 'inputs': {}}
    base = read_labelled(data, 'current', manifest, views, queries)
    for method in methods:
        results = read_labelled(data, method, manifest, views, queries)
        payload = evaluate(method, results, cases, views)
        payload['compared'] = compare(base, results, cases)
        meta['inputs'][method] = sha(data/(method+'.json'))
        meta['methods'][method] = payload
        print(method, 'top5, reading', [[item[key] for key in TARGETS] for item in
                                        (payload['counts']['raw5'], payload['counts']['reading'])])
    if repeats > 0:
        info = controls(cases, repeats)
        write(data/'controls.json', dict(dataset=manifest['dataset'], **info))
    if (data/'controls.json').exists():
        info = load(data/'controls.json')
        must(info['dataset'] == manifest['dataset'], 'Unexpected controls dataset')
        meta['controls'] = dict(n=len(info['runs']), results=info['statistics'], sha=sha(data/'controls.json'))
        print('Randomized', meta['controls']['n'], meta['controls']['results']['reading'])
    name = 'evaluation.json' if list(methods) == list(METHODS) else 'partial.json'
    write(data/name, meta)


if __name__ == '__main__':
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    parser.add_argument('--controls', type=int, default=0)
    parser.add_argument('--methods', choices=list(METHODS), nargs='+', default=list(METHODS))
    opt = parser.parse_args()
    summarize(artifact_root(opt.path), opt.controls, opt.methods)
