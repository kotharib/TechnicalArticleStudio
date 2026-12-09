from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import app
import publishing
import research
import store
from agents import idea_sources, ideation_agent


def test_source_dates_and_scoring():
    now = store.now()
    launch = idea_sources.signal("Vendor", "Azure", "release", "Azure AI Foundry launch", "https://example.com/launch", (now - timedelta(days=1)).isoformat())
    assert ideation_agent.classify(launch["title"]) == "Azure AI Foundry"
    assert ideation_agent.score(100, 80, 60, 20, 40) == 74
    assert idea_sources.signal("Vendor", "Azure", "release", "Launch", "http://example.com") is None
    assert all(domain in research.TOPICS for domain, _, _ in ideation_agent.CATEGORIES.values())


def test_idea_to_article_and_feedback_preserves_existing_pipeline(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'ideas.sqlite3'}")
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(app, "redis", None)
    monkeypatch.setattr(app, "dispatch_ideas", ideation_agent.run_discovery)
    monkeypatch.setattr(app, "queue_generation", lambda *args: None)
    monkeypatch.setattr(ideation_agent.vectors, "URL", "")
    monkeypatch.delenv("STUDIO_IDEATION_MODEL", raising=False)
    signal = idea_sources.signal("Vendor", "Azure", "release", "Azure AI Foundry access control launch", "https://learn.microsoft.com/en-us/azure/ai-services/", store.now().isoformat())
    monkeypatch.setattr(idea_sources, "collect", lambda query, now: ([signal], {"available": ["Vendor"]}))
    with TestClient(app.app, headers={"X-Studio-Key": app.TOKEN}) as client:
        assert client.post("/api/ideas/generate", json={"mode": "hybrid", "query": " "}).status_code == 422
        started = client.post("/api/ideas/generate", json={"mode": "hybrid", "query": "Azure AI Foundry"})
        assert started.status_code == 202
        run = client.get(f"/api/ideas/runs/{started.json()['id']}").json()
        assert run["status"] == "ready"
        card = next(card for card in run["result"]["cards"] if card["evidence"])
        identifier = card["id"]
        assert ideation_agent.get_card("other-tenant", identifier) is None
        assert client.get("/api/ideas/radar").json()["Emerging"][0]["id"] == identifier
        assert client.post("/api/ideas/save", json={"idea_id": identifier}).json() == {"saved": True}
        assert client.get("/api/ideas/backlog?saved=true").json()[0]["id"] == identifier
        article = client.post("/api/ideas/article", json={"idea_id": identifier})
        assert article.status_code == 202, article.json()
        job_id = article.json()["id"]
        job = client.get(f"/v1/jobs/{job_id}").json()
        assert job["input"]["idea_id"] == identifier and job["stage"] == "queued"
        assert signal["url"] in job["input"]["source_urls"]
        direct = client.post("/v1/jobs", json={"topic":"Direct article", "domain":"AI"})
        assert "idea_id" not in client.get(f"/v1/jobs/{direct.json()['id']}").json()["input"]
        publication = publishing.create(app.TENANT, job_id, "Dev.to", "Example", "An article from an idea", None)
        publishing.update_status(app.TENANT, publication, ["draft"], "published", published_at=store.now())
        counts = {"views":1000,"likes":25,"shares":3,"comments":5,"clickthroughs":18}
        assert client.put(f"/v1/publications/{publication}/feedback", json=counts).status_code == 200
        metrics = client.get("/api/ideas/analytics").json()
        assert metrics["topics"][0]["metrics"] == counts
        assert metrics["categories"][0]["platforms"] == {"Dev.to": 1}
        first = client.get("/api/ideas/recommended").json()
        second = client.get("/api/ideas/recommended").json()
        assert first["run"]["id"] == second["run"]["id"]
        assert first["groups"]["Azure"]
    engine.dispose()
