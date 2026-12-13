from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine

import app
import publishing
import publishing_accounts
import reader_experience as reader
import store
import workflow


def test_reader_formatting_preserves_code_references_and_links():
    code = 'print("## References")'
    text = (
        "# Reliable events\n\n## Delivery\n\n" +
        ("An outbox can be written in the same transaction as an order update. " * 6) +
        "\n\n**Example:** Imagine placing an order during a network interruption.\n\n"
        "**Recommendation:** Check the retry path.\n\n"
        f"```python\n{code}\n```\n\n## References\n\n[S1]: https://example.org\n"
    )
    formatted = reader.format_article(text, ["outbox"], {"Delivery": {"summary": "Record the event with the order.",
                                                                       "key insight": "Keep these writes together."}})
    assert "**outbox**" in formatted
    assert "- Check the retry path." in formatted
    assert "> **Summary:** Record the event with the order." in formatted
    assert code in formatted and "[S1]: https://example.org" in formatted
    assert not reader.ReaderExperienceReviewer.review(formatted, {}, [], [])["missing_section_elements"]
    assert all(len(token.content.split()) <= reader.MAX_PARAGRAPH for _, _, token in reader.paragraphs(formatted))


def test_improvement_rejects_missing_citations_and_preserves_opaque_markdown():
    article = (
        "# Reliable events\n\n## Delivery\n\n"
        "The implementation synchronizes the transaction with the event record [S1].\n\n"
        "```python\nprint('sample')\n```\n\n"
        "![Rendered architecture](/api/studio/diagrams/11111111-1111-1111-1111-111111111111/svg)\n\n"
        "## References\n\n[S1]: https://example.org\n"
    )
    unsafe = reader.improve(article, ["simplify"], lambda *args, **kwargs: {"edits": {"0": "The code handles it."}})
    assert unsafe["article"] == article and not unsafe["changed_blocks"]
    safe = reader.improve(article, ["simplify"], lambda *args, **kwargs: {
        "0": "The program records the event in the same transaction [S1].",
    })
    assert safe["changed_blocks"] == 1
    assert "The program records" in safe["article"] and "print('sample')" in safe["article"]
    assert "![Rendered architecture]" in safe["article"] and "[S1]: https://example.org" in safe["article"]


def test_improvement_is_previewed_and_applied_to_the_matching_revision(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'reader.sqlite3'}")
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(app, "redis", None)
    monkeypatch.setattr(app, "enqueue", lambda task, local, *args: local(*args))
    def respond(prompt, **options):
        if prompt.startswith("Review this article excerpt"):
            return {"scores": {key: 80 for key in reader.QUALITY_DIMENSIONS}}
        if prompt.startswith("Audit the proposed technical edit"):
            return {"safe":True}
        return {"markdown": "Write the event record in the same transaction as the order."}
    monkeypatch.setattr(workflow, "chat", respond)
    progress = []
    save = workflow.save_improvement

    def capture(tenant, identifier, revision, attempt, values):
        if "progress" in values:
            progress.append(values["progress"])
        return save(tenant, identifier, revision, attempt, values)

    monkeypatch.setattr(workflow, "save_improvement", capture)
    with TestClient(app.app, headers={"X-Studio-Key": app.TOKEN}) as client:
        job = client.post("/v1/jobs/draft", json={"topic": "Reliable events", "domain": "AI"}).json()["id"]
        path = f"/v1/jobs/{job}"
        response = client.put(path + "/article", json={"title": "Reliable events", "revision": 0,
            "body": "## Delivery\n\nThe system must co-locate the event record and the order in one transaction."})
        assert response.is_success
        assert client.post(path + "/improve", json={"revision": 1, "options": ["simplify"]}).status_code == 202
        proposal = client.get(path + "/improve").json()
        assert proposal["status"] == "ready"
        assert proposal["progress"]["step"] == "Complete" and proposal["progress"]["percentage"] == 100
        assert {"Analysing Article", "Identifying Improvements", "Planning Changes", "Improving Content", "Validating Changes", "Complete"} <= {event["step"] for event in progress}
        assert [event["percentage"] for event in progress] == sorted(event["percentage"] for event in progress)
        assert proposal["quality_report"]["overall_experience"] == 80
        original = client.get(path).json()["result"]
        assert "co-locate" in original["article"] and "reader_improvement" not in original
        assert client.put(path + "/improve", json={"revision": 0, "attempt": proposal["attempt"]}).status_code == 409
        assert client.put(path + "/improve", json={"revision": 1, "attempt": proposal["attempt"]}).is_success
        updated = client.get(path).json()["result"]
        assert "Write the event record" in updated["article"] and updated["revision"] == 2
        assert updated["review"]["reader_experience"]["scores"]["humanization"] == 80
    engine.dispose()


def test_generated_article_reaches_editorial_review_after_humanization(tmp_path, monkeypatch):
    from article_state import ArticleStateManager

    engine = create_engine(f"sqlite:///{tmp_path / 'humanization.sqlite3'}")
    monkeypatch.setattr(store, "engine", engine)
    store.init_db()
    calls = []

    def respond(prompt, **options):
        calls.append(prompt)
        if prompt.startswith("Review section"):
            return {"scores": {key: 85 for key in reader.QUALITY_DIMENSIONS}}
        return {"0": "When an order changes, save the event in the same transaction [S1]."}

    monkeypatch.setattr(workflow, "chat", respond)
    article = "# Orders\n\n## Delivery\n\nThe implementation must co-locate the event record with the order mutation in one transaction [S1]."
    tenant = "writer"
    identifier = store.create_job(tenant, {"humanization_required": True})
    store.transition(tenant, identifier, "ready", result={"article": article})
    with store.engine.begin() as connection:
        with pytest.raises(publishing_accounts.ConnectionError, match="Complete humanization"):
            publishing.check_article(connection, tenant, identifier, delivering=True)
    state = {"tenant": tenant, "job_id": identifier, "article": article, "spec": {"length": 1000},
             "manager": ArticleStateManager(tenant, identifier),
             "sources": [{"id": "S1", "title": "Outbox", "excerpt": "Save the event in the same transaction."}]}
    polished = workflow.humanization_agent(state)
    assert polished["humanization"]["completed"] and polished["humanization"]["changed_blocks"] == 1
    assert workflow.humanization_agent(state) == polished and len(calls) == 1
    review = workflow.review_agent({**state, **polished})["review"]
    assert "When an order changes" in calls[-1] and "co-locate" not in calls[-1]
    assert review["reader_experience"]["scores"]["overall_experience"] == 85
    engine.dispose()
