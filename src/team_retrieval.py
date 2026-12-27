"""Task-specific retrieval over public papers, capabilities and attributed projects.

Only A/B records of eligible teams are recommendation anchors. Other evidence
can aid discovery or supply independently attributed leads. Nothing here changes
a person's affiliation, a task owner, or the status of an experimental result.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
import math
import re
from urllib.parse import urlsplit

from src import ic_judgment as store, ic_topic_scope
from src import judgment_selection, judgment_team_terms as terms, team_local_rank as local, team_haystack


@dataclass
class Document:
    title: str
    url: str
    abstract: str = ''
    teams: list = field(default_factory=list)
    profiles: list = field(default_factory=list)
    project: dict | None = None
    paper: bool = False

    def text(self):
        # Include explanatory evidence once, regardless of the number of authors.
        lines = [self.abstract] if self.abstract else []
        records = self.teams or self.profiles
        if records:
            for fact in records[0]['facts']:
                if fact['text'] not in self.abstract:
                    lines.append(fact['text'])
        return (self.title + '\n' + ' '.join(lines)).strip()[:2800]


def _safe(url):
    if not isinstance(url, str):
        return False
    try:
        value = urlsplit(url)
        return bool(value.hostname and value.scheme in ('http', 'https') and not value.username and not value.password)
    except ValueError:
        return False


def _key(url, title):
    # Do not join different projects or articles that happen to cite one homepage.
    ids = sorted(k for k in ic_topic_scope.source_keys(url) if k.startswith(('doi:', 'arxiv:')))
    return ('id', ids[0]) if ids else ('url', store.source_key(url), terms.normalize(title))


def corpus(records, profiles, catalog, indexed):
    docs = {}
    for key, paper in sorted(indexed.items()):
        title, url = paper.get('title'), paper.get('url')
        if paper.get('kind') != 'paper' or not title or not _safe(url):
            continue
        # An internal note, summary or a citation in the bibliography is never an excerpt.
        text = ic_topic_scope.public_abstract(paper)
        doc = docs.setdefault(_key(url, title), Document(title, url, paper=True))
        if len(text) > len(doc.abstract):
            doc.abstract = text
    for rows, primary in ((records, True), (profiles, False)):
        for row in rows:
            title, url = row['title'], row['url']
            if not title or not _safe(url) or row['grade'] not in ('A', 'B'):
                continue
            doc = docs.setdefault(_key(url, title), Document(title, url))
            (doc.teams if primary else doc.profiles).append(row)
    for identity, card in sorted(catalog.items()):
        for project in (card.get('publicProfile') or {}).get('projects', []):
            source, title = project.get('source'), project.get('title')
            if not _safe(source) or not title or not project.get('proof') or not project.get('role'):
                continue
            # Projects need a named source and evidence. A homepage listing without
            # a stated responsibility is not a PI or institutional assignment.
            fields = {k: project.get(k, '') for k in ('role', 'period', 'sponsor')}
            if project.get('awardKey'):
                fields.update({k: project[k] for k in ('awardKey', 'grantId', 'host', 'principal', 'side')
                               if project.get(k)})
            docs['project', identity, source, title] = Document(
                title, source, project={'id': identity, **fields})
    return list(docs.values())


_CHECKS = (
    (r'一致|等价|相符|正确|精度|错误|失效|定位|equivalen|correctness|mismatch',
     '验证 差异定位 调试', 'verification debugging testbench',
     r'波形|复现|调试|根因|缺陷定位|故障定位|差异定位|信号级|测试台|测试工具|'
     r'debug|root cause|waveform|failure reproduc|signal.level|localization|verilator|断点|回放'),
    (r'吞吐|延迟|时延|计数|事务|次数|周期|能耗|带宽|功耗|latency|throughput|cycles|bandwidth',
     '性能测量 计数 跟踪', 'performance measurement profiling tracing',
     r'计数器|计数工具|事务追踪|性能剖析|性能分析工具|profiling|instrumentation|counters?|transaction trac'),
    (r'规模|变化|扩展|趋势|增加时|反转|scalability|sensitivity',
     '参数扫描 负载 扩展性', 'workload scaling sensitivity analysis',
     r'敏感性分析|参数扫描|扩展性实验|scalability|parameter sweep|sensitivity analysis'),
)


def _questions(request):
    text = terms.task_text(request)
    objects, methods, details = (terms.concepts(text, g) for g in (terms.OBJECTS, terms.METHODS, terms.DETAILS))
    # Keep the question short and the lexical expansion separate. Long mixed
    # keyword lists tend to drown out the differences between short documents.
    title = request['title'].strip()[:90] or request['goal'].strip()[:90]
    # Prefer the task's named process to incidental mentions in a long test plan.
    headline_methods = terms.concepts(title, terms.METHODS)
    core = ' '.join([*objects[:2], *(headline_methods or methods)[:1]])
    technical = ' '.join([core, *details[:4]]).strip()
    if len(technical.split()) < 2:
        technical = title
    checks = [c for c in _CHECKS if re.search(c[0], ' '.join(request['indicators'].values()), re.I)]
    return title, technical, core or title[:45], checks


def query_texts(request):
    title, technical, focus, checks = _questions(request)
    indicators = [title[:46] + ' ' + value[:85] for value in request['indicators'].values()]
    choices = [title, technical, request['goal'].strip()[:95], *indicators,
               *(focus + ' ' + c[2] for c in checks)]
    return list(dict.fromkeys(q for q in choices if q))


_GROUPS = (tuple((*g, 'verilog') if g[0] == 'RTL' else g for g in terms.OBJECTS),
           terms.METHODS, terms.DETAILS)
_ALIASES = tuple(tuple((g, tuple(terms.normalize(x) for x in g)) for g in group) for group in _GROUPS)
_STOP = terms.NOISE | {'测试', '场景', '进行', '验证', '公开', '工作', '需要', '相关', '确认', '以及',
                       'has', 'are', 'this', 'its', 'these', 'that', 'which', 'from', 'will'}


@lru_cache(maxsize=6144)
def _lexical(text):
    normalized = terms.normalize(text)
    tokens = Counter()
    for word in re.findall(r'[a-z][a-z0-9_+]{1,}|[\u4e00-\u9fff]{2,}', normalized):
        if word.isascii():
            if word not in _STOP:
                tokens[word] += 1
        else:
            tokens.update(word[i:i+2] for i in range(len(word) - 1) if word[i:i+2] not in _STOP)
    tagged = []
    for group in _ALIASES:
        # Most glossary entries are absent. Skip their regex scans, but preserve
        # exact boundary checks on hits (notably "IC" or "PIM" inside a word).
        names = frozenset(g[0] for g, aliases in group if any(x in normalized for x in aliases)
                          and terms._pattern(g).search(normalized))
        tagged.append(names)
        tokens.update('@' + name for name in sorted(names))
    return tokens, tuple(tagged)


def _bm25(docs, texts, request):
    """Okapi BM25 with a second copy of titles and explicit bilingual concepts."""
    main = terms.task_text(request)
    query, concepts = _lexical(main)
    title = _lexical(request['title'])[0]
    weights = {w: (2.4 if w.startswith('@') else 1) * (1.5 if w in title else 1) for w in query}
    matches, lengths, coverage, frequency = [], [], [], Counter()
    for doc, text in zip(docs, texts):
        words, fields = _lexical(text)
        heading = _lexical(doc.title)[0]
        counts = {w: words[w] + heading[w] for w in sorted(words.keys() & weights.keys())}
        frequency.update(counts.keys())
        matches.append(counts)
        lengths.append(words.total() + heading.total())
        coverage.append(tuple(sorted(a & b) for a, b in zip(concepts, fields)))
    mean = max(1, sum(lengths) / max(1, len(lengths)))
    idf = {w: math.log1p((len(docs) - n + .5) / (n + .5)) for w, n in frequency.items()}
    k1, b = 1.4, .65
    scores = []
    for n, counts in zip(lengths, matches):
        norm = k1 * (1 - b + b * n / mean)
        scores.append(sum(weights[w] * idf[w] * v * (k1 + 1) / (v + norm) for w, v in counts.items()))
    return scores, coverage


def _rrf(scores, eligible=None):
    # Equal scores have the same vote. All-zero BM25 is not evidence.
    order = sorted(range(len(scores)) if eligible is None else eligible, key=lambda i: -scores[i])
    values = [0.] * len(scores)
    rank = 0
    for place, i in enumerate(order):
        if place and scores[i] != scores[order[place - 1]]:
            rank = place
        values[i] = 24 / (24 + rank)
    return values


def _bucket(doc):
    if doc.teams:
        return 'domestic' if any(r['domestic'] for r in doc.teams) else 'reference'
    if doc.project:
        return 'project'
    return 'profile' if doc.profiles else 'paper'


def _pool(docs, ordered):
    # Reserve separate slots so a large parent university, frequently credited
    # author, or overseas reference cannot crowd out all potential implementers.
    counts = Counter()
    caps = {'domestic': 21, 'reference': 6, 'profile': 12, 'project': 3, 'paper': 4}
    pool = []
    for i in ordered:
        kind = _bucket(docs[i])
        if counts[kind] >= caps[kind] and not any(r['registered'] or r['origin'] for r in docs[i].teams):
            continue
        counts[kind] += 1
        pool.append(i)
    return pool


def _specific_terms(request, texts):
    """Keep a rare *part* of a compound indicator visible even without a full-task match."""
    by_word = {}
    for code, label in request['indicators'].items():
        for term in re.findall(r'(?<![a-zA-Z0-9])[a-zA-Z][a-zA-Z0-9-]{2,}(?![a-zA-Z0-9])', label):
            if term.lower() not in _STOP and (term.isupper() or any(c.isdigit() for c in term)):
                by_word.setdefault(term.casefold(), (code, term))
    hits = defaultdict(list)
    for word, pair in by_word.items():
        match = terms._pattern((word,))
        found = [i for i, text in enumerate(texts) if word in text.casefold() and match.search(text.casefold())]
        if len(found) <= max(3, len(texts) // 100):
            for i in found:
                hits[i].append(pair)
    return hits


@lru_cache(maxsize=4096)
def _operations(text):
    return tuple(pattern for pattern in _CHECKS if re.search(pattern[3], text, re.I))


def _scores(docs, request):
    texts, queries = [d.text() for d in docs], query_texts(request)
    sparse, coverage = _bm25(docs, texts, request)
    dense = local.similarity(queries, texts)
    lexical = _rrf(sparse)
    vectors = [_rrf(row) for row in dense] if dense else []
    title, technical, focus, checks = _questions(request)
    primary = next(iter(terms.concepts(terms.task_text(request), terms.OBJECTS)), '')
    title_objects, title_methods, _ = _lexical(request['title'])[1]
    specific = _specific_terms(request, texts)
    open_title = _lexical(title)[0]
    # Give genuine operations a route into the evidence review, including
    # partial contributions that do not contain the full task description.
    processes = set(terms.concepts(request['title'], terms.METHODS)) - {'verification'}
    routes, fusion, facets = [], [], []
    for i, doc in enumerate(docs):
        bm = lexical[i] if sparse[i] else 0
        semantic = (.60 * max(row[i] for row in vectors[:2]) + .40 * max(row[i] for row in vectors)
                    if vectors else 0)
        hits = sum(bool(c) for c in coverage[i])
        obj, method, _ = coverage[i]
        # A verified award can describe a second task platform even where
        # the title names several (for example, a CPU ISA and an HDL).
        # Require both a specific platform and the actual method in the
        # two titles, independently of any indicator or parent affiliation.
        joint = False
        if doc.project and doc.project.get('awardKey') and title_methods:
            targets, methods, _ = _lexical(doc.title)[1]
            specific_targets = title_objects.intersection(targets) - {'chip', 'processor', 'memory'}
            joint = bool(specific_targets and title_methods.intersection(methods))
        focal = bool(primary in obj or (method and not primary))
        if not primary and not focal:
            common = _lexical(texts[i])[0].keys() & open_title.keys()
            focal = len(common) >= 2 or any(w.isascii() and len(w) >= 4 for w in common)
        observed = _operations(texts[i]) if checks else ()
        operation = next((k for k, c in enumerate(checks) if c in observed), None)
        relevant = focal or bool(processes.intersection(method))
        use = operation is not None and relevant
        facets.append((focal, use, relevant, joint))
        english = bool(re.search(r'[A-Za-z]{4,}', doc.title)) and not re.search(r'[\u4e00-\u9fff]{3}', doc.title)
        route = technical if english else title
        if specific.get(i) and not any(r['origin'] for r in doc.teams):
            route = request['indicators'][specific[i][0][0]][:100]
        elif use and not any(r['origin'] for r in doc.teams):
            route = focus + ' ' + checks[operation][2 if english else 1]
        routes.append(route)
        base = .56 * bm + .44 * semantic if vectors else bm
        fusion.append(base + .06 * hits + .16 * focal + .22 * use + .32 * bool(specific.get(i)))
    ordered = sorted(range(len(docs)), key=lambda i: (-fusion[i], docs[i].title, docs[i].url))
    pool = _pool(docs, ordered)
    pairs = local.rerank_pairs([(routes[i], texts[i][:900]) for i in pool])
    logits = dict(zip(pool, pairs or []))
    reranked = _rrf([logits.get(i, -math.inf) for i in range(len(docs))], pool) if logits else None
    scores = []
    for i in range(len(docs)):
        value = .67 * fusion[i] + .33 * reranked[i] if reranked else fusion[i]
        scores.append({'score': value, 'bm25': sparse[i], 'dense': dense[0][i] if dense else None,
                       'cross': logits.get(i), 'hits': coverage[i], 'fusion': fusion[i],
                       'focal': facets[i][0], 'operation': facets[i][1], 'focus': facets[i][2],
                       'specific': specific.get(i, []), 'projectTitleMatch': facets[i][3]})
    return scores


def _eligible_project(doc, score):
    if not doc.project or doc.project['role'] not in {'项目负责人', '主持', '承担', '牵头', '负责人', 'PI', '课题负责人'}:
        return False
    return bool(score.get('projectTitleMatch') or score['specific'] or score['operation'] or
                (score['focal'] and sum(map(len, score['hits'])) >= 2) or
                (score['focus'] and score['bm25'] and score['cross'] is not None and score['cross'] > 0))


def _background(docs, scores, catalog):
    """Relations require an identical subject ID, public source or paper byline.
    No joining by the organisation in an address or by similar person names.
    """
    projects, papers = defaultdict(list), defaultdict(list)
    for i, (doc, score) in enumerate(zip(docs, scores)):
        if _eligible_project(doc, score):
            projects[doc.project['id']].append(i)
        for row in doc.profiles + doc.teams:
            if score['specific'] or (score['operation'] and score['score'] >= .5) or (
                    score['focal'] and score['score'] >= .65):
                papers[row['id']].append(i)

    def best(indices):
        return max(indices, key=lambda i: (scores[i]['score'], docs[i].title, docs[i].url), default=None)

    def reference(i):
        doc = docs[i]
        return {'title': doc.title, 'url': doc.url, **(doc.project or {})}

    context, boost, leads = {}, {}, []
    for i, (doc, score) in enumerate(zip(docs, scores)):
        if doc.project:
            continue
        for team in doc.teams:
            identity = team['id']
            related = best(j for j in papers[identity] if j != i and
                           terms.normalize(docs[j].title) != terms.normalize(doc.title))
            project = best(projects.get(identity, ()))
            support = []
            if project is not None:
                support.append({**reference(project), 'kind': 'project', 'name': team['name']})
            if related is not None:
                support.append({**reference(related), 'kind': 'record', 'name': team['name']})
            # Only a shared exact publication, never an affiliation-only edge.
            for author in doc.profiles:
                pid = author['id']
                if catalog[pid]['collaborationScope'] != 'person' or not author.get('attributed'):
                    continue
                if 'sameWorkTeams' in author and (identity, team['url']) not in author['sameWorkTeams']:
                    continue
                prior = best(projects.get(pid, ()))
                if prior is not None:
                    support.append({**reference(prior), 'kind': 'authorProject', 'name': author['name']})
            if support:
                unique = {}
                for ref in support:
                    unit = ref.get('awardKey') or (ref['kind'], ref['url'])
                    unique.setdefault(unit, ref)
                context[(identity, team['url'])] = list(unique.values())[:2]
                # Bounded boost per independent source. A large lab cannot earn
                # its way into the shortlist by the raw number of publications.
                if i in papers[identity]:
                    boost[identity, team['url']] = min(.075, .04 * len(unique))
        if doc.teams:
            continue
        for row in doc.profiles:
            identity = row['id']
            if (not row['domestic'] or not row.get('attributed') or i not in papers[identity]
                    or catalog[identity]['collaborationScope'] != 'person'):
                continue
            project = best(projects.get(identity, ()))
            if not score['specific'] and project is None and not (score['operation'] and score['focal']):
                continue
            lead = {'id': identity, 'name': row['name'], 'url': row['url'], 'title': row['title'],
                    'grade': row['grade']}
            if project is not None:
                lead['project'] = reference(project)
            if score['specific']:
                code, word = score['specific'][0]
                lead.update(indicator=code, term=word)
            leads.append((bool(score['specific']), project is not None, score['score'], lead))
    # A documented project may be the only available evidence. Surface its
    # actual role as a lead, never as a measurement or an assigned team.
    domestic = store.domestic_subject_ids(catalog)
    for identity, indices in projects.items():
        if identity not in domestic or any(l[3]['id'] == identity for l in leads):
            continue
        # A grant to a whole university does not identify a lab to contact.
        if catalog[identity].get('collaborationScope') == 'parent':
            continue
        i = best(indices)
        leads.append((False, True, scores[i]['score'], {'id': identity, 'name': catalog[identity]['name'],
                                                       'project': reference(i)}))
    selected, seen, urls = [], set(), set()
    def lead_order(item):
        sid = item[3]['id']
        return (-int(item[0]), -int(item[1]), -item[2], catalog[sid].get('kind') != 'person', sid)

    for _, _, _, lead in sorted(leads, key=lead_order):
        url = lead.get('url') or lead['project']['url']
        source = (lead.get('project', {}).get('awardKey') if not lead.get('url') else None)
        source = source or store.source_key(url)
        if lead['id'] in seen or source in urls:
            continue
        selected.append(lead)
        seen.add(lead['id'])
        urls.add(source)
        if len(selected) == 3:
            break
    return boost, context, selected


def _score_once(docs, request):
    # The same award can be linked to both the PI and the host. Give it a
    # single vote, including in IDF and the bounded local reranker pool.
    unique, positions, pointers = [], {}, []
    for doc in docs:
        key = (doc.project or {}).get('awardKey')
        if not key or key not in positions:
            if key:
                positions[key] = len(unique)
            unique.append(doc)
        pointers.append(positions[key] if key else len(unique) - 1)
    votes = _scores(unique, request)
    return [votes[i] for i in pointers], unique, votes


def retrieve(records, profiles, catalog, indexed, request, topic, *, passages=None):
    docs = corpus(records, profiles, catalog, indexed)
    scores, unique, votes = _score_once(docs, request)
    boost, context, leads = _background(docs, scores, catalog)
    weights = {}
    for doc, score in zip(docs, scores):
        for team in doc.teams:
            key = team['id'], team['url']
            weights[key] = score['score'] + boost.get(key, 0) + .01 * (topic in team['topics'])

    def relevance(row):
        key = row['id'], row['url']
        return (-weights.get(key, 0), -int(row['paperGroup']), *key)

    # Compare the same work bindings, then apply the unchanged registration
    # policy. Neither document ranker can confer ownership or evidence status.
    embedding = any(s['dense'] is not None for s in votes)
    primary = [(r['id'], r['url']) for r in sorted(records, key=relevance)]
    order, channel = team_haystack.supplement(unique, request, primary, embedding=embedding, passages=passages)
    ranks = {key: place for place, key in enumerate(order)}
    ranked = sorted(records, key=lambda r: (not r['registered'], not r['origin'], ranks[r['id'], r['url']]))
    info = {
        'papers': sum(d.paper for d in docs), 'documents': len(unique),
        'people': len({r['id'] for r in profiles if catalog[r['id']]['collaborationScope'] == 'person'}),
        'institutions': len({r['id'] for r in [*profiles, *records]
                             if catalog[r['id']]['collaborationScope'] in ('parent', 'unit', 'institution')}),
        'projects': sum(d.project is not None for d in unique),
        'embedding': embedding, 'haystack': channel,
        'reranked': sum(s['cross'] is not None for s in votes),
        'leads': leads,
    }
    related = [i for i, d in enumerate(docs) if _bucket(d) == 'paper' and scores[i]['focal']
               and scores[i]['score'] >= .65 and sum(bool(v) for v in scores[i]['hits']) >= 2]
    if related:
        doc = docs[max(related, key=lambda i: scores[i]['score'])]
        info['paper'] = {'title': doc.title, 'url': doc.url}
    return ranked, info, context


_ACTION = re.compile(r'\b(?:we|using|implements?|enables?|supports?|captures?|records?|presents?|propos\w+|'
                     r'reproduc\w+|locates?|converts?|compares?|identifies|validat\w+|computes?|collects?|traces?|'
                     r'develop\w*|measur\w+|builds?|built|evaluat\w+|introduc\w+|performs?|demonstrat\w+)\b|'
                     r'搭建|比较|采用|实测|测量|支持|实现|定位|验证了|测试了|使用|实验结果', re.I)
_CREDIT = re.compile(r'署名|共同作者|发表于|作者单位|官网列出')
_BOUNDARY = re.compile(r'不支持|仅限|未能|尚未|不能|无法|仅在|does not|do not|cannot|only when|limited to', re.I)


def needs_shortening(facts):
    return len(facts) > 6 and sum(len(s) for s in facts.values()) > 560


def screen_facts(facts, request, evidence=(), *, limit=6):
    """Only the repeated first-pass input is shortened. Keep exact source IDs,
    operational sentences and explicit limitations. Review/audit use full rows.
    """
    if len(facts) <= limit or (limit == 6 and not needs_shortening(facts)):
        return facts
    query = _lexical(terms.task_text(request))[0]
    checks = _questions(request)[3]

    def importance(key):
        text = facts[key]
        shared = _lexical(text)[0].keys() & query.keys()
        technical = sum(w.startswith('@') for w in shared)
        operation = any(re.search(c[3], text, re.I) for c in checks)
        result = bool(re.search(r'实测|结果表明|测得|报告了|提升了|降低了|下降了|'
                                r'\b(?:achiev\w*|measured|results? (?:show|indicate)|reduced|observed)\b', text, re.I))
        evidence = (4 * bool(_ACTION.search(text)) + 4 * operation + min(4, technical)
                    + 3 * result + 2 * (result and bool(re.search(r'\d', text)))
                    + min(3, len(shared)) - 5 * bool(_CREDIT.search(text)))
        return (-int(bool(_BOUNDARY.search(text))), -evidence, int(key))

    chosen = judgment_selection.passages(sorted(facts, key=importance), evidence, limit,
                                          pinned=[k for k in facts if _BOUNDARY.search(facts[k])])
    return {key: value for key, value in facts.items() if key in chosen}
