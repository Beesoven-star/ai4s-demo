"""Validate named, public experiment archives without unpacking or running them."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import os
from pathlib import Path
import re
import time
from uuid import uuid4
import zlib


# A bounded, streamed alternative to the in-memory checks for tabular data.
MAX_BUNDLE = 512_000_000
_ARCHIVE = re.compile(r'https://zenodo\.org/api/records/([0-9]{4,12})/files/([A-Za-z0-9_+.-]{1,150}\.tar\.gz)/content')


def permitted(url, name, size, checksum):
    m = _ARCHIVE.fullmatch(url)
    return bool(m and m[2] == name and '..' not in name and not name.startswith('.')
                and type(size) is int and 0 < size <= MAX_BUNDLE
                and re.fullmatch(r'[a-f0-9]{32}', checksum))


def _header(data):
    # Inspect only the first 512 decompressed bytes. Do not list or extract
    # members. gzip headers and HTML error pages alone are insufficient.
    if not data.startswith(b'\x1f\x8b\x08'):
        return False
    try:
        head = zlib.decompressobj(31).decompress(data[:2048], 512)
        if len(head) != 512 or head[257:262] != b'ustar':
            return False
        checksum = int(head[148:156].strip(b'\x00 '), 8)
        return sum(head[:148] + b' ' * 8 + head[156:]) == checksum
    except (ValueError, zlib.error):
        return False


def cached(reader, receipt, expected):
    if not expected or receipt.kind != 'bundle' or receipt.final != receipt.url or expected[0] != receipt.size:
        return False
    path = reader.path(receipt)
    if path.stat().st_size != receipt.size or receipt.size > MAX_BUNDLE:
        return False
    h, m = hashlib.sha256(), hashlib.md5(usedforsecurity=False)
    with path.open('rb') as stream:
        if not _header(stream.read(2048)):
            return False
        stream.seek(0)
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            if reader.stop.is_set():
                return False
            h.update(chunk)
            m.update(chunk)
    return h.hexdigest() == receipt.sha and m.hexdigest() == expected[1]


def _partial(reader, url, expected):
    key = hashlib.sha256((url + '#' + expected[1]).encode()).hexdigest()
    return Path(reader.root) / 'partial' / (key + '.part')


def offset(reader, url, expected):
    if expected:
        p = _partial(reader, url, expected)
        if p.is_file() and not p.is_symlink():
            count = p.stat().st_size
            if 0 < count < expected[0]:
                return count
    return 0


def receive(reader, receipt, response, length, expected, timeout, resume=0):
    """Fixed manifest, length and hash. The local content key is always SHA-256."""
    size, checksum = expected
    if length and length + resume != size:
        return replace(receipt, state='digest_mismatch')
    if not 0 < size <= MAX_BUNDLE:
        return replace(receipt, state='oversize')
    temp = Path(reader.root) / 'blobs' / (uuid4().hex + '.part')
    temp.parent.mkdir(parents=True, exist_ok=True)
    h, m = hashlib.sha256(), hashlib.md5(usedforsecurity=False)
    deadline = time.monotonic() + min(1800, timeout * 30)
    partial = _partial(reader, receipt.url, expected)
    count = 0
    try:
        with temp.open('xb') as stream:
            if resume:
                with partial.open('rb') as previous:
                    for chunk in iter(lambda: previous.read(1024 * 1024), b''):
                        if not count and not _header(chunk) or count + len(chunk) > resume:
                            return replace(receipt, state='digest_mismatch')
                        h.update(chunk)
                        m.update(chunk)
                        count += len(chunk)
                        stream.write(chunk)
                if count != resume:
                    return replace(receipt, state='digest_mismatch')
            while count <= size:
                if reader.stop.is_set() or time.monotonic() > deadline:
                    return replace(receipt, state='deferred' if reader.stop.is_set() else 'timeout')
                chunk = response.read(min(256 * 1024, size - count + 1))
                if not chunk:
                    break
                if not count and not _header(chunk):
                    return replace(receipt, state='unsupported')
                h.update(chunk)
                m.update(chunk)
                count += len(chunk)
                stream.write(chunk)
        if count != size or m.hexdigest() != checksum:
            partial.unlink(missing_ok=True)
            return replace(receipt, state='digest_mismatch')
        receipt = replace(receipt, state='ok', kind='bundle', size=count, sha=h.hexdigest())
        final = reader.path(receipt)
        final.parent.mkdir(parents=True, exist_ok=True)
        os.replace(temp, final)
        partial.unlink(missing_ok=True)
        return receipt
    finally:
        if temp.is_file() and 2048 <= count < size and temp.stat().st_size == count and count > resume:
            partial.parent.mkdir(exist_ok=True, parents=True)
            os.replace(temp, partial)
        temp.unlink(missing_ok=True)
