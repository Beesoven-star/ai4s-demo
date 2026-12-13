"""Structured, evidence-led matching over the local IC pilot corpus."""

import argparse
import json

from src import research_subjects


PILOT = research_subjects.ROOT / 'resources/task_matching_pilot.json'
UNIT_SCALE = {'GB/s': ('bandwidth', 0.001), 'TB/s': ('bandwidth', 1), 'TOPS/W': ('efficiency', 1)}
CONDITION_LABELS = {'method': '测量方式', 'scope': '系统边界', 'workload': '工作负载', 'precision': '数值精度'}


def load_pilot():
    return json.loads(PILOT.read_text(encoding='utf-8'))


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
    evidence = {row['id']: row for row in data['evidence']}
    profiles = []
    for entry in data.get('collaborationSubjects', []):
        source_id = entry['work']
        work = evidence.get(source_id)
        if work:
            topic = work['topic']
            source = {'title': '论文原文及作者署名', 'url': work['url'].split('#')[0]}
        else:
            key, ref = source_id.split('-', 1)
            organization = catalog.get('review-rtl-hbm-' + key, {})
            source = organization.get('sources', {}).get(ref)
            work = next((row for row in organization.get('results', []) if ref in row['sources']), None)
            topic = {'sjtu': 'hbm', 'ustc': 'rtl'}.get(key)
            if not source or not work:
                # These two public papers may also be absent in a fresh IC database.
                saved = {
                    'sjtu': ('HMA-Serve：异构加速器推理调度', 'https://arxiv.org/html/2606.29986v1'),
                    'ustc': ('QiMeng-TheoremV：RTL 形式验证', 'https://arxiv.org/html/2611.36857v1'),
                }[key]
                source = {'title': '论文原文及作者署名', 'url': saved[1]}
                work = {'title': saved[0], 'year': 2026, 'stage': '研究与实验'}
        links = {'task-work-' + source_id: source}
        if entry.get('profile'):
            links['task-profile'] = entry['profile']
        profiles.append({key: value for key, value in entry.items() if key not in ('work', 'role', 'profile', 'enrich')} | {
            'topics': list(dict.fromkeys([topic, *(['hbm'] if source_id == 'hpim' else [])])),
            'sources': links, 'identitySources': list(links),
            'reviewedOn': data['collaborationReviewedOn'],
            'results': [{key: work[key] for key in ('title', 'year', 'stage')} |
                        {'role': entry['role'], 'sources': ['task-work-' + source_id]}],
        })
    research_subjects.register_collaboration_subjects(profiles, path)


def compare_measurement(metric, measurement):
    reported = f"{measurement['label']} {measurement['value']:g} {measurement['unit']}"
    source_unit = UNIT_SCALE.get(measurement['unit'])
    target_unit = UNIT_SCALE.get(metric['unit'])
    mismatches = []
    if not source_unit or not target_unit or source_unit[0] != target_unit[0]:
        mismatches.append('量纲不同')
    for key, expected in metric['conditions'].items():
        actual = measurement['conditions'].get(key)
        if actual != expected:
            mismatches.append(f'{CONDITION_LABELS[key]}为{actual or "未披露"}，任务要求{expected}')
    if mismatches:
        return {'status': '不可直接比较', 'detail': reported + '。' + '；'.join(mismatches) + '。'}
    value = measurement['value'] * source_unit[1] / target_unit[1]
    return {'status': '同口径达标' if value > metric['threshold'] else '同口径未达标',
            'detail': f"{reported}，换算为 {value:g} {metric['unit']}。"}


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
