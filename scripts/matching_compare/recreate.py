"""Rebuild any set of tasks in an isolated, retained SQLite copy. No network or analysis API."""
import argparse
from collections import Counter
from contextlib import closing
import os
from pathlib import Path
import sqlite3
from time import perf_counter

from .common import artifact_root, digest, must, offline, sha, write
from .snapshot import connect


def requirements(scope):
    return {**scope, 'indicators': [{k:v for k,v in r.items() if k in ('label','unit','conditions','threshold')}
                                    for r in scope['indicators']]}


def survey_check(tid, decision):
    """Use the actual per-indicator screening and shortlist paths, never save a selection."""
    from src import ic_judgment as st
    code = decision['id']
    result = st.survey({'task': tid, 'indicator': code}, include_visit_plan=True)
    rows = [row for bucket in result['groups'].values() for row in bucket]
    ids = {row['id'] for row in rows}
    slots = result['visitPlan']['entries']
    people = {p['id'] for p in decision.get('contacts', ())}
    offered = {(item['id'], item['workUrl']) for item in [*decision['offers'], *decision.get('contacts', ())]}
    for entry in slots:
        key = entry['subjectId']
        must(entry['taskId'] == tid and entry['indicator'] == code, 'Survey scope crossed')
        must(key in ids and (key, entry['workUrl']) in offered, 'Unrelated survey result')
        must(key not in people or entry['limited'], 'A contact was promoted to a team')
    return dict(people=[dict(id=row['id'], name=row['name'], group=row['group'], reason=row['reason'],
                             limited=row['limitedIndicators'], matched=row['matchedIndicators'],
                             questions=[i['text'] for i in row['issues'] if i.get('indicator') == code])
                        for row in rows],
                plan=[{k:e[k] for k in ('subjectId', 'name', 'limited', 'workUrl', 'question', 'wanted')}
                      for e in slots],
                missing=[list(s) for s in sorted(offered - {(e['subjectId'], e['workUrl']) for e in slots})])


def capture(task, *, with_survey=False):
    from src import ic_judgment as st, judgment_team_fit as fit, research_subjects
    from src.web.ic_judgment import task_evidence
    tid = task['id']
    conf = st.task_config(tid)
    subjects = {s['id']:s for s in research_subjects.catalog()}
    (index, _, _), cards = st.evidence_index()
    pool = fit.candidate_pool(task, conf, subjects, cards, index)
    evidence = task_evidence(tid)
    comparison = st.compare(task, True)
    owners = {o['id'] for o in comparison['owners']}
    used = fit.reading_set(pool)
    rows = []
    for r, d in zip(evidence['rows'], comparison['decisions'], strict=True):
        must(r['id'] == d['id'] and r['label'] == d['label'], 'Comparison and evidence differ')
        direct = [source for source in r['sources'] if source.get('kind') in ('record','annotation')
                  and source.get('subjectId') and source.get('owner') == 'team']
        proven = {(s['subjectId'],s.get('workUrl') or s['url']) for s in direct if not s.get('publicationOnly')}
        peers = [o for o in d['offers'] if o['id'] not in owners and not o['limited'] and
                 (o['id'], o.get('workUrl') or o['source']['url']) in proven]
        must(bool(peers) == r['peerDirect'], 'Evidence and team comparison differ')
        row = dict(**r, direct=direct, peers=peers, offers=d['offers'], contacts=d.get('contacts', []))
        if with_survey:
            row['survey'] = survey_check(tid, d)
        rows.append(row)
    data = dict(id=tid, scope=requirements(st.review_scope(task,conf)), rows=rows, owners=sorted(owners),
                attribution=cards.attributions.stats(), matching=comparison['matching'],
                request=pool['request'], retrieval=pool['retrieval'], population=pool['population'],
                available=pool['available'], reading=[pool['sources'][k] for k in used],
                candidates=evidence.get('candidateWorks', []),
                links=[dict(id=k[0],url=k[1],cells=values) for k,values in pool['links'].items()])
    return data


def tally(reports):
    rows = [r for t in reports for r in t['rows']]
    return dict(tasks=len(reports), indicators=len(rows), direct=sum(bool(r['direct']) for r in rows),
                peers=sum(bool(r['peers']) for r in rows), leads=sum(bool(r['offers']) for r in rows),
                assignments=sum(len(r['peers']) for r in rows), offers=sum(len(r['offers']) for r in rows),
                contactIndicators=sum(bool(r['contacts']) for r in rows),
                contactPeople=len({p['id'] for r in rows for p in r['contacts']}),
                paperOnly=sum(bool(r['direct']) and r['publicationOnly'] for r in rows),
                status=dict(Counter(r['status'] for r in rows)))


def run(snapshot, path, selected=(), existing=False, supplement=True, with_survey=False):
    start = perf_counter()
    os.environ['DNEWS_TEAM_HAYSTACK'] = '1' if supplement else '0'
    path.mkdir(parents=True,exist_ok=False)
    frozen = connect(snapshot, 'rebuild')
    from src import ic_judgment as st, judgment_team_fit as fit, research_subjects as rs
    source = st.tasks()
    previous = [t for t in source if not selected or t['id'] in selected]
    must(previous and (not selected or {t['id'] for t in previous}==set(selected)), 'Incomplete task selection')
    pairs = []
    for old in previous:
        cfg = st.task_config(old['id'])
        scope = st.review_scope(old, cfg)
        req = fit._scope(old, cfg)
        body = {**{k:scope[k] for k in ('title','goal','topic','owners')},
                'criteria':[x['label'] for x in scope['indicators']]}
        if existing:
            task = old
        else:
            task = st.create_task(body)
            cfg2 = st.task_config(task['id'])
            must(requirements(st.review_scope(task,cfg2)) == requirements(scope), 'Requirement loss on recreation')
            req2 = fit._scope(task,cfg2)
            def flat(q):
                return [(label,q.get('conditions',{}).get(k,[])) for k,label in q['indicators'].items()]
            must(flat(req) == flat(req2), 'Inherited conditions changed')
        pairs.append((old,task))
    new_ids = [t['id'] for _,t in pairs]
    if not existing:
        must(len(set(new_ids))==len(previous) and not set(new_ids)&{t['id'] for t in source}, 'Unexpected ID reuse')
        must(len(st.tasks())==len(source)+len(previous), 'Task count mismatch')
        with st.connect(None) as db:
            for table in ('judgment_team_reports','judgment_task_reviews','judgment_works','judgment_stage_checks'):
                must(not set(new_ids) & {r[0] for r in db.execute('SELECT DISTINCT task_id FROM '+table)},
                     'New tasks must have no prior decisions')
    report = []
    for old,task in pairs:
        data = capture(task, with_survey=with_survey)
        data['original'] = old['id']
        report.append(data)
        print(task['id'], old['id'], tally([data]), round(perf_counter()-start,1),flush=True)
    if not existing:
        with closing(sqlite3.connect(rs.database_path().resolve().as_uri()+'?mode=ro',uri=True)) as src, \
                closing(sqlite3.connect(path/'tasks.sqlite')) as dst:
            src.backup(dst)
            must(dst.execute('PRAGMA quick_check').fetchone()[0]=='ok','Bad retained database')
    out = dict(snapshot=frozen['snapshot'], inputs=frozen['files'], existing=existing,
               scopes=digest([r['scope'] for r in report]), data=report, totals=tally(report))
    if not existing:
        out['db'] = sha(path/'tasks.sqlite')
    write(path/'results.json',out)
    print('Complete',out['totals'])


if __name__ == '__main__':
    offline()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('snapshot',type=Path)
    p.add_argument('destination',type=Path)
    p.add_argument('--existing',action='store_true')
    p.add_argument('--without-haystack',action='store_true')
    p.add_argument('--with-survey', action='store_true')
    p.add_argument('--task',action='append')
    arg = p.parse_args()
    run(artifact_root(arg.snapshot), artifact_root(arg.destination), arg.task, arg.existing,
        not arg.without_haystack, arg.with_survey)
