"""Apply manually source-checked HBM and RTL subject evidence."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import discovery, ic_judgment, research_subjects as store


BATCH = store.ROOT / 'resources/ic_task_subject_review_20261211.json'


def finding(db, lead, work_id, *, supplemental=None, bibliography=None):
    row = db.execute('''SELECT l.name,e.payload FROM subject_leads l
        JOIN subject_lead_evidence e ON l.id=e.lead_id
        LEFT JOIN subject_lead_conflicts c ON l.id=c.lead_id
        WHERE l.id=? AND e.work_id=? AND l.kind='person' AND c.lead_id IS NULL''',
        (lead, work_id)).fetchone()
    if not row:
        if supplemental and bibliography:
            if db.execute('SELECT 1 FROM subject_lead_conflicts WHERE lead_id=?', (lead,)).fetchone():
                raise ValueError(f'补核作者存在未解决冲突 {lead}')
            if existing := db.execute('SELECT name,kind FROM subject_leads WHERE id=?', (lead,)).fetchone():
                if existing['kind'] != 'person' or store.normalize_name(existing['name']) != store.normalize_name(supplemental['name']):
                    raise ValueError(f'补核作者与线索不一致 {lead}')
            return supplemental['name'], bibliography
        raise ValueError(f'来源线索缺失或存在未解决冲突 {lead}/{work_id}')
    return row['name'], json.loads(row['payload'])


def duplicate_result(result, sources, dois, title):
    if result['title'].casefold() == title.casefold():
        return True
    for key in result['sources']:
        url = sources.get(key, {}).get('url', '')
        if url.lower().startswith('https://doi.org/') and discovery.normalize_doi(url) in dois:
            return True
    return False


def prepare_card(entry, indexed, profile, current, reviewed_on):
    work_id = entry['work']
    sources = dict(current.get('sources', {}))
    key_suffix = entry.get('lead', entry.get('id'))
    profile_key = 'reviewed-profile-' + key_suffix
    if profile_key in sources and sources[profile_key]['url'] != entry['profile']:
        profile_key += '-' + work_id
    links = {
        profile_key: {'title': '公开身份与院系／团队依据', 'url': entry['profile']},
        work_id + '-review': {'title': profile['sourceLabel'], 'url': profile['source']},
        work_id + '-doi': {'title': '正式出版 DOI', 'url': indexed['doi']},
    }
    identity_sources = [profile_key]
    if extra := entry.get('extra'):
        key = 'reviewed-profile-extra-' + key_suffix
        if key in sources and sources[key]['url'] != extra:
            key += '-' + work_id
        links[key] = {'title': '身份、署名或团队交叉核对', 'url': extra}
        identity_sources.append(key)
    if supplemental := entry.get('supplemental'):
        links[work_id + '-index'] = {'title': '公开题录与作者署名核对', 'url': supplemental['index']}
    for index, link in enumerate(profile.get('evidence', [])):
        links[f'{work_id}-evidence-{index}'] = link
    alternates = profile.get('relatedDois', [])
    for index, doi in enumerate(alternates):
        links[f'{work_id}-related-{index}'] = {'title': '同一成果的会议版本', 'url': f'https://doi.org/{doi}'}
    work_sources = [key for key in links if key.startswith(work_id + '-')]
    all_dois = {profile['doi'], *alternates}
    results = []
    result_position = None
    for result in current.get('results', []):
        if duplicate_result(result, sources, all_dois, indexed['title']):
            if result_position is None:
                result_position = len(results)
            work_sources.extend(result['sources'])
        else:
            results.append(result)
    sources.update(links)
    result = {
        'title': indexed['title'], 'year': int(indexed['date'][:4]),
        'date': indexed['date'], 'venue': indexed['venue'], 'role': entry['role'], 'stage': profile['stage'],
        'sources': list(dict.fromkeys(work_sources)), 'topic': profile['topic'], 'topics': [profile['topic']],
        'grade': 'B', 'evaluation': profile['evaluation'], 'reason': profile['reason'],
        'route': profile['route'], 'boundary': profile['boundary'], 'relation': 'complementary',
        'supports': profile['supports'], 'taskId': profile['taskId'],
    }
    if profile['taskId'] not in result['topics']:
        result['topics'].append(profile['taskId'])
    results.insert(0 if result_position is None else result_position, result)
    preferred_name = entry['name'] if not current or current.get('recordBasis') == 'bibliographic' else current['name']
    names = list(dict.fromkeys([*entry['aliases'], *current.get('aliases', []), current.get('name'), entry['name']]))
    is_person = 'lead' in entry
    updated = {
        **current, 'id': current.get('id') or (('reviewed-' + entry['lead']) if is_person else entry['id']),
        'kind': 'person' if is_person else 'team',
        'name': preferred_name, 'aliases': [name for name in names if name and name != preferred_name],
        'city': entry.get('city') or current.get('city', ''), 'affiliation': entry['affiliation'],
        'unitType': entry['unitType'], 'summary': current.get('summary') or profile['reason'],
        'topics': list(dict.fromkeys([*current.get('topics', []), *result['topics']])), 'sources': sources,
        'identitySources': list(dict.fromkeys([*current.get('identitySources', []), *identity_sources])),
        'results': results, 'reviewedOn': max(reviewed_on, current.get('reviewedOn') or ''),
    }
    if is_person:
        updated['externalId'] = entry['lead']
    updated.pop('indexedThrough', None)
    updated.pop('recordBasis', None)
    return updated


def apply(path, batch, *, write=False):
    counts = Counter()
    with store.connect(path) as db:
        ic_judgment.prepare(db)
        db.execute('BEGIN IMMEDIATE')
        try:
            for entry in [*batch.get('teams', []), *batch['people']]:
                lead_id = entry.get('lead')
                profile = batch['works'][entry['work']]
                wanted = {store.normalize_name(label) for label in [entry['name'], *entry['aliases']]}
                if lead_id:
                    source_name, indexed = finding(db, lead_id, entry['work'], supplemental=entry.get('supplemental'),
                                                   bibliography=profile.get('bibliography'))
                    if store.normalize_name(source_name) not in wanted:
                        raise ValueError(f'线索上的姓名与核对结果不一致 {lead_id}')
                    matches = db.execute('''SELECT id,lead_id,payload FROM subjects
                        WHERE lead_id=? OR json_extract(payload,'$.externalId')=?''', (lead_id, lead_id)).fetchall()
                else:
                    indexed = profile['bibliography']
                    matches = db.execute('SELECT id,lead_id,payload FROM subjects WHERE id=?', (entry['id'],)).fetchall()
                if indexed['id'] != entry['work']:
                    raise ValueError(f'成果 ID 与复核表不一致 {entry["work"]}')
                if discovery.normalize_doi(indexed['doi']) != profile['doi']:
                    raise ValueError(f'DOI 与复核表不一致 {entry["work"]}')
                if date := profile.get('publicationDate'):
                    indexed = {**indexed, 'date': date}
                if len(matches) > 1 or (matches and matches[0]['lead_id'] not in (None, lead_id)):
                    raise ValueError(f'主体 ID 存在冲突 {lead_id or entry["id"]}')
                current = json.loads(matches[0]['payload']) if matches else {}
                subject_kind = 'person' if lead_id else 'team'
                if current and (current['kind'] != subject_kind or not wanted.intersection(
                    store.normalize_name(label) for label in [current['name'], *current['aliases']]
                )):
                    raise ValueError(f'现有卡与复核身份不一致 {current["id"]}')
                if not matches:
                    for row in db.execute('SELECT payload FROM subjects'):
                        existing = json.loads(row['payload'])
                        if existing['kind'] == subject_kind and wanted.intersection(
                            store.normalize_name(label) for label in [existing['name'], *existing['aliases']]
                        ):
                            raise ValueError(f'存在同名卡，请先核对现有 ID {existing["id"]}/{lead_id}')
                updated = prepare_card(entry, indexed, profile, current, batch['reviewedOn'])
                if entry.get('parent') and db.execute('SELECT 1 FROM subjects WHERE id=?', (entry['parent'],)).fetchone():
                    updated['parentId'] = entry['parent']

                kind = 'unchanged' if updated == current else 'enriched' if current else 'new'
                counts[kind] += 1
                print(f'{kind}: {updated["name"]} / {updated["id"]} / {profile["taskId"]}')
                if kind == 'new':
                    db.execute('INSERT INTO subjects VALUES (?, ?, ?)', (updated['id'], lead_id, store.encode(updated)))
                elif kind == 'enriched':
                    db.execute('UPDATE subjects SET payload=?,lead_id=? WHERE id=?',
                               (store.encode(updated), lead_id, updated['id']))

                if entry.get('comparison'):
                    key = 'source-review-' + entry['work']
                    comparison = {
                        **profile, 'id': key, 'subjectId': updated['id'], 'title': indexed['title'],
                        'url': profile['source'], 'date': indexed['date'], 'year': int(indexed['date'][:4]),
                        'role': entry['role'], 'grade': 'B', 'relation': 'complementary', 'reviewedOn': batch['reviewedOn'],
                        'values': {}, 'measurements': profile.get('measurements', []),
                    }
                    previous = db.execute('SELECT payload FROM judgment_works WHERE id=?', (key,)).fetchone()
                    if previous:
                        if json.loads(previous['payload']) != comparison:
                            raise ValueError(f'任务依据存在版本差异，需显式复核 {key}')
                    else:
                        db.execute('INSERT INTO judgment_works VALUES (?, ?, ?)',
                                   (key, profile['taskId'], store.encode(comparison)))
                        counts['comparison'] += 1
            if write:
                db.commit()
            else:
                db.rollback()
        except BaseException:
            db.rollback()
            raise
    return counts


def backup(path):
    output = store.ROOT / '.runtime' / f'a03-before-task-subject-review-{datetime.now():%Y%m%d-%H%M%S-%f}.sqlite'
    output.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as source, closing(sqlite3.connect(output)) as copy:
        source.backup(copy)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=store.database_path())
    parser.add_argument('--batch', type=Path, default=BATCH)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.apply:
        print(f'Backup: {backup(args.database)}')
    counts = apply(args.database, json.loads(args.batch.read_text(encoding='utf-8-sig')), write=args.apply)
    print('Applied' if args.apply else 'Dry run', dict(counts))


if __name__ == '__main__':
    main()
