"""Haystack local hybrid retrieval plus single-module results to replay inside the workbench."""
import argparse
from pathlib import Path
from time import perf_counter

from .common import artifact_root, digest, load, must, offline, retrieval_input, sha, write
from .ranks import ranked, save
from .vectors import combined, names


def get_vectors(root, key, texts, meta):
    import numpy as np
    p = root/(key+'.npy')
    must(sha(p) == meta[key]['sha'] and digest(texts) == meta[key]['texts'], 'Vector input changed')
    return np.load(p, allow_pickle=False)


def pipeline(view, embeddings, domain):
    from haystack import Pipeline, Document, component
    from haystack.document_stores.in_memory import InMemoryDocumentStore
    from haystack.components.retrievers.in_memory import InMemoryBM25Retriever, InMemoryEmbeddingRetriever
    from haystack.components.joiners import DocumentJoiner

    @component
    class Matches:
        # Unmatched terms have zero Okapi votes, not a rank based on insertion order.
        @component.output_types(documents=list[Document])
        def run(self, documents: list[Document]):
            return {'documents': [d for d in documents if d.score != 0.]}

    store = InMemoryDocumentStore(bm25_algorithm='BM25Okapi',
                                  bm25_parameters={'k1': 1.4, 'b': 0.65},
                                  embedding_similarity_function='dot_product', return_embedding=False)
    docs = []
    for d, embedding in zip(view['docs'], embeddings, strict=True):
        # Only lexical search sees the optional existing bilingual analyser.
        # Embeddings are always computed from Document.text() in the main environment.
        content = d['lexical'] + ' ' + d['heading'] if domain else d['text']
        docs.append(Document(id=d['id'], content=content, embedding=embedding.tolist()))
    must(store.write_documents(docs) == len(docs), 'Haystack lost documents')
    p = Pipeline()
    bm25 = InMemoryBM25Retriever(document_store=store, top_k=len(docs))
    vec = InMemoryEmbeddingRetriever(document_store=store, top_k=len(docs))
    p.add_component('keyword', bm25)
    p.add_component('matched', Matches())
    p.add_component('semantic', vec)
    p.add_component('rrf', DocumentJoiner(join_mode='reciprocal_rank_fusion'))
    p.connect('keyword.documents', 'matched.documents')
    p.connect('matched.documents', 'rrf.documents')
    p.connect('semantic.documents', 'rrf.documents')
    return p, vec, store


def scores(docs):
    result = {d.id: float(d.score) for d in docs}
    must(len(docs) == len(result), 'Duplicate Haystack document')
    return result


def execute(path):
    import numpy as np
    import haystack
    started = perf_counter()
    manifest, views, queries = retrieval_input(path)
    vectors = path / 'vectors'
    index = load(vectors / 'index.json')
    must(index['dataset'] == manifest['dataset'], 'E5 vectors from a different dataset')
    phrases = names(queries)
    queries_matrix = get_vectors(vectors, 'queries', phrases, index['files'])
    lookup = dict(zip(phrases, queries_matrix.tolist(), strict=True))
    variants = {name: {} for name in ('haystack', 'haystack_domain', 'e5')}
    module = path/'hs-modules'
    module.mkdir(exist_ok=True)
    log = {}
    for vid, view in views.items():
        t = perf_counter()
        subset = {k: q for k, q in queries.items() if q['view'] == vid}
        texts = [d['text'] for d in view['docs']]
        ids = [d['id'] for d in view['docs']]
        embeddings = get_vectors(vectors, vid, texts, index['files'])
        detail = {}
        for domain in [False, True]:
            engine = 'haystack_domain' if domain else 'haystack'
            pipe, dense, store = pipeline(view, embeddings, domain)
            sparse_table, dense_table = {}, {}
            for qid, q in subset.items():
                text = combined(q)
                payload = {'keyword': {'query': q['lexical'] if domain else text},
                           'semantic': {'query_embedding': lookup[text]}}
                result = pipe.run(data=payload, include_outputs_from={'semantic', 'keyword'})
                joint = scores(result['rrf']['documents'])
                bm = scores(result['keyword']['documents'])
                vec = scores(result['semantic']['documents'])
                must(set(vec) == set(bm) == set(ids), 'Haystack input drift')
                variants[engine][qid] = ranked(view, joint)
                if not domain:
                    variants['e5'][qid] = ranked(view, vec)
                else:
                    must(vec == variants['e5'][qid]['doc'], 'Changing lexical tokens affected the E5 search')
                    sparse_table[qid] = [bm[i] for i in ids]
                    for phrase in q['expanded']:
                        if phrase in dense_table:
                            continue
                        output = scores(dense.run(query_embedding=lookup[phrase])['documents'])
                        dense_table[phrase] = [output[i] for i in ids]
            if domain:
                file = module/(vid + '.npz')
                np.savez(file, docs=ids, phrases=list(dense_table), vectors=list(dense_table.values()),
                         qids=list(sparse_table), bm25=list(sparse_table.values()))
                detail = dict(file=sha(file), expansions=len(dense_table), docs=len(ids))
            store.shutdown()
        log[vid] = {**detail, 'seconds': round(perf_counter()-t, 3)}
        print(vid, log[vid])
    metadata = dict(haystack=haystack.__version__, numpy=np.__version__, model=index['model'], statistics=log,
                    bm25='BM25Okapi, k1=1.4, b=0.65', dense='E5 normalized dot product',
                    joiner='reciprocal_rank_fusion', timings_s=round(perf_counter()-started, 3))
    for name, results in variants.items():
        save(path, name, manifest, views, queries, results, **metadata)
    write(module / 'index.json', dict(dataset=manifest['dataset'], **metadata))


if __name__ == '__main__':
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    execute(artifact_root(parser.parse_args().path))
