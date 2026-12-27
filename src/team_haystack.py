"""An optional local second ordering. It never adds a work, author or proof."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import logging
import math
import os
from threading import RLock

from src import team_local_rank as local

LOG = logging.getLogger(__name__)
_LOCK = RLock()


def enabled():
    return (os.environ.get('DNEWS_TEAM_HAYSTACK', '1').strip().casefold() not in ('0','no','false','off')
            and local.enabled())


def _question(request):
    parts = [request['title'], request['goal']]
    for key, label in request['indicators'].items():
        parts.append(label)
        conditions = request.get('conditions', {}).get(key, ())
        if isinstance(conditions, dict):
            conditions = conditions.values()
        if isinstance(conditions, str):
            conditions = [conditions]
        if conditions:
            parts.append(' '.join(str(s) for s in conditions))
    return '\n'.join(s.strip() for s in parts if s.strip())


def _tokens(text):
    from src.team_retrieval import _lexical
    # Preserve bilingual concepts, punctuation and CJK bigrams as single terms.
    return ' '.join(term.encode().hex() for term in _lexical(text)[0].elements())


def _key(texts, docs):
    fp = hashlib.sha256()
    for text, doc in zip(texts, docs, strict=True):
        for value in (text, doc.title):
            raw = value.encode()
            fp.update(len(raw).to_bytes(8,'big'))
            fp.update(raw)
    return fp.digest()


def _guard_order(primary, proposed, bindings, request, passages=None):
    """Only an independently relevant work may displace a native result.

    Check each team's own evidence. A similar abstract grouped with another
    version of that work cannot supply a missing platform. All untouched
    works retain their relative order, including when no move is justified.
    """
    from src.judgment_alignment import _context
    native = {key: i for i, key in enumerate(primary)}
    accepted = {}
    attempts = 0
    for rank, key in enumerate(proposed):
        if rank >= native[key]:
            continue
        attempts += 1
        title, row = bindings[key]
        heading = row.get('title') or title
        texts = [f['text'] for f in row['facts'] if f.get('kind') != 'context']
        texts.extend((passages or {}).get(key, ()))
        if _context(request, heading) or any(_context(request, heading + ' ' + s) for s in texts):
            accepted[key] = rank
    ordered = sorted(primary, key=lambda k: (accepted.get(k, native[k]), k not in accepted))
    return ordered, attempts, len(accepted)


class _Index:
    """One reusable local store. Haystack retains named in-memory indexes process-wide."""
    def __init__(self):
        os.environ['HAYSTACK_TELEMETRY_ENABLED'] = 'False'
        from haystack import Document, __version__
        from haystack.document_stores.in_memory import InMemoryDocumentStore
        from haystack.components.retrievers.in_memory import InMemoryBM25Retriever
        from haystack.components.joiners import DocumentJoiner

        self.version = __version__
        self.Document = Document
        self.store = InMemoryDocumentStore(bm25_algorithm='BM25Okapi',
                                           bm25_parameters={'k1':1.4, 'b':.65}, return_embedding=False)
        self.lookup = InMemoryBM25Retriever(document_store=self.store)
        self.joiner = DocumentJoiner(join_mode='reciprocal_rank_fusion')
        self.stamp = None

    def prepare(self, texts, docs):
        stamp = _key(texts, docs)
        if self.stamp != stamp:
            self.stamp = None
            self.store.delete_all_documents()
            items = [self.Document(id=str(i), content=_tokens(text) + ' ' + _tokens(doc.title))
                     for i, (text, doc) in enumerate(zip(texts, docs, strict=True))]
            if self.store.write_documents(items) != len(docs):
                raise ValueError('Haystack index incomplete')
            self.stamp = stamp

    def join(self, *lists):
        return self.joiner.run(documents=list(lists))['documents']

    def rank(self, docs, request, texts, similarities, primary, passages):
        # Add independently verified experimental passages to sparse retrieval
        # only. Never let co-bucketed papers from different editions share text.
        enriched = list(texts)
        count = 0
        for i, doc in enumerate(docs):
            spans = {passages.get((r['id'], r['url']), ()) for r in doc.teams}
            if len(spans) == 1 and (quotes := next(iter(spans))):
                enriched[i] += '\n' + '\n'.join(quotes)
                count += 1
        self.prepare(enriched, docs)
        query = _tokens(_question(request))
        matches = self.lookup.run(query=query, top_k=len(docs))['documents'] if query else []
        # Unmatched items are returned by unscaled BM25Okapi. They have no lexical vote.
        lexical = [d for d in matches if d.score is not None and d.score > 0.]
        dense = [self.Document(id=str(i), score=similarities[i])
                 for i in sorted(range(len(docs)), key=lambda i: -similarities[i])]
        values = {int(d.id): d.score for d in self.join(lexical, dense)}
        if len(values) != len(docs) or not all(map(math.isfinite, values.values())):
            raise ValueError('Incomplete Haystack scores')
        by_work, bindings = {}, {}
        for i, doc in enumerate(docs):
            for row in doc.teams:
                key = (row['id'], row['url'])
                if key in by_work:
                    raise ValueError('Ambiguous document')
                by_work[key] = values[i]
                bindings[key] = doc.title, row
        if set(by_work) != set(primary) or len(by_work) != len(primary):
            raise ValueError('Different work candidates')
        if len(set(by_work.values())) < 2:
            return primary, {'active':False, 'reason':'no-signal'}
        # Fuse full work ranks, without mixing incomparable raw score scales.
        # No eligibility, ownership, screening or measurement labels enter the second ranker.
        index = {key: i for i, key in enumerate(primary)}
        other = sorted(primary, key=lambda k: (-by_work[k], k))
        def ballot(keys):
            return [self.Document(id=str(index[k])) for k in keys]
        fused = [primary[int(d.id)] for d in self.join(ballot(primary), ballot(other))]
        if len(fused) != len(primary) or set(fused) != set(primary):
            raise ValueError('Incomplete combined order')
        fused, attempts, supported = _guard_order(primary, fused, bindings, request, passages)
        return fused, {'active':True, 'version':self.version, 'documents':len(docs),
                       'lexicalMatches':len(lexical), 'candidates':len(primary),
                       'withPaperPassages': count,
                       'proposedPromotions': attempts, 'supportedPromotions': supported,
                       'changed':sum(a!=b for a,b in zip(primary,fused,strict=True))}


@lru_cache(maxsize=1)
def _index():
    return _Index()


def supplement(docs, request, primary, *, embedding, passages=None):
    """Fall back atomically before the existing priority and evidence reservations."""
    if not enabled() or not embedding or len(primary) < 2 or len(request['indicators']) < 2:
        return primary, {'active':False, 'reason':'disabled' if not enabled() else 'not-applicable'}
    try:
        texts = [d.text() for d in docs]
        # Reuse normalized workbench E5 vectors. Avoid re-encoding the corpus
        # and passing thousands of embedding lists through Haystack on each query.
        vectors = local.similarity([_question(request)], texts)
        if (not vectors or len(vectors) != 1 or len(vectors[0]) != len(texts)
                or not all(map(math.isfinite, vectors[0]))):
            raise ValueError('Missing local document vector')
        with _LOCK:
            return _index().rank(docs, request, texts, vectors[0], primary, passages or {})
    except Exception as exc:
        # No queries, titles, URLs or model-provider details in failure logs.
        LOG.warning('Local Haystack supplement unavailable (%s)', type(exc).__name__)
        return primary, {'active':False, 'reason':'unavailable'}
