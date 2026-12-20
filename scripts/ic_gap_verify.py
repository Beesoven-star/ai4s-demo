"""Join exact DOI, title, author and affiliation evidence. No sequence matching."""
import collections
import csv
import html
import json
import re
import sqlite3
import unicodedata

from scripts.ic_gap_fetch import doi, key, read, save
from src import research_subjects as store, ic_judgment as judgment, ic_topic_scope as scope

COUNTRIES = {"CN", "HK", "MO", "TW"}


def norm(s):
    plain = re.sub(r"</?[a-zA-Z][^>]*>", "", html.unescape(s or ""))
    return "".join(c for c in unicodedata.normalize("NFKC", plain).casefold() if c.isalnum())


def names(card):
    return {norm(n) for n in (card["name"], *card.get("aliases", [])) if n}


def valid_orcid(s):
    if not re.fullmatch(r"https://orcid.org/\d{4}-\d{4}-\d{4}-\d{3}[0-9X]", s):
        return False
    digits = s.split("/")[-1].replace("-", "")
    value = 0
    for digit in digits[:-1]:
        value = (value + int(digit)) * 2
    return "0123456789X"[(12-value%11)%11] == digits[-1]


def short(value):
    return (value or "").split("/")[-1]


def byline(d, item, oa, cr):
    if not oa or not cr:
        return [], "缺少联网元数据"
    if doi(oa.get("doi") or "") != d or doi(cr.get("DOI") or "") != d:
        return [], "DOI 冲突"
    if oa.get("is_retracted") is not False or cr.get("update-to"):
        return [], "撤稿状态或修订关系待核"
    title = norm(item["title"])
    if not title or norm(oa.get("display_name")) != title or title not in map(norm, cr.get("title") or []):
        return [], "出版方、OpenAlex 与清单题名未完全一致"
    if not re.fullmatch(r"W\d+", short(oa.get("id"))) or not item["date"][:4].isdigit():
        return [], "作品标识或日期异常"
    cross = collections.defaultdict(list)
    for h in cr.get("author") or []:
        name = ((h.get("given") or "") + " " + (h.get("family") or "")).strip()
        if name:
            cross[norm(name)].append((name,h))
    result = []
    authors = oa.get("authorships") or []
    counts = collections.Counter(norm(b.get("raw_author_name")) for b in authors)
    ids = collections.Counter(short(b["author"].get("id")) for b in authors)
    for b in authors:
        author = b["author"]
        aid = short(author.get("id"))
        label = norm(b.get("raw_author_name"))
        if not label or counts[label] != 1 or len(cross[label]) != 1 or ids[aid] != 1 or not re.fullmatch("A[0-9]+",aid):
            continue
        name,h = cross[label][0]
        oid = h.get("ORCID") or ""
        if oid and (not valid_orcid(oid) or author.get("orcid") != oid):
            continue
        units = []
        for aff in h.get("affiliation") or []:
            org = aff.get("name") or ""
            base = ", ".join([org, *(aff.get("place") or [])])
            full = ", ".join([*(aff.get("department") or []), base])
            literal = re.search(r"\b(China|Hong Kong|Taiwan|Macao|Macau)\b",base,re.I)
            precise = oid and aff.get("department") and any(
                inst.get("country_code") in COUNTRIES and norm(inst.get("display_name")) == norm(org)
                for inst in b.get("institutions", []))
            if not org or not (literal or precise or aff.get("verified_pdf_unit")):
                continue
            if not set(b.get("countries", [])) & COUNTRIES:
                continue
            if not any(norm(raw) in (norm(full),norm(base)) for raw in b.get("raw_affiliation_strings", [])):
                continue
            units.append(full)
        if units:
            result.append(dict(aid=aid, name=name, orcid=oid, units=sorted(set(units)),
                               oa_oid=author.get("orcid") or "", work=short(oa["id"])))
    return result, "" if result else "未取得姓名唯一、双来源署名一致的国内单位"


def load_cards(con):
    return {k:json.loads(p) for k,p in con.execute("SELECT id,payload FROM subjects")}


def review(root, rows, apply, today):
    stamp = today.isoformat()
    catalog = {card["id"]:card for card in store.catalog()}
    domestic = judgment.domestic_subject_ids(catalog)
    units = read(store.ROOT/"resources/ic_gap_units.json")
    with store.connect() as con:
        original = load_cards(con)
        blocked = {x[0] for x in con.execute("SELECT lead_id FROM subject_lead_conflicts")}
        reserved = dict(con.execute("SELECT lead_id,id FROM subjects WHERE lead_id IS NOT NULL"))
        lead_names = dict(con.execute("SELECT id,name FROM subject_leads"))
        leads = {}
        for aid,w,p in con.execute("SELECT lead_id,work_id,payload FROM subject_lead_evidence"):
            info = json.loads(p)
            d = doi(info.get("doi") or "")
            if d in rows:
                leads[d,aid,w] = info.get("affiliations",[])
    records = json.loads(json.dumps(original))
    graph = judgment.cards(link_materials=True)
    known = {k:{token for r in card["results"] for s in r["sources"] for token in scope.source_keys(s["url"])}
             for k,card in graph.items()}
    by_id = collections.defaultdict(list)
    labels = collections.defaultdict(set)
    orcids = collections.defaultdict(set)
    for k,v in catalog.items():
        for n in names(v):
            labels[n].add(k)
        if v.get("externalId"):
            by_id[v["externalId"]].append(k)
        for ref in v.get("sources",{}).values():
            if valid_orcid(ref.get("url","")):
                orcids[ref["url"]].add(k)
    for u in units:
        found = set().union(*(labels[n] for n in names(u)))
        if len(found)>1:
            raise ValueError("Multiple unit aliases: " + u["name"])
        if found:
            k = next(iter(found))
            if k not in domestic or catalog[k]["collaborationScope"] not in ("team","institution","unit"):
                raise ValueError(u["name"])
            u["id"] = k
        elif u["url"]:
            u["id"] = "gap-unit-" + key(u["name"])
    topics = {name:k for k,name in scope.names().items()}
    from scripts.ic_gap_experiments import assess, paper_authors, BASE
    rules=read(BASE/'resources/ic_experiment_reviews.json')
    experiments={}
    audit = {}
    verified = {}
    candidates = collections.defaultdict(set)
    for d,item in rows.items():
        def cached(folder):
            path = root/folder/(key(d)+".json")
            return read(path) if path.exists() else {}
        oa, cr = cached("oa"), cached("cr")
        doc,index,dc=cached("papers"),cached("text"),cached("datacite")
        cr=paper_authors(d,item,oa,cr,dc,doc,index)
        experiments[d]=assess(d,item,oa,cr,doc,index,cached("publisher"),rules.get(d))
        hits,reason = byline(d,item,oa,cr)
        choices = [t["id"] for t in scope.classify(item["title"])]
        t = topics.get(item["topic"])
        if t not in choices:
            reason = "专题匹配待复核"
            hits = []
        audit[d] = dict(reason=reason, topic=item["topic"], title=item["title"], count=item["count"],
                        checked=len(hits), original=item["names"], work=oa.get("id"), added=[], existing=[], skipped=[])
        verified[d] = hits
        for b in hits:
            b["mapping"] = {}
            for u in units:
                for full in b["units"]:
                    if "id" in u and any(re.search(r"(?:^|,)" + re.escape(alias.replace(" ", "")) + r"(?:,|$|\()", html.unescape(full).replace(" and Zhejiang Lab,",",Zhejiang Lab,").replace(" ", ""), re.I) for alias in u["aliases"]):
                        if "Hong Kong" in full and "Shenzhen" in full and u["city"]=="香港":
                            continue
                        b["mapping"][u["id"]] = u
            if len(b["mapping"])==1 and b["orcid"]:
                candidates[b["aid"],b["orcid"],norm(b["name"]),next(iter(b["mapping"]))].add(d)
    save(root/"experiments.json",experiments)
    save(root/"verified.json",verified)
    claimed = {}
    def append(d, k, base, role, oid=""):
        item = rows[d]
        row = audit[d]
        card = records.get(k)
        proof=experiments[d].get("proof")
        upgrade=None
        if card is not None:
            if known.get(k,set()) & set(scope.source_keys(doi=d)) or any(
                    norm(r["title"])==norm(item["title"]) for r in card["results"]):
                same=[r for r in card["results"] if any(doi(card["sources"].get(s,{}).get("url",""))==d for s in r["sources"])]
                if not proof or len(same)!=1 or same[0].get("grade")!="C" or norm(same[0]["title"])!=norm(item["title"]):
                    row["existing"].append(card["name"])
                    return
                upgrade=same[0]
        else:
            card = dict(id=k, topics=[], results=[], sources={}, country="中国", aliases=[], city="")
            card.update(base)
            records[k] = card
        token = key(d)
        refs = {"doi-"+token:dict(title="DOI 出版原文",url="https://doi.org/"+d),
                "cr-"+token:dict(title="Crossref 出版方逐人署名",url="https://api.crossref.org/works/"+d),
                "oa-"+token:dict(title="OpenAlex 作品记录",url=row["work"])}
        if d.startswith("10.48550/arxiv."):
            del refs["cr-"+token]
            refs["dc-"+token]=dict(title="DataCite 作者记录",url="https://api.datacite.org/dois/"+d)
        if proof:
            refs["exp-"+token]=dict(title=proof["location"]+" · "+proof["stage"],url=proof["url"])
        if oid:
            refs["oid-"+token] = dict(title="该篇论文所列 ORCID",url=oid)
        for sid,ref in refs.items():
            if sid in card.setdefault("sources",{}) and card["sources"][sid]!=ref:
                raise ValueError("Source collision")
            card["sources"][sid]=ref
        if not card.get("identitySources") and k not in original:
            card["identitySources"] = [s for s in card["sources"] if not s.startswith("exp-")]
        # Identity URLs may recur on unrelated papers. Deduplicate works by publication only.
        refs = {sid:r for sid,r in refs.items() if not sid.startswith("oid-")}
        topic = topics[item["topic"]]
        work = dict(title=item["title"], date=item["date"], year=int(item["date"][:4]),
                    grade="C", stage="论文署名核对", role=role, sources=list(refs),topics=[topic])
        if item["venue"]:
            work["venue"] = item["venue"]
        if upgrade:
            work=upgrade
            work["sources"]=list(dict.fromkeys([*refs,*work["sources"]]))
        if proof:
            benchmark=dict(title=proof["stage"],conditions={"测试条件":proof["conditions"]},
                           result=proof["result"],boundary=proof["boundary"],source=refs["exp-"+token])
            work.setdefault("benchmarks",[]).append(benchmark)
            summary=proof["conditions"]+"。"+proof["result"]+"（"+proof["location"]+"）。"
            work.update(grade="B",stage=proof["stage"],verifiedByline=True,experiment=proof,
                        reason=summary,boundary=proof["boundary"],role=work.get("role",""))
        if not upgrade:
            card["results"].append(work)
        if topic not in card["topics"]:
            card["topics"].append(topic)
        card["reviewedOn"] = max(card.get("reviewedOn") or "", stamp)
        row["added"].append(dict(id=k,name=card["name"],role=role,grade=work["grade"],upgraded=bool(upgrade),created=k not in original))
    # First establish new identities, then revisit their other papers in the same transaction.
    for only_people in (False, True):
        if only_people:
            history = {k:list(v["results"]) for k,v in records.items()}
            for k in records.keys()-original.keys():
                if records[k]["kind"]=="person":
                    by_id[records[k]["externalId"]].append(k)
        for d,hits in verified.items():
            row = audit[d]
            if only_people:
                row["skipped"] = []
            contributors = collections.defaultdict(list)
            for b in hits:
                for k,u in b["mapping"].items():
                    contributors[k].append(b["name"])
            for k,people in ([] if only_people else contributors.items()):
                u = next(unit for unit in units if unit.get("id")==k)
                base = dict(kind="institution", name=u["name"], aliases=u["aliases"],city=u["city"],
                            unitType="institute" if u["name"].endswith("研究所") else "university",
                            summary="按出版方逐人署名和 OpenAlex 作品记录核实参与单位。仅确认所列论文归属。")
                if u["url"]:
                    base["sources"]={"unit":dict(title="单位公开资料",url=u["url"])}
                append(d,k,base,"、".join(people)+" 的本篇署名包含"+u["name"]+"。仅核实参与，不推定负责全部实验。")
            for b in hits:
                aid,oid,name = b["aid"],b["orcid"],b["name"]
                if aid in blocked or len(by_id[aid])>1:
                    row["skipped"].append(name+" 标识冲突")
                    continue
                if any(x["id"] in by_id[aid] for x in row["added"]):
                    continue
                if by_id[aid]:
                    k = by_id[aid][0]
                    card = records[k]
                    if (k in original and k not in domestic) or card["kind"]!="person" or norm(name) not in names(card):
                        row["skipped"].append(name+" 现档姓名或归属不一致")
                        continue
                    old_oids = [r["url"] for r in card.get("sources",{}).values() if valid_orcid(r.get("url",""))]
                    if (old_oids and b["oa_oid"] not in old_oids) or (oid and orcids[oid]-{k}):
                        row["skipped"].append(name+" ORCID 冲突")
                        continue
                    if not oid:
                        # Without a publisher ORCID require a matching prior institutional signature.
                        affiliations = leads.get((d,aid,b["work"]),[])
                        prior = [r["role"] for r in (original.get(k, {}).get("results", []) if not only_people else history[k]) if r.get("role")]
                        same = any(len(norm(x))>=9 and any(norm(x) in norm(y) for y in b["units"])
                                   and any(norm(x) in norm(y) for y in prior) for x in affiliations)
                        if not same and card.get("publicationInstitutionId") not in b["mapping"]:
                            row["skipped"].append(name+" 缺出版方 ORCID 及历史单位印证")
                            continue
                    base = {}
                else:
                    if not oid or len(b["mapping"])!=1:
                        continue
                    unit = next(iter(b["mapping"]))
                    if len(candidates[aid,oid,norm(name),unit]) < 2:
                        continue
                    k = "reviewed-"+aid
                    reverse = norm("".join(reversed(name.split())))
                    if (k in original or aid in reserved or (aid in lead_names and norm(lead_names[aid])!=norm(name))
                        or (orcids[oid]|labels[norm(name)]|labels[reverse])-{k}):
                        row["skipped"].append(name+" 同名或已有标识待消歧")
                        continue
                    if k in records and (records[k]["publicationInstitutionId"]!=unit or
                                         norm(name)!=norm(records[k]["name"]) or k not in orcids[oid]):
                        continue
                    base = dict(kind="person",name=name,externalId=aid,affiliation=records[unit]["name"],
                                publicationInstitutionId=unit,summary="至少两篇不同 DOI 的逐人署名、单位、ORCID 和作者标识一致。仅确认发表时单位。")
                    if aid in lead_names:
                        claimed[k]=aid
                    labels[norm(name)].add(k)
                    orcids[oid].add(k)
                append(d,k,base,"论文作者 "+name+"，该篇核实的国内署名为"+"、".join(b["units"])+"。不推定现职或测试能力。",oid)
            row["existing"] = sorted(set(row["existing"]))
            if only_people:
                unresolved = set(row["original"]) - set(row["existing"]) - {x["name"] for x in row["added"]}
                for name in sorted(unresolved):
                    row["skipped"].append(name+" 原清单作者未通过逐人核对，未写入该关系")
            if row["added"] or not row["reason"]:
                row["reason"] = ("已补充署名证据" if row["added"] else "已有证据，未重复写入" if row["existing"]
                                 else "个人身份或具体单位未通过入库条件")
    changed = {k:r for k,r in records.items() if r!=original.get(k)}
    for k,r in changed.items():
        if k not in original and (r["country"]!="中国" or store.collaboration_scope(r)=="parent"):
            raise ValueError(k)
        if k in original and k not in domestic:
            raise ValueError(k)
    save(root/("plan.json" if changed else "unchanged.json"),dict(records=changed, audit=audit))
    print("Reviewed",len(audit),"papers with changes",sum(bool(v["added"]) for v in audit.values()),
          "evidence",sum(len(v["added"]) for v in audit.values()),"existing",len(set(changed)&original.keys()),
          "new",collections.Counter(r["kind"] for k,r in changed.items() if k not in original))
    if apply and changed:
        with store.connect() as db:
            backup = root/("before-"+key(json.dumps(changed,sort_keys=True))+".sqlite")
            if not backup.exists():
                with sqlite3.connect(backup) as dest:
                    db.backup(dest)
            with db:
                db.execute("BEGIN IMMEDIATE")
                if load_cards(db)!=original or blocked!={x[0] for x in db.execute("SELECT lead_id FROM subject_lead_conflicts")}:
                    raise RuntimeError("Database changed; rerun with cached metadata")
                for k,card in changed.items():
                    if k in original:
                        db.execute("UPDATE subjects SET payload=? WHERE id=?",(store.encode(card),k))
                    else:
                        db.execute("INSERT INTO subjects(id,lead_id,payload) VALUES(?,?,?)",(k,claimed.get(k),store.encode(card)))
                if db.execute("PRAGMA foreign_key_check").fetchall() or load_cards(db)!=records:
                    raise RuntimeError("Verification failed")
        save(root/("committed-"+backup.stem+".json"),audit)
    label = "result" if apply and changed else "preview" if not apply else "unchanged"
    with (root/(label+".csv")).open("w",encoding="utf-8-sig",newline="") as file:
        writer = csv.writer(file)
        def safe(text):
            return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text
        writer.writerow(["专题","原有AB级单位","标题","出版方","作品","已核国内署名数","结论","本轮新增主体","旧档补证","已有证据","待核原因","可读材料","实验复核","本轮写入等级","测试条件","实验结果","适用边界","原文定位","实验来源"])
        for d,r in audit.items():
            e=experiments[d]
            writer.writerow([r["topic"],r["count"],safe(r["title"]),"https://doi.org/"+d,r["work"],r["checked"],r["reason"],
                             *["、".join(x["name"] for x in r["added"] if x["created"]==flag) for flag in [True,False]],
                             "、".join(r["existing"]),"、".join(r["skipped"]),e["source"],e["status"],
                             ",".join(sorted(set(x["grade"] for x in r["added"]))),
                             *[safe(e.get("proof",{}).get(k,"")) for k in ("conditions","result","boundary","location","url")]])

