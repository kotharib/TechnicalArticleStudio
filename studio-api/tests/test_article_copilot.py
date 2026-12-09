from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import app
import article_library
import store
import workflow
from agents.article_copilot import ArticleCopilotAgent, targets
from agents.document_editor import outline_view


ARTICLE = (
    "# Delivery\n\n## Overview\n\nRead [the guide](https://example.org/docs) before configuring delivery.\n\n"
    "## Retries\n\nThe client retries 3 times [S1].\n\n"
    "Use the existing keys for all retries.\n\n"
    "    retry_limit = 3\n\n## References\n\n[S1]: https://example.org/docs\n"
)


def select_paragraph(article, prefix):
    return next(key for key, (_, _, text) in targets(article)[1].items() if text.startswith(prefix))


def test_copilot_targets_and_preserves_immutable_markdown():
    article = ARTICLE.replace("\n", "\r\n")
    selected = select_paragraph(article, "The client")
    events = []
    def request(prompt, **options):
        if options["label"] == "Copilot fact and citation check":
            return {"safe": True}
        assert "Use the existing keys" not in prompt
        return {"markdown": "- The client makes 3 retry attempts [S1]."}
    proposal = ArticleCopilotAgent(request).propose(article, "Put this in bullets", selected, [], [], events.append)
    assert proposal["integrity_checked"] is True
    assert proposal["changed_blocks"] == 1
    assert proposal["article"] == article.replace("The client retries 3 times [S1].", "- The client makes 3 retry attempts [S1].")
    assert [event["percentage"] for event in events] == sorted(event["percentage"] for event in events)
    assert proposals_are_section_local(article)


def proposals_are_section_local(article):
    selections, blocks, choices = targets(article)
    section = next(choice["id"] for choice in choices["sections"] if choice["label"] == "Retries")
    return [blocks[key][2] for key in selections[section]] == [
        "The client retries 3 times [S1].", "Use the existing keys for all retries."
    ]


def test_copilot_rejects_fact_and_citation_regressions():
    selected = select_paragraph(ARTICLE, "The client")
    for candidate in ["The client retries 4 times [S1].", "The client retries 3 times.",
                      "The client attempts delivery 3 times, including the first call [S1]."]:
        def request(prompt, **options):
            return {"safe": False} if options["label"] == "Copilot fact and citation check" else {"markdown": candidate}
        proposal = ArticleCopilotAgent(request).propose(ARTICLE, "Simplify", selected, [], [], lambda event: None)
        assert proposal["article"] == ARTICLE and proposal["rejected_blocks"] == 1


def test_copilot_versions_compare_and_restore(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'copilot.sqlite3'}")
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(app, "redis", None)
    monkeypatch.setattr(app, "enqueue", lambda task, local, *args: local(*args))
    def respond(prompt, **options):
        if prompt.startswith("Audit the proposed technical edit"):
            return {"safe": True}
        return {"markdown": "The client makes 3 retry attempts [S1]."}
    monkeypatch.setattr(workflow, "chat", respond)
    with TestClient(app.app, headers={"X-Studio-Key": app.TOKEN}) as client:
        job = client.post("/v1/jobs/draft", json={"topic": "Delivery", "domain": "AI"}).json()["id"]
        path = f"/v1/jobs/{job}"
        assert client.put(path + "/article", json={"title": "Delivery", "revision": 0, "body": ARTICLE}).is_success
        choices = client.get(path + "/copilot-targets").json()
        target = next(choice["id"] for choice in choices["paragraphs"] if "The client" in choice["label"])
        assert client.post(path + "/improve", json={"revision": 0, "instruction": "Simplify", "target": target}).status_code == 409
        assert client.post(path + "/improve", json={"revision": 1, "instruction": "Simplify", "target": target}).status_code == 202
        proposal = client.get(path + "/improve").json()
        assert proposal["status"] == "ready" and proposal["integrity_checked"]
        assert "The client retries 3 times" in client.get(path).json()["result"]["article"]
        assert client.put(path + "/improve", json={"revision": 1, "attempt": proposal["attempt"]}).is_success
        history = client.get(path + "/versions").json()["versions"]
        assert [version["revision"] for version in history] == [2, 1, 0]
        assert history[0]["note"]["instruction"] == "Simplify"
        changes = client.get(path + "/versions/2?compare_to=1").json()["changes"]
        assert len(changes) == 1
        assert changes[0]["before"] == ["The client retries 3 times [S1]."]
        assert client.put(path + "/versions/1", json={"revision": 1}).status_code == 409
        assert client.put(path + "/versions/1", json={"revision": 2}).json()["revision"] == 3
        assert client.get(path + "/versions/3").json()["article"] == client.get(path + "/versions/1").json()["article"]
        assert "makes 3 retry attempts" in client.get(path + "/versions/2").json()["article"]
        assert article_library.list_versions("other-workspace", job, store.get_job(app.TENANT, job), offset=1) == []
    engine.dispose()


def test_structural_moves_update_contents_and_preserve_source_and_code():
    fence = chr(96)*3
    code = f"{fence}python\n## Architecture\n{fence}"
    article = (
        "# Delivery\n\n## Implementation\n\nUse an outbox [S1].\n\n" + code + "\n\n"
        "## Contents\n\n- [Old entry](#old)\n\n"
        "## Architecture\n\nKeep the transaction boundary.\n\n## References\n\n[S1]: https://example.org/docs\n"
    )
    agent = ArticleCopilotAgent(lambda *args, **kwargs: None)
    first = agent.propose(article, "Move contents to the top", "article", [], [], lambda status: None)
    moved = agent.propose(first["article"], "Move architecture section before implementation", "article", [], [], lambda status: None)
    assert [entry["title"] for entry in outline_view(moved["article"])] == ["Contents", "Architecture", "Implementation"]
    assert moved["article"].index("- [Architecture](#architecture)") < moved["article"].index("- [Implementation](#implementation)")
    assert code in moved["article"]
    assert "[S1]: https://example.org/docs" in moved["article"]


def test_executive_summary_falls_back_to_verbatim_prose_when_model_invents_citation():
    article = "# Delivery\n\n## Implementation\n\nSave the event with the order.\n\n## Recovery\n\nRetry only after a timeout."
    agent = ArticleCopilotAgent(lambda *args, **kwargs: {"markdown_body": "Invented claim [S1]."})
    preview = agent.propose(article, "Add an executive summary", "article", [], [], lambda state: None)
    assert preview["changed_blocks"] == 1
    assert "## Executive summary\n\nSave the event with the order.\n\nRetry only after a timeout." in preview["article"]
    assert "[S1]" not in preview["article"] and "verbatim" in preview["notice"]


def test_outline_reorder_preview_assets_and_quality_threshold(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'editor.sqlite3'}")
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(app, "redis", None)
    monkeypatch.setattr(app, "enqueue", lambda task, local, *args: local(*args))
    monkeypatch.setattr(app, "verify_destination", lambda *args: None)
    monkeypatch.setattr(workflow.publishing, "configured", lambda platform: True)
    with TestClient(app.app, headers={"X-Studio-Key": app.TOKEN}) as client:
        job = client.post("/v1/jobs/draft", json={"topic": "Delivery", "domain": "AI"}).json()["id"]
        path = f"/v1/jobs/{job}"
        assert client.put(path + "/article", json={"title": "Delivery", "body": ARTICLE, "revision": 0}).is_success
        original = client.get(path + "/outline").json()
        order = [part["id"] for part in reversed(original["sections"])]
        assert client.put(path + "/outline", json={"revision": 1, "order": order[:1]}).status_code == 409
        assert client.put(path + "/outline", json={"revision": 1, "order": order}).is_success
        assert [part["title"] for part in client.get(path + "/outline").json()["sections"]] == ["Retries", "Overview"]
        assert any(item["event"] == "article_outline_reordered" for item in client.get(path + "/audit").json()["events"])
        assert client.post(path + "/improve", json={"revision": 2, "instruction": "Generate a hero image"}).status_code == 202
        proposal = client.get(path + "/improve").json()
        assert proposal["status"] == "ready" and proposal["media_assets"][0]["asset_type"] == "hero"
        assert client.put(path + "/improve", json={"revision": 2, "attempt": proposal["attempt"]}).is_success
        result = client.get(path).json()["result"]
        assert proposal["media_assets"][0]["image_url"] in result["article"]
        assert result["media_assets"][0]["asset_id"] == proposal["media_assets"][0]["asset_id"]
        assert client.post(path + "/improve", json={"revision": 3, "instruction": "Optimize this article for LinkedIn"}).status_code == 202
        preview = client.get(path + "/improve").json()
        assert preview["channel_copy"]["body"] and preview["changed_blocks"] == 0
        with store.engine.begin() as connection:
            row = store.lock_article(connection, app.TENANT, job)
            output = row["result"]
            output["humanization"] = {"completed": True}
            output["review"]["publication_review"] = {"revision": 3, "overall_experience": 89.9}
            connection.execute(store.jobs.update().where(store.jobs.c.id == job).values(result=output))
        request = {"job_id": job, "platform": "Dev.to", "title": "Delivery", "body": "A reviewed example.",
                   "approved": True, "publish_now": True}
        blocked = client.post("/v1/publications", json=request)
        assert blocked.status_code == 409 and "at least 90" in blocked.json()["detail"]
        with store.engine.begin() as connection:
            output = store.lock_article(connection, app.TENANT, job)["result"]
            output["review"]["publication_review"]["overall_experience"] = 98
            output["review"]["storytelling_review"] = {"revision": 3, "passed": False,
                "findings": ["Overview needs a concrete worked example."]}
            connection.execute(store.jobs.update().where(store.jobs.c.id == job).values(result=output))
        blocked = client.post("/v1/publications", json=request)
        assert blocked.status_code == 409 and "storytelling" in blocked.json()["detail"]
        approval = client.put(path + "/editorial-review", json={"status": "approved", "revision": 3})
        assert approval.status_code == 409 and "storytelling" in approval.json()["detail"]
        assert client.get("/v1/publications").json() == []
    engine.dispose()
