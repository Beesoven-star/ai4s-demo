"""Local, evidence-based separation of task work, research transfer and new opportunities."""
from collections import defaultdict
from functools import lru_cache
import re

from src import ic_problem_discovery as search, judgment_team_terms as terms, team_local_rank as local

LANES = ('task', 'research', 'frontier')
PER_LANE = 2
# These are bilingual aliases for evidence, not an enumeration of research questions.
_OBJECTS = (*terms.OBJECTS, ('RTL', 'verilog', 'register-transfer level'),
            ('processor', 'core', 'cores', '核级', 'risc-v', 'riscv'),
            ('chiplet', 'chiplets', 'die-to-die', '多裸片', '芯粒', '小芯片'),
            ('LLM', 'llms', 'language models', '语言模型'), ('embodied', '具身', 'physical ai'),
            ('memory', '存储系统', '高带宽', '带宽域', '显存', 'dram', 'hbm'),
            ('analog', '模拟电路'), ('MoE', '专家混合', 'mixture of experts', '混合专家'),
            ('photonic', 'photonics', '光子', '光互连'), ('interconnect', '互连', 'interconnects'))
_METHODS = (*terms.METHODS, ('verification', '验证', 'formal proof', 'proofs', 'verifier', 'model checking',
            'testbench', 'functional coverage', 'functional correctness', '测试台', '回归'),
            ('formal verification', 'formal proof', 'model checking', 'formal guarantees', 'formally verified',
             'formal evaluation', '形式证明', '形式化证明', '模型检验', '模型检查'),
            ('simulation', 'simulating', 'cycle accurate', 'simulated'),
            ('inference', 'serving', 'decoding', '解码'), ('interconnect', 'interconnects'),
            ('routing', 'router', 'routers', '路由'), ('traffic', '流量', '拥塞', 'congestion'),
            ('memory', '内存', '显存', '存储器', 'memory systems', '带宽域', '内存层次'),
            ('edge', '端侧', 'on-device', 'edge computing', 'edge devices'),
            ('logging', '日志', 'printf', '打印', 'log messages', 'log output'),
            ('tracing', 'trace', 'traces', '追踪', '跟踪'), ('profiling', '性能剖析'),
            ('recovery', 'retransmission', 'replay', '恢复', '重传'),
            ('compression', '压缩', 'compressed'), ('mapping', '映射'),
            ('training', '模型训练', '微调', 'fine tuning'), ('transfer', 'DMA', '传输', 'data movement'))
_GENERIC = {'bandwidth', 'latency', 'throughput', 'energy', 'power', 'performance', 'speed', 'capacity',
            'llm', 'chip', 'memory', 'architecture', 'optimization', 'efficiency', 'design',
            'accelerator', 'acceleration', 'systems', 'system', 'improvement', 'technology', 'gpu',
            'verification', 'simulation', 'yield', 'inference', 'computing', 'large', 'generation',
            'throughput', 'amount', 'use', 'improved', 'based', 'ai', 'silicon', 'computer'}
_SALES = re.compile(r'荣获|荣膺|获奖|年度.*奖|上市公司|投资机构|融资|市占率|年度榜单|入选.*榜|战略签约|行业报告|产业.*报告|份额过半', re.I)
_PLATFORMS = {row[0] for row in terms.PLATFORM_TERMS}
_BROAD = {'verification', 'simulation', 'edge', 'inference', 'training', 'memory', 'interconnect'}
_FLUIDICS = re.compile(r'microfluidic|valve array|biochips?|lab.on.a.chip|微流控|生物芯片', re.I)
_SILICON = re.compile(r'\b(?:CMOS|ASIC|FPGA|ICs?|VLSI|semiconductor|transistor|integrated circuit)\b|'
                      r'集成电路|半导体|晶体管|读出电路|片上电路', re.I)


@lru_cache(maxsize=4096)
def _features(text):
    objects = {s.casefold() for s in terms.concepts(text, _OBJECTS)} - {'chip'}
    methods = {s.casefold() for s in terms.concepts(text, _METHODS)}
    rare = search._specific(search.terms(text)) - _GENERIC
    return objects, methods, rare


def _body(source):
    return (source['title'] + '。' + search.plain(source['evidence_text'])[:325])[:500]


def _in_scope(text):
    # "Chip" also describes fluid channels. Keep sensor interfaces with a concrete IC component.
    return not _FLUIDICS.search(text) or bool(_SILICON.search(text))


def _support(query, seed, paper):
    """A subject plus a distinct operation must be present; a topic tag or metric pair cannot qualify."""
    objects, actions, names = _features(query)
    a, b, u = _features(seed)
    c, d, v = _features(paper)
    focus = objects & (a | c)
    work = actions & (b | d)
    if work == {'edge'}:
        # "At the edge" is a deployment setting. It does not identify a transferable method.
        return None
    # An unknown tool, process or material may occur verbatim across languages.
    uncommon = {w for w in names & (u | v) if len(w) >= 3 and w not in actions and w != 'edge computing'}
    anchors = focus | uncommon
    # A hierarchy is a distinct design choice for a model, not an extra signal for memory alone.
    if 'memory' in work and anchors & {'llm', 'moe', 'kv cache'}:
        anchors = anchors - {'memory'}
    if not anchors or not (anchors & (a | u)):
        return None
    if not ((c | v) & anchors or work & d):
        return None
    if not (work - anchors) and len(uncommon) < 2:
        return None
    if not ((b & work) or (a & c & anchors) or (u & v & uncommon)):
        return None
    # Require the research object to be specific, even for custom tasks.
    if not anchors - {'memory', 'gpu', 'soc', 'accelerator', 'chip', 'processor'} and not (
            {'processor', 'memory'} & anchors and work - {'memory', 'interconnect', 'inference'}):
        return None
    return sorted(anchors), sorted(work - anchors), len((a & c & focus) | (u & v & uncommon))


def _same_work(seed, paper):
    """A story republishing the paper's title or abstract cannot count as a second source."""
    def normal(text):
        return re.sub(r'[\W_]+', '', text.casefold())
    title = normal(paper['title'])
    story = normal(seed['title'] + ' ' + seed['evidence_text'])
    abstract = normal(paper['evidence_text'])
    if len(title) > 32 and title in story or len(abstract) > 90 and abstract[:90] in story:
        return True
    return bool(search.ic_topic_scope.source_keys(seed['url']) & search.ic_topic_scope.source_keys(paper['url']))


def _pairs(candidates, adopted, priorities):
    pairs = []
    for item in candidates:
        seed = item['item']
        key = search.digest(seed['id'])[:16]
        if key in adopted or _SALES.search(seed['title']):
            continue
        best = None
        left = _body(seed)
        if not _in_scope(left):
            continue
        objects, methods, _ = _features(left)
        for index, choice in enumerate(item['matches'][:8]):
            score, paper, anchors = choice
            if _same_work(seed, paper) or search.digest(paper['id'])[:16] in adopted:
                continue
            detail = set(anchors) - _GENERIC
            if not detail:
                continue
            right = _body(paper)
            if not _in_scope(right):
                continue
            other, operations, _ = _features(right)
            aligned = operations & methods & priorities
            if index >= 4 and not aligned:
                continue
            shared = (objects & other) - {'memory', 'llm', 'gpu'}
            quality = (score + 3 * min(4, len(detail)) + 4 * bool(paper.get('date'))
                       + 9 * bool(shared) + 4 * bool(operations & methods)
                       + 16 * bool(aligned))
            if not best or quality > best['rank']:
                best = {**item, 'rank': quality, 'matches': [choice], 'anchors': anchors[:4],
                        'seedText': left, 'paperText': right, 'key': key}
        if best:
            pairs.append(best)
    return sorted(pairs, key=lambda p: (-p['rank'], p['key']))


def _links(pairs, references, *, research=False, health=None):
    """Use bilingual object/action gates for recall, then confirm the *pair* against a full local goal."""
    probes = []
    for ref in references:
        query = ref['_query']
        for k, pair in enumerate(pairs):
            support = _support(query, pair['seedText'], pair['paperText'])
            if not support:
                continue
            objects, actions, shared = support
            probes.append((ref, k, objects, actions, shared))
    if not probes:
        return {}
    docs = sorted({k for _, k, *_ in probes})
    queries = list(dict.fromkeys(ref['_query'] for ref, *_ in probes))
    query_idx = {q: i for i, q in enumerate(queries)}
    doc_idx = {k: i for i, k in enumerate(docs)}
    passages = [pairs[k]['seedText'] + '\n' + pairs[k]['paperText'] for k in docs]
    cos = local.similarity(queries, passages)
    # The local models are optional. Without a semantic check we do not advertise a task link.
    if cos is None:
        if health is not None:
            health['semantic'] = False
        return {}
    shortlist = defaultdict(list)
    for ref, k, objects, actions, shared in probes:
        query = ref['_query']
        similar = cos[query_idx[query]][doc_idx[k]]
        strength = 4 * min(shared, 2) + 3 * len(actions) + len(objects) + similar * 60
        shortlist[query].append((strength, k, ref, objects, actions, similar))
    trials = [x for q in queries for x in sorted(shortlist[q], key=lambda x: (-x[0], x[1]))[:8]]
    logits = local.rerank_pairs([(ref['_query'], passages[doc_idx[k]]) for _, k, ref, *_ in trials])
    links = {}
    if logits is None:
        if health is not None:
            health['semantic'] = False
        return {}
    for (strength, k, ref, objects, actions, similar), score in zip(trials, logits):
        # A transfer can start with a looser match than a claim about an ongoing task.
        if similar < .71 or score < (-4.0 if research else -3.0):
            continue
        match = {name: value for name, value in ref.items() if not name.startswith('_')}
        shared_terms = list(dict.fromkeys(objects + actions))[:6]
        if research:
            match['terms'] = shared_terms
        else:
            match['matches'] = shared_terms
            match['sameTopic'] = bool(pairs[k]['topic'] and pairs[k]['topic'] == ref['topic'])
            # An actual indicator, not just the task title, must have matching work to verify.
            indicators = []
            for i in ref.get('indicators', []):
                focus, work, rare = _features(i['label'])
                if focus & _PLATFORMS and not (focus & _PLATFORMS & set(objects)):
                    continue
                precise = work - _BROAD
                if precise and not (precise & _features(pairs[k]['seedText'])[1]
                                    & _features(pairs[k]['paperText'])[1]):
                    continue
                concrete = (focus & set(objects)) | (work & set(actions)) | (rare & set(objects))
                if concrete and (work & set(actions) or len(concrete) >= 2):
                    specificity = len(concrete) + 2 * len(work & set(actions) - {'verification', 'simulation'})
                    indicators.append((specificity, i))
            if not indicators:
                continue
            selected = max(indicators, key=lambda row: row[0])[1]
            # Test the chosen deliverable on its own. Other indicators in a long task can
            # otherwise mask a genuine link, or lend relevance to an unrelated one.
            scoped = '。'.join([ref['title'], selected['label'], ref.get('_goal', '')]).rstrip('。')
            focus_scores = local.rerank_pairs([(scoped, passages[doc_idx[k]])])
            if focus_scores is None:
                if health is not None:
                    health['semantic'] = False
                continue
            if focus_scores[0] < -1.0:
                continue
            score = (score + focus_scores[0]) / 2
            match['focus'] = selected['label']
            match['focusId'] = selected['id']
            match['indicators'] = [i for _, i in indicators if i['id'] == selected['id']]
            match['scopeVersion'] = search.digest(ref['_query'])
        grade = strength + 3 * min(4, score)
        if k not in links or grade > links[k][0]:
            links[k] = grade, match
    return links


def check_plan(row):
    """The proposed experiment and its deliverables must still address the selected indicator."""
    if row['lane'] != 'task':
        return
    task, = row['profile']['tasks']
    objects, methods, _ = _features(task['focus'])
    experiment = ' '.join([row['question'], row['hypothesis'], row['baseline'], *row['steps']])
    targets, actions, _ = _features(experiment)
    measures = ' '.join(row['criteria'])
    if objects & _PLATFORMS and not objects & _PLATFORMS & targets:
        raise ValueError('验证方案没有覆盖指定平台')
    if methods - _BROAD and not (methods - _BROAD) & actions:
        raise ValueError('验证方案与任务指标不符')
    if 'formal verification' in methods and not re.search(
            r'证明|可证|可满足|形式化|等价|反例|断言|性质|定理|模型检验|模型检查|proof|assertion', measures, re.I):
        raise ValueError('验收指标未核对证明结果')
    if 'verification' in methods and not re.search(
            r'通过|正确|对错|覆盖|验证|错误|报错|检出|反例|缺陷|回归|故障|一致|失败|命中|断言|复现|定位', measures):
        raise ValueError('验收指标未核对验证结果')


def _past(docs):
    references = []
    for name, line, _ in docs:
        # Generic implementation plans and planned directions are not a track record.
        if not re.search(r'以往|既有成果|前期研究|已完成|已结题|历史研究|研究基础|已登记成果', name):
            continue
        title = re.sub(r'^[\d.、\s]+', '', line)
        if len(title) >= 8:
            kind = '已登记成果' if name == '已登记成果' else '以往研究方向'
            references.append({'name': name, 'line': line, 'kind': kind, '_query': title})
    return references


def select(candidates, tasks, docs, health=None):
    """Allocate capacity independently. A missing category never donates extra slots to a dominant task."""
    adopted = {t['lead'][8:] for t in tasks if t['lead'].startswith('insight-')}
    ongoing = [t for t in tasks if t['assigned']]
    priorities = {method for t in ongoing for i in t.get('indicators', [])
                  for method in _features(i['label'])[1] - _BROAD}
    pairs = _pairs(candidates, adopted, priorities)
    active = _links(pairs, ongoing, health=health)
    background = _links(pairs, _past(docs), research=True, health=health)
    ranked = {key: [] for key in LANES}
    for k, pair in enumerate(pairs):
        profile = {'tasks': [], 'documents': []}
        if k in active:
            lane = 'task'
            strength, task = active[k]
            profile['tasks'].append(task)
        elif k in background:
            lane = 'research'
            strength, doc = background[k]
            profile['documents'].append(doc)
        else:
            lane, strength = 'frontier', 0
        ranked[lane].append({**pair, 'lane': lane, 'profile': profile, 'priority': pair['rank'] + strength})
    output, used = [], set()
    for lane in LANES:
        ordered = sorted(ranked[lane], key=lambda row: (-row['priority'], row['key']))[:10]
        if not ordered:
            continue
        # The two sources also need to discuss related work, independently of the local link.
        scores = local.rerank_pairs([(p['seedText'], p['paperText']) for p in ordered])
        if scores is not None:
            ordered = sorted(({**p, 'priority': p['priority'] + 4 * min(3, score)}
                              for p, score in zip(ordered, scores) if score >= -1.0),
                             key=lambda p: (-p['priority'], p['key']))
        elif health is not None:
            health['semantic'] = False
        chosen, topics, owners, origins, checks = [], set(), set(), set(), set()
        for diverse in (2, 1, 0):
            for row in ordered:
                seed, paper = row['item'], row['matches'][0][1]
                if len(chosen) >= PER_LANE:
                    break
                if seed['id'] in used or paper['id'] in used:
                    continue
                owner = row['profile']['tasks'][0]['id'] if lane == 'task' else ''
                check = (owner, row['profile']['tasks'][0]['focusId']) if owner else None
                if check and check in checks:
                    continue
                if diverse and row['priority'] < .72 * ordered[0]['priority']:
                    continue
                if diverse and ((owner and owner in owners) or (row['topic'] and row['topic'] in topics)):
                    continue
                if diverse == 2 and seed['kind'] in origins:
                    continue
                used.update([seed['id'], paper['id']])
                chosen.append(row)
                checks.add(check)
                origins.add(seed['kind'])
                topics.add(row['topic'])
                owners.add(owner)
        output.extend(chosen)
    return output
