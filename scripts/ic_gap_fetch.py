"""Collect public metadata for an immutable, gap-ranked DOI queue."""
import argparse
import csv
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


def doi(value):
    return re.sub(r"^https?://(?:dx\.)?doi\.org/", "", value.strip().lower())


def key(d):
    return hashlib.sha256(d.encode()).hexdigest()[:24]


def save(f, data):
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), "utf8")
    tmp.replace(f)


def read(f):
    return json.loads(f.read_text("utf-8-sig"))


def freeze(path, root):
    with path.open(encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))[1:]
    result = {}
    for count, topic, date, venue, title, names, url in rows:
        d = doi(url)
        if not re.fullmatch(r"10\.\d{4,9}/[^\s?#]+", d) or d in result:
            raise ValueError(d)
        result[d] = dict(count=int(count), topic=topic, date=date, venue=venue,
                         title=title, names=names.split("、") if names else [])
    manifest = root / "manifest.json"
    if manifest.exists() and read(manifest) != result:
        raise ValueError("Use a fresh run directory for a changed queue")
    save(manifest, result)
    return result


def get(url):
    for attempt in range(3):
        try:
            req = Request(url, headers={"User-Agent": "AI4SWorkbench/1.0 (bibliographic verification)"})
            with urlopen(req, timeout=15) as response:
                return json.load(response)
        except (OSError, ValueError) as exc:
            status = getattr(exc, "code", None)
            if status in (400, 401, 403, 404) or attempt == 2:
                raise
            delay = exc.headers.get("Retry-After", "10") if status == 429 else ""
            if status == 429 and (not delay.isdigit() or int(delay) > 60):
                raise
            time.sleep(max(1,int(delay)) if delay else 2**attempt)


def collect(rows, root):
    errors = {}
    pending = [d for d in rows if not (root / "oa" / (key(d)+".json")).exists()]
    for p in range(0, len(pending), 30):
        group = pending[p:p+30]
        params = dict(filter="doi:"+"|".join(group), select="id,doi,display_name,authorships,publication_year,is_retracted", per_page=100)
        try:
            batch = get("https://api.openalex.org/works?" + urlencode(params))
            for w in batch["results"]:
                d = doi(w.get("doi") or "")
                if d in group:
                    save(root / "oa" / (key(d)+".json"), w)
        except Exception as exc:
            print("OpenAlex", str(exc)[:90])
        for d in group:
            if not (root / "oa" / (key(d)+".json")).exists():
                errors[d] = "OpenAlex did not return an exact DOI match"
        time.sleep(.3)
    print("OpenAlex", len(list((root/"oa").glob("*.json"))))
    for n, d in enumerate(rows, 1):
        f = root / "cr" / (key(d)+".json")
        if f.exists():
            continue
        try:
            w = get("https://api.crossref.org/works/" + quote(d, safe="/"))["message"]
            if doi(w["DOI"]) != d:
                raise ValueError("Different DOI")
            save(f, {k:w.get(k) for k in ("DOI","title","author","published","update-to","subtype")})
        except Exception as exc:
            errors[d] = str(exc)[:120]
            save(root/"errors.json", errors)
        if n % 25 == 0:
            print(n, "errors", len(errors))
        time.sleep(.25)
    save(root/"errors.json", errors)
    print("Crossref", len(list((root/"cr").glob("*.json"))), "errors", len(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("csv", type=Path)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    items = freeze(args.csv, args.root)
    print("Frozen",len(items))
    collect(items, args.root)

