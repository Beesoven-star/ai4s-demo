"""Apply the reviewed campus batch and rank the remaining publication leads.

Run with DNEWS_RESEARCH_DOMAIN=ic. Default is a dry run.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import ic_judgment as judgment, ic_topic_scope as scope, research_subjects as store

BATCH = store.ROOT / "resources/ic_campus_review_20261213.json"


def identifier(label):
    return hashlib.sha256(label.encode()).hexdigest()[:20]


def prepare(rows, catalog):
    names = {}
    for key, card in catalog.items():
        for label in [card["name"], *card["aliases"]]:
            names.setdefault(store.normalize_name(label), set()).add(key)
    domestic = judgment.domestic_subject_ids(catalog)
    new, evidence, topics = {}, [], {}
    for row in rows:
        name, url = row["name"], row["url"]
        matches = names.get(store.normalize_name(name), set())
        if len(matches) > 1 or not set(row["topics"]) <= scope.names().keys():
            raise ValueError(name)
        key = next(iter(matches), "campus-" + identifier(name))
        source = "campus-" + identifier(url)
        if key in catalog:
            card = catalog[key]
            if key not in domestic or card["collaborationScope"] in ("parent", "person"):
                raise ValueError(name)
            if any(item["title"] == row["title"] for item in card["results"]):
                continue
            if any(ref["url"] == url for ref in card["sources"].values()):
                raise ValueError("Check overlapping evidence for " + name)
        else:
            if not row["affiliation"]:
                raise ValueError("Existing unit missing: " + name)
            parent = names.get(store.normalize_name(row["affiliation"]), set()) & domestic
            new[key] = dict(id=key, name=name, aliases=[], kind="institution" if name.endswith(("系", "学院")) else "team",
                            unitType="university", city=row["city"], country="中国",
                            affiliation=row["affiliation"], summary=row["title"] + "。" + row["role"],
                            identitySources=[source], sources={}, results=[], topics=[], reviewedOn="2026-12-13")
            if len(parent) == 1:
                new[key]["parentId"] = next(iter(parent))
        result = {k: row[k] for k in ("date", "title", "stage", "topics", "role")}
        if row.get("venue"):
            result.update(venue=row["venue"], venueReviewedOn=row["venueReviewedOn"])
        result.update(grade="B", year=int(row["date"][:4]), sources=[source])
        evidence.append((key, {source: dict(url=url, title=row["source"])}, result, "2026-12-13"))
        topics.setdefault(key, []).extend(row["topics"])
    return new, evidence, topics


def queue(destination):
    catalog = {r["id"]: r for r in store.catalog()}
    domestic = judgment.domestic_subject_ids(catalog)
    cards = judgment.cards(link_materials=True)
    coverage = {topic: sum(
        catalog[k]["collaborationScope"] in ("team", "unit", "institution")
        and any(topic in work["formalTopics"] and work["grade"] in ("A", "B")
                for work in cards[k]["results"]) for k in domestic) for topic in scope.names()}
    authors = {catalog[k]["externalId"]: k for k in domestic
               if catalog[k]["kind"] == "person" and catalog[k].get("externalId")}
    indexed = {k: {token for r in cards[k]["results"] for s in r["sources"]
                   for token in scope.source_keys(s["url"])} for k in authors.values()}
    groups = {}
    with store.connect() as db:
        for lead, work, payload in db.execute(
                "SELECT lead_id,work_id,payload FROM subject_lead_evidence "
                "WHERE lead_id NOT IN (SELECT lead_id FROM subject_lead_conflicts)"):
            if lead not in authors:
                continue
            item = json.loads(payload)
            key = authors[lead]
            doi = item.get("doi")
            if not doi or indexed[key] & set(scope.source_keys(doi=doi)):
                continue
            group = groups.setdefault(doi.lower(), (item, set()))
            group[1].add(catalog[key]["name"])
    output = []
    for item, people in groups.values():
        matches = scope.classify(item["title"])
        if not matches:
            continue
        topic = matches[0]["id"]
        output.append([coverage[topic], scope.names()[topic], item["date"], item["venue"],
                       item["title"], "、".join(sorted(people)), item["doi"]])
    output.sort(key=lambda r: (r[0], -int(r[2][:4]), r[-1]))
    with destination.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["该专题已有AB级单位数", "题名初筛专题", "日期", "出处", "论文", "国内已建档作者线索（署名待核）", "DOI"])
        writer.writerows(output)
    print("Unique leads", len(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--queue", type=Path)
    args = parser.parse_args()
    review = json.loads(BATCH.read_text(encoding="utf-8-sig"))
    additions, evidence, topics = prepare(review, {r["id"]: r for r in store.catalog()})
    print("New units", len(additions), "new evidence", len(evidence))
    if args.apply and evidence:
        store.register_reviewed_subjects(list(additions.values()), evidence, card_topics=topics)
    if args.queue:
        queue(args.queue)

