"""Read-only join from a task's offered primary works to the shared collection.

Only the chosen work URL and subject identify an association. The supporting
quote may have a different URL, and co-authors may share the same DOI. A
coverage gap is not a score and must never feed back into task matching.
"""
from __future__ import annotations

from collections import defaultdict
from src import work_evidence
from src.work_fetch import clean_url
from src.work_inventory import GRADES


def collect_references(library, decisions):
    records = defaultdict(list)
    for row in library.collection.values():
        if row.get('grade') in GRADES and row.get('subject') and (source := clean_url(row.get('url'))):
            records[row['subject'], source].append(row)

    selected = {}
    unresolved = 0
    for decision in decisions:
        for offer in decision.get('offers') or ():
            subject = offer.get('id')
            url = clean_url(offer.get('workUrl'))
            if not subject or not url:
                unresolved += 1
                continue
            key = (subject, url)
            if key not in selected:
                candidates = records.get(key, ())
                # Never use the first item if one page lists several works.
                material = work_evidence.summary(candidates[0]) if len(candidates) == 1 else None
                if not material:
                    state = 'ambiguous' if candidates else 'pending'
                elif material['state'] in ('hold', 'conflict') or candidates[0].get('error') or candidates[0].get('stale'):
                    state = 'review'
                elif material['coverage'] == 'full' and material['document']:
                    state = 'full'
                elif material['document']:
                    state = 'partial'
                else:
                    state = 'missing'
                selected[key] = dict(subject=subject, name=offer['name'], url=url,
                                     state=state, record=material, indicators=[])
            items = selected[key]['indicators']
            if not any(t['id'] == decision['id'] for t in items):
                items.append(dict(id=decision['id'], label=decision['label'], limited=bool(offer.get('limited', True))))

    def priority(item):
        return (item['state'] == 'full', -len(item['indicators']),
                item['name'], item['subject'], item['url'])

    works = sorted(selected.values(), key=priority)
    return dict(items=works, unresolvedOffers=unresolved)
