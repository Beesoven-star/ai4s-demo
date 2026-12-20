"""Cache the public bibliography needed by audit_subject_leads.py.

Use a fresh directory per snapshot. Only public identifiers leave the machine.
An interrupted run can be resumed with the same directory. No database writes.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import audit_subject_leads as review


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, params=None):
    if params:
        url += '?' + urlencode(params)
    req = Request(url, headers={'User-Agent': 'AI4SWorkbench/1.0 (public byline verification)',
                                'Accept': 'application/json'})
    for attempt in range(3):
        sleep(0.5 if 'pub.orcid.org/' in url or 'api.ror.org/' in url else 1.25)
        try:
            with build_opener(NoRedirect).open(req, timeout=50) as response:
                return json.load(response)
        except HTTPError as e:
            if e.code == 301 and url.startswith('https://pub.orcid.org/v3.0/'):
                moved = re.fullmatch(r'https://pub.orcid.org/v3.0/([\dX-]+)/(?:works|personal-details)',
                                     e.headers.get('Location', ''))
                if moved and review.orcid(moved[1]):
                    return {'status': 'redirect', 'successor': moved[1]}
            if e.code not in (500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f'{req.host} HTTP {e.code}，已保留进度。请稍后重试。') from None
        except (URLError, TimeoutError, ValueError):
            if attempt == 2:
                raise RuntimeError(f'{req.host} 暂不可用，已保留进度。') from None
        sleep(2 ** (attempt + 1))


def save(path, records):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(records, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    tmp.replace(path)


def fill(folder, name, identifiers, fetch, offline, *, size=1, section=None):
    path = folder / (name + '.json')
    cache = review.read_json(path) if path.exists() else {}
    data = cache if not section else cache.setdefault(section, {})
    missing = sorted(set(identifiers) - data.keys())
    print(name, section or '', '缺少', len(missing), flush=True)
    if not missing:
        if not offline and not path.exists():
            save(path, cache)
        return data
    if offline:
        raise RuntimeError(f'快照不全，{name} 缺少 {len(missing)} 项。')
    try:
        for begin in range(0, len(missing), size):
            batch = missing[begin:begin + size]
            records = fetch(batch)
            if not set(batch) <= records.keys():
                raise RuntimeError(f'{name} 返回的编号不全，请核对 {sorted(set(batch)-records.keys())[:3]}')
            data.update({key: records[key] for key in batch})
            if size > 1 or (begin + 1) % 20 == 0:
                save(path, cache)
    finally:
        if data:
            save(path, cache)
    return data


def openalex(group, ids):
    fields = ('id,display_name,doi,publication_date,authorships,primary_location,is_retracted,type'
              if group == 'works' else 'id,display_name,ror,country_code,type')
    params = {'filter': 'openalex:' + '|'.join(ids), 'per_page': len(ids), 'select': fields}
    if api_key := os.environ.get('OPENALEX_API_KEY'):
        params['api_key'] = api_key
    rows = request('https://api.openalex.org/' + group, params)['results']
    return {review.last(row['id']): row for row in rows}


def registry(ids):
    record = request('https://api.ror.org/v2/organizations/' + review.last(ids[0]))
    return {record['id']: {k: record[k] for k in ('id', 'status', 'names', 'locations')}}


def publication_matches(raw, work_ids):
    """Store only DOIs in this local study, excluding references to other works."""
    found = set()
    for group in raw['group']:
        for item in (group.get('external-ids') or {}).get('external-id') or []:
            if item.get('external-id-type') != 'doi' or item.get('external-id-relationship') not in (None, 'self'):
                continue
            doi = (item.get('external-id-normalized') or {}).get('value') or item.get('external-id-value')
            if wid := work_ids.get(review.doi(doi)):
                found.add(wid)
    return sorted(found)


def public_profile(oid, work_ids, section='works'):
    if not oid or review.orcid(oid) != oid:
        raise ValueError('ORCID 格式有误')
    raw = request(f'https://pub.orcid.org/v3.0/{oid}/{section}')
    today = datetime.now(timezone.utc).date().isoformat()
    if raw.get('status') == 'redirect':
        return {oid: {**raw, 'works': [], 'as_of': today}}
    if section == 'works':
        return {oid: {'status': 'ok', 'works': publication_matches(raw, work_ids), 'as_of': today}}
    name = raw.get('name') or {}
    parts = [(name.get(k) or {}).get('value', '') for k in ('given-names', 'family-name')]
    names = [' '.join(parts).strip(), (name.get('credit-name') or {}).get('value', '')]
    names.extend(x.get('content', '') for x in (raw.get('other-names') or {}).get('other-name', []))
    return {oid: {'status': 'ok', 'names': sorted(set(filter(None, names))), 'as_of': today}}


def collect(database, folder, offline=False):
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        _, pubs, orgs, _, _ = review.load_leads(db)
    work_ids = {review.doi(p['doi']): wid for wid, p in pubs.items()}
    if (len(work_ids) != len(pubs) or any(not re.fullmatch(r'10\.1109/(?:jssc|tcad|isscc\d*)\.20\d\d\.\d+', d)
                                           for d in work_ids) or any(not re.fullmatch(r'W[1-9]\d*', i) for i in pubs)
            or any(not re.fullmatch(r'I[1-9]\d*', i) for i in orgs)):
        raise ValueError('请先核实重复或异常的论文、机构编号。')
    if not offline:
        folder.mkdir(exist_ok=True, parents=True)

    def crossref(ids):
        params = {'filter': ','.join('doi:' + review.doi(pubs[i]['doi']) for i in ids), 'rows': len(ids),
                  'select': 'DOI,title,author,container-title,type,published,update-to'}
        rows = request('https://api.crossref.org/works', params)['message']['items']
        return {work_ids.get(review.doi(row['DOI'])): row for row in rows}

    fill(folder, 'oa', pubs, lambda ids: openalex('works', ids), offline, size=50)
    fill(folder, 'cr', pubs, crossref, offline, size=40)
    organizations = fill(folder, 'org', orgs, lambda ids: openalex('institutions', ids), offline, size=45)
    rors = {organizations[k].get('ror') for k in orgs}
    fill(folder, 'ror', [v for v in rors if re.fullmatch(r'https://ror.org/[a-z0-9]{9}', v or '')], registry, offline)
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = review.audit(db, folder)[0]
    primary = {p['orcid'] for row in rows.values() for p in row['detail'] if p['orcid']}
    profiles = fill(folder, 'orcid', primary, lambda ids: public_profile(ids[0], work_ids), offline)
    names, alternatives = set(), set()
    for row in rows.values():
        if row['issue'] not in ('作者编号冲突', '署名冲突', '疑似重复'):
            continue
        papers = row['detail']
        oid = papers[0]['orcid']
        if oid and all(p.get('orcidMatch') and p['orcid'] == oid and p['id'] in profiles[oid]['works']
                       for p in papers):
            names.add(oid)
            if row['issue'] == '作者编号冲突':
                alternatives.update(o for p in papers for o in p.get('observed', []))
    fill(folder, 'orcid-checks', names, lambda ids: public_profile(ids[0], work_ids, 'personal-details'),
         offline, section='personal-details')
    fill(folder, 'orcid-checks', alternatives - profiles.keys(), lambda ids: public_profile(ids[0], work_ids),
         offline, section='works')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=review.store.database_path())
    parser.add_argument('--metadata', required=True, type=Path)
    parser.add_argument('--offline', action='store_true', help='Check coverage without network calls or file writes')
    args = parser.parse_args()
    collect(args.database, args.metadata, args.offline)
