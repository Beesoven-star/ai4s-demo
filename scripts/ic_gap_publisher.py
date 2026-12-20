from scripts.ic_gap_fetch import *
import html
def ieee(root):
    for n,d in enumerate(read(root/'manifest.json')):
        p=root/"cr"/(key(d)+".json")
        out=root/"publisher"/p.name
        if not p.exists() or out.exists():continue
        link=((read(p).get("resource") or {}).get("primary") or {}).get("URL","")
        if not re.fullmatch(r"https://ieeexplore.ieee.org/document/\d+/?",link):continue
        try:
            with urlopen(link,timeout=8) as r:s=r.read(3000000).decode("utf8","ignore")
            md=re.search(r'xplGlobal\.document\.metadata\s*=\s*(\{.*?\});',s,re.S)
            if md:
                meta=json.loads(md[1])
                if doi(meta.get("doi",""))==d and meta.get("abstract"):
                    save(out,dict(url=link,doi=d,text=html.unescape(meta["abstract"])))
            print(n,len(s),out.exists())
        except Exception as exc:print(n,str(exc)[:60])
        time.sleep(.7)

