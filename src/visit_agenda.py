"""Compile a question per (task, indicator, subject). Never infer a result from a visit."""
from __future__ import annotations

import hashlib
import json
import re

from src import experiment_review, ic_judgment as store, ic_visits
from src import judgment_criteria, judgment_support, judgment_team_fit, team_metric_scope


def digest(*parts):
    canonical = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def scope_id(task, config, version):
    # Restoring an old task scope must not reactivate obsolete selections.
    return digest(task['id'], version, store.review_scope(task, config))


def entry_id(subject, task_id, scope, indicator, context=''):
    # A specific question outside a task (or a paper-specific meeting) has its own identity.
    return digest(subject, task_id, scope, indicator, context)


def _request(label, planned, default):
    """Use the audit's measurement request unless a task already specifies a deliverable.

    Only consider the application's controlled wording, never arbitrary input from a
    user, a paper or the answer to a meeting. Preserve the shared comparison, agreement
    and factor-sweep rules when they override a field-specific hint.
    """
    audit = judgment_support.inquiry(label)
    if planned:
        return planned, audit
    profile = team_metric_scope.inquiry(label)
    if profile and audit.endswith(profile):
        # Some profiles are questions rather than structured lists. Use only an
        # unambiguous request for materials; otherwise keep the experiment plan.
        requests = re.findall(r'(?:能否|可否|请|[，,])提供([^？?。]+)[？?。]', profile)
        if len(requests) == 1:
            requested = re.split(r'[，,]并(?:说明|注明|核实|确认)', requests[0])[0].strip()
            if requested:
                return requested, audit
    return default, audit


def indicator_slots(task, config):
    request = judgment_team_fit._scope(task, config)
    settings = request.get('conditions', {})
    proposals = {p.get('criterion'): p for p in (task.get('planning') or {}).get('measurements', ())
                 if isinstance(p, dict)}
    for key, label in request['indicators'].items():
        given = settings.get(key, [])
        plan = experiment_review.plan(key, label, given)
        record, audit = _request(label, proposals.get(label, {}).get('record'), plan['record'])
        yield dict(indicator=key, label=label, wanted=record, evidenceAsk=audit,
                   conditions=list(dict.fromkeys([*given, *plan['settings']])))


def _public_offer(offer):
    source = offer['source']
    if (source.get('grade') not in ('A', 'B') or not ic_visits.usable_url(source.get('url'))
            or not ic_visits.usable_url(offer.get('workUrl'))):
        return None
    return {k: source[k] for k in ('title', 'url', 'grade', 'date', 'reviewedOn') if k in source}


def _public_work_summaries(comparison):
    """Index already selected results without borrowing another subject's description."""
    summaries = {}
    for peer in comparison.get('peers', ()):
        for work in peer.get('works', ()):
            if (work.get('subjectId') != peer['id'] or work.get('grade') not in ('A', 'B')
                    or not ic_visits.usable_url(work.get('url'))):
                continue
            reason, role = work.get('reason'), work.get('role')
            # A bottleneck field describes the goal, while the role describes the work.
            if role and reason == (work.get('evaluation') or {}).get('bottleneck'):
                reason = role
            text = (reason or role or '').strip()
            if text:
                summaries.setdefault((peer['id'], work['url']), set()).add(text)
    return {key: next(iter(texts)) for key, texts in summaries.items() if len(texts) == 1}


def compile_plan(task, comparison, scope):
    """Re-use the exact offered works, including the distinction between a work and an excerpt."""
    task_id = task['id']
    title = comparison['task']['title']
    summaries = _public_work_summaries(comparison)
    decisions = {d['id']: d for d in comparison['decisions']}
    slots, entries = [], []
    for slot in indicator_slots(task, comparison['config']):
        code = slot['indicator']
        decision = decisions[code]
        offers = {}
        for offer in decision['offers']:
            if source := _public_offer(offer):
                # Repeated publications for a single offer must not inflate coverage.
                offers.setdefault(offer['id'], (offer, source))
        problems = [o for o in decision['owners'] if o['conflict'] or o['state'] == 'gap']
        question = decision['question']
        if question == judgment_criteria.evidence_question(slot['label']):
            question = slot['evidenceAsk']
        if problems:
            question = ('请先核对有分歧的记录。' if any(o['conflict'] for o in problems)
                        else '请对照承担方尚未解决的缺口。') + question
        slot.update(taskId=task_id, taskTitle=title, scope=scope, question=question,
                    urgent=bool(problems), choices=len(offers))
        slots.append(slot)
        # Contact entries remain limited. They can be saved and exported
        # without increasing the number of comparable teams in this slot.
        for person in decision.get('contacts', ()):
            if source := _public_offer(person):
                offers.setdefault(person['id'], ({
                    **person, 'status': '作者署名 · 分工待核', 'limited': True,
                    'hint': f"可通过{person['unit']['name']}核对作者分工和实验条件。",
                }, source))
        for identity, (offer, source) in offers.items():
            key = entry_id(identity, task_id, scope, code)
            item = dict(**slot, key=key, subjectId=identity, name=offer['name'], kind='match',
                        reason=offer['hint'], boundary=offer['status'], limited=offer['limited'],
                        workSummary=(offer.get('excerpt') or '').strip() or summaries.get((identity, offer['workUrl']), ''),
                        workUrl=offer['workUrl'], sources=[source])
            if offer.get('unit'):
                item['question'] = ic_visits.author_question(slot['label'], question)
            else:
                item['question'] = ic_visits.credited_question(offer, question)
            if '署名' in offer['status']:
                item['wanted'] += '，并核对实际执行团队和人员分工'
            item['token'] = digest(key, item['workUrl'], source, item['boundary'], item['limited'],
                                   item['question'], item['wanted'], item['reason'], item['conditions'], item['evidenceAsk'])
            entries.append(item)
    return dict(taskId=task_id, title=title, scope=scope, indicators=slots, entries=entries)
