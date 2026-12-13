import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import app
import diagram_rendering as diagrams
import publishing
import store


GRAPH = {"title": "Architecture diagram", "alt": "Client sends a request to the API", "nodes": [{"id": "a", "label": "Client"}, {"id": "b", "label": "API"}], "edges": [{"from": "a", "to": "b"}]}
MERMAID = "graph TD\n  A[Client] --> B[API]"


def test_legacy_sources_never_reach_reader_markdown():
    article = (f"# Story\n\n```mermaid\n{MERMAID}\n```\n\n```plantuml\n@startuml\nClient -> API\n@enduml\n```\n\n"
               '```json\n{"type":"excalidraw","elements":[]}\n```\n\n'
               '<pre>\ngraph TD\nA --> B\n</pre>\n\n```python\nprint(42)\n```')
    safe = diagrams.clean_markdown(article)
    assert safe.count(diagrams.UNAVAILABLE) == 4
    assert all(token not in safe for token in ("graph TD", "@startuml", "excalidraw", "A --> B"))
    assert "```python\nprint(42)" in safe


def test_private_assets_editor_gate_and_public_png(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'diagrams.sqlite3'}")
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(app, "redis", None)
    monkeypatch.setenv("STUDIO_DIAGRAM_EDITOR_KEY", "fixture-editor-credential")
    with TestClient(app.app, headers={"X-Studio-Key": app.TOKEN}) as client:
        job_id = store.create_job(app.TENANT, {"topic": "Architecture"})
        raw = f"## Architecture\n\n```mermaid\n{MERMAID}\n```"
        store.transition(app.TENANT, job_id, "ready", result={"article": raw, "diagrams": {"mermaid": MERMAID}, "derivatives": {"Medium": raw}})
        result = client.get(f"/v1/jobs/{job_id}").json()["result"]
        card, = result["diagrams"]
        identifier = card["id"]
        assert "graph TD" not in json.dumps(result) and "diagram_source" not in json.dumps(result)
        assert card["rendered_image_url"] in result["article"] == result["derivatives"]["Medium"]
        assert client.get(f"/v1/diagrams/{identifier}/svg").headers["content-type"] == "image/svg+xml"
        assert client.get(f"/v1/diagrams/{identifier}/png").content.startswith(b"\x89PNG")
        assert not diagrams.lookup(identifier, "another-workspace")
        assert client.get(f"/v1/diagrams/{identifier}/source").status_code == 403
        assert MERMAID in client.get(f"/v1/diagrams/{identifier}/source", headers={"X-Studio-Editor-Key": "fixture-editor-credential"}).text
        assert client.get(f"/public/diagrams/{identifier}.png").status_code == 404
        diagrams.approve_asset(identifier, app.TENANT)
        assert client.get(f"/public/diagrams/{identifier}.png").headers["content-type"] == "image/png"
        broken, rendered = diagrams.compose(app.TENANT, job_id, "# Broken", {"nodes": [], "edges": []})
        assert diagrams.UNAVAILABLE in broken and not rendered
    engine.dispose()


@pytest.mark.parametrize("platform", ["LinkedIn", "Medium", "Dev.to", "Hashnode", "WordPress"])
def test_publish_payloads_receive_images_not_source(monkeypatch, platform):
    for name in publishing.SETTINGS[platform]:
        monkeypatch.setenv(name, "https://wordpress.example" if name == "STUDIO_WORDPRESS_URL" else "fixture")
    monkeypatch.setenv("STUDIO_PUBLIC_DIAGRAM_BASE_URL", "https://studio.example")
    published_assets = []
    monkeypatch.setattr(diagrams, "approve_asset", lambda *args: published_assets.append(args))
    identifier = "00000000-0000-4000-8000-000000000001"
    image = {"id": identifier, "alt": "Architecture workflow", "png": diagrams.render(GRAPH)[1]}
    sent = []

    def handler(request):
        sent.append(request)
        if request.url.path == "/rest/images":
            return httpx.Response(200, json={"value": {"uploadUrl": "https://www.linkedin.com/dms-uploads/test", "image": "urn:li:image:fixture"}})
        if request.method == "PUT":
            assert request.content.startswith(b"\x89PNG")
            return httpx.Response(201)
        if request.url.path in {"/wp-json/wp/v2/media", "/v1/images"}:
            assert b"\x89PNG" in request.content
            return httpx.Response(201, json={"source_url": "https://assets.example/rendered.png", "data": {"url": "https://assets.example/rendered.png"}})
        return httpx.Response(201, headers={"x-restli-id": "post-1"}, json={"url": "remote", "link": "remote",
            "data": {"url": "remote", "publishPost": {"post": {"url": "remote"}}}})

    client_class = httpx.Client
    monkeypatch.setattr(publishing.httpx, "Client", lambda **kwargs: client_class(transport=httpx.MockTransport(handler), **kwargs))
    body = f"An architecture walkthrough.\n\n```mermaid\n{MERMAID}\n```\n\n![Flow](/api/studio/diagrams/{identifier}/svg)"
    assert publishing.deliver(platform, "Architecture", body, assets={identifier: image}, tenant="fixture")
    serialized = sent[-1].content.decode()
    assert "graph TD" not in serialized and "/api/studio/diagrams" not in serialized
    if platform == "LinkedIn":
        assert json.loads(serialized)["content"]["media"]["id"] == "urn:li:image:fixture"
    elif platform in {"Dev.to", "Hashnode"}:
        assert f"https://studio.example/api/public-diagrams/{identifier}.png" in serialized and published_assets
    else:
        assert "https://assets.example/rendered.png" in serialized

@pytest.mark.parametrize("topic,fmt", [("Azure enterprise architecture","drawio"),(".NET services","drawio"),
                                       ("Agentic AI","mermaid"),("RAG pipeline","mermaid"),("React component architecture","mermaid")])
def test_architecture_formats_round_trip(topic, fmt):
    import architecture_formats as formats
    graph = formats.prepare(GRAPH, "auto", topic)
    assert graph["diagram_format"] == fmt
    restored = formats.decode(graph["diagram_source"],fmt)
    assert [node["label"] for node in restored["nodes"]] == ["Client","API"]
    assert restored["edges"] == graph["edges"]
    svg, png = diagrams.render(graph)
    assert b"Client" in svg and png.startswith(b"\x89PNG")


def test_sequence_messages_in_source_and_render():
    import architecture_formats as formats
    graph = formats.prepare({**GRAPH,"kind":"sequence","edges":[{"from":"a","to":"b","label":"Send request"}]},"mermaid","API")
    assert formats.decode(graph["diagram_source"],"mermaid")["kind"] == "sequence"
    assert b"Send request" in diagrams.render(graph)[0]


@pytest.mark.parametrize("raw,fmt", [
    ('<!DOCTYPE graph><mxGraphModel/>',"drawio"),
    ('<mxfile><diagram/><diagram/></mxfile>',"drawio"),
    ('flowchart TD\nA["Client"]\nB["API"]\nA --> Missing',"mermaid"),
    ('flowchart TD\nclick A "url"',"mermaid"),
])
def test_reject_invalid_diagram_studio_source(raw,fmt):
    import architecture_formats as formats
    with pytest.raises(ValueError):
        formats.decode(raw,fmt)


def test_diagram_preview_edit_replace_and_restore(tmp_path,monkeypatch):
    import diagram_studio
    engine = create_engine(f"sqlite:///{tmp_path / 'editing.sqlite3'}")
    monkeypatch.setattr(store,"engine",engine)
    monkeypatch.setattr(app,"redis",None)
    monkeypatch.setattr(app.workflow,"diagram_agent",lambda state: GRAPH)
    monkeypatch.setenv("STUDIO_DIAGRAM_EDITOR_KEY","fixture-editor-credential")
    headers = {"X-Studio-Editor-Key":"fixture-editor-credential"}
    with TestClient(app.app,headers={"X-Studio-Key":app.TOKEN}) as client:
        tenant = app.TENANT
        job = store.create_job(tenant,{"topic":"Azure architecture","length":1500})
        article,assets = diagrams.compose(tenant,job,"## Architecture\n\nClient calls the API.",GRAPH)
        store.transition(tenant,job,"ready",result={"article":article,"diagrams":assets,"review":{},"derivatives":{}})
        path = f"/v1/jobs/{job}"
        def preview(**kwargs):
            response = client.post(path+"/diagram-preview",json={"revision":0,"target":assets[0]["id"],**kwargs})
            assert response.status_code==200,response.text
            return response.json()
        first = preview()
        xml = client.get("/v1/diagrams/"+first["asset"]["id"]+"/source",headers=headers).text
        changed = preview(action="edit",format="drawio",source=xml.replace('value="API"','value="Orders API"').replace('x="80"','x="220"'),base=first["asset"]["id"])
        assert b"Orders API" in client.get(changed["asset"]["rendered_image_url"].replace("/api/studio","/v1")).content
        assert "<mxGraphModel" not in str(changed)
        assert store.get_job(tenant,job)["result"]["article"]==article
        copy, _ = diagram_studio.copilot(tenant,job,store.get_job(tenant,job),"Convert the diagram to Draw.io","article")
        assert assets[0]["id"] not in copy
        saved = client.put(path+"/article",json={"revision":0,"title":"Azure architecture","body":changed["article"]})
        assert saved.status_code==200,saved.text
        assert client.post(path+"/diagram-preview",json={"revision":0}).status_code==409
        import article_library
        article_library.edit(tenant,job,None,None,1,restore=0)
        assert article==store.get_job(tenant,job)["result"]["article"]
    engine.dispose()
