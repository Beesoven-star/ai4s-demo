"""Offline checks for the one-shot directory campaign and technical scope gate."""
import json
from urllib.parse import parse_qs,urlsplit

import pytest

from scripts import audit_subject_imports as audit
from scripts import commit_subject_corpus as commit
from scripts import enrich_subject_corpus as collect
from src import judgment_publications as bib
from src import subject_campaign as campaign
from src import subject_directory_search as search
from src import subject_relevance as scope
from src import subject_sites as sites


@pytest.mark.parametrize("title,abstract",[
    ("High quality image restoration with neural networks", "We trained on GPUs using a hardware accelerator."),
    ("SOC chip based smart window curtain design", "We use a system on chip."),
    ("Using GPU experiments to train generic recognition models", "We used available GPUs."),
    ("Smart irrigation for agriculture using FPGA devices", "FPGA development board as controller"),
    ("Chromatin immunoprecipitation by ChIP-seq", ""),
    ("Memory retrieval and working memory of adults", ""),
    ("Thermal resistance during lithium battery charging", "A power module"),
    ("A switched-capacitor DC-DC converter for 48 V mild hybrid vehicles", "We demonstrate a board-level converter."),
    ("大数据集成应用与宏观产业政策", "集成电路"),
    ("集成电路产业链韧性研究", ""),
    ("Editorial: CMOS Design Advances", "CMOS"),
    ("基于芯片的教学改革", "芯片设计"),
])
def test_unrelated_outputs_are_not_admitted(title,abstract):
    assert not scope.subject_field(title,abstract)


@pytest.mark.parametrize("title",[
    "Realtime trace comparison for RISC-V processor verification",
    "A 28 nm CMOS temperature readout circuit",
    "Chiplet-to-chiplet optical interconnects",
    "Energy-efficient high-bandwidth memory controller",
    "Device engineering for ferroelectric transistors",
    "Power delivery networks for modern accelerators",
    "Machine Learning-Enabled Performance-Driven Analog IC Layout Automation",
    "面向片上系统的异构计算架构",
])
def test_direct_ic_research_is_eligible_for_review(title):
    assert scope.subject_field(title)


def test_neuromorphic_circuit_needs_a_specific_technology_anchor():
    evidence = scope.topic_evidence('CMOS electronic synaptic circuits with charge injection',
                                    'A CMOS circuit for adjustable synaptic weights.')
    assert evidence and evidence[0] == 'analog'
    assert scope.topic_evidence('Memory in neural networks', 'A generic synaptic model.') is None


def test_filter_at_write_time_and_blind_review():
    ok={'title':'New hardware verification with RTL simulation','abstract':'A new chip verification method. We test new RTL designs.',
        'doi':'10.1234/model','url':'https://doi.org/10.1234/model','credit':'Example Author',
        'people':[{'name':'Example Author'}],'openalex':'https://openalex.org/W444'}
    bad={**ok,'title':'Estimating tourist preferences with machine learning','doi':'10.1234/bad'}
    uid=audit.identifier(ok)
    wrong=audit.identifier(bad)
    verdicts=audit.parse('{"rows":[[2,1,1],[1,1,1]]}',[(uid,ok),(wrong,bad)])
    assert commit.eligible(ok,verdicts[uid],{})
    assert not commit.eligible(bad,verdicts[wrong],{})
    assert not commit.eligible(ok,verdicts[uid],{'dois':{ok['doi']:'manual exclusion'}})
    assert not commit.eligible(ok,{**verdicts[uid],'accepted':False},{})
    assert audit.identifier({**ok,'abstract':'The abstract was revised.'})!=uid
    assert audit.identifier({**ok,'credit':'Someone Else'})==uid
    assert 'Example Author' not in audit.question([(uid,ok)])
    with pytest.raises(ValueError):
        commit.eligible(ok,None,{})
    with pytest.raises(ValueError):
        audit.parse('{"rows":[[1,1,2],[1,2,1]]}',[(uid,ok),(wrong,bad)])
    with pytest.raises(ValueError):
        audit.parse('{"rows":[[1,1,55]]}',[(uid,ok)])
    with pytest.raises(ValueError):
        audit.parse('{"rows":[[true,1,1]]}',[(uid,ok)])
    card={'id':'sample','kind':'person','name':'Example Author','aliases':[],'results':[]}
    b={'publications':[ok,bad],'notices':[],'projects':[{'title':'集成电路教学改革','source':'https://edu.example.edu/'}],
       'sites':[],'model':'mock','stats':{'found':5},'warnings':[],'usage':{'calls':1}}
    out,results,refused=commit.assemble(card,[b,b],[],verdicts,{})
    assert out['publications']==[ok] and not out['projects']
    assert list(results)==[ok['doi']] and refused['offTopic']==4
    b['blocked']=True
    out,results,_=commit.assemble(card,[b],[],verdicts,{})
    assert not out['publications'] and not results


def test_one_name_in_a_list_is_not_an_author_homepage():
    owner={'name':'Jing Zhang','kind':'person','aliases':[]}
    assert sites.profile_title(owner,'Jing Zhang - Sample University','https://sample.edu/people/jz')
    assert not sites.profile_title(owner,'Wang Li--中文主页-- Jing Zhang, Wang Li',
                                    'https://sample.edu/profile/people')
    assert not sites.profile_title(owner,'Jing Zhang','https://sample.edu/lwcg/50/content/777.htm')
    assert not sites.profile_title(owner,'Li Ang; Jing Zhang; A paper on chips','https://sample.edu/')
    assert not sites.profile_title(owner,'Jing Zhanghao','https://sample.edu/')


def test_full_affiliation_never_a_substring():
    assert bib.unit_in_byline('Example University','EE, The Example University, HK',allow_article=True)
    assert not bib.unit_in_byline('Example University','Another Example University',allow_article=True)
    assert not bib.unit_in_byline('Example University (South)','Example University,North',allow_article=True)
    assert bib.unit_in_byline('Example University (South)','EE,Example University,South',allow_article=True)
    assert not bib.unit_in_byline('Example University','The Example University')


def test_pooled_search_rechecks_author_and_institution_on_same_byline(monkeypatch):
    def byline(a,i):
        return {'author':{'id':'https://openalex.org/'+a},'institutions':[{'id':'https://openalex.org/'+i}]}
    card={'kind':'person','topics':['rtl']}
    pool=campaign.Pool(5)
    client=campaign.CampaignReader(pool,{'group':['A1','A2']})
    requested=[]
    def api(url):
        requested.append(url)
        return {'results':[{'id':'right','authorships':[byline('A1','I2')]},
                           {'id':'different authors','authorships':[byline('A1','I3'),byline('A2','I2')]},
                           {'id':'wrong author','authorships':[byline('A2','I2')]}]}
    monkeypatch.setattr(client,'api',api)
    found=client.works_for(card,{'author':'A1','inst':'I2'})
    assert [w['id'] for w in found]==['right']
    assert 'authorships.author.id:A1|A2' in parse_qs(urlsplit(requested[0]).query)['filter'][0]
    assert not client.works_for(card,{'author':'','inst':'I2'})


def test_explicit_roles_are_distinct_and_require_person_match():
    template=('Science and Technology Committee Research on FPGA Architectures '
              'Duration & Funding:2021.04–2025.01,RMB 100,000 '
              'Status & Role:● Completed,Co-Principal Investigator (Prof. Jing Zhang)')
    owner={'name':'Jing Zhang','kind':'person','aliases':[]}
    def records(text):
        return list(sites.structured_grants([{'source':'https://u.example.edu/','text':text}],owner))
    assert records(template)[0]['role']=='共同负责人'
    assert records(template.replace('Co-',''))[0]['role']=='项目负责人'
    assert not records(template.replace('2025.01','2017.04'))
    assert not records(template.replace('Jing Zhang','Another Teacher'))
    assert not records(template.replace('Co-Principal Investigator','Collaborator'))


def test_unnamed_teams_use_public_titles_only():
    c={'kind':'team','name':'内部项目组','privateNotes':'Internal notes','topics':['rtl'],
       'sources':{'preprint':{'url':'https://arxiv.org/abs/2510.12345'}},
       'results':[{'title':'Designing 3D-NAND-CIM for 10 weights/mm²','sources':['preprint']}]}
    assert not search.query_for(c,{})
    assert search.source_query(c)=='"Designing 3D-NAND-CIM for 10 weights/mm2" research group'
    c['results'][0]['sources']=[]
    assert not search.source_query(c)


def test_active_task_precedes_other_matches_and_elsewhere():
    a={'id':'riscv','topic':'rtl','owners':set(),'terms':[set(),set(),set()],'active':True}
    other={**a,'id':'gpu','owners':{'s'},'topic':'gpu','active':False}
    c={'name':'Example','id':'s','topics':['rtl'],'results':[]}
    assert campaign._rank(c,[other,a])[0]==0
    assert campaign._rank({**c,'topics':[]},[a,other])[0]==1
    assert campaign._rank({**c,'topics':[],'id':'another'},[a,other])[0]==2


def test_windows_retry_renames_without_repeating_a_lookup(tmp_path,monkeypatch):
    file=tmp_path/'queue.json'
    replace=type(file).replace
    attempts=[]
    def transient(self,target):
        attempts.append(target)
        if len(attempts)==1:
            raise PermissionError()
        return replace(self,target)
    monkeypatch.setattr(type(file),'replace',transient)
    collect.write(file,{'done':True})
    assert json.loads(file.read_text())=={'done':True} and len(attempts)==2


def test_offline_supplement_is_bound_to_exact_search_and_byline():
    work={'title':'RTL test generation with formal models','abstract':'This paper presents a new RTL testbench.',
          'doi':'10.1234/example','people':[{'name':'Jing Zhang','external':'A10','unit':'Department of Design','unitId':'I13'}]}
    uid=audit.identifier(work)
    search_result={'sites':[],'notices':[],'projects':[],'publications':[work],'stats':{},'blocked':False}
    card={'kind':'person','name':'Jing Zhang','id':'c','externalId':'A10'}
    rec={'id':'c','signature':'one','search':search_result}
    reviewed={'id':'c','signature':'one','hash':commit.digest(search_result),'checked':'2026-12-19',
              'decisions':{uid:'include'}}
    verdicts=audit.parse('{"rows":[[1,1,1]]}',[(uid,work)])
    result=commit.reviewed_offline(rec,reviewed,card,verdicts)
    assert result['publications']==[work] and result['usage']=={'calls':0}
    assert result['reviewedOffline']
    for invalid in [None,{**reviewed,'decisions':{}},{**reviewed,'signature':'stale'}]:
        with pytest.raises(ValueError):
            commit.reviewed_offline(rec,invalid,card,verdicts)
    with pytest.raises(ValueError):
        commit.reviewed_offline(rec,reviewed,{**card,'externalId':'A12'},verdicts)
    work['title']='Another study'
    with pytest.raises(ValueError):
        commit.reviewed_offline(rec,reviewed,card,verdicts)


def test_campus_site_requires_an_exact_name_on_a_real_faculty_page():
    c={'kind':'institution','name':'示例大学微电子学院','aliases':[]}
    p={'title':'示例大学集成电路学部_微电子学院','url':'https://sme.sample.edu.cn/'}
    assert sites._organization(c,p)
    assert not sites._organization(c,{**p,'title':'示例大学集成电路学部_电子学院'})
    for suffix in ['page/4/','seiee_mobile/list/345-1-20.htm','news/list_43_3.html']:
        assert not sites._organization(c,{'title':c['name'],'url':p['url']+suffix})


def test_technical_topic_is_taken_from_the_abstract_not_the_card():
    from src.ic_topic_scope import _screened_assignment
    title='Automatic Synthesis of Models From Communication Traces of SoC Designs'
    body='This paper proposes a method for validation of system-on-chip designs.'
    result=_screened_assignment(title,body)
    assert [r['id'] for r in result]==['rtl']
    assert result[0]['terms'][0] in title
    assert _screened_assignment('GPU testing of image restoration methods','We timed a model on a GPU.')==[]
    assert _screened_assignment('Circuit miniaturization using an RF antenna',
                                'Metal-integrated suspended line design for a filtering antenna array.')==[]


def test_unfunded_imports_only_show_a_verbatim_abstract_excerpt():
    from src.ic_paper_notes import extract_abstract_notes
    abstract='This article proposes a microarchitecture for on-chip network scheduling.'
    sample={'title':'Fast routing','abstract_text':abstract,'content_type':'paper','summary_kind':'source'}
    assert not extract_abstract_notes(sample)
    excerpt=extract_abstract_notes({**sample,'verification_note':scope.PROFILE_NOTE+'已核实'})
    assert excerpt['basis']=='abstract_excerpt' and excerpt['points'][0]['text']==abstract
    assert not extract_abstract_notes({**sample,'verification_note':scope.PROFILE_NOTE,'summary_kind':'human'})
