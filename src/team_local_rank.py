"""Offline, optional CPU models. Cache only content hashes and numeric outputs."""
from contextlib import closing
from functools import lru_cache
import hashlib
import logging
import os
from pathlib import Path
import sqlite3
from threading import RLock

from src.team_model_files import MODELS, model_dir, model_file

LOG = logging.getLogger(__name__)
_LOCK = RLock()
_LIMITS = {'embedding': 192, 'reranker': 288}
_FEATURES = {'input_ids': 'ids', 'attention_mask': 'attention_mask', 'token_type_ids': 'type_ids'}


def enabled():
    return os.environ.get('DNEWS_TEAM_LOCAL_MODELS', '1').casefold() not in ('0', 'no', 'false', 'off')


def _assets(key):
    files = []
    for source, (size, sha256) in MODELS[key]['files'].items():
        path = model_file(key, source)
        stat = path.stat()
        if stat.st_size != size:
            raise ValueError('Incomplete model')
        files.append((path, stat.st_mtime_ns, sha256))
    return tuple(files)


@lru_cache(maxsize=2)
def _model(key, assets):
    # Optional packages are imported only when the pinned model is present.
    import onnxruntime as ort
    from tokenizers import Tokenizer
    paths = {}
    for path, _, expected in assets:
        with path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError('Unexpected model checksum')
        paths[path.suffix] = str(path)
    tok = Tokenizer.from_file(paths['.json'])
    tok.enable_truncation(max_length=_LIMITS[key])
    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, min(6, (os.cpu_count() or 2) // 2))
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.add_session_config_entry('session.intra_op.allow_spinning', '0')
    session = ort.InferenceSession(paths['.onnx'], options, providers=['CPUExecutionProvider'])
    return tok, session


def _infer(key, assets, item):
    import numpy as np
    tok, session = _model(key, assets)
    encoded = tok.encode(*item)
    feed = {i.name: np.asarray([getattr(encoded, _FEATURES[i.name])], dtype=np.int64)
            for i in session.get_inputs()}
    output = session.run(None, feed)[0]
    # Each item is encoded independently. No padding tokens and no dependence on
    # the activation ranges of neighbouring documents in a quantized batch.
    if key == 'embedding':
        vector = output[0].mean(axis=0)
        value = vector / max(float(np.linalg.norm(vector)), 1e-12)
    else:
        value = output[0]
    if not np.isfinite(value).all():
        raise ValueError('Invalid local inference result')
    return value.astype('<f4', copy=False)


def _predict(key, items):
    import numpy as np
    assets = _assets(key)
    width = 384 if key == 'embedding' else 1
    prefix = f"{key}/{MODELS[key]['revision']}/{_LIMITS[key]}/v1/"
    folder = Path(os.environ.get('DNEWS_TEAM_INDEX') or model_dir())
    folder.mkdir(parents=True, exist_ok=True)
    cache = folder / 'features.sqlite'
    results = []
    with closing(sqlite3.connect(cache, timeout=10)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS features (id TEXT PRIMARY KEY, value BLOB NOT NULL)')
        keys = []
        for item in items:
            digest = hashlib.sha256()
            for part in item:
                raw = part.encode('utf-8')
                digest.update(len(raw).to_bytes(8, 'big'))
                digest.update(raw)
            keys.append(prefix + digest.hexdigest())
        cached = {}
        for start in range(0, len(keys), 400):
            batch = keys[start:start+400]
            placeholders = ','.join('?' for _ in batch)
            cached.update(db.execute(f'SELECT id,value FROM features WHERE id IN ({placeholders})', batch))
        for identity, item in zip(keys, items):
            raw = cached.get(identity)
            value = np.frombuffer(raw, dtype='<f4') if raw and len(raw) == width * 4 else None
            if value is None or not np.isfinite(value).all():
                value = _infer(key, assets, item)
                if value.shape != (width,):
                    raise ValueError('Unexpected model dimensions')
                with db:
                    db.execute('INSERT OR REPLACE INTO features VALUES(?,?)', (identity, value.tobytes()))
                cached[identity] = value.tobytes()
            results.append(value)
    return np.stack(results)


def _run(key, items):
    if not enabled() or not items:
        return None
    with _LOCK:
        try:
            return _predict(key, items)
        except (FileNotFoundError, ImportError):
            return None
        except Exception as error:
            # No network fallback. Do not include any task content in logs.
            LOG.warning('Local %s unavailable (%s)', key, type(error).__name__)
            return None


def similarity(queries, documents):
    """One cosine row per query over stable public document text."""
    if not queries or not documents:
        return None
    items = [('query: ' + q,) for q in queries] + [('passage: ' + d,) for d in documents]
    values = _run('embedding', items)
    if values is None:
        return None
    return (values[:len(queries)] @ values[len(queries):].T).tolist()


def rerank(query, documents):
    return rerank_pairs([(query, document) for document in documents])


def rerank_pairs(pairs):
    """A raw cross-encoder logit is relative to a query, never a probability of success."""
    values = _run('reranker', pairs)
    return None if values is None else values[:, 0].tolist()
