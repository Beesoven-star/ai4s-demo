"""Optional diagnostic: translate the same queries offline, leaving all document vectors fixed."""
from pathlib import Path
import argparse
import re
from contextlib import chdir
from time import perf_counter

from .common import artifact_root, must, offline, retrieval_input, sha, write
from .get_models import MT_LOCK, check


def translate(path, weights, threads):
    import torch
    import transformers
    from transformers import MarianMTModel, MarianTokenizer

    start = perf_counter()
    torch.manual_seed(0)
    torch.set_num_threads(threads)
    check(weights, MT_LOCK)
    modelpath = weights/'opus-mt-zh-en'
    # SentencePiece's Windows binding fails on absolute paths with non-ASCII parent names.
    with chdir(modelpath.parent):
        tok = MarianTokenizer.from_pretrained(modelpath.name, local_files_only=True)
    model = MarianMTModel.from_pretrained(str(modelpath), local_files_only=True).eval()
    manifest, _, queries = retrieval_input(path)
    # Deterministic, sentence-by-sentence translation. Never edit a translation by hand.
    phrases = list(dict.fromkeys(line for item in queries.values() for key in ('title', 'abstract')
                                 for line in item[key].splitlines() if re.search(r'[\u3400-\u9fff]', line)))
    table = {}
    for k in range(0, len(phrases), 8):
        lines = phrases[k:k+8]
        source = tok(lines, return_tensors='pt', padding=True, truncation=False)
        must(source['input_ids'].shape[1] <= 512, 'Split overlong queries generically before translation')
        with torch.inference_mode():
            out = model.generate(**source, max_new_tokens=192, num_beams=4, do_sample=False)
        decoded = tok.batch_decode(out, skip_special_tokens=True)
        for text, translation in zip(lines, decoded, strict=True):
            must(translation.strip(), 'Empty machine translation')
            table[text] = translation.strip()
    generated = {}
    for qid, q in queries.items():
        generated[qid] = {name: '\n'.join(table.get(line, line) for line in q[name].splitlines())
                          for name in ('title', 'abstract')}
    meta = dict(model=sha(MT_LOCK), transformers=transformers.__version__, timings_s=round(perf_counter()-start, 3),
                beam=4, cap=192, threads=threads)
    write(path/'translated.json', dict(dataset=manifest['dataset'], queries=generated, lines=table, meta=meta))
    print(len(phrases), 'lines /', len(queries), 'queries', meta)


if __name__ == '__main__':
    offline()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('data', type=Path)
    p.add_argument('--weights', type=Path)
    p.add_argument('--threads', type=int, default=4)
    args = p.parse_args()
    data = artifact_root(args.data)
    translate(data, (args.weights or data.parent/'weights').resolve(), args.threads)
