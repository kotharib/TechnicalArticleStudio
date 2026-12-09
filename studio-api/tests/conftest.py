import secrets

import pytest

import app


@pytest.fixture(autouse=True)
def internal_service_key(monkeypatch):
    key = secrets.token_urlsafe(32)
    monkeypatch.setenv("STUDIO_API_KEY", key)
    monkeypatch.setattr(app, "TOKEN", key)
