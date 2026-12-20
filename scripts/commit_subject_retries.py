"""Apply a reviewed academic retry on top of an unchanged, rate-limited receipt.

Reuses the initial snapshot and the publication gate. No network access.
"""
import argparse
from collections import Counter
from copy import deepcopy
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.commit_subject_corpus import (assemble, decisions, digest, eligible,
    identifier, isolated, verify_databases)
from scripts.enrich_subject_corpus import configure_environment, read, write
from scripts.retry_subject_lookups import needs_retry
from src import subject_enrichment as flow, research_subjects as store
from src.discovery_lock import FileLock


def prepare(card, prior, record, receipt, reviews, deny, failures):
    raw = record['search']
    old = prior['report']
    if (not needs_retry(old) or record['id'] != card['id'] or prior['id'] != card['id']
            or prior['campaignId'] != record['prior'] or old['campaignId'] != record['prior']
            or raw['blocked'] or raw['sites'] or raw['projects'] or raw['notices']
            or record['network']['limit'] or raw['network'] != record['network']):
        raise ValueError('补查未完成或初次记录有变动')
    items = raw['publications']
    selected = []
    if items:
        keys = {identifier(w) for w in items}
        if (not receipt or receipt.get('hash') != digest(record) or not receipt.get('checked')
                or len(keys) != len(items) or set(receipt['decisions']) != keys):
            raise ValueError('署名及研究内容尚未逐条复核')
        for item in items:
            key = identifier(item)
            choice = receipt['decisions'][key]
            if choice in ('scope', 'insufficient', 'limit'):
                continue
            if (choice != 'include' or not item['credit'] or not eligible(item, reviews.get(key), deny)
                    or not any(p['unit'] and p['unitId'] and p['name'] in item['credit'] for p in item['people'])):
                raise ValueError('补查论文缺少署名或技术依据')
            selected.append(item)
        if len(selected) > 3:
            raise ValueError('单卡收录过多')
    batch = deepcopy(raw)
    batch.update(publications=selected, reviewedOffline=bool(items), model=old['model'], usage=old['usage'])
    networks = [old['network'], *failures, raw['network']]
    checked, labels, rejected = assemble(card, [batch], networks, reviews, deny)
    if len(checked['publications']) != len(selected):
        raise ValueError('署名、题录或原有论文记录有变化')
    checked['stats'] = dict(Counter(old['stats']) + Counter(raw['stats']))
    for field in ('found','checked','matched','pages'):
        checked['stats'].setdefault(field, 0)
    warned = []
    for warning in old['warnings']:
        if warning.startswith('OpenAlex') and '请求受限' in warning:
            continue
        if warning.startswith('本次没有可确认') and selected:
            continue
        if warning.startswith('没有检索到可归属') and checked['stats']['found']:
            continue
        warned.append(warning)
    limits = checked['network']['limit']
    if 'OpenAlex' in limits and not raw['network']['failed'].get('OpenAlex') and not raw['network']['capped']:
        limits.remove('OpenAlex')
    if limits:
        warned.append('、'.join(limits) + ' 请求受限，已停止该来源')
    if 'found' not in raw['stats'] and not limits:
        warned = [w for w in warned if w != '没有检索到可归属的论文候选']
        warned.append('公开信息不足以确定论文署名身份，未按名称猜测归属')
    checked['warnings'] = list(dict.fromkeys(warned))
    checked['campaignId'] = digest([record['prior'], record['signature'], checked, labels])
    return checked, labels, rejected


def run(root, name, live):
    trial = (root/'simulations'/name).resolve()
    if trial.parent != root/'simulations':
        raise ValueError('校验目录不正确')
    if not live:
        trial.mkdir(exist_ok=True, parents=True)
        isolated(root, trial)
    reviews = decisions(root)
    deny = read(root/'exclude.json', {})
    registry = flow.latest()
    pending = []
    for f in sorted((root/'retry').glob('*.json')):
        rec = read(f)
        sid = rec['id']
        previous = root/'before-retry'/f.name
        if not previous.exists():
            if live:
                raise ValueError('缺少上一轮核对记录')
            write(previous, read(root/'commits'/f.name))
        initial = read(previous)
        actual = registry[sid]
        sample = read(trial/'results'/f.name, {})
        if actual.get('retryOf') == rec['prior'] and sample.get('campaignId') == actual['campaignId']:
            pending.append((f.name, initial, None, None, sample, actual))
            continue
        if actual != initial['report']:
            raise flow.Changed('卡片或核对记录发生变化')
        with store.connect() as db:
            ctx = flow._state(db, sid)
        if ctx['signature'] != rec['signature']:
            raise flow.Changed('卡片资料已变化')
        failures = [read(p)['network'] for p in sorted((root/'retry-failed').glob(f.stem+'-*.json'))]
        batch, labels, rejected = prepare(ctx['card'], initial, rec, read(root/'retry-reviewed'/f.name),
                                            reviews, deny, failures)
        package = {**initial, 'signature': rec['signature'], 'labels': labels, 'campaignId': batch['campaignId'],
                   'excluded': dict(Counter(initial['excluded']) + Counter(rejected))}
        if live and (batch['campaignId'] != sample.get('campaignId') or not sample.get('report')):
            raise ValueError('与试写的数据不一致')
        pending.append((f.name, initial, ctx, batch, package, sample.get('report')))
    stamp = digest([item[4]['campaignId'] for item in pending])
    if not pending or live and read(trial/'verified.json', {}).get('hash') != stamp:
        raise ValueError('缺少完整试写记录')
    counts = Counter()
    for filename, initial, ctx, batch, package, previous in pending:
        result = (flow._apply(ctx, batch, previous=initial['report'])['report'] if ctx else previous)
        if result['campaignId'] != package['campaignId'] or result['retryOf'] != initial['campaignId']:
            raise ValueError('补查回执不匹配')
        if live and previous['linkedWorks'] != result['linkedWorks']:
            raise ValueError('正式库在试写后有变动')
        target = root/'commits' if live else trial/'results'
        write(target/filename, {**package, 'report': result})
        counts['checked'] += 1
        counts['papers'] += len(result['linkedWorks'])
        counts['new'] += result['stats']['inserted']
        counts['changed'] += int(bool(result['linkedWorks']))
    verify_databases()
    write(trial/('published.json' if live else 'verified.json'), {'hash': stamp, 'counts': dict(counts)})
    print(dict(counts), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--trial')
    mode.add_argument('--commit')
    args = parser.parse_args()
    os.environ['DNEWS_DISCOVERY_AUTO'] = '0'
    configure_environment()
    root = (ROOT/'.runtime'/args.directory).resolve()
    if root.parent != (ROOT/'.runtime').resolve():
        parser.error('请检查目录')
    with FileLock(root/'commit.lock'), FileLock(root/'retry.lock'):
        run(root, args.trial or args.commit, bool(args.commit))
