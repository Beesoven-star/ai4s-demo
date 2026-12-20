"""Explicit install only. The matching server will never download a model."""
import argparse
import hashlib
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.team_model_files import MODELS, model_file


def matches(path, length, expected):
    if not path.is_file() or path.stat().st_size != length:
        return False
    with path.open('rb') as data:
        return hashlib.file_digest(data, 'sha256').hexdigest() == expected


def fetch(key, name, verify):
    spec = MODELS[key]
    size, expected = spec['files'][name]
    path = model_file(key, name)
    if matches(path, size, expected):
        print('Verified', key, name, flush=True)
        return
    if verify:
        raise SystemExit(f'Not installed or damaged: {key}/{name}')
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/{spec['name']}/resolve/{spec['revision']}/{name}?download=true"
    part = path.with_suffix(path.suffix + '.partial')
    for attempt in range(4):
        if matches(part, size, expected):
            break
        start = part.stat().st_size if part.exists() and part.stat().st_size < size else 0
        headers = {'User-Agent': 'AI4S-TeamModelSetup/1.0'}
        if start:
            headers['Range'] = f'bytes={start}-'
        print('Download', key, name, start, '/', size, flush=True)
        try:
            with urlopen(Request(url, headers=headers), timeout=90) as response:
                if not response.url.startswith('https://'):
                    raise ValueError('Expected HTTPS')
                if response.status == 206:
                    if not response.headers.get('Content-Range', '').startswith(f'bytes {start}-'):
                        raise ValueError('Unexpected download range')
                else:
                    start = 0
                with part.open('ab' if start else 'wb') as stream:
                    while chunk := response.read(1024 * 1024):
                        stream.write(chunk)
                        if stream.tell() > size:
                            raise ValueError('Unexpected file size')
                        if stream.tell() % (64 * 1024**2) < len(chunk):
                            print(key, stream.tell(), '/', size, flush=True)
        except (OSError, URLError, HTTPError) as error:
            print('Download interrupted', type(error).__name__, getattr(error, 'code', ''), flush=True)
            time.sleep(2**attempt)
    if not matches(part, size, expected):
        raise SystemExit('Missing or invalid model file. Run the installer again to resume.')
    part.replace(path)
    print('Installed', key, name, path.stat().st_size, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--only', choices=list(MODELS))
    options = parser.parse_args()
    for key, spec in MODELS.items():
        if not options.only or options.only == key:
            for name in sorted(spec['files'], reverse=True):
                fetch(key, name, options.verify)
