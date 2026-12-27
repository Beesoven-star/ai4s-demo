"""Structured, evidence-led matching over the local IC pilot corpus."""

import argparse
from decimal import Decimal
from functools import lru_cache
import json
import math

from src import judgment_quantities as numbers, research_subjects


PILOT = research_subjects.ROOT / 'resources/task_matching_pilot.json'
REVIEW_CATALOG = research_subjects.ROOT / 'resources/ic_review_catalog.json'
UNIT_SCALE = {'GB/s': ('bandwidth', 0.001), 'TB/s': ('bandwidth', 1), 'TOPS/W': ('efficiency', 1)}
CONDITION_LABELS = {'method': '测量方式', 'scope': '系统边界', 'workload': '工作负载', 'precision': '数值精度'}


@lru_cache(maxsize=1)
def _catalog(modified):
    return json.loads(REVIEW_CATALOG.read_text(encoding='utf-8'))


def review_catalog():
    """Reviewed examples are data and cannot affect another task sharing the same indicator ID."""
    return _catalog(REVIEW_CATALOG.stat().st_mtime_ns)


def load_pilot():
    data = json.loads(PILOT.read_text(encoding='utf-8'))
    examples = review_catalog()['tasks']
    for task in data['tasks']:
        selected = examples.get(task['id'], {}).get('defaultIndicators')
        if selected:
            task['defaultIndicators'] = list(selected)
    return data


def install_subjects(data, path=None):
    evidence_by_id = {row['id']: row for row in data['evidence']}
    cards = []
    for entry in data['additionalSubjects']:
        evidence = [evidence_by_id[evidence_id] for evidence_id in entry['evidenceIds']]
        card = {key: value for key, value in entry.items() if key != 'evidenceIds'}
        card.update({
            'kind': 'institution',
            'summary': '试点收录以下公开成果及发表时的署名关系。',
            'topics': list(dict.fromkeys(row['topic'] for row in evidence)),
            'reviewedOn': data['reviewedOn'],
            'identitySources': [row['id'] for row in evidence],
            'sources': {row['id']: {'title': row['sourceLabel'], 'url': row['url']} for row in evidence},
            'results': [
                {key: row[key] for key in ('title', 'year', 'stage', 'role')} | {'sources': [row['id']]}
                for row in evidence
            ],
        })
        cards.append(card)
    updates = []
    for evidence_id in data['additionalCardEvidence']:
        row = evidence_by_id[evidence_id]
        source_id = f'trial-{evidence_id}'
        sources = {source_id: {'title': row['sourceLabel'], 'url': row['url']}}
        result = {key: row[key] for key in ('title', 'year', 'stage', 'role')} | {'sources': [source_id]}
        updates.append((row['subjectId'], sources, result, data['reviewedOn']))
    return research_subjects.register_reviewed_subjects(cards, updates, path)


def collaboration_work(row, data):
    profile = next((entry for entry in data.get('collaborationSubjects', []) if entry['work'] == row['id']), None)
    return {**row, 'subjectId': profile['id'], 'role': profile['role']} if profile else row


def install_collaboration_subjects(data, path=None):
    catalog = {row['id']: row for row in research_subjects.catalog(path)}
    reviewed = review_catalog()
    evidence = {row['id']: row for row in data['evidence']}
    profiles = []
    for entry in data.get('collaborationSubjects', []):
        source_id = entry['work']
        work = evidence.get(source_id)
        if work:
            topic = work['topic']
            source = {'title': '论文原文及作者署名', 'url': work['url'].split('#')[0]}
        else:
            entry_info = reviewed['catalogWorks'].get(source_id)
            if not entry_info:
                continue
            ref = entry_info['source']
            organization = catalog.get(entry_info['subjectId'], {})
            source = organization.get('sources', {}).get(ref)
            work = next((row for row in organization.get('results', []) if ref in row['sources']), None)
            topic = entry_info['topic']
            if not source or not work:
                work = entry_info.get('publicSource')
                if not work:
                    continue
                source = {'title': '论文原文及作者署名', 'url': work['url']}
        links = {'task-work-' + source_id: source}
        if entry.get('profile'):
            links['task-profile'] = entry['profile']
        profiles.append({key: value for key, value in entry.items() if key not in ('work', 'role', 'profile', 'enrich')} | {
            'topics': list(dict.fromkeys([topic, *reviewed['works'].get(source_id, {}).get('relatedTopics', [])])),
            'sources': links, 'identitySources': list(links),
            'reviewedOn': data['collaborationReviewedOn'],
            'results': [{key: work[key] for key in ('title', 'year', 'stage')} |
                        {'role': entry['role'], 'sources': ['task-work-' + source_id]}],
        })
    research_subjects.register_collaboration_subjects(profiles, path)


def compare_measurement(metric, measurement):
    """Only a structured observation with a known comparison direction may pass or fail."""
    observed, threshold = measurement.get('value'), metric.get('threshold')
    source, target = (numbers.canonical_unit(m.get('unit') or '') for m in (measurement, metric))
    reported = f"{measurement.get('label', '')} {observed} {source}".strip()
    problems = []
    if measurement.get('metricId') and measurement['metricId'] != metric.get('id'):
        problems.append('读数对应的指标不同')
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (observed, threshold)):
        problems.append('缺少有效读数或阈值')
    factor = Decimal(1)
    if not source or not target:
        problems.append('单位未披露')
    elif source != target:
        a, b = UNIT_SCALE.get(source), UNIT_SCALE.get(target)
        if not a or not b or a[0] != b[0]:
            problems.append('单位不同且无已核实的换算关系')
        else:
            factor = Decimal(str(a[1])) / Decimal(str(b[1]))
    symbol = numbers.canonical_operator(metric.get('operator'))
    declared = numbers.bounds(metric.get('label', ''))
    operators = numbers.COMPARATORS
    if symbol is None and len(declared) == 1:
        symbol = declared[0].operator
    if symbol not in operators or len(declared) > 1 or (declared and symbol != declared[0].operator):
        problems.append('请确认阈值和比较方向')
    if declared and not problems:
        bound = declared[0]
        if bound.value != Decimal(str(threshold)) or (bound.unit and bound.unit != target):
            problems.append('指标文字与登记的阈值或单位不一致')
    for key, expected in metric.get('conditions', {}).items():
        actual = measurement.get('conditions', {}).get(key)
        if actual is None or actual == '' or actual != expected:
            shown = '未披露' if actual is None or actual == '' else actual
            problems.append(f'{CONDITION_LABELS.get(key, key)}为{shown}，任务要求{expected}')
    if problems:
        return {'status': '不可直接比较', 'detail': reported + '。' + '。'.join(problems) + '。'}
    value = Decimal(str(observed)) * factor
    passed = operators[symbol](value, Decimal(str(threshold)))
    unit_note = f'，换算为 {value.normalize():f} {target}' if source != target else ''
    return {'status': '同口径达标' if passed else '同口径未达标',
            'detail': f"{reported}{unit_note}。要求 {symbol} {threshold:g} {target}。"}


def compare_metrics(metrics, measurements):
    rows = []
    for metric in metrics:
        related = [measurement for measurement in measurements if measurement['metricId'] == metric['id']]
        comparisons = [compare_measurement(metric, measurement) for measurement in related]
        if not comparisons:
            comparisons = [{'status': '未见公开值', 'detail': '该成果未给出可用于该项验收的公开数值。'}]
        rows.extend({'id': f"{metric['id']}-{index}", 'label': metric['label'], **result}
                    for index, result in enumerate(comparisons))
    return rows


def find_candidates(task_id, include_related, data=None, *, subject_catalog=None):
    data = data if data is not None else load_pilot()
    task = next((row for row in data['tasks'] if row['id'] == task_id), None)
    if task is None:
        raise KeyError(task_id)
    catalog = research_subjects.catalog() if subject_catalog is None else subject_catalog
    subjects = {subject['id']: subject for subject in catalog}
    criterion_ids = {criterion['id'] for criterion in task['criteria']}
    topics = [task['topic'], *(task['relatedTopics'] if include_related else [])]
    grouped = {}
    for original in data['evidence']:
        row = collaboration_work(original, data)
        if row['topic'] in topics and criterion_ids.intersection(row['supports']) and row['subjectId'] in subjects:
            if research_subjects.collaboration_scope(subjects[row['subjectId']]) == 'parent':
                continue
            grouped.setdefault(row['subjectId'], []).append({
                **row, 'comparisons': compare_metrics(task['metrics'], row['measurements'])
            })

    groups = {'direct': [], 'complementary': []}
    required = set(task['directCriteria'])
    for subject_id, evidence in grouped.items():
        direct = any(required.issubset(row['supports']) for row in evidence)
        subject = subjects[subject_id]
        groups['direct' if direct else 'complementary'].append({
            'id': subject_id, 'name': subject['name'], 'kind': subject['kind'],
            'unit': subject.get('affiliation') or subjects.get(subject.get('publicationInstitutionId'), {}).get('name') or '',
            'evidence': sorted(evidence, key=lambda row: (-len(required.intersection(row['supports'])), -row['year'], row['id'])),
        })
    for candidates in groups.values():
        candidates.sort(key=lambda candidate: candidate['name'])
    return {
        'task': task, 'topics': data['topics'], 'searchedTopics': topics, 'groups': groups,
        'candidateCount': sum(len(rows) for rows in groups.values()),
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install-subjects', action='store_true', required=True)
    parser.parse_args()
    print(f'Installed {install_subjects(load_pilot())} reviewed A03 subject cards.')
