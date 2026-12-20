"""Recover primary experiment evidence. Never infer task compliance from paper results."""
import re
import html
import hashlib
from pathlib import Path
from scripts.ic_gap_fetch import read, doi

BASE = Path(__file__).resolve().parents[1]
METRIC = re.compile(r'\d+(?:\.\d+)?\s*(?:[GMT]?F?LOPS/W|TOPS/W|GTEPS|[GMT]B/s|[numμ]s\b|dB/cm|%|×)',re.I)
SETUP = re.compile(r'(?i)\b(?:compared (?:with|to)|using|under|dataset|benchmark|FPGA|GPU|[a-z]*net\d+|MAC|[0-9]+[\s-]*(?:nm|bit|MHz|GHz))\b')
def compact(text):
    return re.sub(r'\s+', '', html.unescape(text).lower().replace('\x02',''))

def snippets(text):
    for sentence in re.split(r'(?<=[.!?])\s+', ' '.join(text.split())):
        if METRIC.search(sentence) and SETUP.search(sentence) and len(sentence)<750:
            yield sentence

def pdf_matches(d,item,doc,index):
    from scripts.ic_gap_verify import norm
    pages = doc.get('pages') or []
    url = doc.get('url','')
    return bool(pages and url.startswith('https://') and url in index.get('pdfs',[]) and
                norm(item['title']) and norm(item['title']) in norm(pages[0][:650]) and
                (not d.startswith('10.48550/arxiv.') or url.split('/')[-1].lower()==d.split('arxiv.')[-1]))

def paper_authors(d,item,oa,cr,dc,doc,index):
    """Reviewed first-page signature markers, matched by name and unit, never by list index."""
    from scripts.ic_gap_verify import norm
    if not pdf_matches(d,item,doc,index):
        return cr
    front=' '.join(doc['pages'][0].split())[:1600]
    if dc and doi(dc.get('doi',''))==d:
        cr=dict(DOI=d,title=[v['title'] for v in dc['titles']],author=dc['creators'])
    if not cr:return {}
    verified=[]
    for h in cr.get('author') or []:
        if dc:
            name=h.get('name','')
            printed=(h.get('givenName','')+' '+h.get('familyName','')).strip()
        else:
            printed=name=((h.get('given') or '')+' '+(h.get('family') or '')).strip()
        matches=[b for b in oa.get('authorships',[]) if norm(b.get('raw_author_name'))==norm(name)]
        if not printed or len(matches)!=1:continue
        units=[]
        for raw in matches[0].get('raw_affiliation_strings',[]):
            if not raw:continue
            direct=compact(printed+' '+raw.replace(',','')) in compact(front.replace(',',''))
            linked=any(printed+marker in front and marker+' '+department in front
                       and norm(raw)==norm('Beihang University'+department)
                       for marker,department in [('†','School of Computer Science and Engineering'),
                                                 ('‡','School of Integrated Circuit Science and Engineering')])
            if not dc and not any(norm(x['name'])==norm(raw) for x in h.get('affiliation',[])):
                continue
            numbered=any(norm(marker+raw) in norm(front) for marker in
                         re.findall(re.escape(printed)+r'(\d+)(?=,\*)',front))
            shared=('1Department of Electrical and Computer Engineering and State Key Laboratory' in front
                    and norm(raw) in norm(front) and printed in front.split('1Department')[0]
                    and not re.search(r'\d',front.split('1Department')[0].split(item['title'])[-1])
                    and not re.search(r'2(?:Department|School|Institute|College)',front))
            if (dc and (direct or numbered or shared)) or linked:
                units.append(dict(name=raw,verified_pdf_unit=linked))
        if units:
            verified.append(dict(given=name,family='',affiliation=units))
    if dc:return {**cr,'author':verified}
    return {**cr,'author':[{**h,'affiliation':next((v['affiliation'] for v in verified if
        norm(v['given'])==norm((h.get('given') or '')+(h.get('family') or ''))),h.get('affiliation',[]))}
        for h in cr.get('author') or []]}

def assess(d,item,oa,cr,doc,index,pub,rule):
    from scripts.ic_gap_verify import norm
    primary=(cr.get('abstract') or '') if doi(cr.get('DOI',''))==d else ''
    pdf=pdf_matches(d,item,doc,index)
    indexed=index.get('text','') if index.get('id')==oa.get('id') else ''
    published=pub.get('text','') if pub.get('doi')==d else ''
    pages=doc['pages'] if pdf else []
    candidates=[dict(page=i,text=s) for i,t in enumerate([published or primary or indexed,*pages])
                for s in snippets(t)]
    info=dict(candidates=candidates,source='全文' if pdf else '出版方摘要' if primary or published else '索引摘要' if indexed else '仅元数据',
              status='实验数值与条件待复核' if candidates else '缺少可配对的结果与条件')
    if (doi(oa.get('doi') or '')!=d or doi(cr.get('DOI') or '')!=d or oa.get('is_retracted') is not False
            or cr.get('update-to') or not norm(item['title']) or norm(item['title'])!=norm(oa.get('display_name'))
            or norm(item['title']) not in map(norm,cr.get('title') or [])):
        info['status']='论文身份或版本待核'
        return info
    if not rule:
        # A single first-party claim can be parsed without a manually reviewed table.
        # Reject projections, ambiguous alternatives, references and unnamed test setups.
        claims=[]
        for page_no,source in enumerate([published or primary,*pages]):
            if page_no and re.search(r'(?im)^\s*(?:[IVX]+\.?\s+)?references\s*$',source):break
            for sentence in snippets(source):
                m=re.fullmatch(
                    r"(?i:(?:Our|The proposed) [\w -]{1,55} (?:measured|achieved|delivered)) "
                    r"(?P<value>\d+(?:\.\d+)?) (?:TOPS/W|GB/s|GTEPS|TFLOPS/W|TB/s|ns|ms) "
                    r"(?:on|using) (?P<setup>[\w -]{1,55} (?:at|with) (?P<setting>\d+(?:\.\d+)?) "
                    r"(?:MHz|GHz|bits?|V|channels|threads))\.",sentence)
                if not m or not float(m['value']) or not float(m['setting']):continue
                if re.search(r'(?i)\b(?:estimated|peak|projected|theoretical|expected|prior|previous|baseline|target)\b',sentence):continue
                claims.append((page_no,sentence[:m.start('setup')].rsplit(' ',2)[0],m['setup']))
        if len(claims)==1:
            p,metric,setup=claims[0]
            info.update(status='B',proof=dict(stage='论文实验结果',conditions=setup,result=metric,
                        location=f'第 {p} 页' if p else '出版方摘要',
                        url=doc['url']+'#page='+str(p) if p else 'https://doi.org/'+d,
                        boundary='仅限论文所述实验，不推定任务达标'))
        return info
    p=rule['page']
    info['status']='原文定位或实验条件未通过复核'
    if p:
        if not 1<=p<=len(pages):return info
        text=pages[p-1]
        url=doc['url']+'#page='+str(p)
    elif rule['publisher']:
        url=rule['publisher']
        registered=((cr.get('resource') or {}).get('primary') or {}).get('URL','')
        if not registered or url.replace('/abstract/','/').rstrip('/')!=registered.rstrip('/'):return info
        text=indexed or published
    else:
        url='https://doi.org/'+d
        text=primary
    # Re-check the reviewed version. A new revision or a changed comparator needs a fresh review.
    if rule.get('reviewedTextSHA256') and hashlib.sha256(compact(text).encode()).hexdigest()!=rule['reviewedTextSHA256']:
        info['status']='原文版本变化，需重核实验口径'
        return info
    if not rule['values'] or not rule['setup'] or not any(re.search(r'\d',v) for v in rule['values']):return info
    if not all(t and compact(t) in compact(text) for t in rule['setup']+rule['values']):return info
    if rule.get('publisher'):info['source']='出版页人工核验＋索引摘要复核'
    proof={k:rule[k] for k in ('stage','conditions','result','boundary','location')}
    if p:proof['location']=f'第 {p} 页 '+proof['location']
    info.update(status='B',proof=dict(**proof,url=url))
    return info

