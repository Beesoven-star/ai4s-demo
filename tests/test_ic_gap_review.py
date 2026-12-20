import copy
from scripts.ic_gap_fetch import freeze
from scripts.ic_gap_verify import byline
from src.ic_judgment import capability_evidence
import pytest


def records():
    oa = dict(id="https://openalex.org/W7",doi="10.1109/demo",display_name="GPU Test",
              is_retracted=False,authorships=[
                  dict(author={"id":"A1"},raw_author_name="Lin Gao",countries=["CN"],
                       raw_affiliation_strings=["Test University, Shanghai, China"]),
                  dict(author={"id":"A2"},raw_author_name="Jones Mark",countries=["US"],
                       raw_affiliation_strings=["Other University, US"])])
    cr = dict(DOI="10.1109/demo",title=["GPU Test"],author=[
        dict(given="Jones",family="Mark",affiliation=[dict(name="Other University, US")]),
        dict(given="Lin",family="Gao",affiliation=[dict(name="Test University",place=["Shanghai, China"],
                                                        department=["School of Computing"])])])
    return oa,cr


def verify(oa,cr):
    return byline("10.1109/demo",dict(title="GPU Test",date="2026"),oa,cr)[0]


def test_not_by_position_and_no_foreign_authors():
    hits=verify(*records())
    assert len(hits)==1 and hits[0]["aid"]=="A1"
    assert hits[0]["units"]==["School of Computing, Test University, Shanghai, China"]


@pytest.mark.parametrize("failure", ["duplicate","retracted","title","doi","orcid","country","affiliation"])
def test_hold_if_conflicting(failure):
    oa,cr=records()
    person=cr["author"][1]
    if failure=="duplicate":
        cr["author"].append(copy.deepcopy(person))
    if failure=="retracted":
        oa["is_retracted"]=True
    if failure=="title":
        cr["title"]=["Unrelated work"]
    if failure=="doi":
        cr["DOI"]="10.1109/other"
    if failure=="orcid":
        person["ORCID"]="https://orcid.org/0000-0002-1825-0097"
    if failure=="country":
        oa["authorships"][0]["countries"]=["FR"]
    if failure=="affiliation":
        person["affiliation"][0]["name"]="Other university"
    assert not verify(oa,cr)


def test_already_frozen(tmp_path):
    f=tmp_path/"queue.csv"
    f.write_text("header\n0,x,2026,a,b,c,10.1109/demo\n",encoding="utf8")
    assert len(freeze(f,tmp_path))==1
    f.write_text("header\n0,x,2026,a,b,c,10.1109/other\n",encoding="utf8")
    with pytest.raises(ValueError):
        freeze(f,tmp_path)


def test_explicit_grade_c_not_promoted():
    subject=dict(id="review-rtl-hbm-ime-cas",sources={"s":{"title":"s","url":"https://example.org"}},
                 results=[dict(title="Test",year=2026,role="Publication",grade="C",sources=["s"])])
    assert capability_evidence(subject,[],{})[0]["grade"]=="C"


from scripts.ic_gap_experiments import assess, snippets


@pytest.mark.parametrize("change,accepted", [("none",True),("index",False),("retracted",False),
                                            ("wrong_title",False),("unit",False),("condition",False)])
def test_experiment_requires_primary_conditions_and_values(change,accepted):
    oa,cr=records()
    sentence="Our test board achieved 12 GB/s using Test FPGA at 300 MHz."
    cr["abstract"]=sentence
    if change=="index":cr.pop("abstract")
    if change=="retracted":oa["is_retracted"]=True
    if change=="wrong_title":cr["title"]=["Different"]
    if change=="unit":cr["abstract"]=sentence.replace("GB/s","Gbps")
    if change=="condition":cr["abstract"]=sentence.replace(" at 300 MHz","")
    r=assess(oa["doi"],dict(title="GPU Test"),oa,cr,{},dict(id=oa["id"],text=sentence),{},None)
    assert ("proof" in r)==accepted
    if accepted:
        assert r["status"]=="B"
        assert "300 MHz" in r["proof"]["conditions"]
        assert "12 GB/s" in r["proof"]["result"]


def test_pdf_requires_bound_page():
    oa,cr=records()
    url="https://arxiv.org/pdf/1234.12345"
    rule=dict(page=2,setup=["Test FPGA"],values=["12 GB/s"],stage="测试",conditions="Test FPGA",
              result="12 GB/s",location="图 1",boundary="板级")
    doc=dict(pages=["GPU Test", "Test FPGA 12 GB/s"],url=url)
    def check():
        return assess(oa["doi"],dict(title="GPU Test"),oa,cr,doc,dict(pdfs=[url]),{},rule)
    assert check()["proof"]["url"].endswith("#page=2")
    doc["pages"][1]="Test FPGA"
    assert "proof" not in check()
    doc["pages"]=["Different paper","Test FPGA 12 GB/s"]
    assert "proof" not in check()


def test_new_paper_extracts_one_result_without_prior_recipe():
    oa,cr=records()
    url="https://arxiv.org/pdf/1234.12345"
    statement="Our board achieved 12 GB/s on Test FPGA at 300 MHz."
    def evaluate(sentence):
        return assess(oa["doi"],dict(title="GPU Test"),oa,cr,
                      dict(pages=["GPU Test",sentence],url=url),dict(pdfs=[url]),{},None)
    proof=evaluate(statement)["proof"]
    assert proof["conditions"]=="Test FPGA at 300 MHz" and proof["url"].endswith("#page=2")
    assert "proof" not in evaluate(statement+" "+statement.replace("12","13"))
    assert "proof" not in evaluate(statement.replace("Our board","Our projected design"))
