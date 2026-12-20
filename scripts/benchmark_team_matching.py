"""Replay a *prepared* public task pool. No online search, cached reports or writes to production."""
import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.ic_preview_server import configure_environment


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


async def run(folder, variant, count, rebuild):
    from src import analysis_connection as api, judgment_team_fit as fit
    data = json.loads((folder / f'{variant}-snapshot.json').read_text(encoding='utf-8'))
    service = api.status()
    if not service['key_configured'] or any(service[key] != data['service'][key] for key in ('model', 'base_url')):
        raise SystemExit('Restore the original model and connection before comparing.')
    baseline = json.loads((folder / 'legacy-snapshot.json').read_text(encoding='utf-8'))
    if data['request'] != baseline['request'] or data['task']['id'] != baseline['task']['id']:
        raise SystemExit('Different tasks or indicators.')
    original = api.complete
    for i in range(1, count + 1):
        path = folder / f'{variant}-{i}.json'
        if path.exists():
            print('Already recorded', path.name)
            continue
        calls = []
        local_seconds = None
        if rebuild:
            start = perf_counter()
            fresh = fit.prepare(data['task']['id'])
            local_seconds = round(perf_counter() - start, 3)
            if (fresh['signature'] != data['signature'] or fresh.get('retrieval') != data.get('retrieval')
                    or fresh['sources'] != data['sources']):
                raise SystemExit('The candidate set or model changed. No provider request made for this run.')
            data = fresh
        async def measured(prompt, **kwargs):
            started = perf_counter()
            meta = {'limit': kwargs['policy_overrides']['max_tokens'],
                    'inputHash': hashlib.sha256(prompt.encode('utf-8')).hexdigest()}
            try:
                out = await original(prompt, **kwargs)
                meta['usage'] = out.usage
                return out
            except Exception as exc:
                meta.update(error=type(exc).__name__, usage=getattr(exc, 'usage', {}))
                raise
            finally:
                meta['seconds'] = round(perf_counter() - started, 3)
                calls.append(meta)
                write(path.with_suffix('.receipts.json'), calls)
        started = perf_counter()
        print('Start', variant, i, fit.VERSION, len(fit.reading_set(data)), flush=True)
        # Only bypass report reuse/persistence. Both screening passes, tie-breaks,
        # adjudication and the provider, including its prompt cache, are real.
        with patch.object(fit, '_read', return_value=None), patch.object(fit, '_save', return_value=None), \
                patch.object(api, 'complete', measured):
            report = await fit._generate(data)
        signature = data['signature']
        usage = Counter()
        for call in calls:
            usage.update(call.get('usage', {}))
        result = {'report': report, 'seconds': round(perf_counter() - started, 3), 'version': fit.VERSION,
                  'signature': signature, 'timestamp': datetime.now(timezone.utc).isoformat(),
                  'calls': len(calls), 'usage': dict(usage), 'localSeconds': local_seconds}
        write(path, result)
        print(path.name, result['seconds'], len(calls), usage.get('total_tokens'),
              {group: [row['name'] for row in rows] for group, rows in report['groups'].items()}, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder', type=Path, required=True)
    parser.add_argument('--variant', choices=('legacy', 'hybrid', 'verified'), required=True)
    parser.add_argument('--runs', type=int, choices=range(1, 6), default=3)
    parser.add_argument('--live', action='store_true', help='Send the prepared evidence to the configured paid API.')
    parser.add_argument('--rebuild', action='store_true', help='Also rebuild and compare local candidates each run.')
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not args.live or not folder.is_relative_to((ROOT / '.runtime').resolve()):
        parser.error('Use a prepared directory in .runtime and explicitly opt in with --live.')
    os.environ.update(DNEWS_DISCOVERY_AUTO='0', DNEWS_TEAM_ONLINE='0')
    configure_environment()
    os.environ.update(DNEWS_DISCOVERY_DB=str(folder / 'input/discovery-ic.sqlite'),
                      DNEWS_RESEARCH_SUBJECTS_DB=str(folder / 'input/research-subjects.sqlite'))
    asyncio.run(run(folder, args.variant, args.runs, args.rebuild))
