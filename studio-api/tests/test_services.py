import os
from uuid import uuid4

import pytest
from fastapi import HTTPException
from redis import Redis
from sqlalchemy import create_engine

import app
import store
import vectors


def connection_setting(key):
    value = os.getenv(key)
    if not value:
        pytest.skip(f"{key} is not configured")
    return value


def test_postgres_claims_jobs_once(monkeypatch):
    engine = create_engine(connection_setting("STUDIO_TEST_DATABASE_URL"))
    monkeypatch.setattr(store, "engine", engine)
    try:
        store.init_db()
        tenant = str(uuid4())
        identifier = store.create_job(tenant, {"topic": "Concurrent jobs"})
        assert store.transition(tenant, identifier, "starting", expected="queued")
        assert not store.transition(tenant, identifier, "starting", expected="queued")
        assert store.get_job(tenant, identifier)["stage"] == "starting"
        assert store.get_job(str(uuid4()), identifier) is None
    finally:
        engine.dispose()


def test_redis_enforces_rate_limit(monkeypatch):
    with Redis.from_url(connection_setting("STUDIO_TEST_REDIS_URL")) as connection:
        monkeypatch.setattr(app, "redis", connection)
        fixed_time = app.time.time()
        monkeypatch.setattr(app.time, "time", lambda: fixed_time)
        tenant = str(uuid4())
        for _ in range(8):
            app.limit(tenant)
        with pytest.raises(HTTPException) as error:
            app.limit(tenant)
        assert error.value.status_code == 429


def test_qdrant_hybrid_index_and_search(monkeypatch):
    monkeypatch.setattr(vectors, "URL", connection_setting("STUDIO_TEST_QDRANT_URL"))
    monkeypatch.setattr(vectors, "MODEL", "studio-ci-fixture")
    monkeypatch.setattr(vectors, "_embed", lambda texts: [[1.0, 0.0] for _ in texts])
    tenant = str(uuid4())
    source = {"url": "https://learn.microsoft.com/docs", "id": "S1", "title": "Reference", "retrieved_date": "2026-01-01", "excerpt": "The transactional outbox stores events in the same transaction."}
    assert vectors.index_and_search(tenant, "AI", "transactional outbox", [source])[0]["url"] == source["url"]
    assert vectors.index_and_search(tenant, "AI", "transactional outbox", [])[0]["id"] == "S1"
    assert vectors.index_and_search(str(uuid4()), "AI", "transactional outbox", []) == []
