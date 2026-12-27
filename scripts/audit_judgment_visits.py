"""Cross-check *every saved IC task* against the evidence and visit APIs, offline.

Run from the project root with python scripts/audit_judgment_visits.py.
The original SQLite databases are only opened for read-only backup. The JSON
summary deliberately excludes names, quotes, contact information and URLs.
No AI requests, server process, or fixed task/indicator list are needed.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]


def check_indicator(task_id, decision, evidence, groups):
    """Return violations, including mismatched *works* behind a correct team ID."""
    from src import ic_decisions, ic_topic_scope, ic_visits

    problems = []
    offers = {o['id']: o for o in decision['offers']}
    rows = {v['id']: v for group in groups.values() for v in group}
    if len(rows) != sum(map(len, groups.values())):
        problems.append('duplicate_subject')
    if len(offers) != len(decision['offers']):
        problems.append('duplicate_offer')
    if (evidence.get('visitCount') != len(offers)
            or evidence.get('limitedVisits') != sum(o['limited'] for o in offers.values())):
        problems.append('coverage_counts')
    if offers.keys() - rows.keys():
        problems.append('missing_subject')
    if rows.keys() - offers.keys():
        problems.append('unexpected_subject')
    for group, entries in groups.items():
        for row in entries:
            if row['group'] != group or row['topicOnly']:
                problems.append('unrelated_or_misgrouped')
            if group != 'other' and (not row['sources'] or row['sources'][0]['grade'] not in ic_decisions.PUBLIC):
                problems.append('weak_group_evidence')
            if any(s['grade'] == 'internal' or not ic_visits.usable_url(s['url']) for s in row['sources']):
                problems.append('invalid_visit_source')
            issues = row['issues']
            if (not 2 <= len(issues) <= 3 or len({i['text'] for i in issues}) != len(issues)
                    or any(not i['origin'] or not ic_visits.usable_url(i['url']) for i in issues)):
                problems.append('invalid_agenda')
            offer = offers.get(row['id'])
            if not offer:
                continue
            cited = [q for q in issues if q.get('taskId') == task_id and q.get('indicator') == decision['id']]
            if not any(q.get('source', {}).get('url') == offer['source']['url'] for q in cited):
                problems.append('wrong_indicator_citation')
            keys = ic_topic_scope.source_keys(offer['workUrl'])
            if not any(keys & ic_topic_scope.source_keys(s['url'])
                       for work in row['matchedWorks'] for s in work['sources']):
                problems.append('wrong_work')
            if decision['label'] not in row['matchedIndicators'] + row['limitedIndicators']:
                problems.append('indicator_lost')
            if offer['status'] not in ic_decisions.DIRECT and decision['label'] in row['matchedIndicators']:
                problems.append('reference_promoted')
    return sorted(set(problems))


def audit():
    from src import ic_judgment as store
    from src.web import ic_judgment as api

    tasks, failures = [], []
    totals = Counter()
    for task in store.tasks():
        key = task['id']
        decisions = api.comparison(key)['decisions']
        evidence = api.task_evidence(key)['rows']
        lookup = {e['id']: e for e in evidence}
        if len(lookup) != len(evidence) or len(decisions) != len(lookup) or set(lookup) != {d['id'] for d in decisions}:
            failures.append({'task': key, 'errors': ['indicator_set']})
        stats = Counter(indicators=len(decisions), direct=sum(e['status'] in ('record', 'annotation') for e in evidence),
                        withVisits=0, offers=0, limited=0, verified=0)
        for decision in decisions:
            indicator = decision['id']
            offers = decision['offers']
            stats.update(withVisits=int(bool(offers)), offers=len(offers), limited=sum(o['limited'] for o in offers))
            response = api.survey(api.Survey(task=key, indicator=indicator))
            problems = check_indicator(key, decision, lookup.get(indicator, {}), response['groups'])
            if problems:
                failures.append({'task': key, 'indicator': indicator, 'errors': problems})
            else:
                stats['verified'] += len(offers)
        totals.update(stats)
        tasks.append({'task': key, **stats, 'evidence': dict(Counter(e['status'] for e in evidence))})
    return {'totals': dict(totals), 'tasks': tasks, 'failures': failures}


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    sys.path.insert(0, str(ROOT))
    from scripts.benchmark_visit_advice import freeze

    os.environ.setdefault('DNEWS_DISCOVERY_DB', str(ROOT / 'news-data' / 'discovery-ic.sqlite'))
    os.environ.setdefault('DNEWS_DISCOVERY_SOURCES', str(ROOT / 'resources' / 'discovery_sources_ic.json'))
    os.environ.update(DNEWS_RESEARCH_DOMAIN='ic', DNEWS_DISCOVERY_AUTO='0', DNEWS_TEAM_ONLINE='0',
                      DNEWS_PLANNING_AUTO='0')
    with TemporaryDirectory(prefix='ic-visit-audit-') as directory:
        os.environ['DNEWS_TEAM_INDEX'] = directory
        freeze(Path(directory))
        result = audit()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result['failures'] else 0


if __name__ == '__main__':
    sys.exit(main())
