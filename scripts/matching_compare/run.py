"""Repeat the isolated study with any set of workbench tasks, or recheck an existing run."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

from .common import ROOT, artifact_root, must


def options(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('data', type=Path, help='A new run folder inside .runtime. Its parent contains the sidecar.')
    p.add_argument('--snapshot', type=Path, help='Reuse a previously frozen input instead of reading news-data')
    p.add_argument('--source', type=Path, help='Alternative directory of workbench SQLite databases')
    p.add_argument('--seed-cache', type=Path, help='Optional workbench features.sqlite to snapshot')
    p.add_argument('--cold', action='store_true', help='Ignore the seed cache in the snapshot')
    p.add_argument('--task', action='append', help='One task ID. Repeat for a subset. Default is all tasks.')
    p.add_argument('--controls', type=int, default=30, help='Number of seeded permutations')
    p.add_argument('--sidecar', type=Path, help='Dedicated Python executable for the two external engines')
    p.add_argument('--timing', action='store_true', help='Include the optional, local, CPU warm lookup comparison')
    p.add_argument('--check-only', action='store_true', help='Verify and publish existing scores, without running models')
    p.add_argument('--second', type=Path, help='Independently reproduced run to check for exact score equality')
    p.add_argument('--out', type=Path, help='Directory for the self-contained HTML. Defaults to data/report.')
    p.add_argument('--notes', type=Path, help='Optional editorial input, consumed by the final report only')
    a = p.parse_args(argv)
    if a.controls < 0 or (a.snapshot and (a.source or a.seed_cache)) or (a.cold and a.seed_cache):
        p.error('Invalid control count or inconsistent snapshot/cache arguments')
    if a.check_only and any([a.task, a.source, a.seed_cache, a.snapshot, a.cold, a.timing]):
        p.error('Check-only reads the existing run and cannot change its inputs')
    return a


def main(argv=None):
    a = options(argv)
    data = artifact_root(a.data)
    workspace = data.parent
    snap = artifact_root(a.snapshot) if a.snapshot else workspace / (data.name + '-snapshot')
    second = artifact_root(a.second) if a.second else None
    out = a.out.resolve() if a.out else data / 'report'
    sidecar = (a.sidecar.resolve() if a.sidecar else
               workspace / 'venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python'))
    env = dict(os.environ, PYTHONHASHSEED='0', PYTHONUTF8='1', HF_HUB_OFFLINE='1',
               TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', HAYSTACK_TELEMETRY_ENABLED='False',
               DO_NOT_TRACK='1', HF_HOME=str(workspace/'hf'), TOKENIZERS_PARALLELISM='false',
               OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='4', MATCH_COMPARE_COLD='1' if a.cold else '0')

    def step(name, *args, external=False):
        print('----', name, flush=True)
        subprocess.run([str(sidecar) if external else sys.executable, '-X', 'utf8', '-u', '-m',
                        'scripts.matching_compare.' + name, *map(str, args)], cwd=ROOT, check=True, env=env)

    if second:
        must(second != data and (second/'evaluation.json').is_file(), 'Expected another completed run')
    if not a.check_only:
        must(not data.exists(), 'Choose a fresh data directory, or use --check-only')
        must(sidecar.is_file() and (workspace/'openreview-expertise'/'expertise'/'models').is_dir(),
             'Set up the two retrieval engines first. See README.md.')
        from . import get_models
        for lock in [get_models.LOCK, get_models.MT_LOCK]:
            get_models.check(workspace/'weights', lock)
        if not a.snapshot:
            step('snapshot', snap, *(['--source', a.source.resolve()] if a.source else []),
                 *(['--seed-cache', a.seed_cache.resolve()] if a.seed_cache else []))
        must((snap/'frozen.json').is_file(), 'Expected a frozen input')
        filters = [arg for k in a.task or [] for arg in ('--task', k)]
        step('prepare', snap, data, *filters)
        step('vectors', snap, data)
        step('haystack_local', data, external=True)
        step('expertise', data, '--threads', 6, '--batch', 8, external=True)
        step('translate', data, '--threads', 3, external=True)
        step('expertise', data, '--translated', '--threads', 6, '--batch', 8, external=True)
        step('workbench', snap, data)
        step('metrics', data, '--controls', a.controls)
        step('affinity_check', data, external=True)
        step('batch_check', data, external=True)
        step('expand', data, external=True)
        step('sensitivity', snap, data)
        step('fusion', data, external=True)
        step('source_order', snap, data)
        if a.timing:
            step('latency', data, external=True)
    else:
        must((data/'evaluation.json').is_file(), 'Expected a completed run')
    step('verify', data, *(['--second', second] if second else []))
    step('publish', data, out, *(['--notes', a.notes.resolve()] if a.notes else []))
    print(out / '匹配方案对照.html')


if __name__ == '__main__':
    main()
