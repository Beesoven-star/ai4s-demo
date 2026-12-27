"""Public, source-local author, contact and contribution links for the current evidence snapshot.

The graph is computed from active cards and paper editions. Never persist a
paper affiliation as a current membership or copy a person's grades to a unit.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import re
import unicodedata

from src import ic_topic_scope, paper_credit, paper_matching, paper_store
from src.paper_text import title_key

_TEAM = {'team', 'unit', 'institution'}
_STRONG = {'marker', 'metadata'}
_EXECUTION = re.compile(
    r'负责.{0,12}(?:实现|开发|搭建|调试|采集|运行|测试|测量|验证|实验)|工程设计开发|'
    r'\b(?:performed|conducted|ran|implemented|developed|built|carried out|collected)\b.{0,50}'
    r'\b(?:experiments?|measurements?|measurements? setup|prototype|test(?:s|bed|bench)?|data|evaluation)\b', re.I)
_EXCLUDE = re.compile(
    r'仅(?:提供|指导|参与讨论)|尚待|待核|不详|未明确|经费|监督|撰写|写作|文字编辑|'
    r'\b(?:writing|editing|funding|supervis\w*|proofread\w*|suggestions?|discussions?|consult\w*)\b', re.I)
_PROFILE = re.compile(r'主页|个人|课题组|成员|师资|教师|身份|团队|人员|学校|简历|导师|'
                      r'\b(?:staff|people|profile|member|faculty|laboratory|lab)\b', re.I)
_NEGATED_BYLINE = re.compile(r'姓名冲突|未署名|非作者|并非|无法确认|重名待核|作者身份待核|同名待核|'
                              r'\b(?:not (?:a |an )?author|unverified|name conflict)\b', re.I)
_ABBREVIATIONS = {'lab': 'laboratory', 'dept': 'department', 'univ': 'university', 'inst': 'institute'}
_PERFORMED = re.compile(
    r'开展|完成|执行|实施|进行|负责|实测|研制|搭建|实现|采集|开发|调试|'
    r'\b(?:measured|tested|validated|performed|conducted|ran|implemented|developed|built|'
    r'carried out|collected|undertook|executed)\b', re.I)
_DESIGN_ONLY = re.compile(
    r'设计(?:了)?(?:实验|测试)方案|实验设计|设计实验|撰写.*测试脚本|'
    r'(?:测量|测试|实验)(?:结果|数据)?的?(?:整理|分析|审核|复核|方案设计|方法设计)|'
    r'\b(?:planned|designed|proposed)\s+(?:the\s+)?(?:experiments?|tests?|measurements?)\b', re.I)


def _normalize(text):
    return ' '.join(unicodedata.normalize('NFKC', text or '').casefold().split())


def _name(text):
    # Keep the complete name. Never guess an initial, split a surname or transliterate.
    return re.sub(r'[\s.·\-‐]+', '', _normalize(text))


def _aliases(card):
    return {x for x in [card.get('name'), *card.get('aliases', ())] if x}


def _unit_key(text):
    text = re.sub(r'\b(lab|dept|univ|inst)\b\.?', lambda m: _ABBREVIATIONS[m[1]], _normalize(text))
    return title_key(text)


def _eligible(work, sid):
    primary = (work.get('sources') or [{}])[0]
    return bool(work.get('subjectId', sid) == sid and work.get('title')
                and work.get('grade') in ('A','B') and primary.get('grade', work['grade']) in ('A','B')
                and paper_store.source_ok(primary.get('url') or '') and not work.get('withdrawn'))


def _authored(work, sid):
    # The workbench checks task-registered records separately from native card credits.
    from src.judgment_team_fit import _author_link
    return not _NEGATED_BYLINE.search(work.get('role') or '') and _author_link(work, sid)


def _unit_names(catalog):
    names = defaultdict(set)
    for sid, card in catalog.items():
        if card.get('collaborationScope') not in _TEAM or card.get('paperGroup'):
            continue
        for name in _aliases(card):
            token = _unit_key(name)
            # Acronyms without corroboration are too ambiguous for affiliation promotion.
            if len(token) >= (8 if token.isascii() else 4):
                names[token].add(sid)
    return {k:next(iter(v)) for k,v in names.items() if len(v)==1}


def _addresses(author, units):
    """Match full address components and whole aliases. Never combine different affiliations."""
    seen = set()
    if author.get('link') not in _STRONG:
        return seen
    for address in re.split(r'\s+/\s+|[;；]', author.get('affiliation') or ''):
        fields = [s.strip('()（） \t') for s in re.split(r'[,，]', _normalize(address)) if s.strip()]
        for pos in range(len(fields)):
            for length in range(1, min(4, len(fields)-pos)+1):
                hit = units.get(_unit_key(' '.join(fields[pos:pos+length])))
                if hit:
                    seen.add(hit)
    return seen


def _contact(card, work_url, catalog, units):
    """Contact in the directory only. Exclude parent schools and publication-only IDs."""
    if not card.get('reviewedOn'):
        return None
    links = [card.get('sources',{}).get(k,{}) for k in card.get('identitySources',())]
    sites = [s for s in (card.get('publicProfile') or {}).get('sites',[]) if s.get('checkedOn')]
    source = next((s for s in [*links, *sites] if paper_store.source_ok(s.get('url') or '')
                   and not ic_topic_scope.source_keys(s['url']) & ic_topic_scope.source_keys(work_url)
                   and _PROFILE.search((s.get('kind') or '')+' '+(s.get('title') or ''))), None)
    if not source:
        return None
    parent = card.get('parentId')
    unit = units.get(_unit_key(card.get('affiliation')))
    explicit = catalog.get(parent, {})
    if explicit.get('collaborationScope') in _TEAM and not explicit.get('paperGroup'):
        if unit and parent != unit:
            return None
        unit = parent
    if not unit:
        return None
    return dict(id=unit, name=catalog[unit]['name'], url=source['url'], reviewed=card['reviewedOn'])


def _role_source(doc, row):
    via = row.get('via','pdf')
    if via not in ('pdf','html','xml'):
        return None
    quote, role = row.get('quote') or '', row.get('role') or ''
    if (not role or not quote or not paper_credit.affirmative(quote) or not paper_credit.affirmative(role)
            or not row.get('name') or len(quote)>1000):
        return None
    page = row.get('page')
    if via == 'pdf':
        if (type(page) is not int or page<1 or
                doc.get('pages') and str(page) not in doc['pages'] and page not in doc['pages']):
            return None
        if doc.get('locations') and str(page) not in doc['locations']:
            return None
        url = paper_store.page_url(doc,page)
    else:
        url = row.get('url')
    if not paper_store.source_ok(url or ''):
        return None
    execution = bool((paper_matching._EXPERIMENT_ROLE.search(role) or _EXECUTION.search(role))
                     and not _EXCLUDE.search(role) and not paper_matching._NON_EXECUTION.search(role))
    # Designing experiments, providing code or the CRediT label Validation
    # identifies a contribution without naming the person taking the readings.
    action = _DESIGN_ONLY.sub('', role)
    return dict(name=row['name'], role=role, quote=quote, url=url, page=page, via=via,
                execution=bool(execution and _PERFORMED.search(action)
                               and (paper_matching._EXPERIMENT_ROLE.search(action) or _EXECUTION.search(action))))


def _mentioned(role, name):
    """A name must appear as a complete name in a positive, work-specific credit."""
    if not name or not role or _NEGATED_BYLINE.search(role):
        return False
    pattern = r'(?<![A-Za-z])' + re.escape(name) + r'(?![A-Za-z])'
    if re.search('[\u3400-\u9fff]', name):
        pattern = (r'(?:^|[^\w]|作者|成员|以及|和|与)' + re.escape(name)
                   + r'(?=$|[^\w]|负责|承担|参与|署名|完成|等|的|和|与|及|为)')
    return bool(re.search(pattern, role, re.I))


def _single_entry(people, names):
    hits = {k for k in people if k and k in names}
    if len(hits) == 1:
        matches = people[next(iter(hits))]
        if len(matches) == 1:
            return matches[0]
    return None


def _publication(work, doc):
    if doc:
        return 'document', doc['id']
    url = work['sources'][0]['url']
    # Without a resolved edition, require a shared persistent key AND matching title.
    keys = ic_topic_scope.source_keys(url, work.get('doi') or '')
    ids = sorted(k for k in keys if k.startswith(('doi:','arxiv:','work:')))
    return 'source', tuple(ids) or (url.split('#')[0],), paper_store.edition(url), title_key(work['title'])


def _canonical_publications(records):
    """A missing DOI is not a disagreement. Never bridge incompatible identifiers.

    First collect explicit evidence per *exact* URL, title and edition. A
    source without a DOI can share a byline if there is one unambiguous
    identifier. Never use this shortcut to attach a new full text.
    """
    assertions = defaultdict(lambda: defaultdict(set))
    pending = []
    for sid, url, work, doc in records:
        key = _publication(work, doc)
        same = url.split('#')[0], paper_store.edition(url), title_key(work['title'])
        claims = assertions[same]
        for identifier in ic_topic_scope.source_keys(url, work.get('doi') or ''):
            kind = identifier.split(':', 1)[0]
            if kind in ('doi', 'arxiv', 'work'):
                claims[kind].add(identifier)
        if doc:
            claims['document'].add(doc['id'])
        pending.append((key, same, (sid, url, work, doc)))
    for key, same, item in pending:
        claims = assertions[same]
        if any(len(v) > 1 for v in claims.values()):
            continue
        if key[0] == 'source':
            for kind in ('arxiv', 'doi', 'work'):
                if kind in claims:
                    key = 'source', tuple(claims[kind]), *same[1:]
                    break
        yield key, item


def _source_credit(doc):
    people = defaultdict(list)
    for p in doc['credit']['people']:
        people[_name(p['name'])].append(p)
    statements = []
    for r in paper_matching.all_roles(doc):
        if role := _role_source(doc,r):
            key = _name(role['name'])
            # Publisher declarations can include names missing from a PDF byline.
            # Keep the work-level statement, never resolve an ambiguous actor.
            if key and len(people.get(key,())) <= 1 and (key in people or role['via'] in ('xml','html')):
                statements.append(role)
    return people, statements


def _project_reference(library, ref):
    """Validate an explicit catalogue citation against the exact, complete edition."""
    article = library.docs.get(ref.get('document'))
    if (not article or article.get('coverage') != 'full' or not ref.get('marker')
            or article['url'] != ref.get('articleUrl') or not ref.get('doi')
            or not all(paper_store.source_ok(ref.get(k) or '') for k in ('source', 'catalogue'))
            or not paper_store.same_title(article['title'], ref.get('title', ''))):
        return None
    doi = ic_topic_scope.source_keys(doi=ref['doi'])
    if not any(doi.intersection(b['keys']) and paper_store.same_title(b['title'], ref['title'])
               for b in article['bindings']):
        return None
    return article


class WorkAttributions:
    """Small in-memory index with one edge per exact subject/work binding."""
    def __init__(self, catalog, cards, library):
        self.links = {}
        self.work_keys = {}
        self.team_works = defaultdict(set)
        self.passages = {}
        self.references = defaultdict(list)
        self.documents = {}
        self.units = _unit_names(catalog)
        self.identities = defaultdict(set)
        for sid, card in catalog.items():
            if card.get('collaborationScope') == 'person':
                for alias in _aliases(card):
                    self.identities[_name(alias)].add(sid)
        self.disputed = defaultdict(set)
        inventories = defaultdict(list)
        for item in getattr(library, 'collection', {}).values():
            inventories[item.get('subject'), item.get('url')].append(item)
            if (item.get('withdrawn') or item.get('ambiguous') or item.get('stale')
                    or item.get('error')):
                self.disputed[item.get('subject')].update(
                    ic_topic_scope.source_keys(item.get('url') or ''))
        groups = defaultdict(list)
        publications = defaultdict(set)
        records = []
        for sid, record in cards.items():
            if sid not in catalog or catalog[sid].get('collaborationScope') == 'parent':
                continue
            for work in record['results']:
                if work.get('sources') and (work.get('withdrawn') or work.get('verifiedByline') is False
                        or _NEGATED_BYLINE.search(work.get('role') or '')):
                    self.disputed[sid].update(ic_topic_scope.source_keys(work['sources'][0].get('url') or ''))
                if not _eligible(work,sid):
                    continue
                url = work['sources'][0]['url']
                records.append((sid, url, work, library.work(work)))
        for key, item in _canonical_publications(records):
            sid, url, work, doc = item
            if self.disputed.get(sid) and self.disputed[sid].intersection(
                    ic_topic_scope.source_keys(url, work.get('doi') or '')):
                continue
            publications[item[:2]].add(key)
            groups[key].append(item)
        for key, batch in groups.items():
            accepted = [item for item in batch if len(publications[item[:2]]) == 1]
            if accepted:
                self.work_keys.update((item[:2], key) for item in accepted)
                self.team_works[key].update((sid, url) for sid, url, _, _ in accepted
                                            if catalog[sid].get('collaborationScope') in _TEAM)
                self._bind(catalog, accepted)
                for sid, url, work, doc in accepted:
                    pair = sid, url
                    if pair not in self.team_works[key]:
                        continue
                    if doc and doc.get('coverage') == 'full':
                        self.passages[pair] = tuple(dict.fromkeys(
                            f['quote'] for f in doc.get('facts', ()) if
                            f['kind'] in ('setup', 'method', 'measured', 'simulation') and f.get('quote')))
                        continue
                    matches = inventories[pair]
                    if (len(matches) == 1 and matches[0].get('grade') in ('A', 'B')
                            and paper_store.same_title(work['title'], matches[0].get('title', ''))):
                        for ref in matches[0].get('projectPapers', ()):
                            if article := _project_reference(library, ref):
                                self.references[pair].append((ref, article))

    def _bind(self, catalog, batch):
        doc = batch[0][3]
        people, roles = _source_credit(doc) if doc else ({}, [])
        ids = defaultdict(set)
        individual = {}
        for sid, url, work, _ in batch:
            card = catalog[sid]
            if card.get('collaborationScope') != 'person' or not _authored(work,sid):
                continue
            names = {_name(alias) for alias in _aliases(card)}
            author = _single_entry(people, names)
            if people and not author:
                # The publication may be missing a byline or there may be a namesake.
                # Never use a conflicting extraction to transfer a role.
                continue
            if author:
                ids[_name(author['name'])].add(sid)
            item = dict(id=sid, name=card['name'], url=url)
            if author:
                item['author'] = author['name']
            if contact := _contact(card, url, catalog, self.units):
                item['contact'] = contact
            individual[sid] = item
        # A primary byline can identify an existing person without a duplicate
        # work on their personal card. Require a unique full name, a precise
        # publication address and a separately checked profile for that unit.
        # Never persist this as a new personal result or institutional grade.
        for key, authors in people.items():
            registered = self.identities.get(key, ())
            if len(authors) != 1 or len(registered) != 1 or key in ids:
                continue
            author = authors[0]
            if key.isascii() and (len(author['name'].split()) < 2 or
                                  any(len(_name(x)) < 2 for x in author['name'].split())):
                continue
            sid = next(iter(registered))
            if (any(candidate == sid for candidate, *_ in batch)
                    or any(self.disputed.get(sid, set()).intersection(
                        ic_topic_scope.source_keys(url, work.get('doi') or '')) for _, url, work, _ in batch)):
                continue
            addresses = _addresses(author, self.units)
            if not addresses or sid in individual:
                continue
            card = catalog[sid]
            contact = _contact(card, doc['url'], catalog, self.units)
            if not contact or contact['id'] not in addresses:
                continue
            page = author.get('page')
            if not page or (doc.get('locations') and str(page) not in doc['locations']):
                continue
            ids[key].add(sid)
            individual[sid] = dict(id=sid, name=card['name'], author=author['name'], contact=contact,
                                   via='byline', url=paper_store.page_url(doc, page))
        for key, sids in ids.items():
            if len(sids)>1:
                for sid in sids:
                    individual.pop(sid,None)
        profiles = [individual[k] for k in sorted(individual)]
        if doc and (profiles or roles):
            self.documents[doc['id']] = dict(document=doc['id'], people=profiles, roles=roles)
        for sid, url, work, _ in batch:
            card = catalog[sid]
            person = card.get('collaborationScope') == 'person'
            if person and sid not in individual:
                continue
            source = {'people': [individual[sid]] if person else profiles, 'roles': []}
            if doc:
                source['document'] = doc['id']
            for role in roles:
                key = _name(role['name'])
                who = ids.get(key,set())
                if person and who != {sid}:
                    continue
                credit = dict(role)
                if len(who)==1:
                    credit['personId'] = next(iter(who))
                matched = _single_entry(people,{key})
                if matched and matched.get('link') in _STRONG and matched.get('affiliation'):
                    credit['affiliation'] = matched['affiliation']
                    page = matched.get('page')
                    if page and (not doc.get('locations') or str(page) in doc['locations']):
                        credit['affiliationUrl'] = paper_store.page_url(doc, page)
                    if (not person and not card.get('paperGroup') and card.get('collaborationScope') in _TEAM
                            and sid in _addresses(matched,self.units)
                            and (work.get('reviewedOn') or work.get('verifiedByline'))
                            and not _NEGATED_BYLINE.search(work.get('role') or '')
                            and (_mentioned(work.get('role'), matched['name']) or
                                 bool(len(who)==1 and who.intersection(card.get('verifiedMembers',()))))):
                        credit['teamId'] = sid
                source['roles'].append(credit)
            if source['people'] or source['roles']:
                self.links[sid,url] = source

    def for_work(self, sid, url):
        return self.links.get((sid,url))

    def authored_teams(self, sid, url):
        """Block transfer of a co-author's project to another version in a retrieval bucket."""
        if not self.for_work(sid, url):
            return frozenset()
        return frozenset(self.team_works.get(self.work_keys[sid, url], ()))

    def supporting_paper(self, pair, request, indicator):
        """Never copy a secondary paper's credit, value or direct status into a project."""
        refs = self.references.get(pair)
        if not refs:
            return None
        query = paper_matching.Query(request['indicators'][indicator], request.get('conditions', {}).get(indicator, ()))
        found = []
        for ref, article in refs:
            if not paper_matching._context(article, request):
                continue
            pick = query.pick(article)
            if not pick:
                continue
            _, score, fact = pick
            if (fact['page'] not in ref.get('pages', ())
                    or title_key(ref['marker']) not in title_key(fact['quote'])):
                continue
            found.append((score, dict(title=article['title'], document=article['id'], quote=fact['quote'],
                                      url=paper_store.page_url(article, fact['page']),
                                      location=paper_store.location(article, fact['page']),
                                      catalogue=ref['catalogue'], marker=ref['marker'])))
        if found:
            return max(found, key=lambda hit: (hit[0], hit[1]['document']))[1]
        return None

    def stats(self):
        seen, people, contacts, roles, assigned = (set() for _ in range(5))
        for (sid,url), record in self.links.items():
            key = self.work_keys[sid, url]
            seen.add(key)
            for p in record['people']:
                people.add((key,p['id']))
                if unit := p.get('contact'):
                    contacts.add((key,p['id'],unit['id']))
            for r in record['roles']:
                roles.add((key,r['name'],r['role']))
                if r.get('teamId') == sid and r['execution']:
                    assigned.add((key,sid,r['name']))
        return dict(works=len(seen), personWorks=len(people), contacts=len(contacts),
                    people=len({p for _, p in people}), contactUnits=len({u for _, _, u in contacts}),
                    papersWithRoles=len({x[0] for x in roles}),
                    sourceRoles=len(roles), teamExecutors=len(assigned))


def for_work(cards, sid, url):
    index = getattr(cards,'attributions',None)
    return index.for_work(sid,url) if index else None


def attach(cards, item, sid, url):
    """Expose only the exact, selected publication. Never mutate the cached index."""
    proof = for_work(cards, sid, url)
    article = item.get('document') or item.get('paper', {}).get('document')
    if not proof or (article and proof.get('document') != article):
        return
    item['attribution'] = deepcopy(proof)


def contact_candidates(task_id, request, profiles, cards, domestic):
    """Find people worth asking about a particular work, outside the team ranking.

    Reuse the normal indicator alignment only on verified authors with a
    separate contact source. Shared words, a passage and a project title
    alone cannot make an unrelated person a contact for an indicator.
    """
    from src import judgment_alignment
    if not getattr(cards, 'attributions', None):
        return {}
    selected, authors = [], {}
    for row in profiles:
        if not row.get('attributed') or not row['domestic']:
            continue
        pair = row['id'], row['url']
        binding = for_work(cards, *pair)
        if not binding:
            continue
        author = next((p for p in binding['people'] if p['id'] == row['id']
                       and p.get('contact', {}).get('id') in domestic), None)
        if author:
            selected.append(row)
            authors[pair] = author
    found = judgment_alignment.align(task_id, request, selected, cards)
    contacts = defaultdict(list)
    for key, cells in found.items():
        person = authors[key]
        for code, cell in cells.items():
            if cell['basisKind'] not in ('review', 'record', 'annotation'):
                continue
            contacts[code].append({
                'id': person['id'], 'name': person['name'], 'unit': dict(person['contact']),
                'source': dict(cell['evidence']), 'workUrl': key[1],
                'excerpt': cell['quote'], 'limited': True, 'basisKind': cell['basisKind'],
            })
    return dict(contacts)


def connect_decisions(cards, decisions, contacts, owners, request=None):
    """Do not let a contact become another vote for the same team or publication."""
    for decision in decisions:
        seen = set(owners)
        for offer in decision['offers']:
            attach(cards, offer, offer['id'], offer['workUrl'])
            if request and getattr(cards, 'attributions', None):
                related = cards.attributions.supporting_paper(
                    (offer['id'], offer['workUrl']), request, decision['id'])
                if related:
                    offer.setdefault('attribution', {'people': [], 'roles': []})['projectEvidence'] = related
            seen.add(offer['id'])
        seen_people = set()
        for person in contacts.get(decision['id'], ()):
            if (person['id'] in seen or person['unit']['id'] in seen
                    or person['id'] in seen_people):
                continue
            decision.setdefault('contacts', []).append(deepcopy(person))
            seen_people.add(person['id'])


def experimenters(proof):
    """Group explicit experiment credits. Do not infer who measured any one value."""
    return list(dict.fromkeys(r['name'] for r in proof.get('roles', ()) if r['execution']))
