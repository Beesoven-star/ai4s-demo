"""Independent arithmetic checks on full outputs, plus optional warm/cold comparison."""
import argparse
from collections import Counter
from pathlib import Path

from .common import artifact_root, digest, load, must, offline, retrieval_input, sha, write
from .metrics import METHODS, TARGETS, PRIMARY
from .prepare import rid


def tokenizer_counts(path):
    x = load(path)
    result = {}
    for name in ('specter', 'scincl'):
        rows = [q for diag in x['meta']['diagnostics'].values() for q in diag[name]['inputs'].values()]
        result[name] = {k: sum(row[k] for row in rows) for k in ('unknown','tokens')}
    return result


def timing(data, manifest, queries):
    import numpy as np
    fn = data/'latency.json'
    if not fn.exists():
        return None
    timing = load(fn)
    must(timing['dataset'] == manifest['dataset'] and timing['n'] == len(queries), 'Stale timing')
    rows = timing['samples']
    must(timing['maximum_delta'] < 1e-5 and len(rows) == len(queries)*timing['repeats'],
         'Timing misses queries or returns different scores')
    must({(row['qid'], row['repeat']) for row in rows} ==
         {(qid, i) for qid in queries for i in range(timing['repeats'])}, 'Duplicate timing')
    for n, record in timing['summary_ms'].items():
        vs = [r['times_ms'][n] for r in rows]
        must(min(vs) > 0 and np.isclose(np.median(vs), record['median']) and
             np.isclose(np.percentile(vs, 90), record['p90']), 'Timing summary mismatch')
    return {k:timing[k] for k in ['n', 'repeats', 'warmup', 'summary_ms', 'maximum_delta']}


def confirm_fusion(data, manifest, queries, cases):
    """Recount after composing the full raw lists independently of the Haystack joiner."""
    fn = data/'fusion.json'
    if not fn.exists():
        return {}
    bundle = load(fn)
    must(bundle['dataset'] == manifest['dataset'], 'Stale fusion')
    results = {}
    for name, expected in bundle['sources'].items():
        must(name in METHODS, 'Unknown fusion input')
        results[name] = load(data/(name+'.json'))['results']
        must(digest(results[name]) == expected, 'New inputs to the joiner')
    summary = {}
    for key, item in bundle['stats'].items():
        members = key.split('+')
        orders = {}
        for qid in queries:
            reference = results[members[0]][qid]['rank']
            positions = [{k:i+1 for i,k in enumerate(results[name][qid]['rank'])} for name in members]
            votes = {r:sum(1 / (60 + pos[r]) for pos in positions) / (len(members) / 61)
                     for r in reference}
            orders[qid] = sorted(reference, key=lambda k: -votes[k])
        must(digest(orders) == item['order_digest'], 'Full fusion order mismatch')
        counts = {stage:Counter() for stage in ['raw3','raw5','full10']}
        for case in cases.values():
            rows = case['records']
            tq = next(q for q,k in case['queries'].items() if k is None)
            full = [k for k in orders[tq] if rows[k]['domestic']][:10]
            for qid, cid in case['queries'].items():
                if cid is None:
                    continue
                chosen = {}
                for k in orders[qid]:
                    if rows[k]['domestic']:
                        chosen.setdefault(rows[k]['id'], k)
                shortlist = list(chosen.values())[:5]
                sample = item['indicators'][qid]
                must(shortlist == sample['teams'] and full == sample['works'], 'Fused roster drift')
                for target in TARGETS:
                    keys = set(case['references'][cid][target])
                    for stage, candidates in [('raw3',shortlist[:3]), ('raw5',shortlist), ('full10',full)]:
                        values = [rows[k]['id'] for k in candidates] if target == 'offer_teams' else candidates
                        counts[stage][target] += int(bool(set(values) & keys))
        must(counts == item['values'], 'Fusion miscount')
        summary[key] = {k:item[k] for k in ['values','label']}
    return summary


def validate(data, second=None):
    import numpy as np
    manifest, views, queries = retrieval_input(data)
    cases, ev = load(data/'private.json'), load(data/'evaluation.json')
    must(manifest['dataset'] == ev['dataset'] and ev['methods'].keys() == METHODS.keys(), 'Wrong evaluation')
    report = dict(dataset=ev['dataset'], verified={}, warm_cold={}, scope={})
    tags = {}
    for tid, task in cases.items():
        rows = task['records']
        pairs = views[task['view']]['pairs']
        must(set(rows) == set(pairs), 'Retrieval keys')
        for rid_, row in rows.items():
            pair = pairs[rid_]
            must(rid_ == rid(row) and (row['id'], row['domestic']) == (pair['team'], pair['domestic']),
                 'Identity mismatch')
        for cid, ref in task['references'].items():
            direct = set()
            transferable = set()
            for proof in ref['proof']:
                must(proof['kind'] in ('record','annotation'), 'Ineligible proof type')
                k = rid(dict(id=proof['subjectId'], url=proof.get('workUrl') or proof['url']))
                direct.add(k)
                if not proof.get('publicationOnly'):
                    transferable.add(k)
            eligible = {o['id'] for o in ref['offers'] if not o['limited']} - set(task['owners'])
            peer = {x for x in transferable if rows[x]['id'] in eligible}
            must(direct == set(ref['direct']) and peer == set(ref['peer']), 'Mismatched proof or peer')
            must(direct <= rows.keys() and peer <= direct, 'Reference not bound to its work')
            tags[tid, cid] = bool(direct), bool(peer), bool(ref['offer_pairs'])
    report['scope']['indicators'] = len(tags)
    report['scope']['population'] = [sum(x) for x in zip(*tags.values())]
    report['scope']['views'] = {vid: dict(documents=len(v['docs']), pairs=len(v['pairs']),
                                           teams=len({x['team'] for x in v['pairs'].values()}),
                                           domestic_works=sum(x['domestic'] for x in v['pairs'].values()),
                                           domestic_teams=len({x['team'] for x in v['pairs'].values() if x['domestic']}))
                                 for vid, v in views.items()}
    if second:
        must(data != second, 'A rerun needs separate files')
        m2, _, _ = retrieval_input(second)
        must(m2 == manifest, 'Rerun dataset differs')
        ev2 = load(second/'evaluation.json')
        must(ev2['methods'] == ev['methods'], 'Evaluation drift')
    for name, summary in ev['methods'].items():
        output = data/(name+'.json')
        must(ev['inputs'][name] == sha(output), 'Changed scores')
        scores = load(output)
        must(scores['dataset'] == ev['dataset'] and set(scores['results']) == set(queries), 'Inputs not shared')
        if second:
            cold = load(second/(name+'.json'))
            must(cold['results'] == scores['results'], 'Scores/rank drift: ' + name)
            report['warm_cold'][name] = digest(cold['results'])
        check = {k: Counter() for k in summary['counts']}
        for tid, payload in summary['tasks'].items():
            case = cases[tid]
            bound = case['records']
            view = views[case['view']]
            def split(order):
                works = [k for k in order if bound[k]['domestic']]
                chosen = {}
                for k in works:
                    chosen.setdefault(bound[k]['id'],k)
                return works, list(chosen.values())
            def orders(qid):
                values = scores['results'][qid]
                order = values['rank']
                must(Counter(order) == Counter(bound.keys()), 'Duplicate or missing binding')
                must(set(values['doc']) == {d['id'] for d in view['docs']}, 'Document coverage')
                priority = sorted(order, key=lambda k: (not bound[k]['registered'], not bound[k]['origin']))
                return (*split(order), *split(priority))
            full_works, full, fixed_works, _ = orders(payload['task_query'])
            reading = payload['reading']
            must(set(reading) <= set(payload['inventory']) and len(set(reading)) == len(reading), 'Invalid reading')
            if name == 'current':
                must(reading == case['original_reading'], 'Deployment disagreement')
            for cid, rec in payload['indicators'].items():
                works, raw, _, priority = orders(rec['qid'])
                must(rec['top'] == raw[:10] and rec['work_top'] == works[:10], 'Saved roster mismatch')
                ds = {'raw': raw, 'works': works, 'full':full, 'full_works':full_works,
                      'full_priority':fixed_works, 'priority':priority, 'reading':split(reading)[0]}
                ref = case['references'][cid]
                for mode, lst in ds.items():
                    for target in TARGETS:
                        keys = set(ref[target])
                        ranked = [bound[k]['id'] for k in lst] if target == 'offer_teams' else lst
                        rank = min((ranked.index(k)+1 for k in keys if k in ranked), default=None)
                        must(rank == rec[mode][target], 'Reference rank mismatch')
                        for n in ([None] if mode == 'reading' else [1,3,5,10]):
                            check[mode+str(n or '')][target] += int(bool(set(ranked[:n]) & keys))
        must(all(dict(check[k]) == summary['counts'][k] for k in check), 'Aggregate error')
        report['verified'][name] = dict(queries=len(scores['results']), totals=len(check)*len(TARGETS))
    if ev.get('controls'):
        ctrl = load(data/'controls.json')
        must(sha(data/'controls.json') == ev['controls']['sha'] and len(ctrl['runs']) == ev['controls']['n'],
             'Control mismatch')
        for r in ctrl['runs']:
            for target in ('offer_pairs', 'direct', 'peer'):
                total = sum(bool(set(v[target]) & set(r['selected'][t])) for t, c in cases.items()
                            for v in c['references'].values())
                must(total == r['reading'][target], 'Control miscount')
        if second:
            must(ctrl == load(second/'controls.json'), 'Control drift')
    for n in ('expertise','expertise_mt'):
        report[n] = tokenizer_counts(data/(n+'.json'))
    if second:
        for name in ['vectors','hs-modules']:
            for f in (data/name).glob('*.np*'):
                must(sha(f) == sha(second/name/f.name), 'Rerun array changed: '+f.name)
        must(load(data/'translated.json')['queries'] == load(second/'translated.json')['queries'], 'MT drift')
        if (second/'runtime-cache'/'features.sqlite').exists():
            report['model_cache'] = sha(second/'runtime-cache'/'features.sqlite')
        report['warm_cold']['runs'] = [sha(p/'evaluation.json') for p in [data,second]]
    report['timings'] = [r for path in ([data, second] if second else [data])
                          if (r := timing(path, manifest, queries))]
    report['fusion'] = confirm_fusion(data, manifest, queries, cases)
    if (data/'batch-check.json').is_file():
        single = load(data/'batch-check.json')
        group = load(data/'expertise.json')['results']
        must(single['dataset'] == manifest['dataset'] and single['orders'].keys() == queries.keys(),
             'Mismatched individual queries')
        same = 0
        totals = Counter()
        for c in cases.values():
            records = c['records']

            def head(order):
                top = {}
                for k in order:
                    if records[k]['domestic']:
                        top.setdefault(records[k]['id'], k)
                return list(top.values())[:5]

            for qid, code in c['queries'].items():
                order = single['orders'][qid]
                must(Counter(order) == Counter(records.keys()), 'Missing candidate in individual query')
                top = head(order)
                same += int(top == head(group[qid]['rank']))
                if code is not None:
                    for target in ['offer_pairs', 'direct', 'peer']:
                        totals[target] += int(bool(set(top) & set(c['references'][code][target])))
        must(same == single['comparison']['same_top5'] and
             all(single['metrics']['raw5'][k] == v for k, v in totals.items()), 'Single query mismatch')
        report['single'] = dict(same=same, raw5=totals)
    if second:
        for fn in ['expanded.json', 'sensitivity-scores.json', 'sensitivity.json', 'fusion.json', 'batch-check.json', 'source-order.json']:
            if (data/fn).exists() or (second/fn).exists():
                must(load(data/fn) == load(second/fn), 'Extra diagnostic differs: ' + fn)
    if (data/'source-order.json').exists():
        order_control = load(data/'source-order.json')
        jobs = order_control['tasks']
        must(order_control['dataset'] == manifest['dataset'] and jobs.keys() == cases.keys(),
             'Different source-order inputs')
        for tid, x in jobs.items():
            must(set(x['relevant']) <= set(x['changed']) <= set(cases[tid]['records']) and
                 set(x['queries']) == (set(cases[tid]['queries']) if x['relevant'] else set()),
                 'Source-order diagnostic incomplete')
        obs = [v for r in jobs.values() for v in r['queries'].values()]
        report['source_order'] = dict(changed=len({k for i in jobs.values() for k in i['changed']}),
                                      affected=len(obs), reordered=sum(not i['same'] for i in obs),
                                      top_diff=sum(not i['same10'] for i in obs),
                                      domestic_diff=sum(not i['same5'] for i in obs),
                                      read_diff=sum(not i.get('reading', True) for i in obs))
    report['evaluation'] = sha(data/'evaluation.json')
    report['evidence_agreement'] = all(ref['local_direct'] == ref['direct'] for t in cases.values()
                                       for ref in t['references'].values())
    write(data / 'validation.json', report)
    print('Verified', len(tags), 'criteria,', len(report['verified']), 'methods. Cold rerun:', bool(second))


if __name__ == '__main__':
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    parser.add_argument('--second', type=Path)
    args = parser.parse_args()
    validate(artifact_root(args.path), artifact_root(args.second) if args.second else None)
