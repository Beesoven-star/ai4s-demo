"""Incremental public-work acquisition for the IC workbench. No task or model calls."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import threading
import time

from src import paper_store, work_store, work_inventory
from src.work_collection import Collector
from src.work_fetch import Fetcher, clean_url

LOG = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]


def enabled():
    return os.getenv('DNEWS_AUTO_WORK_EVIDENCE', os.getenv('DNEWS_DISCOVERY_AUTO', '0')) == '1'


def cache_root():
    return Path(os.getenv('DNEWS_WORK_EVIDENCE_CACHE', '') or ROOT / '.runtime' / 'ic-work-library').resolve()


def bibliography(root):
    path = root / 'bibliography.json'
    if not path.is_file():
        return []
    if path.stat().st_size > 2_000_000:
        raise ValueError('公开文献入口清单过大')
    data = json.loads(path.read_text('utf8'))
    if not isinstance(data, list):
        raise ValueError('公开文献入口应为列表')
    return [x for x in data if isinstance(x, dict) and isinstance(x.get('title'), str)
            and clean_url(x.get('url')) and (x.get('doi') or clean_url(x.get('source')))]


def snapshot():
    from src import ic_judgment, research_subjects
    path, mtime, size, _ = paper_store.signature()
    base = paper_store.load(path, mtime, size)
    if base.info.get('state') in ('unreadable', 'incompatible'):
        raise ValueError('论文证据库暂不可读，保留上一批采集记录')
    catalog = {v['id']: v for v in research_subjects.catalog()}
    domestic = ic_judgment.domestic_subject_ids(catalog)
    (materials, _, _), cards = ic_judgment.evidence_index()
    works = list(work_inventory.inventory(catalog, cards, domestic, base))
    return works, materials, base


def _retain(new, prior, base):
    """Never let intermittent access loss erase verified data. Recheck withdrawals."""
    if (not prior or new['version'] != prior['version'] or new.get('withdrawn')
            or new.get('ambiguous') or prior.get('withdrawn') or prior.get('ambiguous')
            or any(t.get('issue') in ('doi_conflict', 'edition_mismatch', 'identifier_mismatch',
                                       'digest_mismatch', 'title_conflict', 'authors_unverified',
                                       'title_unverified', 'conflicting_identifiers')
                   and (t.get('via') in ('source', 'publisher', 'citation') or
                        t.get('url') == prior.get('articleUrl')) for t in new['attempts'])):
        return
    old = prior.get('document')
    if prior.get('origin') in ('base', 'alias') and old not in base.docs:
        return
    if old and (not new.get('document') or new.get('coverage') != 'full' and prior.get('coverage') == 'full'):
        for key in ('document', 'coverage', 'origin', 'bindings', 'articleUrl', 'method'):
            new[key] = prior[key]
        new['retained'] = prior.get('retained') or prior['checked']
    if new.get('document') == old:
        for key, fields in [('assets', ('kind', 'sha')), ('credits', ('name', 'role', 'quote'))]:
            seen = {tuple(v.get(k) for k in fields) for v in new[key]}
            for v in prior[key]:
                if (key != 'assets' or v['state'] == 'verified') and tuple(v.get(k) for k in fields) not in seen:
                    new[key].append(v)


def run_batch(works, base, materials, target, fetcher, *, limit=12, refresh=False, leads=(), now=None,
              only_domestic=False, progress=None):
    """Publish a complete snapshot or keep the previous one. Never edit team or task tables."""
    now = int(time.time()) if now is None else now
    target = Path(target).resolve()
    with work_store.writer(target):
        previous, docs, info = work_store.read(target)
        works = list(work_inventory.include_leads(works, leads))
        active = {w.key: w for w in works}
        if not active and previous:
            raise ValueError('未读取到任何有效档案，保留上一批结果')
        current = {key: row for key, row in previous.items()
                   if not row.get('document') or row['document'] in base.docs or row['document'] in docs}
        rows = {k: v for k, v in current.items() if k in active and active[k].version == v.get('version')}
        missing = set(previous) - set(rows)
        todo = work_inventory.due(works, current, now, refresh=refresh)
        if only_domestic:
            todo = [w for w in todo if w.domestic and w.grade in work_inventory.GRADES]
        service = Collector(fetcher, base, materials, leads=leads)
        done = failures = 0
        for w in todo[:limit] if limit else todo:
            if fetcher.stop.is_set() or not fetcher.offline and fetcher.remaining <= 0:
                break
            prior = current.get(w.key)
            try:
                related = {}
                rec, doc = service.collect(w, related=related)
                if fetcher.stop.is_set():
                    break
                _retain(rec, prior, base)
                docs.update(related)
                if doc:
                    docs[doc['id']] = doc
                work_inventory.reschedule(rec, prior, now)
            except Exception as e:
                # The next team still gets a turn. No HTTP body, credential, or raw URL in logs.
                LOG.warning('Public acquisition failed for %s (%s)', w.key[:10], type(e).__name__)
                failures += 1
                if prior and w.version == prior.get('version'):
                    rec = dict(prior)
                else:
                    rec = {**w.public(), 'document': '', 'assets': [], 'credits': [], 'coverage': '',
                           'attempts': [], 'bindings': [], 'origin': '', 'method': '', 'articleUrl': ''}
                rec.update(checked=now, next=now + 3600, error='parse_error')
            rows[w.key] = rec
            done += 1
            if progress:
                progress(done, rec)
        if fetcher.stop.is_set() or not done and not missing:
            return dict(processed=0, pending=len(todo), failures=0, requests=dict(fetcher.usage),
                        revision=info.get('revision', ''))
        used = {row['document'] for row in rows.values() if row['document']}
        used.update(study['document'] for row in rows.values() for study in row.get('projectPapers', ())
                    if study.get('document'))
        articles = {k: v for k, v in docs.items() if k in used and k not in base.docs}
        if unknown := used - (base.docs.keys() | articles.keys()):
            raise ValueError('采集批次缺少正文，未发布')
        summary = dict(processed=done, failures=failures, pending=len(todo) - done, requests=dict(fetcher.usage))
        audit = dict(updated=now, registered=len(active), state='ready', eligible=sum(
            w.domestic and w.grade in ('A', 'B') for w in works), version=work_inventory.PIPELINE,
            lastBatch=summary)
        revision = work_store.write(target, rows, articles, audit)
        return {**summary, 'revision': revision}


def sync(*, root=None, limit=12, budget=120, offline=False, refresh=False, stop=None,
         only_domestic=False, timeout=12):
    root = Path(root or cache_root())
    fetcher = Fetcher(root, budget=budget, offline=offline, refresh=refresh, stop=stop, timeout=timeout)
    works, materials, base = snapshot()
    return run_batch(works, base, materials, work_store.path_for(paper_store.database_path()),
                     fetcher, limit=limit, leads=bibliography(root), refresh=refresh,
                     only_domestic=only_domestic)


def _stamp():
    from src import research_subjects, ic_topic_scope, discovery
    seeds = (research_subjects.SEED, ic_topic_scope.SUBJECT_EVIDENCE, cache_root() / 'bibliography.json')
    return (*ic_topic_scope._signature(research_subjects.database_path()),
            *ic_topic_scope._signature(discovery._path()),
            *(p.stat().st_mtime_ns if p.exists() else 0 for p in seeds), paper_store.signature()[:3])


class AcquisitionWorker:
    """The existing IC application lifecycle owns this bounded background reader."""
    def __init__(self, *, interval=45, pause=25):
        self.interval, self.pause = interval, pause
        self.stopped = threading.Event()
        self.thread = None
        self.stamp = None
        self.next = 0

    def start(self):
        if self.thread or not enabled():
            return
        self.thread = threading.Thread(target=self._run, name='ic-work-acquisition', daemon=True)
        self.thread.start()

    def tick(self):
        stamp = _stamp()
        if stamp == self.stamp and time.time() < self.next:
            return
        result = sync(limit=5, budget=54, stop=self.stopped)
        self.stamp = stamp
        self.next = time.time() + (self.interval if result['pending'] else 900)
        return result

    def _run(self):
        if self.stopped.wait(self.pause):
            return
        while not self.stopped.is_set():
            try:
                self.tick()
            except BlockingIOError:
                pass
            except Exception as e:
                LOG.warning('Public work acquisition paused for this pass (%s)', type(e).__name__)
            self.stopped.wait(self.interval)

    async def stop(self):
        self.stopped.set()
        if self.thread is not None:
            await asyncio.to_thread(self.thread.join, 2)
