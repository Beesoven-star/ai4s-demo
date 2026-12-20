"""Extract local text from whitelisted open access articles for evidence checks."""
from scripts.ic_gap_fetch import *
import pypdfium2 as pdf
from urllib.parse import urlsplit
import sys

HOSTS={"arxiv.org","dl.acm.org","pmc.ncbi.nlm.nih.gov","ieeexplore.ieee.org","onlinelibrary.wiley.com","www.epj-conferences.org","eprints.soton.ac.uk","www.mdpi.com"}
def extract(root):
    for i,d in enumerate(read(root/"manifest.json")):
        source=root/"text"/(key(d)+".json")
        out=root/"papers"/(key(d)+".json")
        if out.exists() or not source.exists():continue
        for url in read(source)["pdfs"]:
            if urlsplit(url).scheme!="https" or urlsplit(url).netloc not in HOSTS:continue
            try:
                with urlopen(url,timeout=16) as res:
                    data=res.read(44000000)
                if not data.startswith(b"%PDF"):continue
                with pdf.PdfDocument(data) as doc:
                    pages=[doc[p].get_textpage().get_text_bounded() for p in range(min(120,len(doc)))]
                save(out,dict(url=url,pages=pages))
                print(i,len(pages))
                break
            except Exception as exc: print(i,str(exc)[:90])
            finally: time.sleep(3.1 if urlsplit(url).netloc=="arxiv.org" else .4)
if __name__=="__main__":extract(Path(sys.argv[1]))
