"""Download only pinned public model artifacts. No workspace data is sent."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path

LOCK = Path(__file__).with_name('models.json')


def validate(path, spec):
    if not path.is_file() or path.stat().st_size != spec['size']:
        return False
    with path.open('rb') as f:
        if 'sha256' in spec:
            return hashlib.file_digest(f, 'sha256').hexdigest() == spec['sha256']
        git_blob = b'blob %d\0' % spec['size'] + f.read()
        return hashlib.sha1(git_blob, usedforsecurity=False).hexdigest() == spec['git_blob']


MT_LOCK = Path(__file__).with_name('translation.json')


def files(folder, lock=LOCK):
    for name, entry in json.loads(lock.read_text('utf8')).items():
        for file, spec in entry['files'].items():
            yield folder / name.split('/')[-1] / file, name, entry['revision'], spec


def check(folder, lock=LOCK):
    for path, _, _, spec in files(folder, lock):
        if not validate(path, spec):
            raise ValueError(f'Missing or invalid model artifact {path}')


def fetch(item):
    import httpx
    path, name, revision, spec = item
    if validate(path, spec):
        return
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + '.partial')
    for i in range(3):
        try:
            url = f'https://huggingface.co/{name}/resolve/{revision}/{path.name}'
            downloaded = tmp.stat().st_size if tmp.is_file() and tmp.stat().st_size < spec['size'] else 0
            headers = {'Range': f'bytes={downloaded}-'} if downloaded else {}
            with httpx.stream('GET', url, follow_redirects=True, headers=headers, timeout=90.0) as resp:
                if resp.status_code not in (200, 206):
                    print(path.name, resp.status_code, resp.url.host, flush=True)
                    continue
                if resp.status_code == 206 and not resp.headers.get('Content-Range','').startswith(f'bytes {downloaded}-'):
                    raise ValueError('Unexpected byte range')
                with tmp.open('ab' if resp.status_code == 206 else 'wb') as f:
                    for chunk in resp.iter_bytes(1024*1024):
                        f.write(chunk)
            if validate(tmp, spec):
                tmp.replace(path)
                print('verified', path.parent.name, path.name, spec['size'], flush=True)
                return
            print('incomplete', path.name, tmp.stat().st_size, flush=True)
        except httpx.HTTPError as exc:
            print(type(exc).__name__, path.name, flush=True)
    raise RuntimeError(f'Could not obtain verified {path}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--translation', action='store_true')
    args = parser.parse_args()
    lock = MT_LOCK if args.translation else LOCK
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(fetch, files(args.folder, lock)))
    check(args.folder, lock)
