"""Run gap-directed public paper search and conservative domestic verification."""
import argparse
import csv
import json
import sys
from pathlib import Path
from urllib.parse import urlencode
from datetime import date
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import ic_gap_fetch as net
from scripts import expand_ic_campus
from src import ic_topic_scope as scope, ic_judgment as judgment, research_subjects as store

# Search phrases are public topic terms only. No local people, tasks or notes leave the app.
QUERIES = {
    "auto-0a2ef5a5af7d87f4": "analog circuit sizing language model simulation",
    "auto-cd60c61849faa8f8": "RTL generation multi agent verification",
    "auto-a78e72508ea90a59": "photonic neural network error calibration",
    "hbm": "HBM processing in memory accelerator",
    "pim": "compute in memory accelerator",
    "chiplet": "chiplet interconnect validation",
    "rtl": "Verilog verification",
    "analog": "analog integrated circuit ADC",
    "power-thermal": "chip thermal management",
    "optics": "silicon photonic interconnect",
    "process": "semiconductor lithography",
    "eda-physical": "logic synthesis physical design",
    "ai-accelerators": "FPGA AI accelerator",
    "memory-devices": "SRAM memory chip",
    "hardware-security": "hardware trust integrated circuits",
    "sensing-embedded": "sensor interface chip",
}


def gaps():
    catalog = {row["id"]: row for row in store.catalog()}
    domestic = judgment.domestic_subject_ids(catalog)
    graph = judgment.cards(link_materials=True)
    counts = {}
    for topic in scope.names():
        counts[topic] = sum(
            catalog[k]["collaborationScope"] in ("team", "unit", "institution")
            and any(topic in r["formalTopics"] and r["grade"] in ("A", "B")
                    for r in graph[k]["results"]) for k in domestic)
    return dict(sorted(counts.items(), key=lambda pair: pair[1]))


def crossref_search(topic, limit):
    params = {"query.title": QUERIES[topic], "query.affiliation": "China",
              "filter": "from-pub-date:2023-01-01", "rows": limit,
              "select": "DOI,title,published"}
    items = net.get("https://api.crossref.org/works?" + urlencode(params))["message"]["items"]
    matches = []
    for item in items:
        if not item.get("title") or not item.get("published"):
            continue
        parts = item["published"]["date-parts"][0]
        matches.append(dict(doi=item["DOI"], display_name=item["title"][0],
                            publication_date="-".join(str(p).zfill(2) for p in parts), fallback=True))
    return matches


def discover(root, target, limit):
    counts = gaps()
    net.save(root/"coverage.json", counts)
    results = {}
    failures = {}
    for topic, count in counts.items():
        if count >= target or not QUERIES.get(topic):
            continue
        params = {"filter": "institutions.country_code:cn|hk|mo|tw,from_publication_date:2023-01-01,has_doi:true",
                  "search": QUERIES[topic], "per_page": limit,
                  "select": "id,doi,display_name,publication_date,is_retracted,authorships"}
        url = "https://api.openalex.org/works?" + urlencode(params)
        page = root/"search"/(topic+".json")
        try:
            if not page.exists() or net.read(page)["url"] != url:
                try:
                    net.save(page, dict(url=url, results=net.get(url)["results"]))
                except (OSError, ValueError, KeyError) as exc:
                    failures[topic] = "OpenAlex: " + str(exc)
                    net.save(page, dict(url=url, results=crossref_search(topic, limit), via="Crossref"))
                time.sleep(.35)
            for w in net.read(page)["results"]:
                d = net.doi(w.get("doi") or "")
                title = w.get("display_name") or ""
                if not d or (not w.get("fallback") and w.get("is_retracted") is not False) or d in results:
                    continue
                if topic not in {t["id"] for t in scope.classify(title)}:
                    continue
                results[d] = [count, scope.names()[topic], w["publication_date"], "", title, "", "https://doi.org/"+d]
                if not w.get("fallback"):
                    net.save(root/"oa"/(net.key(d)+".json"), w)
        except (OSError, ValueError, KeyError) as exc:
            failures[topic] = failures.get(topic, "") + " " + str(exc)
    net.save(root/"search-errors.json", failures)
    print("Live search matches", len(results), "query warnings", len(failures))
    return results


def run(args):
    root = args.root
    root.mkdir(parents=True, exist_ok=True)
    if args.offline and not (args.csv or (root/"manifest.json").exists()):
        raise ValueError("Offline runs require existing metadata")
    manifest = root/"manifest.json"
    if manifest.exists() and not args.csv:
        rows = net.read(manifest)
    elif args.csv:
        rows = net.freeze(args.csv, root)
    else:
        local = root/"local.csv"
        expand_ic_campus.queue(local)
        with local.open(encoding="utf-8-sig") as f:
            header, *leads = csv.reader(f)
        unique = {net.doi(r[-1]):r for r in leads}
        if args.limit:
            for d, hit in discover(root, args.target, args.limit).items():
                unique.setdefault(d, hit)
        ranked = root/"ranked.csv"
        with ranked.open("w", encoding="utf-8-sig", newline="") as f:
            out = csv.writer(f)
            out.writerow(header)
            out.writerows(sorted(unique.values(), key=lambda r:int(r[0])))
        rows = net.freeze(ranked, root)
    if not args.offline:
        from scripts import ic_gap_sources, ic_gap_publisher
        ic_gap_sources.fetch(root,rows)
        net.collect(rows, root)
        ic_gap_publisher.ieee(root)
        try:
            from scripts.ic_gap_pdf import extract
        except ModuleNotFoundError as e:
            if e.name != "pypdfium2": raise
            print("Missing pypdfium2, skipping PDF extraction")
        else:
            extract(root)
    from scripts.ic_gap_verify import review
    review(root, rows, args.apply, args.reviewed_on)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path, help="New directory per run, same directory to resume")
    p.add_argument("--csv", type=Path, help="Use a fixed list instead of discovering new papers")
    p.add_argument("--limit", type=int, default=10, help="OpenAlex hits per under-covered topic")
    p.add_argument("--target", type=int, default=10)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--offline", action="store_true")
    p.add_argument("--reviewed-on", default=date.today().isoformat(), type=date.fromisoformat)
    run(p.parse_args())

