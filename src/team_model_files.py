"""Pinned, data-only model assets for offline retrieval. No remote model code."""
import os
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[1] / '.runtime' / 'ic-team-models'
# sha256 and byte size from the respective pinned Hugging Face revisions.
MODELS = {
    'embedding': {
        'name': 'intfloat/multilingual-e5-small',
        'revision': '614241f622f53c4eeff9890bdc4f31cfecc418b3',
        'files': {
            'onnx/model_qint8_avx512_vnni.onnx': (118346824, 'dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88'),
            'tokenizer.json': (17082730, '0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39'),
        },
    },
    'reranker': {
        'name': 'onnx-community/bge-reranker-v2-m3-ONNX',
        'revision': '6f5ff65298512715a1e669753bc754d2bc8f367b',
        'files': {
            'onnx/model_quantized.onnx': (570727094, '912fc1215c2dbff6499700534bd8d31253af01573861abbfc43afd1fab6cce5d'),
            'tokenizer.json': (17082900, '8bf8afbfd11306bd872018c53bfdf2e160a56f8edbcf49933324404791c148d3'),
        },
    },
}


def model_dir():
    return Path(os.environ.get('DNEWS_TEAM_MODEL_DIR') or DEFAULT).resolve()


def model_file(key, source):
    return model_dir() / key / MODELS[key]['revision'] / Path(source).name
