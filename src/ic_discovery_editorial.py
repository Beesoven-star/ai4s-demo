"""Apply source-checked Discovery introductions without a model connection."""

from functools import lru_cache
import json
from pathlib import Path


EDITION = Path(__file__).resolve().parents[1] / 'resources/ic_discovery_editorial_20261201.json'


@lru_cache(maxsize=1)
def _editorial_rows():
    if not EDITION.is_file():
        return {}
    edition = json.loads(EDITION.read_text(encoding='utf-8'))
    if edition['version'] != 1:
        raise ValueError(f'Unsupported discovery editorial edition: {edition["version"]}')
    return edition['items']


def apply_editorial(item):
    """Attach a versioned introduction only to the source and date reviewed."""
    entry = _editorial_rows().get(item['id'])
    if not entry or (
        entry['content_type'] != item['content_type']
        or entry['source_url'] != item.get('url')
        or entry['published_date'] != ((item.get('published_at') or '')[:10] or None)
    ):
        return
    item['editorial_intro'] = entry['introduction']
    item['reading_notes'] = entry['reading_notes']
