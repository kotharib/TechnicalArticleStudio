from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import app
import publishing
import store
from agents import idea_sources, ideation_agent, thought_leadership_engine as thought


def test_scores_use_the_requested_weights():
    fields = dict.fromkeys(thought.WEIGHTS, 0)
    for name, weight in thought.WEIGHTS.items():
        assert thought.thought_score(fields | {name: 100}) == weight
    assert thought.thought_score(dict.fromkeys(thought.WEIGHTS, 100)) == 100


def test_thought_leadership_preserves_the_article_handoff_and_tracks_outcomes(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'thought.sqlite3'}")
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(app, "redis", None)
    monkeypatch.setattr(app, "dispatch_thought", thought.run_batch)
    monkeypatch.setattr(app, "queue_generation", lambda *args: None)
    monkeypatch.setattr(thought.vectors, "URL", "")
    monkeypatch.delenv("STUDIO_IDEATION_MODEL", raising=False)
    official = idea_sources.signal("Documentation", "RAG", "official", "RAG failure recovery and evaluation", "https://docs.langchain.com/oss/python/langchain/retrieval", store.now().isoformat(), "Use failure recovery and evaluate retrieval quality")
    competitor = idea_sources.signal("Dev.to", "RAG", "editorial", "RAG getting started", "https://dev.to/example/rag", store.now().isoformat(), "A first query example")
    monkeypatch.setattr(idea_sources, "collect", lambda *args: ([official, competitor], {}))
    with TestClient(app.app, headers={"X-Studio-Key": app.TOKEN}) as client:
        assert client.get("/api/ideas/thought-leadership").json() == {"batch": None, "has_seeds": False}
        seed_run, _ = ideation_agent.start_run(app.TENANT, "ai", "")
        ideation_agent.run_discovery(app.TENANT, seed_run)
        board = client.get("/api/ideas/thought-leadership").json()["batch"]
        assert board["status"] == "ready"
        cards = board["result"]["cards"]
        predictions = [card for card in cards if card["insight_type"] == "Predictions" and card["supporting_signals"][0]["url"] == official["url"]]
        assert {card["horizon_months"] for card in predictions} == {3, 6, 12, 24}
        confidence = {card["horizon_months"]: card["confidence_score"] for card in predictions}
        assert confidence[3] > confidence[24]
        counter = next(card for card in cards if card["insight_type"] == "Contrarian Insights")
        assert official["url"] in [source["url"] for source in counter["supporting_signals"]]
        assert thought.get_card("another-tenant", counter["id"]) is None
        submitted = client.post("/api/ideas/thought-leadership/article", json={"idea_id": counter["id"]})
        assert submitted.status_code == 202, submitted.text
        run_id = submitted.json()["id"]
        job = client.get(f"/v1/jobs/{run_id}").json()
        assert job["stage"] == "queued"
        assert job["input"]["thought_leadership_id"] == counter["id"] and job["input"]["idea_id"] == counter["seed_id"]
        assert official["url"] in job["input"]["source_urls"]
        direct = client.post("/v1/jobs", json={"topic": "Direct existing article", "domain": "AI"})
        assert "thought_leadership_id" not in client.get(f"/v1/jobs/{direct.json()['id']}").json()["input"]
        publication = publishing.create(app.TENANT, run_id, "Dev.to", counter["title"], "Reviewed article", None)
        publishing.update_status(app.TENANT, publication, ["draft"], "published", published_at=store.now())
        counts = {"views": 500, "likes": 18, "shares": 2, "comments": 4, "clickthroughs": 12}
        assert client.put(f"/v1/publications/{publication}/feedback", json=counts).status_code == 200
        assert thought._activity(app.TENANT)[counter["id"]] == {"articles": 1, "published": 1, "metrics": counts}
        writes = []
        monkeypatch.setattr(thought.vectors, "URL", "https://qdrant.example")
        monkeypatch.setattr(thought.vectors, "_embed", lambda texts: [[1.0, 0.0] for _ in texts])
        monkeypatch.setattr(thought.vectors, "_collection", lambda name, size: f"/collections/{name}")
        monkeypatch.setattr(thought.vectors, "_qdrant", lambda method, path, payload: writes.append((method, path, payload)))
        thought.sync_card(app.TENANT, counter["id"])
        method, path, payload = writes[0]
        assert (method, path) == ("PUT", "/collections/thought_leadership/points?wait=true")
        assert payload["points"][0]["payload"]["performance"]["metrics"] == counts
    engine.dispose()
