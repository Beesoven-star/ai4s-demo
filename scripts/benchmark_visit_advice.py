"""Repeat visit analysis on a fixed local snapshot. No production writes, web search or report reuse."""
import argparse
import asyncio
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.ic_preview_server import configure_environment


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def freeze(folder):
    from src import research_subjects
    inputs = folder / 'input'
    inputs.mkdir(parents=True, exist_ok=True)
    for source, name in ((research_subjects.database_path(), 'research-subjects.sqlite'),
                         (Path(os.environ['DNEWS_DISCOVERY_DB']), 'discovery-ic.sqlite')):
        target = inputs / name
        if not target.exists():
            with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True)) as db, \
                    closing(sqlite3.connect(target)) as backup:
                db.backup(backup)
    os.environ.update(DNEWS_RESEARCH_SUBJECTS_DB=str(inputs/'research-subjects.sqlite'),
                      DNEWS_DISCOVERY_DB=str(inputs/'discovery-ic.sqlite'))


def legacy(filters, path):
    from src import ic_judgment
    start = time.perf_counter()
    data = ic_judgment.survey(filters)
    rows = [{'id': x['id'], 'name': x['name'], 'group': k, 'direct': x['matchedIndicators'],
             'limited': x['limitedIndicators'], 'issues': x['issues'], 'works': [w['title'] for w in x['matchedWorks']]}
            for k, group in data['groups'].items() for x in group]
    save(path, {'task': filters.get('task'), 'rows': rows, 'elapsed': round(time.perf_counter()-start, 2),
                'coverage': data['options']['coverage'], 'usage': {'calls': 0, 'total_tokens': 0}})


async def run(args):
    from src import judgment_visit_advice as advice
    root = args.folder.resolve()
    filters = {'task': args.task} if args.task else {'keyword': args.keyword}
    if args.indicator:
        filters['indicator'] = args.indicator
    freeze(root)
    for n in range(1, args.runs+1):
        path = root / f'legacy-{n}.json'
        if not path.exists():
            legacy(filters, path)
        elif json.loads(path.read_text(encoding='utf-8'))['task'] != filters.get('task'):
            raise SystemExit('Existing baseline has a different task.')
    folder = root / args.variant
    folder.mkdir(exist_ok=True)
    snapshot = folder / 'snapshot.json'
    for n in range(1, args.runs+1):
        path = folder / f'run-{n}.json'
        if path.exists():
            print('Recorded', path.name)
            continue
        start = time.perf_counter()
        data = advice.prepare(filters)
        seconds = round(time.perf_counter() - start, 3)
        meta = {'signature': data['signature'], 'filters': filters, 'model': data['service']['model'],
                'promptHash': hashlib.sha256(advice.prompt(data).encode('utf-8')).hexdigest(),
                'retrieval': data['retrieval'], 'candidates': data['candidates'], 'origin': data['origin']}
        if not snapshot.exists():
            save(snapshot, meta)
        elif json.loads(snapshot.read_text(encoding='utf-8')) != meta:
            raise SystemExit('Input changed. Use a separate variant or restore the frozen data.')
        print('Prepared', n, seconds, meta['retrieval'], meta['promptHash'][:12], flush=True)
        if not args.live:
            return
        if not data['service']['key_configured'] or not data['candidates']:
            raise SystemExit('No configured model or candidates.')
        usage = Counter()
        start = time.perf_counter()
        result = {'signature': data['signature'], 'localSeconds': seconds}
        try:
            def audit(raw, second):
                kind = 'review' if second else 'answer'
                save(folder/f'{kind}-{n}.json', raw)
            if args.first_pass:
                # Reuse an actual unmodified provider reply for a local validation
                # comparison. Do not count the original charge again in the ledger.
                source = root / args.first_pass
                original = json.loads((source/'snapshot.json').read_text(encoding='utf-8'))
                first = json.loads((source/f'run-{n}.json').read_text(encoding='utf-8'))
                if (any(original[k] != meta[k] for k in ('model', 'filters', 'promptHash', 'candidates')) or
                        first['signature'] != original['signature'] or first['usage']['calls'] != 1 or
                        'report' not in first or 'firstPass' in first):
                    raise ValueError('First pass must have one recorded provider call with identical input.')
                answer = json.loads((source/f'answer-{n}.json').read_text(encoding='utf-8'))
                usage.update(first['usage'])
                result.update(firstPass=args.first_pass, firstSeconds=first['apiSeconds'])
                report = await advice.finish_review(data, answer, usage, audit=audit)
            else:
                report = await advice.analyze(data, usage, audit=audit)
            result['report'] = report
            result['rows'] = [{'id': x['id'], 'name': x['name'], 'evidence': x['sources'][0]}
                              for x in advice.present(data, report)['rows']]
        except Exception as exc:
            result['error'] = type(exc).__name__
            raise
        finally:
            result.update(apiSeconds=round(time.perf_counter()-start, 3), usage=dict(usage))
            result['newUsage'] = dict(usage - Counter(first['usage'])) if 'firstPass' in result else dict(usage)
            save(path, result)
        print(path.name, result['apiSeconds'], dict(usage), [r['name'] for r in result['rows']], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder', type=Path, required=True)
    parser.add_argument('--variant', default='hybrid')
    parser.add_argument('--first-pass', help='Recheck a recorded first pass with exactly the same model input.')
    subject = parser.add_mutually_exclusive_group(required=True)
    subject.add_argument('--task')
    subject.add_argument('--keyword')
    parser.add_argument('--indicator')
    parser.add_argument('--runs', type=int, choices=range(1, 6), default=3)
    parser.add_argument('--live', action='store_true', help='Each new run uses the paid analysis connection.')
    args = parser.parse_args()
    if (not args.folder.resolve().is_relative_to((ROOT/'.runtime').resolve()) or
            not args.variant.replace('-', '').isalnum() or args.variant == 'input' or
            (args.first_pass and (not args.first_pass.replace('-', '').isalnum()
                                  or args.first_pass in ('input', args.variant)))):
        parser.error('Use a dedicated folder in .runtime and a simple variant name.')
    os.environ.update(DNEWS_DISCOVERY_AUTO='0', DNEWS_TEAM_ONLINE='0')
    configure_environment()
    asyncio.run(run(args))
