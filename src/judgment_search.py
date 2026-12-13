"""Bounded, read-only literature lookup. Send only vocabulary terms to OpenAlex."""
import json
import re
from urllib.parse import urlencode
from urllib.request import urlopen

from src import ic_topic_scope, judgment_task_analysis as analysis


def keywords(task, indicators):
    text = ' '.join([task['title'], task['question'], *(i['label'] for i in indicators)]).casefold()
    terms = [group[0].upper() for group in analysis.PLATFORM_TERMS if analysis._platform_hits(text, [group])]
    for word in ('rtl', 'uvm', 'pim', 'dram', 'sram', 'noc', 'serdes', 'ddr', 'llm', 'asic', 'eda'):
        if analysis._platform_hits(text, [(word,)]):
            terms.append(word.upper())
    for variants in analysis.TECHNICAL_TERMS:
        if len(terms) >= 3:
            break
        if any(word in text for word in variants):
            terms.append(variants[1])
    return ' '.join(dict.fromkeys(terms[:4]))


def _lookup(query):
    params = urlencode({'search': query, 'filter': 'authorships.institutions.country_code:cn',
                        'per_page': 25, 'select': 'id,doi,title,publication_date,abstract_inverted_index,authorships'})
    with urlopen('https://api.openalex.org/works?' + params, timeout=12) as response:
        return json.loads(response.read(4_000_000))['results']


def _paper(row):
    title = row.get('title') or ''
    url = row.get('doi') or row.get('id', '')
    if not title or not re.fullmatch(r'https://(?:doi\.org/10\.\d+/[^\s]+|openalex\.org/W\d+)', url, re.I):
        return
    index = row.get('abstract_inverted_index') or {}
    abstract = ' '.join(word for _, word in sorted((pos, word) for word, positions in index.items()
                                                   for pos in positions if isinstance(pos, int)))
    if len(abstract) < 60:
        return
    authors = []
    for entry in row.get('authorships', []):
        name = (entry.get('author') or {}).get('display_name')
        institutions = entry.get('institutions') or []
        if not name or not institutions or any(unit.get('country_code') != 'CN' for unit in institutions):
            continue
        affiliations = entry.get('raw_affiliation_strings') or []
        if len(affiliations) == 1 and affiliations[0]:
            authors.append(name[:90] + ' · ' + affiliations[0][:240])
    if not authors:
        return
    return {'title': title[:300], 'url': url, 'text': abstract if len(abstract) <= 950 else abstract[:300] + ' … ' + abstract[-640:],
            'kind': 'paper', 'date': row.get('publication_date') or '', 'subjects': [],
            'online': True, 'byline': authors[:2]}


def enrich(task, indicators, documents):
    query = keywords(task, indicators)
    info = {'query': query, 'found': 0, 'added': 0}
    if not query:
        return {**info, 'warning': '未提取到可公开检索的技术词，本轮仅使用本库。'}
    try:
        rows = _lookup(query)
        info['found'] = len(rows)
        papers = [paper for row in rows if (paper := _paper(row))]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {**info, 'warning': 'OpenAlex 暂时不可用，本轮仅使用本库。'}
    platforms = analysis._platforms(task)
    ranked = []
    for paper in papers:
        full = paper['title'] + ' ' + paper['text']
        hits = analysis._platform_hits(full, platforms)
        if platforms and hits < max(1, len(platforms) - 1):
            continue
        ranked.append(((hits, bool(analysis.RESULT_TEXT.search(paper['text'])),
                        analysis._platform_hits(paper['title'], platforms), paper['date']), paper))
    seen = set()
    names = set()
    for item in documents.values():
        seen.update(ic_topic_scope.source_keys(item['url']))
        names.add(re.sub(r'\W', '', item['title'].casefold()))
    for _, paper in sorted(ranked, key=lambda pair: pair[0], reverse=True):
        keys = ic_topic_scope.source_keys(paper['url'])
        name = re.sub(r'\W', '', paper['title'].casefold())
        if keys & seen or name in names:
            continue
        names.add(name)
        seen.update(keys)
        documents[str(len(documents) + 1)] = paper
        info['added'] += 1
        if info['added'] >= 6:
            break
    return info
