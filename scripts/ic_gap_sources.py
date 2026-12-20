from scripts.ic_gap_fetch import *
from concurrent.futures import ThreadPoolExecutor
def enrich(root,rows):
    ds=list(rows)
    for n in range(0,len(ds),20):
        group=[d for d in ds[n:n+20] if not (root/"text"/(key(d)+".json")).exists()]
        if not group:continue
        url="https://api.openalex.org/works?"+urlencode(dict(filter="doi:"+"|".join(group),select="id,doi,display_name,authorships,is_retracted,abstract_inverted_index,locations",per_page=50))
        try:
            for w in get(url)["results"]:
                d=doi(w.get("doi") or "")
                if d not in group:continue
                words=sorted((p,s) for s,positions in (w.get("abstract_inverted_index") or {}).items() for p in positions)
                save(root/"text"/(key(d)+".json"),dict(text=" ".join(s for p,s in words),pdfs=[x["pdf_url"] for x in w.get("locations",[]) if x.get("pdf_url")],id=w["id"]))
                save(root/"oa"/(key(d)+".json"),{k:w[k] for k in ("id","doi","display_name","authorships","is_retracted")})
        except Exception as exc:print("abstracts",str(exc)[:120])
        time.sleep(1)

def primary(root,rows):
    for i,d in enumerate(rows):
        ar=d.startswith("10.48550/arxiv.")
        path=root/("datacite" if ar else "cr")/(key(d)+".json")
        if path.exists() and (ar or 'abstract' in read(path)):continue
        try:
            if ar:
                w=get("https://api.datacite.org/dois/"+d)["data"]["attributes"]
            else:
                w=get("https://api.crossref.org/works/"+quote(d,safe="/"))["message"]
                w={k:w.get(k) for k in ("DOI","title","author","published","update-to","subtype","abstract","link","resource")}
            save(path,w)
        except Exception as exc: print(i,str(exc)[:110])
        if i%15==0:print("primary",i)
        time.sleep(.28)

def fetch(root,rows):
    with ThreadPoolExecutor(2) as executor:
        a=executor.submit(enrich,root,rows)
        primary(root,rows)
        a.result()
    print("done")

