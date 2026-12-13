from types import SimpleNamespace

import pytest
import httpx
from sqlalchemy import create_engine

import architecture_formats
import diagram_rendering as diagrams
import section_diagrams
import store
from article_builder import ArticleComposer, SectionPlannerAgent
from article_state import ArticleStateManager
from agents.document_editor import outline

TOPIC = "Building an Enterprise Multi-Agent RAG System Using Azure AI Services"
EXAMPLES = {
    "RAG workflow": ("Retriever", "Index"),
    "Multi-agent workflow": ("Planner", "Reviewer"),
    "Azure architecture": ("Azure Container Apps", "Azure AI Search"),
}


@pytest.fixture
def database(tmp_path,monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'sections.db'}")
    monkeypatch.setattr(store,"engine",engine)
    store.init_db()
    yield
    engine.dispose()


@pytest.mark.parametrize("preference,formats",[
    ("auto",["mermaid","mermaid","drawio"]), ("mermaid",["mermaid"]*3),
    ("drawio",["drawio"]*3), ("none",[]),
])
def test_section_generation_and_composition(database,preference,formats):
    spec = {"topic":TOPIC,"diagram_format":preference}
    job = store.create_job("workspace",spec)
    state = {"tenant":"workspace","job_id":job,"spec":spec,"manager":ArticleStateManager("workspace",job)}
    headings = list(EXAMPLES)
    structure = {"sections":headings,"title":TOPIC,"executive_summary":"","subtitle":""}
    plans = SectionPlannerAgent.plan(structure,[],1000,spec)
    sections = []
    for i,p in enumerate(plans):
        start,end = EXAMPLES[p["section_name"]]
        sections.append({"position":i,"section_name":p["section_name"],"plan":p,
                         "draft":[{"body":f"{start} sends a request to {end}."} for _ in p["units"]]})

    def agent(state):
        heading = state["article"].splitlines()[0]
        left,right = EXAMPLES[heading]
        return {"title":heading,"alt":f"{left} calls {right}","nodes":[{"id":"a","label":left},{"id":"b","label":right}],
                "edges":[{"from":"a","to":"b"}]}

    composer = ArticleComposer()
    figures,assets,report = section_diagrams.generate(state,sections,SimpleNamespace(composer=composer),None,agent)
    article = composer.assemble(structure,sections,[],figures)
    result = diagrams.public_result("workspace",job,{"article":article,"diagram_report":report,"diagrams":assets})
    assert [p["format"] for p in report]==formats
    assert len(result["diagrams"])==len(formats)
    assert not any(token in result["article"] for token in ["flowchart TD","mxGraphModel",diagrams.UNAVAILABLE])
    bodies = {s.title:s.body for s in outline(article)[1]}
    for p,asset in zip(report,assets,strict=True):
        assert asset["rendered_image_url"] in bodies[p["section"]]
        row = diagrams.lookup(asset["id"],"workspace")
        graph = diagrams._legacy_graph(row["source"])
        assert architecture_formats.decode(graph["diagram_source"],p["format"])["edges"]
        assert row["png"].startswith(b"\x89PNG") and row["svg"].startswith(b"<svg")
    assert not section_diagrams.missing(result,{}, "workspace",job)
    if preference=="auto":
        import diagram_studio
        item={"input":spec,"result":result}
        converted,_=diagram_studio.copilot("workspace",job,item,"Use Mermaid for workflow diagrams.","article")
        assert assets[2]["id"] in converted and all(a["id"] not in converted for a in assets[:2])
        azure,_=diagram_studio.copilot("workspace",job,item,"Convert the Azure diagram to Draw.io.","article")
        assert assets[2]["id"] not in azure and all(a["id"] in azure for a in assets[:2])


@pytest.mark.parametrize("failure", ["invalid", "connection", "timeout"])
def test_render_failure_retry_and_policy(database, failure):
    spec={"diagram_settings":{"retries":2}}
    spec["topic"]="RAG workflow"
    job=store.create_job("workspace",spec)
    state={"spec":spec,"tenant":"workspace","job_id":job,"manager":ArticleStateManager("workspace",job)}
    calls=[]
    def broken(state):
        calls.append(state)
        if failure == "connection":
            raise httpx.ConnectError("Model unavailable")
        if failure == "timeout":
            raise httpx.ReadTimeout("Model timed out")
        return {"nodes":[],"edges":[]}
    composer=ArticleComposer()
    section={"position":0,"section_name":"RAG workflow","plan":{"units":[{"subsection":None}],"required_diagrams":True},
             "draft":[{"body":"A retriever queries an index."}]}
    figures,assets,report=section_diagrams.generate(state,[section],SimpleNamespace(composer=composer),None,broken)
    assert len(calls)==3 and not assets and report[0]["status"]=="failed"
    result={"article":"## RAG workflow\n\n"+figures[0],"diagram_report":report}
    assert section_diagrams.missing(result,{}, "workspace",job)
    assert not section_diagrams.missing(result,{"block_failure":False},"workspace",job)

def test_retry_derives_multi_agent_handoffs_from_section_sentences():
    body = ("The Planner Agent analyzes the request. It assigns the Retrieval Agent a task. "
            "The Retrieval Agent queries Azure AI Search. "
            "The Synthesis Agent receives the passages from the Retrieval Agent.")
    plan = {"diagram_type":"Multi-agent workflow","section":"Multi-agent workflow"}
    graph = section_diagrams.explicit_graph(body,plan)
    labels = {n["id"]:n["label"] for n in graph["nodes"]}
    assert [(labels[e["from"]],labels[e["to"]]) for e in graph["edges"]]==[
        ("Planner Agent","Retrieval Agent"),("Retrieval Agent","Azure AI Search"),("Retrieval Agent","Synthesis Agent")]
    assert section_diagrams.explicit_graph("A Search Client queries Azure AI Search.",plan) is None


def test_administration_policy_snapshot_and_failure_gates(database,monkeypatch):
    import app
    import publishing
    from fastapi.testclient import TestClient
    monkeypatch.setattr(app,"redis",None)
    with TestClient(app.app,headers={"X-Studio-Key":app.TOKEN}) as client:
        config=section_diagrams.DiagramSettings(preferred="drawio",editing=False).model_dump()
        assert client.put("/v1/admin/diagram-settings",json=config).status_code==200
        assert client.get("/v1/admin/providers").json()["diagram_settings"]==config
        job=client.post("/v1/jobs/draft",json={"domain":"AI","topic":TOPIC}).json()["id"]
        item=store.get_job(app.TENANT,job)
        assert item["input"]["diagram_settings"]==config
        assert client.post(f"/v1/jobs/{job}/diagram-preview",json={"revision":0}).status_code==403
        result={**item["result"], "article":"## RAG workflow\n\nDiagram temporarily unavailable",
                "diagram_report":[{"status":"failed","format":"drawio","diagram_type":"RAG workflow","section":"RAG workflow"}]}
        store.transition(app.TENANT,job,"ready",result=result)
        decision=client.put(f"/v1/jobs/{job}/editorial-review",json={"status":"approved","revision":0})
        assert decision.status_code==409 and "diagram" in decision.text
        with store.engine.begin() as conn, pytest.raises(publishing.accounts.ConnectionError,match="diagram"):
            publishing.check_article(conn,app.TENANT,job,delivering=True)
