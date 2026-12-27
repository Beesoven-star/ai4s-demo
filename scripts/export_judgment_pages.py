"""Build the IC public examples from curated resources and an already public snapshot."""
import argparse
from contextlib import closing
from datetime import date
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import ic_decisions, ic_judgment, ic_result_evidence, ic_topic_scope, research_subjects, task_matching
from scripts import expand_ic_campus


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def public_content(snapshot):
    # Both store paths are temporary even if the launching process is the IC preview.
    with TemporaryDirectory(prefix='ic-public-') as temp:
        discovery_path = Path(temp) / 'public.sqlite'
        subject_path = Path(temp) / 'seed.sqlite'
        with patch.dict(os.environ, DNEWS_DISCOVERY_DB=str(discovery_path),
                        DNEWS_RESEARCH_SUBJECTS_DB=str(subject_path)):
            with closing(sqlite3.connect(discovery_path)) as db, db:
                db.execute('CREATE TABLE discovery_items(id TEXT PRIMARY KEY, payload TEXT)')
                db.executemany('INSERT INTO discovery_items VALUES (?,?)',
                               [(r['id'], encode(r)) for r in snapshot['items']])
            data = task_matching.load_pilot()
            task_matching.install_subjects(data)
            research_subjects.install_bibliography()
            task_matching.install_collaboration_subjects(data)
            ic_topic_scope.install_reviewed_evidence()
            # Only reviewed public university pages. No local lead or contact data.
            batch = json.loads(expand_ic_campus.BATCH.read_text(encoding='utf-8'))
            additions, evidence, linked = expand_ic_campus.prepare(
                [row for row in batch if row.get('venueReviewedOn')], {s['id']: s for s in research_subjects.catalog()})
            research_subjects.register_reviewed_subjects(list(additions.values()), evidence, card_topics=linked)
            topics = list(snapshot['ic_topics']['details'].values())
            today = date.fromisoformat(snapshot['facets']['today'])
            catalog = research_subjects.catalog()
            graph, cards = ic_judgment.evidence_index()
            affiliations = ic_topic_scope.verified_publication_affiliations(catalog, graph=graph)
            for subject in catalog:
                if subject['id'] in affiliations:
                    subject['verifiedPublicationAffiliations'] = affiliations[subject['id']]
            comparisons = {}
            for task in data['tasks']:
                result = ic_judgment.compare(task, True, topics=topics)
                result.pop('audit')
                for peer in result['peers']:
                    for key in ('stageSignature', 'check', 'internalLevel'):
                        peer.pop(key, None)
                    peer['assessment'] = {i['id']: ic_decisions.indicator_view(peer, i['id'])
                                          for i in result['indicators'] if peer['scope'] != 'person'}
                    for value in peer['assessment'].values():
                        value.pop('internal', None)
                        value.pop('reports', None)
                comparisons[task['id']] = result
            directions = {}
            progress = {}
            for topic in topics:
                record = ic_judgment.topic_progress({**topic, 'events': list(topic.get('events', ()))})
                events = [e for e in record['events'] if e.get('comparison_only')]
                if events:
                    progress[topic['id']] = events
            options = ic_judgment.survey({}, topics=topics, as_of=today)['options']
            focuses = {f"indicator/{task}/{i['id']}": {'task': task, 'indicator': i['id']}
                       for task, result in comparisons.items() for i in result['indicators']}
            for key in [*comparisons, *focuses, 'all', *('topic/' + t['id'] for t in options['topics']),
                        *('topic/' + track for track in ic_judgment.TRACKS)]:
                if key == 'all':
                    query = {'scopes': ['team', 'unit', 'institution', 'person']}
                elif key in comparisons:
                    query = {'task': key}
                elif key in focuses:
                    query = focuses[key]
                else:
                    query = {'direction': key.split('/', 1)[1]}
                survey = ic_judgment.survey(query, topics=topics, as_of=today)
                for rows in survey['groups'].values():
                    for row in rows:
                        row.pop('contact', None)
                if key.startswith('topic/') or key in focuses:
                    survey.pop('options', None)
                directions[key] = survey
            public_cards = {key: {**card, 'results': ic_result_evidence.representative(card['results'])}
                            for key, card in cards.items()}
            return {'subjects': catalog, 'cards': public_cards, 'comparisons': comparisons,
                    'surveys': directions, 'progress': progress, 'asOf': today.isoformat()}


def export(snapshot_path, output):
    snapshot = json.loads(snapshot_path.read_text(encoding='utf-8'))
    content = public_content(snapshot)
    encoded = encode(content)
    if any(s in encoded for s in ('"contact":', '"internal"', '"stageSignature":', '"audit":', '"check":',
                                  '"grade":"internal"', '"planning":', '"taskId":"local-')):
        raise ValueError('Private fields in public examples.')
    if any(entry['owners'] or entry['config'] for entry in content['comparisons'].values()):
        raise ValueError('Unexpected non-public task configuration.')
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix('.json.tmp')
    temp.write_text(encoded + '\n', encoding='utf-8')
    temp.replace(output)
    print(f"Exported {len(content['subjects'])} public cards and {len(content['comparisons'])} task examples.")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, default=ROOT / 'web/public-pages/data/snapshot.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'web/public-pages/data/judgment.json')
    args = parser.parse_args()
    export(args.snapshot, args.output)
