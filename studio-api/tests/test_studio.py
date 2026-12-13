from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import jwt
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine

import app
import publishing
import publishing_accounts as accounts
import platform_adapters
import research
import store
import studio_auth
import provider_registry as registry
import vectors
import workflow
from agents import visual_content_agent as visuals
from article_builder import OutputLimit, SectionPlannerAgent, output_budget
from article_state import ArticleStateManager, recover_interrupted_articles


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'studio.sqlite3'}")
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(app, "redis", None)
    monkeypatch.setattr(app, "enqueue", lambda task, local, *args: local(*args))
    with TestClient(app.app, headers={"X-Studio-Key": app.TOKEN}) as client:
        yield client
    engine.dispose()


def test_article_library_restore_clone_and_confirmed_purge(client):
    created = client.post("/v1/jobs/draft", json={"topic": "Outbox walkthrough", "domain": "AI"})
    assert created.status_code == 201
    identifier = created.json()["id"]
    path = f"/v1/jobs/{identifier}"
    assert client.get(path).json()["input"]["writing"]["writing_mode"] == "Technical Storytelling"
    edit = {"title": "A practical outbox", "body": "Riya's team saw duplicate orders.", "revision": 0}
    assert client.put(path + "/article", json=edit).status_code == 200
    assert client.put(path + "/article", json=edit).status_code == 409
    assert "Riya" in client.get(path).json()["result"]["article"]
    clone = client.post(path + "/lifecycle", json={"action": "clone"}).json()["id"]
    assert clone != identifier
    assert client.get(f"/v1/jobs/{clone}").json()["result"]["article"].startswith("# A practical outbox (copy)")
    assert client.post(path + "/lifecycle", json={"action": "archive"}).status_code == 200
    assert client.get("/v1/jobs?view=archived").json()[0]["id"] == identifier
    assert client.post(path + "/lifecycle", json={"action": "trash"}).status_code == 200
    assert client.get(path).status_code == 404
    assert client.post(path + "/lifecycle", json={"action": "purge"}).status_code == 409
    assert client.post(path + "/lifecycle", json={"action": "restore"}).status_code == 200
    assert client.get(path).json()["article_status"] == "archived"
    assert client.post(path + "/lifecycle", json={"action": "trash"}).status_code == 200
    assert client.post(path + "/lifecycle", json={"action": "purge", "confirmed": True}).status_code == 200
    assert client.get("/v1/jobs?view=deleted").json() == []
    assert client.get(f"/v1/jobs/{clone}").status_code == 200


def test_story_plan_recovers_scenario_from_hook_and_conflict():
    from agents.educational_editorial import StorytellingAgent

    outline = {"story": {"hook": "One order became two.", "conflict": "Riya's team found duplicate events."}}
    plan = StorytellingAgent.plan(outline)
    assert plan["scenario"] == "One order became two. Riya's team found duplicate events."


def test_world_class_requires_quality_and_approval_before_scheduling(client, monkeypatch):
    from agents.educational_editorial import WorldClassEditorialAgent
    from sqlalchemy import update

    monkeypatch.setattr(app, "verify_destination", lambda *args: None)
    assert client.put("/v1/admin/feature-flags", json={"world_class_content": True}).status_code == 200
    job = client.post("/v1/jobs/draft", json={"topic": "Teaching reliable software", "domain": "AI"}).json()["id"]
    assert client.get(f"/v1/jobs/{job}").json()["input"]["writing"]["world_class_mode"] is True
    draft = client.post("/v1/publications", json={"job_id": job, "platform": "Dev.to",
                       "title": "Delivery draft", "body": "The work item needs a durable event."}).json()["id"]
    schedule = {"schedule": (store.now() + timedelta(hours=1)).isoformat(), "approved": True}
    endpoint = f"/v1/publications/{draft}/schedule"
    with store.engine.begin() as connection:
        article = store.lock_article(connection, app.TENANT, job)
        result = {**article["result"], "humanization": {"completed": True}}
        connection.execute(update(store.jobs).where(store.jobs.c.id == job).values(result=result))
    assert "quality check" in client.post(endpoint, json=schedule).json()["detail"]
    assert client.put(f"/v1/jobs/{job}/editorial-review", json={"status": "approved"}).status_code == 409

    with store.engine.begin() as connection:
        article = store.lock_article(connection, app.TENANT, job)
        result = dict(article["result"])
        result["review"]["quality_gate"] = WorldClassEditorialAgent.evaluate(
            WorldClassEditorialAgent.THRESHOLDS,
            [{"teaching": dict(scenario=True, starts_with_scenario=True, example=True,
                               practical_advice=True, simple_explanation=True)}], [], {"world_class_mode": True},
        )
        result["review"]["publication_review"] = {"overall_experience": 95, "revision": 0}
        connection.execute(update(store.jobs).where(store.jobs.c.id == job).values(result=result))
    assert "editor must approve" in client.post(endpoint, json=schedule).json()["detail"]
    assert client.put(f"/v1/jobs/{job}/editorial-review", json={"status": "approved", "revision": 0}).status_code == 200
    assert client.post(endpoint, json=schedule).status_code == 200
    assert client.post(f"/v1/jobs/{job}/lifecycle", json={"action": "trash"}).status_code == 409


def test_reading_snapshots_merge_and_are_revision_scoped(client):
    from uuid import uuid4

    job = client.post("/v1/jobs/draft", json={"topic": "Story metrics", "domain": "AI"}).json()["id"]
    endpoint = f"/v1/jobs/{job}/reading"
    reading = dict(viewer=str(uuid4()), revision=0, seconds=15, depth=96, likes=0, clicks=1,
                   shares=0, liked=True, bookmarked=True)
    assert client.put(endpoint, json=reading).status_code == 200
    assert client.put(endpoint, json={**reading, "seconds": 2}).status_code == 200
    summary = client.get("/v1/reading-analytics").json()[0]
    assert summary["reading_sessions"] == 1 and summary["average_reading_seconds"] == 15
    assert summary["completion_rate"] == summary["click_through_rate"] == 100
    assert summary["likes"] == summary["bookmarks"] == 1
    assert client.put(f"/v1/jobs/{job}/article", json={"title": "Story metrics", "body": "New revision.", "revision": 0}).is_success
    assert client.put(endpoint, json=reading).status_code == 404
    assert client.get("/v1/reading-analytics").json() == []


def test_scraper_drops_navigation_and_redirects_off_allowlist():
    html = b"<html><head><title>Docs</title></head><body><nav>Navigation</nav><main><h1>Reference</h1><p>" + (b"An outbox updates durable state and writes an event in one transaction. " * 5) + b"</p></main></body></html>"
    def handler(request):
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "https://127.0.0.1/private"})
        assert request.url.host == "learn.microsoft.com"
        return httpx.Response(200, content=html, headers={"content-type": "text/html"})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        source = research.scrape(client, "https://learn.microsoft.com/docs")
        assert source and "outbox" in source["excerpt"] and "Navigation" not in source["excerpt"]
        assert research.scrape(client, "https://learn.microsoft.com/redirect") is None
    assert not research.allowed("https://learn.microsoft.com@127.0.0.1/")


def test_hybrid_queries_keep_tenants_isolated(monkeypatch):
    monkeypatch.setattr(vectors, "URL", "https://qdrant.example")
    monkeypatch.setattr(vectors, "_embed", lambda texts: [[1.0, 0.0] for _ in texts])
    calls = []
    def request(method, path, payload=None):
        calls.append((method, path, payload))
        return {"points": []} if path.endswith("/query") else {}
    monkeypatch.setattr(vectors, "_qdrant", request)
    source = {"url": "https://learn.microsoft.com/docs", "id": "S1", "title": "Docs", "retrieved_date": "2026-01-01", "excerpt": "key terms"}
    assert vectors.index_and_search("workspace-a", "AI", "key terms", [source]) == [source]
    assert calls[-2][2]["points"][0]["payload"]["tenant"] == "workspace-a"
    query = calls[-1][2]
    assert query["query"] == {"fusion": "rrf"}
    assert all(search["filter"] == query["filter"] for search in query["prefetch"])


def test_streamed_model_response_requires_completion(monkeypatch):
    frames = [{"message": {"content": '{"status":'}}, {"message": {"content": '"ready"}'}}, {"done": True, "done_reason": "stop"}]

    def handler(request):
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, text="\n".join(map(json.dumps, frames)))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(workflow.httpx, "stream", client.stream)
        assert workflow.chat("Status", structured=True) == {"status": "ready"}
        frames.pop()
        with pytest.raises(ValueError, match="stream ended early"):
            workflow.chat("Status", structured=True)
        frames.append({"done": True, "done_reason": "length"})
        with pytest.raises(OutputLimit) as error:
            workflow.chat("Status", structured=True)
        assert error.value.partial == '{"status":"ready"}'
        frames[:] = [{"message": {"content": '```json\n{"status":"ready"}\n```'}}, {"done": True}]
        assert workflow.chat("Status", structured=True) == {"status": "ready"}


def test_capped_markdown_drops_incomplete_content():
    first = "A complete paragraph with supported claims [S1]."
    text = f"{first}\n\n{first}\n\n```python\nprint('partial')"
    assert workflow.complete_markdown_prefix(text) == first
    assert workflow.complete_markdown_prefix(f"{first}\n\nAn unfinished sentence") == first


def test_completed_run_has_publishing_copy_without_requested_channels(client, monkeypatch):
    job_id = store.create_job(app.TENANT, {"topic": "Outbox design", "domain": "Microservices", "channels": []})
    article = ("# Reliable event delivery\n\n## Executive summary\n\n"
               "A transactional outbox records pending messages alongside database changes [S1].\n\n"
               "## Relay design\n\nA relay sends committed messages to a broker and may retry delivery.\n\n"
               "## References\n\nA source list entry that should never be included in the LinkedIn copy.")
    sent = []
    monkeypatch.setattr(publishing, "deliver", lambda *args, **kwargs: sent.append(args))
    record = {"article": article, "derivatives": {"Dev.to": "# Platform-specific copy"}}
    store.transition(app.TENANT, job_id, "ready", result=record)
    response = client.get(f"/v1/jobs/{job_id}").json()["result"]["publication_copy"]
    assert set(response) == set(publishing.PLATFORMS)
    assert response["LinkedIn"]["title"] == "Reliable event delivery"
    assert "A relay sends committed messages" in response["LinkedIn"]["body"]
    assert "[S1]" not in response["LinkedIn"]["body"]
    assert "A source list entry" not in response["LinkedIn"]["body"]
    assert response["Dev.to"]["body"] == "# Platform-specific copy"
    assert response["Medium"]["body"].startswith("# Reliable event delivery")
    assert client.get("/v1/publications").json() == []
    assert sent == []

    record["derivatives"]["LinkedIn Post"] = "This is the original generated LinkedIn post."
    store.transition(app.TENANT, job_id, "ready", result=record)
    prepared = client.get(f"/v1/jobs/{job_id}").json()["result"]["publication_copy"]
    assert prepared["LinkedIn"]["body"] == record["derivatives"]["LinkedIn Post"]


def test_oauth_is_browser_bound_single_use_and_refreshes(client, monkeypatch):
    monkeypatch.setenv("STUDIO_PUBLISHING_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("STUDIO_X_OAUTH_CLIENT_ID", "example-client")
    monkeypatch.setenv("STUDIO_X_OAUTH_CLIENT_SECRET", "example-secret")
    monkeypatch.setenv("STUDIO_PUBLISHING_ORIGIN", "http://127.0.0.1:3001")
    calls = []

    def provider(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/token"):
            fields = parse_qs(request.content.decode())
            if fields["grant_type"] == ["refresh_token"]:
                assert fields["refresh_token"] == ["refresh-one"]
                return httpx.Response(200, json={"access_token":"token-two", "expires_in":3600})
            assert fields["code"] == ["opaque-code"]
            assert fields.get("code_verifier")
            return httpx.Response(200, json={"access_token":"token-one", "refresh_token":"refresh-one", "expires_in":0})
        return httpx.Response(200, json={"data":{"id":"123", "username":"writer"}})

    monkeypatch.setattr(accounts, "_client", lambda: httpx.Client(transport=httpx.MockTransport(provider)))
    browser = {"X-Studio-OAuth-Browser":"a"*43}
    begin = client.post("/v1/connections/x/authorize", json={}, headers=browser)
    authorization = parse_qs(urlsplit(begin.json()["authorization_url"]).query)
    assert authorization["code_challenge_method"] == ["S256"]
    params = {"state":authorization["state"][0], "code":"opaque-code"}
    fail = client.get("/v1/connections/x/callback", params=params, headers={"X-Studio-OAuth-Browser":"b"*43}, follow_redirects=False)
    assert fail.headers["location"].endswith("connection-failed") and not calls
    success = client.get("/v1/connections/x/callback", params=params, headers=browser, follow_redirects=False)
    assert success.headers["location"].endswith("connected")
    replay = client.get("/v1/connections/x/callback", params=params, headers=browser, follow_redirects=False)
    assert replay.headers["location"].endswith("connection-failed")
    assert len(calls) == 2
    public = client.get("/v1/connections").json()
    x = next(item for item in public if item["slug"]=="x")
    identifier = x["accounts"][0]["id"]
    assert x["accounts"][0]["status"] == "expired"
    assert "token-one" not in json.dumps(public)
    row = accounts.get(app.TENANT, identifier, "X")
    assert b"token-one" not in row["secret"]
    assert accounts.credentials_for(app.TENANT, identifier, "X")["token"] == "token-two"
    assert accounts.get("other-tenant", identifier) is None


def test_google_sign_in_validates_signed_identity_and_revokes_session(client, monkeypatch):
    monkeypatch.setenv("STUDIO_AUTH_MODE","sso")
    monkeypatch.setenv("STUDIO_API_KEY","internal-test-key-"+"x"*32)
    monkeypatch.setenv("STUDIO_SSO_GOOGLE_CLIENT_ID","studio-google-client")
    monkeypatch.setenv("STUDIO_SSO_GOOGLE_CLIENT_SECRET","studio-google-secret")
    monkeypatch.setenv("STUDIO_SSO_ORIGIN","http://127.0.0.1:3001")
    key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
    monkeypatch.setattr(studio_auth,"_key_set",lambda url: SimpleNamespace(
        get_signing_key_from_jwt=lambda token:SimpleNamespace(key=key.public_key())))
    binding = {"X-Studio-OAuth-Browser":"A"*43}
    provider_calls = []

    def sign_in_options():
        response = client.post("/v1/auth/google/authorize",headers=binding)
        assert response.status_code==200,response.text
        return parse_qs(urlsplit(response.json()["authorization_url"]).query)

    params = sign_in_options()
    assert params["code_challenge_method"]==["S256"]
    now = int(store.now().timestamp())
    claims = {"iss":"https://accounts.google.com","aud":"studio-google-client","sub":"immutable-google-user",
              "iat":now,"exp":now+360,"nonce":"wrong","name":"Workspace Reader"}
    def simulate_provider(request):
        provider_calls.append(request.url.path)
        fields = parse_qs(request.content.decode())
        assert fields["code_verifier"]
        return httpx.Response(200,json={"id_token":jwt.encode(claims,key,algorithm="RS256",headers={"kid":"test"})})
    monkeypatch.setattr(studio_auth,"_client",lambda:httpx.Client(transport=httpx.MockTransport(simulate_provider)))
    url="/v1/auth/google/callback"
    denied=client.get(url,headers=binding,params={"state":params["state"][0],"code":"dummy"},follow_redirects=False)
    assert denied.headers["location"]=="/?signin=failed"
    params=sign_in_options()
    claims["nonce"]=params["nonce"][0]
    mismatched=client.get(url,headers={"X-Studio-OAuth-Browser":"B"*43},
                          params={"state":params["state"][0],"code":"dummy"},follow_redirects=False)
    assert mismatched.headers["location"]=="/?signin=failed" and len(provider_calls)==1
    success=client.get(url,headers=binding,params={"state":params["state"][0],"code":"dummy"},follow_redirects=False)
    assert success.headers["location"]=="/"
    assert "HttpOnly" in success.headers["set-cookie"]
    token=success.cookies["studio_session"]
    headers={"X-Studio-Session":token}
    assert client.get("/v1/auth/session",headers=headers).json()["user"]["role"]=="Reader"
    replay=client.get(url,headers=binding,params={"state":params["state"][0],"code":"dummy"},follow_redirects=False)
    assert replay.headers["location"]=="/?signin=failed" and len(provider_calls)==2
    assert client.post("/v1/auth/logout",headers=headers).status_code==200
    assert client.get("/v1/jobs",headers=headers).status_code==401


def test_admin_can_configure_custom_login_without_restart(client,monkeypatch):
    import dataclasses
    monkeypatch.setenv("STUDIO_PROVIDER_KEY",Fernet.generate_key().decode())
    monkeypatch.setenv("STUDIO_AUTH_MODE","local")
    config=dataclasses.asdict(registry.Definition("Custom login","oauth2",client_id="workspace-client",
        scopes="profile",authorization_endpoint="https://identity.example/authorize",
        token_endpoint="https://identity.example/token",userinfo_endpoint="https://identity.example/me"))
    path="/v1/admin/providers/auth/custom"
    response=client.put(path,json={"config":config,"client_secret":"write-only-example-secret"})
    assert response.status_code==200,response.text
    admin=client.get("/v1/admin/providers")
    assert "write-only-example-secret" not in admin.text
    entry=next(item for item in admin.json()["providers"] if item["slug"]=="custom")
    assert entry["enabled"] and entry["has_secret"]
    with store.engine.connect() as conn:
        secret=conn.execute(registry.REGISTRY.select().where(registry.REGISTRY.c.slug=="custom")).mappings().one()["secret"]
    assert b"write-only-example-secret" not in secret
    binding={"X-Studio-OAuth-Browser":"a"*43}
    started=client.post("/v1/auth/custom/authorize",headers=binding).json()["authorization_url"]
    params=parse_qs(urlsplit(started).query)
    assert params["scope"]==["profile"]
    def response_from_provider(method,url,**options):
        if method=="POST":
            assert options["data"]["client_secret"]=="write-only-example-secret"
            return {"access_token":"fixture-access"}
        return {"sub":"custom-identity","name":"First administrator"}
    monkeypatch.setattr(registry,"request_json",response_from_provider)
    callback=client.get("/v1/auth/custom/callback",params={"state":params["state"][0],"code":"fixture"},
                        headers=binding,follow_redirects=False)
    assert callback.headers["location"]=="/"
    session={"X-Studio-Session":callback.cookies["studio_session"]}
    user=client.get("/v1/auth/session",headers=session).json()["user"]
    assert user["role"]=="Reader"
    assert client.get("/v1/admin/providers",headers=session).status_code==403
    assert client.put(path,headers=session,json={"config":config}).status_code==403
    assert client.put("/v1/admin/feature-flags",json={"require_sso":True}).status_code==409
    assert client.put(f"/v1/auth/users/{user['id']}/role",json={"role":"Admin"}).status_code==200
    assert client.put("/v1/admin/feature-flags",headers=session,json={"require_sso":True}).status_code==200
    assert client.get("/v1/jobs").status_code==401
    assert client.get("/v1/auth/session").json()["mode"]=="sso"
    assert client.get("/v1/admin/providers",headers=session).status_code==200
    assert client.put(path,headers=session,json={"config":{**config,"enabled":False}}).status_code==409


def test_provider_endpoint_policy_rejects_private_destinations(client,monkeypatch):
    import dataclasses
    config=dataclasses.asdict(registry.Definition("Invalid","oauth2",client_id="client",
        authorization_endpoint="https://identity.example/authorize",token_endpoint="https://127.0.0.1/token",
        userinfo_endpoint="https://identity.example/me"))
    response=client.put("/v1/admin/providers/auth/invalid",json={"config":config,"client_secret":"stay-secret"})
    assert response.status_code==422 and "stay-secret" not in response.text
    monkeypatch.setattr(registry.socket,"getaddrinfo",lambda *args,**kwargs:[
        (None,None,None,None,("93.184.216.34",443)),(None,None,None,None,("10.0.0.2",443)),
    ])
    with pytest.raises(registry.RegistryError,match="nonpublic"):
        registry.resolve_public("identity.example")
    monkeypatch.setattr(registry,"resolve_public",lambda host:"93.184.216.34")
    def capture(self,request):
        assert request.url.host=="93.184.216.34"
        assert request.headers["Host"]==request.extensions["sni_hostname"]=="identity.example"
        return httpx.Response(200,json={})
    monkeypatch.setattr(httpx.HTTPTransport,"handle_request",capture)
    assert registry.request_json("GET","https://identity.example/keys")=={}


def test_managed_oidc_verifies_provider_signing_key(client,monkeypatch):
    import dataclasses
    monkeypatch.setenv("STUDIO_PROVIDER_KEY",Fernet.generate_key().decode())
    issuer="https://id.example"
    config=dataclasses.asdict(registry.Definition("Company OIDC","oidc",client_id="studio-client",scopes="openid",
        authorization_endpoint=issuer+"/authorize",token_endpoint=issuer+"/token",jwks_endpoint=issuer+"/keys",issuer=issuer))
    assert client.put("/v1/admin/providers/auth/company",json={"config":config,"client_secret":"fixture-secret"}).status_code==200
    browser={"X-Studio-OAuth-Browser":"c"*43}
    begin=client.post("/v1/auth/company/authorize",headers=browser).json()["authorization_url"]
    params=parse_qs(urlsplit(begin).query)
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    jwk=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))|{"kid":"test-key"}
    now=int(store.now().timestamp())
    token=jwt.encode({"iss":issuer,"aud":"studio-client","sub":"stable-id","nonce":params["nonce"][0],
                      "iat":now,"exp":now+120},key,algorithm="RS256",headers={"kid":"test-key"})
    monkeypatch.setattr(registry,"request_json",lambda method,url,**options:
                       {"id_token":token} if url.endswith("/token") else {"keys":[jwk]})
    callback=client.get("/v1/auth/company/callback",headers=browser,follow_redirects=False,
                        params={"state":params["state"][0],"code":"fixture"})
    assert callback.headers["location"]=="/"
    assert client.get("/v1/auth/session",headers={"X-Studio-Session":callback.cookies["studio_session"]}).json()["user"]["provider"]=="company"


def test_publishing_policies_are_checked_in_queue_and_worker(client,monkeypatch):
    job=store.create_job(app.TENANT,{"topic":"Queue policy","profile":"STYLE_FOWLER"})
    store.transition(app.TENANT,job,"ready",result={"article":"# Queue policy\n\nA draft to review and publish.",
        "humanization":{"completed":True},"review":{"publication_review":{"overall_experience":95,"revision":0}}})
    publication=publishing.create(app.TENANT,job,"Dev.to","Queue policy","A draft to review and publish.",None)
    publishing.update_status(app.TENANT,publication,["draft"],"queued")
    outbound=[]
    monkeypatch.setattr(publishing,"deliver",lambda *args,**kwargs:outbound.append(args))
    assert client.put("/v1/admin/feature-flags",json={"direct_publishing":False}).status_code==200
    publishing.send(app.TENANT,publication)
    assert not outbound
    assert publishing.get_publication(app.TENANT,publication)["status"]=="failed"
    assert client.post(f"/v1/publications/{publication}/publish").status_code==409


def test_roles_and_all_private_resources_are_user_scoped(client, monkeypatch):
    monkeypatch.setenv("STUDIO_AUTH_MODE","sso")
    monkeypatch.setenv("STUDIO_PUBLISHING_KEY",Fernet.generate_key().decode())
    owner=studio_auth._register("github","author","Editor")
    reader=studio_auth._register("github","reader","Reader")
    admin=studio_auth._register("google","admin","Administrator")
    studio_auth.assign_role(owner,"Editor")
    studio_auth.assign_role(admin,"Admin")
    first={"X-Studio-Session":studio_auth.new_session(owner)}
    other={"X-Studio-Session":studio_auth.new_session(reader)}
    admin_headers={"X-Studio-Session":studio_auth.new_session(admin)}
    assert client.get("/v1/jobs").status_code==401
    job_id=store.create_job(owner,{"topic":"Private article","domain":"AI","profile":"STYLE_FOWLER"})
    store.transition(owner,job_id,"ready",result={"article":"# Private article\n\nThis is private content."})
    assert client.get("/v1/jobs",headers=first).json()[0]["id"]==job_id
    assert client.get(f"/v1/jobs/{job_id}",headers={**other,"X-Studio-Tenant":owner}).status_code==404
    assert client.get(f"/v1/jobs/{job_id}",headers=admin_headers).status_code==404
    assert client.post("/v1/jobs",headers=other,json={"topic":"New article","domain":"AI"}).status_code==403
    assert client.put(f"/v1/jobs/{job_id}/editorial-review",headers=first,json={"status":"approved"}).status_code==200
    assert client.get(f"/v1/jobs/{job_id}",headers=first).json()["editorial_review"]["status"]=="approved"
    assert client.get("/v1/connections",headers=first).status_code==403
    assert client.get("/v1/auth/users",headers=first).status_code==403
    assert client.put(f"/v1/auth/users/{admin}/role",headers=admin_headers,json={"role":"Reader"}).status_code==409
    assert client.put(f"/v1/auth/users/{reader}/role",headers=admin_headers,json={"role":"Publisher"}).status_code==200
    assert client.get("/v1/auth/session",headers=other).json()["user"]["role"]=="Publisher"
    with store.engine.begin() as conn:
        asset_id = "689ab712-6a1e-494f-bf1d-00808512272c"
        conn.execute(visuals.MEDIA.insert().values(id=asset_id, tenant=owner, article_id=job_id,
            asset_type="hero", prompt="", title="Private hero", alt="Private image", caption="", description="", theme="editorial",
            svg=b"<svg></svg>",png=b"png",thumbnail=b"png",approved=False,created_at=store.now()))
    assert client.get(f"/v1/media/{asset_id}/svg",headers=first).status_code==200
    assert client.get(f"/v1/media/{asset_id}/svg",headers=other).status_code==404
    assert client.get(f"/public/media/{asset_id}.png").status_code==404
    connection=accounts._save(owner,"devto","account-id","Private connection",{"token":"private-token"})
    assert all(not platform["accounts"] for platform in client.get("/v1/connections",headers=other).json())
    assert client.post(f"/v1/connections/{connection}/disconnect",headers=other).status_code==404
    publication=publishing.create(owner,job_id,"Dev.to","Private article","Private publication body.",None)
    publishing.update_status(owner,publication,["draft"],"published",published_at=store.now())
    publishing.record_feedback(owner,publication,{"likes":3,"views":40})
    assert client.get("/v1/publications",headers=other).json()==[]
    assert client.get("/v1/analytics",headers=other).json()==[]
    assert client.get("/v1/analytics",headers=first).json()[0]["engagement"]==3


def test_wordpress_com_oauth_publishes_to_authorized_site(client, monkeypatch):
    monkeypatch.setenv("STUDIO_PUBLISHING_KEY",Fernet.generate_key().decode())
    monkeypatch.setenv("STUDIO_WORDPRESS_OAUTH_CLIENT_ID","wp-test")
    monkeypatch.setenv("STUDIO_WORDPRESS_OAUTH_CLIENT_SECRET","wp-secret")
    monkeypatch.setattr(accounts,"_client",lambda:httpx.Client(transport=httpx.MockTransport(
        lambda request:httpx.Response(200,json={"access_token":"wp-token","blog_id":"7712","blog_url":"https://example.wordpress.com"}))))
    binding={"X-Studio-OAuth-Browser":"a"*43}
    start=client.post("/v1/connections/wordpress/authorize",headers=binding,json={"credentials":{"blog":"7712"}})
    params=parse_qs(urlsplit(start.json()["authorization_url"]).query)
    assert params["blog"]==["7712"] and params["scope"]==["posts media"]
    result=client.get("/v1/connections/wordpress/callback",headers=binding,
                      params={"state":params["state"][0],"code":"sample"},follow_redirects=False)
    assert result.headers["location"]=="/?publishing=connected"
    platform=next(item for item in client.get("/v1/connections").json() if item["slug"]=="wordpress")
    assert platform["manual"] and platform["accounts"][0]["method"]=="oauth"
    account=platform["accounts"][0]["id"]
    credentials=accounts.credentials_for(app.TENANT,account,"WordPress")
    assert credentials["blog_id"]=="7712"
    def capture(request):
        assert request.url.path=="/wp/v2/sites/7712/posts"
        assert request.headers["Authorization"]=="Bearer wp-token"
        assert json.loads(request.content)["status"]=="publish"
        return httpx.Response(201,json={"link":"https://example.wordpress.com/new"})
    publisher=httpx.Client(transport=httpx.MockTransport(capture))
    monkeypatch.setattr(publishing.httpx,"Client",lambda **options:publisher)
    assert publishing.deliver("WordPress","Example","Content to publish.",connection=credentials)=="https://example.wordpress.com/new"


def test_connected_account_schedules_then_delivers_and_records_metrics(client, monkeypatch):
    monkeypatch.setenv("STUDIO_PUBLISHING_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(accounts, "_client", lambda: httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200,json={"id":43,"username":"writer"}))))
    account = client.post("/v1/connections/devto/connect", json={"credentials":{"token":"devto-test-secret"}}).json()["id"]
    spec = {"topic":"Durable scheduling","profile":"STYLE_FOWLER"}
    job = store.create_job(app.TENANT, spec)
    store.transition(app.TENANT, job, "ready", result={"article":"# Durable scheduling\n\nExample article.",
        "humanization":{"completed":True},"review":{"publication_review":{"overall_experience":95,"revision":0}}})
    schedule = store.now()+timedelta(minutes=5)
    payload = {"job_id":job,"platform":"Dev.to","title":"Durable scheduling","body":"This is the publication text."}
    created = client.post("/v1/publications", json=payload)
    assert created.status_code == 201
    publication = created.json()["id"]
    schedule_payload = {"schedule":schedule.isoformat(),"account_id":account}
    assert client.post(f"/v1/publications/{publication}/schedule",json=schedule_payload).status_code == 409
    assert client.post(f"/v1/publications/{publication}/schedule",json={**schedule_payload,"approved":True}).status_code == 200
    assert client.get("/v1/publications").json()[0]["account_id"] == account
    sent = []
    def deliver(platform, title, body, **kwargs):
        assert kwargs["connection"]["token"] == "devto-test-secret"
        sent.append(platform)
        return "321"
    monkeypatch.setattr(publishing, "deliver", deliver)
    publishing.publish_due()
    assert not sent
    with store.engine.begin() as conn:
        conn.execute(publishing.PUBLICATIONS.update().where(publishing.PUBLICATIONS.c.id==publication).values(due_at=store.now()-timedelta(seconds=1)))
    publishing.publish_due()
    publishing.publish_due()
    assert sent == ["Dev.to"]
    assert client.put(f"/v1/publications/{publication}/feedback", json={"impressions":400,"clickthroughs":20}).status_code==200
    monkeypatch.setattr(platform_adapters, "collect_metrics", lambda *args: {"views":120,"likes":4})
    merged = client.post(f"/v1/publications/{publication}/metrics").json()["metrics"]
    assert merged == {"views":120,"likes":4,"impressions":400,"clickthroughs":20,"ctr":5.0}
    assert client.get("/v1/analytics").json()[0]["metrics"] == merged
    assert client.post(f"/v1/connections/{account}/disconnect").status_code==200
    assert accounts.get(app.TENANT,account)["secret"] is None
    assert client.post(f"/v1/publications/{publication}/metrics").status_code==409


def test_batch_repurpose_creates_editable_drafts_without_sending(client, monkeypatch):
    job = store.create_job(app.TENANT, {"topic":"Transactional outbox","profile":"STYLE_FOWLER"})
    store.transition(app.TENANT, job, "ready", result={"article":"# Transactional outbox\n\nKeep event delivery durable and observable."})
    calls = []
    monkeypatch.setattr(publishing, "deliver", lambda *args, **kwargs: calls.append(args))
    request = {"job_id":job,"platforms":["LinkedIn","Ghost","Substack"]}
    path = "/v1/publications/repurpose"
    assert client.post(path, json=request).json()["created"] == request["platforms"]
    assert client.post(path, json=request).json()["existing"] == request["platforms"]
    saved = client.get("/v1/publications").json()
    assert len(saved)==3 and {item["status"] for item in saved} == {"draft"}
    draft = next(item for item in saved if item["platform"]=="LinkedIn")
    copy_path = f"/v1/publications/{draft['id']}/draft"
    assert client.get(copy_path).json()["body"].startswith("What should engineers know")
    assert client.put(copy_path,json={"title":"Edited title","body":"An explicitly reviewed publication draft."}).status_code==200
    assert client.get(copy_path).json()["title"] == "Edited title"
    assert not calls


def test_generation_review_and_explicit_publishing(client, monkeypatch):
    source = {"url": "https://learn.microsoft.com/docs", "id": "S1", "title": "Docs", "retrieved_date": "2026-01-01", "excerpt": "Documented example"}
    monkeypatch.setattr(research, "collect", lambda urls: [source])
    monkeypatch.setattr(vectors, "URL", "")
    def response(prompt, **kwargs):
        if prompt.startswith("Synthesize"):
            return {"concepts": ["transactional outbox"]}
        if prompt.startswith("Create an outline"):
            return {"title": "Outbox", "sections": ["Problem", "Implementation", "Conclusion"], "executive_summary": "Use a transactional outbox [S1]."}
        if prompt.startswith("Write section"):
            group = prompt.split(" for ", 1)[0].replace(" ", "-")
            example = ("Imagine a Jaipur online retailer accepting a prepaid order during a flash sale. "
                       "The database commits the order, but dispatch loses its connection. "
                       "**Store the event with the order** so the relay can retry after recovery [S1].")
            count = max(1, round(kwargs["target_words"] / len(example.split())))
            return "\n\n".join(f"Case {group}-{index}. {example}" for index in range(count))
        if prompt.startswith("Return one JSON object keyed directly"):
            return {}
        if prompt.startswith("Generate a single short runnable"):
            return {"language": "python", "title": "Record an event", "code": "print('Example event')"}
        if prompt.startswith("Create reader cues"):
            return {"what": "An outbox saves outgoing events with the order.", "why": "Dispatch can safely retry.",
                    "summary": "Keep events durable.", "example": "Imagine an order that must be retried.",
                    "key insight": "Consider the event and the transaction together."}
        if prompt.startswith("Review"):
            keys = (*workflow.METRICS, *workflow.WorldClassEditorialAgent.SCORES, "scannability", "humanization")
            return {"scores": {key: 98 for key in keys}, "unsupported_claims": [],
                    "storytelling": {"example": True, "indian_context": True, "story_or_analogy": True,
                                     "excessive_jargon": False, "movie_material": False, "inappropriate_humour": False}}
        if "seo_title" in prompt:
            return {"seo_title": "Outbox"}
        if prompt.startswith("Plan one useful architecture diagram"):
            return {"title": "Outbox architecture", "nodes": [{"id": "db", "label": "Database"}, {"id": "out", "label": "Outbox"}], "edges": [{"from": "db", "to": "out"}]}
        raise AssertionError(prompt)
    monkeypatch.setattr(workflow, "chat", response)
    job_id = client.post("/v1/jobs", json={"topic": "Transactional outbox", "domain": "Microservices", "channels": []}).json()["id"]
    result = client.get(f"/v1/jobs/{job_id}").json()
    assert result["stage"] == "ready"
    assert result["result"]["review"]["cited_sources"] == ["S1"]
    assert result["result"]["diagrams"][0]["diagram_title"] == "Outbox architecture"
    planned, = result["result"]["diagram_report"]
    assert planned["status"]=="rendered" and planned["format"]=="mermaid"
    assert planned["asset_id"]==result["result"]["diagrams"][0]["id"]
    assert "flowchart TD" not in result["result"]["article"]
    visual_assets = result["result"]["media_assets"]
    hero = visual_assets[0]
    assert hero["asset_type"] == "hero"
    assert result["result"]["article"].splitlines()[2] == visuals.markdown_image(hero)
    assert "prompt" not in hero
    assert len(visual_assets) >= 8
    reader_review = result["result"]["review"]["reader_experience"]
    assert all(reader_review["visuals"].values()) and not reader_review["missing_section_elements"]
    assert "> **Key takeaway:** **Consider the event and the transaction together.**" in result["result"]["article"]
    storytelling = result["result"]["review"]["storytelling_review"]
    assert storytelling["passed"], storytelling["findings"]
    assert len({asset["theme"] for asset in visual_assets}) == 1
    diagram = client.get(result["result"]["diagrams"][0]["rendered_image_url"].replace("/api/studio/", "/v1/"))
    assert visuals.BrandingProfile.configured().primary.encode() in diagram.content
    svg = client.get(hero["image_url"].replace("/api/studio/", "/v1/"))
    assert svg.headers["content-type"] == "image/svg+xml"
    assert b"<svg" in svg.content
    png = client.get(hero["png_url"].replace("/api/studio/", "/v1/") + "?download=true")
    assert "attachment;" in png.headers["content-disposition"]
    assert Image.open(BytesIO(png.content)).size == (1600, 900)
    thumbnail = Image.open(BytesIO(client.get(hero["thumbnail_url"].replace("/api/studio/", "/v1/")).content))
    assert thumbnail.width <= 480 and thumbnail.height <= 270
    assert not visuals.lookup(hero["asset_id"], "another-tenant")
    public = f"/public/media/{hero['asset_id']}.png"
    assert client.get(public).status_code == 404
    monkeypatch.setenv("STUDIO_PUBLIC_MEDIA_BASE_URL", "https://studio.example")
    stored_hero = visuals.lookup(hero["asset_id"], app.TENANT)
    hosted, attachment = publishing._media_url(None, "Dev.to", [], {}, stored_hero, app.TENANT)
    assert hosted.startswith("https://studio.example/api/public-media/") and attachment is None
    assert client.get(public).headers["content-type"] == "image/png"
    _, linkedin = publishing._asset_body(app.TENANT, job_id, "A post about an outbox", "LinkedIn")
    assert [item["asset_type"] for item in linkedin.values()] == ["linkedin_post"]
    _, wp_assets = publishing._asset_body(app.TENANT, job_id, result["result"]["article"], "WordPress")
    assert any(item.get("asset_type") == "feature" for item in wp_assets.values())
    assert client.get("/v1/knowledge").json()[0]["url"] == source["url"]
    assert client.get("/v1/knowledge", params={"q": "documented", "domain": "Microservices"}).json()[0]["id"] == "S1"
    assert client.get("/v1/knowledge", params={"q": "missing"}).json() == []
    assert client.get("/v1/jobs", headers={"X-Studio-Key": "wrong"}).status_code == 401
    assert store.get_job("another-tenant", job_id) is None
    request = {"job_id": job_id, "platform": "Dev.to", "title": "Outbox", "body": result["result"]["article"]}
    sent = []
    monkeypatch.setattr(publishing, "configured", lambda platform: True)
    monkeypatch.setattr(publishing, "deliver", lambda *args, **kwargs: sent.append((args, kwargs)) or "https://dev.to/example")
    publication = client.post("/v1/publications", json=request)
    assert publication.status_code == 201 and sent == []
    publication_id = publication.json()["id"]
    assert client.post(f"/v1/publications/{publication_id}/publish").status_code == 202
    assert client.post(f"/v1/publications/{publication_id}/publish").status_code == 409
    assert len(sent) == 1
    assert hero["asset_id"] in sent[0][1]["assets"]
    metrics = {"views": 500, "likes": 8, "shares": 2, "comments": 3, "clickthroughs": 12}
    assert client.put(f"/v1/publications/{publication_id}/feedback", json=metrics).status_code == 200
    assert client.get("/v1/analytics").json()[0]["metrics"] == metrics


def test_visual_policy_carousel_and_wordpress_delivery(client, monkeypatch):
    assert [visuals.cadence(length) for length in (1000, 1500, 3000, 3001, 5000, 5001)] == [
        (0, 0), (2, 0), (2, 0), (3, 1), (3, 1), (4, 2)
    ]
    job_id = store.create_job(app.TENANT, {})
    headings = ["Context", "Architecture", "Workflow", "Implementation", "Impact", "Trends", "Trade-offs"]
    sections = [{"section_name": heading, "plan": {"required_diagrams": heading == "Architecture"},
                 "draft": [{"body": "A relay publishes committed events."}]} for heading in headings]
    state = {"tenant": app.TENANT, "job_id": job_id, "manager": ArticleStateManager(app.TENANT, job_id),
             "synthesis": {"concepts": ["Outbox table", "Relay", "Broker"], "relationships": [{"from": "Relay", "to": "Broker"}]},
             "spec": {"topic": "Outbox", "domain": "Microservices", "length": 8000, "channels": [], "thought_leadership_type": "trend"}}
    agent = visuals.VisualContentAgent(state, {"title": "Outbox", "executive_summary": "Keep deliveries durable."}, sections)
    planned = list(agent.plan())
    carousel = [brief for brief in planned if brief.asset_type == "carousel"]
    assert [brief.slide for brief in carousel] == list(range(1, 8))
    assert [brief.section for brief in carousel] == ["Hook", "Problem", "Architecture", "Solution", "Implementation", "Takeaways", "Call to action"]
    assert len([brief for brief in planned if brief.asset_type == "architecture"]) == 2
    assert len([brief for brief in planned if brief.asset_type in {"technical_illustration", "concept", "workflow"}]) == 4
    assert {"future_trend", "technology_radar", "prediction", "industry_shift", "executive_summary"} <= {brief.asset_type for brief in planned}
    svg, png, _ = visuals.render(carousel[2], agent.brand)
    assert b"ARCHITECTURE" in svg
    assert Image.open(BytesIO(png)).size == (1080, 1350)
    architecture = next(brief for brief in planned if brief.asset_type == "architecture")
    svg, _, _ = visuals.render(architecture, agent.brand)
    assert b">Relay</text>" in svg and b">Broker</text>" in svg

    media_url = "https://publisher.example/uploads/feature.png"
    calls = []
    def handler(request):
        calls.append(request)
        if request.url.path.endswith("/media"):
            return httpx.Response(201, json={"source_url": media_url, "id": 42})
        payload = json.loads(request.content)
        assert payload["featured_media"] == 42
        assert media_url in payload["content"]
        return httpx.Response(201, json={"link": "https://publisher.example/article"})

    monkeypatch.setenv("STUDIO_WORDPRESS_URL", "https://publisher.example")
    monkeypatch.setenv("STUDIO_WORDPRESS_USER", "test-user")
    monkeypatch.setenv("STUDIO_WORDPRESS_PASSWORD", "test-password")
    publisher = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(publishing.httpx, "Client", lambda **kwargs: publisher)
    asset = {"id": job_id, "asset_type": "feature", "png": png, "alt": "Relay workflow"}
    assert publishing.deliver("WordPress", "Outbox", f"![Relay](/api/studio/media/{job_id}/svg)",
                              assets={job_id: asset}, tenant=app.TENANT).endswith("/article")
    assert len(calls) == 2


def test_capped_generation_saves_paragraph_and_resumes_without_rewriting(client, monkeypatch):
    model_calls = []
    pause = True
    pause_review = True
    partial = "A checkpoint preserves the completed paragraph [S1]."
    architecture = "Write section 'Architecture', group 1/2,"

    def response(prompt, **kwargs):
        assert kwargs["tokens"] <= output_budget()
        model_calls.append(prompt)
        if prompt.startswith("Synthesize"):
            return {}
        if prompt.startswith("Create an outline"):
            return {"title": "Durable workflow", "sections": ["Introduction", "Architecture", "Conclusion"]}
        if prompt.startswith("Write section"):
            key = prompt.split(" for ", 1)[0]
            if key == architecture and pause:
                if not any("Prior paragraphs:\n" + partial in call for call in model_calls):
                    raise OutputLimit("capped", partial + "\n\nAn unfinished thought")
                raise OutputLimit("capped", partial)
            assert "An unfinished thought" not in prompt
            if key == architecture:
                assert partial in prompt
            body = key + " wraps up " + " ".join(["evidence"] * kwargs["target_words"]) + " [S1]."
            return f"{partial}\n\n{body}" if key == architecture else body
        if prompt.startswith("Plan one useful architecture diagram"):
            return {}
        if prompt.startswith("Create reader cues"):
            return {}
        if prompt.startswith("Return one JSON object keyed directly"):
            return {}
        if prompt.startswith("Review"):
            if pause_review and prompt.startswith("Review section 'Architecture'"):
                raise OutputLimit("review capped")
            return {"scores": {"technical_accuracy": 80}}
        if "seo_title" in prompt:
            return {}
        raise AssertionError(prompt)

    monkeypatch.setattr(workflow, "chat", response)
    references = {"kind": "upload", "title": "Reference", "excerpt": "Evidence", "retrieved_date": "2026-12-04"}
    spec = app.JobSpec(topic="Durable workflows", domain="AI", channels=[]).model_dump(mode="json")
    job_id = store.create_job(app.TENANT, {**spec, "reference_documents": [references]})
    url = f"/v1/jobs/{job_id}"
    workflow.run_job(app.TENANT, job_id)
    result = client.get(url).json()
    assert result["stage"] == "resumable", result
    assert result["progress"]["current_section"] == "Architecture"
    ledger = ArticleStateManager(app.TENANT, job_id)
    assert ledger.list_sections()[1]["draft"][0]["body"] == partial
    assert len([call for call in model_calls if call.startswith(architecture)]) == 5
    assert any("a specific failure scenario" in call for call in model_calls if call.startswith(architecture))

    store.transition(app.TENANT, job_id, "writing", expected="resumable")
    recover_interrupted_articles()
    assert client.get(url).json()["stage"] == "resumable"
    pause = False
    model_calls.clear()
    assert client.post(f"{url}/resume").status_code == 202
    result = client.get(url).json()
    assert result["stage"] == "resumable"
    assert result["progress"]["checkpoint_phase"] == "reviewing"
    assert ledger.get("review:storytelling:0")
    assert len([call for call in model_calls if call.startswith("Review section 'Architecture'")]) == 4
    assert not any(call.startswith(("Synthesize", "Create an outline", "Write section 'Introduction'")) for call in model_calls)

    pause_review = False
    model_calls.clear()
    assert client.post(f"{url}/resume").status_code == 202
    result = client.get(url).json()
    assert result["stage"] == "ready", result
    assert result["progress"]["percentage"] == 100
    assert result["result"]["article"].count(partial) == 1
    assert "An unfinished thought" not in result["result"]["article"]
    assert not any(call.startswith(("Synthesize", "Create an outline", "Write section", "Plan one useful", "Review section 'Introduction'")) for call in model_calls)
    assert {item["section_name"] for item in result["result"]["review"]["checks"]} == {"Introduction", "Architecture", "Conclusion"}
    assert client.post(f"{url}/resume").status_code == 409


def test_long_form_plan_keeps_word_budget_and_hierarchy():
    outline = {"sections": ["Introduction", "Architecture", "Implementation", "Conclusion"]}
    for length in (5000, 8000, 12000):
        sections = SectionPlannerAgent.plan(outline, [], length)
        assert sum(section["target_word_count"] for section in sections) == length
        assert all(sum(unit["words"] for unit in section["units"]) == section["target_word_count"] for section in sections)
        assert all(unit["words"] * 2 + 150 <= output_budget() for section in sections for unit in section["units"])
        assert bool(sections[1]["units"][0]["subsection"]) == (length > 5000)


def test_cancelled_schedule_cannot_dispatch(client, monkeypatch):
    job_id = store.create_job(app.TENANT, {"topic": "Example"})
    store.transition(app.TENANT, job_id, "ready", result={"article": "# Example\n\nA reviewed article.",
        "humanization": {"completed": True}, "review": {"publication_review": {"overall_experience": 90, "revision": 0}}})
    monkeypatch.setattr(app, "redis", object())
    monkeypatch.setattr(publishing, "configured", lambda platform: True)
    schedule = store.now() + timedelta(minutes=10)
    payload = {"job_id": job_id, "platform": "Dev.to", "title": "Example", "body": "Publication draft", "schedule": schedule.isoformat()}
    assert client.post("/v1/publications", json=payload).status_code == 409
    result = client.post("/v1/publications", json={**payload, "approved": True})
    assert result.status_code == 201
    identifier = result.json()["id"]
    assert client.post(f"/v1/publications/{identifier}/unschedule").status_code == 200
    row = publishing.get_publication(app.TENANT, identifier)
    assert row["due_at"] is None and row["status"] == "draft"


def test_reusable_style_is_scoped_to_workspace(client, monkeypatch):
    original = store.create_job(app.TENANT, {"topic": "Sample style"})
    foreign = store.create_job("another-workspace", {"topic": "Private style"})
    for tenant, job in [(app.TENANT, original), ("another-workspace", foreign)]:
        store.transition(tenant, job, "ready", result={"style_signature": '{"tone":"plain"}'})
    assert [style["id"] for style in client.get("/v1/styles").json()] == [original]
    monkeypatch.setattr(app, "queue_generation", lambda *args: None)
    request = {"topic": "Another article", "domain": "AI", "profile": "STYLE_CUSTOM", "style_run": foreign}
    assert client.post("/v1/jobs", json=request).status_code == 404
    result = client.post("/v1/jobs", json={**request, "style_run": original})
    assert result.status_code == 202
    assert client.get(f"/v1/jobs/{result.json()['id']}").json()["input"]["style_run"] == original
