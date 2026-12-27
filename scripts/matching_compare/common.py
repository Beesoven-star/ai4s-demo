"""Shared I/O and isolation. The public retrieval payload never contains audit labels."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
API_VERSION = 1
SOURCE_REV = '6cdce79e97bc924350e12d825f59f902019f0159'


def offline():
    """Network access is deliberately separate from benchmark execution."""
    # Benchmark components against the original ranker without feeding the
    # supplementary Haystack order back into its own control arm.
    os.environ['DNEWS_TEAM_HAYSTACK'] = '0'
    os.environ.update(DNEWS_DISCOVERY_AUTO='0', DNEWS_TEAM_ONLINE='0', DNEWS_TEAM_LOCAL_MODELS='1',
                      HAYSTACK_TELEMETRY_ENABLED='False', DO_NOT_TRACK='1', HF_HUB_OFFLINE='1',
                      TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
                      TOKENIZERS_PARALLELISM='false', TORCH_FORCE_WEIGHTS_ONLY_LOAD='1')

    def guard(event, args):
        if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto'):
            raise PermissionError('External connections are disabled for benchmark runs')
    sys.addaudithook(guard)


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False,
                              separators=(',', ':')) + '\n', encoding='utf-8')
    tmp.replace(path)


def read(path):
    return Path(path).read_text('utf-8')


def load(path):
    return json.loads(read(path))


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def must(test, message):
    if not test:
        raise ValueError(message)


def artifact_root(path):
    parent = (ROOT / '.runtime').resolve()
    out = Path(path).resolve()
    must(out.is_relative_to(parent) and out != parent, 'Choose a new folder under .runtime')
    return out


def scope_for(request, key):
    """Keep inherited test conditions even when the active request is a single metric."""
    if key is None:
        return request
    scope = {**request, 'indicators': {key: request['indicators'][key]}}
    settings = request.get('conditions', {}).get(key)
    scope.pop('conditions', None)
    if settings:
        scope['conditions'] = {key: settings}
    return scope


def query_content(request):
    # Never use task IDs, assigned team names, supports, evidence labels or cached suggestions.
    def condition_text(value):
        if isinstance(value, dict):
            return ' '.join(f'{k} {v}' for k, v in value.items())
        if isinstance(value, (list, tuple)):
            return ' '.join(map(condition_text, value))
        return str(value)

    parts = [request['goal']]
    for code, label in request['indicators'].items():
        parts.append(label)
        if code in request.get('conditions', {}):
            parts.append(condition_text(request['conditions'][code]))
    return request['title'], '\n'.join(p.strip() for p in parts if p.strip())


def retrieval_input(path):
    manifest = load(path / 'manifest.json')
    must(manifest['version'] == API_VERSION, 'Incompatible dataset')
    for name, checksum in manifest['files'].items():
        must(sha(path / name) == checksum, 'Dataset changed: ' + name)
    return manifest, load(path / 'corpus.json'), load(path / 'queries.json')
