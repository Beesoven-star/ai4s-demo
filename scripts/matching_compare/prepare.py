"""Export a uniform workbench search payload. Keep references and policy data separate."""
import argparse
from collections import defaultdict
from pathlib import Path
import os

from .common import (API_VERSION, artifact_root, digest, must, offline, query_content,
                     scope_for, sha, write)
from .snapshot import connect


def rid(row):
    return 'r' + digest([row['id'], row['url']])[:24]


def unique_docs(docs):
    # Exactly the grouping in team_retrieval._score_once. Checked against the real call below.
    seen = set()
    for doc in docs:
        key = (doc.project or {}).get('awardKey')
        if key:
            if key in seen:
                continue
            seen.add(key)
        yield doc


def lexical(text):
    from src import team_retrieval as ret
    # Hex keeps a bilingual concept such as "@xxx yyy" one BM25 term, even with punctuation.
    return ' '.join(word.encode().hex() for word in ret._lexical(text)[0].elements())


def export_corpus(docs, rows):
    from src import team_retrieval as ret
    documents, pairs, seen = [], {}, set()
    for doc in docs:
        text = doc.text()
        title, _, abstract = text.partition('\n')
        key = [doc.url, doc.title, text, doc.project]
        did = 'd' + digest(key)[:24]
        must(did not in seen, 'Duplicate document ID')
        seen.add(did)
        documents.append(dict(id=did, title=title, abstract=abstract, text=text,
                              url=doc.url, bucket=ret._bucket(doc), lexical=lexical(text),
                              heading=lexical(doc.title)))
        for r in doc.teams:
            key = rid(r)
            must(key not in pairs, 'A team-work pair has multiple documents')
            pairs[key] = dict(team=r['id'], doc=did, domestic=r['domestic'])
    must(set(pairs) == set(rows), 'An eligible pair lacks its source document')
    return {'docs': documents, 'pairs': pairs}


def reference(task, p, rows):
    from src import ic_judgment as store, judgment_evidence as ev
    # Read what the user can actually see, including valid pre-existing reviews.
    # These labels are only used downstream for diagnostics, never by a search backend.
    audit = ev.inspect(task)
    comparison = store.compare(task, True)
    decisions = {d['id']: d['offers'] for d in comparison['decisions']}
    assigned = sorted(owner['id'] for owner in comparison.get('owners', []))
    references = {}
    local = defaultdict(list)
    ev._direct(p['request'], p['records'], local, p['links'])

    def key(s):
        return rid({'id': s['subjectId'], 'url': s.get('workUrl') or s['url']})

    for metric in audit['rows']:
        code = metric['id']
        offers = decisions.get(code, [])
        direct = [r for r in metric['sources'] if r['kind'] in ('record', 'annotation') and r.get('subjectId')]
        unassigned = {r['id'] for r in offers if not r['limited']} - set(assigned)
        targets = sorted({key(s) for s in direct})
        peer = sorted({key(s) for s in direct if not s.get('publicationOnly') and s['subjectId'] in unassigned})
        local_direct = sorted({key(s) for s in local[code]})
        # A source that cannot be joined to its own work must not silently count for a different one.
        must(set(targets + local_direct) <= rows.keys(), f'Unbound proof: {code}')
        linked = sorted(rid({'id': team, 'url': url}) for (team, url), cells in p['links'].items()
                        if code in cells)
        offer_pairs = {rid({'id': offer['id'], 'url': offer.get('workUrl') or offer['source']['url']})
                       for offer in offers}
        references[code] = dict(label=metric['label'], conditions=metric['conditions'], status=metric['status'],
                                direct=targets, peer=peer, local_direct=local_direct, linked=linked,
                                offers=offers, offer_pairs=sorted(offer_pairs & rows.keys()),
                                offer_teams=sorted({s['id'] for s in offers}),
                                proof=direct, sources=metric['sources'], ask=metric['ask'])
    must(list(references) == list(p['request']['indicators']), 'Audit criteria differ from the task')
    return references, assigned


def query(request, view):
    from src import team_retrieval as ret
    title, abstract = query_content(request)
    return dict(title=title, abstract=abstract, view=view,
                expanded=ret.query_texts(request), lexical=lexical(ret.terms.task_text(request)))


def export(snapshot, path, task_filter=None):
    from src import ic_judgment as store, judgment_team_fit as fit, research_subjects, team_retrieval as ret
    tasks = [t for t in store.tasks() if not task_filter or t['id'] in task_filter]
    must(tasks and (not task_filter or set(task_filter) == {t['id'] for t in tasks}), 'Unknown or empty tasks')
    catalog = {r['id']: r for r in research_subjects.catalog()}
    (indexed, _, _), cards = store.evidence_index()
    cases, queries, views = {}, {}, {}
    for task in tasks:
        tid = task['id']
        config = store.task_config(tid)
        p = fit.candidate_pool(task, config, catalog, cards, indexed)
        req = p['request']
        rows = {rid(r): r for r in p['records']}
        must(len(rows) == len(p['records']), 'Non-unique work record')
        profiles = fit._records({**task, 'topic': p['topic']}, req, catalog, cards, indexed, scopes=('person', 'parent'))
        docs = list(unique_docs(ret.corpus(p['records'], profiles, catalog, indexed)))
        corpus = export_corpus(docs, rows)
        view = digest(corpus)[:16]
        views[view] = corpus
        must(p['retrieval']['documents'] == len(docs), 'Document set drift')
        qids = {}
        for code in [None, *req['indicators']]:
            qid = 'q' + digest([tid, code])[:20]
            must(qid not in queries, 'Non-unique query')
            qids[qid] = code
            queries[qid] = query(scope_for(req, code), view)
        refs, owners = reference(task, p, rows)
        stats = {k: v for k, v in p['retrieval'].items() if isinstance(v, (int, bool))}
        sources = [rid(row) for row in p['sources'].values()]
        reading = [rid(p['sources'][k]) for k in fit.reading_set(p)]
        cases[tid] = dict(title=req['title'], request=req, view=view, queries=qids, references=refs,
                          owners=owners, records=rows, topic=p['topic'], stats=stats,
                          original_inventory=sources, original_reading=reading,
                          links={rid({'id': team, 'url': url}): by_code for (team, url), by_code in p['links'].items()})
        print(tid, view, len(docs), len(rows), len(qids)-1, 'labels',
              [(len(v['direct']), len(v['peer']), len(v['linked']), len(v['offer_pairs']),
                len(v['offer_teams'])) for v in refs.values()], flush=True)
    for name, data in [('queries', queries), ('corpus', views), ('private', cases)]:
        write(path / (name + '.json'), data)
    files = {name: sha(path/name) for name in ['queries.json', 'corpus.json', 'private.json']}
    write(path/'manifest.json', dict(version=API_VERSION, snapshot=snapshot['snapshot'], files=files,
                                    dataset=digest([snapshot['snapshot'], files]), tasks=len(cases),
                                    indicators=len(queries)-len(cases), views=len(views)))


def main():
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--task', action='append')
    args = parser.parse_args()
    out = artifact_root(args.out)
    out.mkdir(parents=True, exist_ok=False)
    frozen = connect(args.snapshot, 'work-' + digest(str(out))[:12])
    if os.environ.get('MATCH_COMPARE_COLD') == '1':
        os.environ['DNEWS_TEAM_INDEX'] = str(out/'runtime-cache')
    export(frozen, out, args.task)


if __name__ == '__main__':
    # The workbench joins several sources through sets. A direct CLI export must
    # have the same iteration order as a managed run, even in a fresh interpreter.
    if os.environ.get('PYTHONHASHSEED') != '0':
        import subprocess
        import sys
        command = [sys.executable, '-X', 'utf8', '-u', '-m', __spec__.name, *sys.argv[1:]]
        raise SystemExit(subprocess.call(command, env=dict(os.environ, PYTHONHASHSEED='0')))
    main()
