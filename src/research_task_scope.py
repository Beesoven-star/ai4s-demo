"""Editable task scopes, evidence-based candidate selection and route drafts."""

import re
from contextlib import closing
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from typing import Annotated

from src import discovery


Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Goal = Literal['survey', 'reproduce']


class Scope(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=100)
    question: str = Field(min_length=1, max_length=500)
    goal: Goal
    deliverable: str = Field(min_length=1, max_length=400)
    constraints: str = Field(default='', max_length=400)
    topics: list[Term] = Field(min_length=1, max_length=20)
    context: list[Term] = Field(default_factory=list, max_length=20)
    exclude: list[Term] = Field(default_factory=list, max_length=20)

    @field_validator('topics', 'context', 'exclude')
    @classmethod
    def unique_terms(cls, terms):
        return list(dict.fromkeys(term.casefold() for term in terms))


PACKAGING = ['chiplet', 'chiplets', 'package', 'packaging', '3d ic', '3d stack', 'stacked dram', 'stacking', 'hbm', 'tsv', '封装', '芯粒', '堆叠', '硅通孔']
THERMAL_TERMS = ['thermal', 'thermo-mechanical', 'cooling', 'hotspot', 'hotspots', 'temperature',
                 '散热', '热仿真', '热管理', '热应力', '热点', '峰值温度']
GOALS = {
    'survey': ('做方法调研', '梳理方法、适用条件与值得继续验证的问题。'),
    'reproduce': ('跑可复现的对比', '完成一组可复查的对比算例，记录输入设置、结果与限制。'),
}
REPRODUCIBILITY = ['benchmark', 'repository', 'open source', 'open-source', 'dataset', 'code available', 'github', '公开算例', '开源', '数据集']
LAYOUT_INPUTS = ['gds', 'pdk', 'process design kit', '版图', '工艺包']
COMPONENT = ['tsv array', 'through-silicon via array', '硅通孔阵列']
SYSTEM_RESULT = ['package-level hotspot', 'system-level hotspot', '封装级热点', '封装级温度']


def hits(text, terms):
    text = text.casefold()
    result = []
    for term in terms:
        left = r'(?<![a-z0-9])' if re.match('[a-z0-9]', term[0]) else ''
        right = r'(?![a-z0-9])' if re.match('[a-z0-9]', term[-1]) else ''
        if re.search(left + re.escape(term) + right, text):
            result.append(term)
    return result


def read_materials(conn):
    return [to_material(row) for row in conn.execute('SELECT payload, collected_date FROM discovery_items')]


def to_material(row):
    item = json.loads(row['payload'])
    kind = item['content_type']
    body = (item.get('abstract_text') or '').strip()
    basis = 'abstract' if kind == 'paper' else 'brief'
    if not body and item.get('summary_kind') in ('source', 'human'):
        body = (item.get('summary') or '').strip()
        basis = 'summary' if kind == 'paper' else 'brief'
    return {
        'id': item['id'], 'title': item['title'], 'url': item.get('url'), 'kind': kind,
        'source': item.get('venue_name') or item.get('journal') or item.get('source', ''),
        'collected_date': row['collected_date'], 'published_date': item.get('published_at'),
        'text': body, 'basis': basis if body else 'title',
        'model_text': body if item.get('summary_kind') != 'human' else '',
        'archived': kind == 'news' and item.get('news_scope') == 'archive',
    }


def target_step(scope, item):
    if item['kind'] == 'news':
        return 'experiment' if scope.goal == 'reproduce' else 'scope'
    return 'baseline' if scope.goal == 'reproduce' else 'compare'


def eligible(scope, item):
    # A headline match distinguishes the research subject from an incidental keyword in the background.
    title = item['title']
    content = f"{title} {item['text']}"
    topic = hits(title, scope.topics)
    if item['archived'] or hits(content, scope.exclude):
        return None
    context = hits(content, scope.context)
    if scope.context and not context:
        return None
    if not topic:
        topic = hits(item['text'], scope.topics)
        if not topic:
            return None
        disposition = 'pending'
    else:
        disposition = 'accepted'
    if hits(' '.join(scope.context), PACKAGING) and not hits(title, scope.context):
        disposition = 'pending'
    if hits(title, COMPONENT) and not hits(content, SYSTEM_RESULT) and hits(content, THERMAL_TERMS):
        disposition = 'pending'

    reproducibility = hits(content, REPRODUCIBILITY)
    needs_layout_inputs = item['kind'] == 'paper' and bool(hits(item['text'], LAYOUT_INPUTS)) and bool(
        hits(scope.constraints, ['没有', '无厂商', '仅公开', '只用公开', 'without', 'public only'])
        and hits(scope.constraints, [*LAYOUT_INPUTS, '厂商', '公开参数', '公开数据'])
    )
    # News leads generally inform scope and experiment design. A title-only paper is a reading item.
    reason = '与任务相关的内容包含' + '、'.join(dict.fromkeys([*topic[:3], *context[:2]])) + '。'
    if disposition == 'pending':
        reason += '研究对象或摘要中的关联需进一步确认。'
    elif item['basis'] == 'title':
        reason += '当前只有题录，先作为待读线索。'
    elif scope.goal == 'reproduce' and reproducibility:
        reason += '提到' + '、'.join(reproducibility[:2]) + '，仍需核对实际可用的输入和条件。'
    if scope.goal == 'reproduce' and needs_layout_inputs:
        reason += '摘要涉及版图或工艺输入，需先核对有没有符合任务约束的公开替代输入。'
    score = (18 if disposition == 'accepted' else 0) + min(len(topic), 4) * 2 + min(len(context), 4)
    score += (6 if reproducibility and item['basis'] != 'title' and scope.goal == 'reproduce' else 0)
    score -= (5 if scope.goal == 'reproduce' and needs_layout_inputs else 0)
    score += (2 if item['basis'] != 'title' else 0)
    return {**item, 'status': disposition, 'step': target_step(scope, item), 'reason': reason, 'score': score,
            'reproducibility_signal': bool(reproducibility)}


def public_item(item):
    return {key: value for key, value in item.items() if key not in ('score', 'text', 'model_text', 'archived')} | {
        'excerpt': item['text'][:360],
    }


def rank(scope, materials):
    matches = [match for item in materials if (match := eligible(scope, item))]
    return sorted(matches, key=lambda item: (item['score'], item['collected_date'], item['id']), reverse=True)


def draft_route(scope):
    if scope.goal == 'reproduce':
        steps = [
            ('baseline', '找到可复现的基线', '核对公开算例、几何或数据、参数、工具及边界条件。', '确认至少一个可运行的公开或简化算例，并记录缺失输入。'),
            ('experiment', '搭建一次可比较的实验', '选定对比方案和指标，统一其余实验条件。', '保存两组可复查的输入与约束，说明改变了哪些变量。'),
            ('results', '整理结果与证据缺口', '整理对比结果，标注对简化假设和输入的依赖。', scope.deliverable),
        ]
    else:
        steps = [
            ('scope', '界定研究范围与实际问题', '查找公开报道及背景文献，记录关注对象与技术约束。', '明确本次调研覆盖的问题以及对应资料。'),
            ('compare', '比较已有方法与适用条件', '对照论文的研究对象、输入、方法与评价依据。', '完成带资料引用的方法对比表。'),
            ('questions', '列出可进一步验证的问题', '梳理材料覆盖到什么程度，标记仍需获取的证据。', scope.deliverable),
        ]
    return [{'id': key, 'title': title, 'action': action, 'done_when': done_when, 'done': False, 'notes': ''}
            for key, title, action, done_when in steps]


def preview(scope, db_path=None):
    with closing(discovery._connect(db_path)) as db:
        matches = rank(scope, read_materials(db))
    return {'scope': scope.model_dump(), 'route': draft_route(scope), 'sample': [public_item(item) for item in matches[:10]],
            'counts': {key: sum(item['status'] == key for item in matches) for key in ('accepted', 'pending')}}



def goal_options():
    return [{'id': goal, 'label': label, 'deliverable': deliverable}
            for goal, (label, deliverable) in GOALS.items()]


def manual_clarification(*, warning=None):
    return {'directions': [], 'goal': None, 'goals': goal_options(), 'model_used': False, 'warning': warning}
