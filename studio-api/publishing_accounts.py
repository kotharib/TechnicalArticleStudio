import base64
import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import Column, DateTime, LargeBinary, String, Table, delete, insert, select, update

import store
import provider_registry as registry


@dataclass(frozen=True)
class Provider:
    name: str
    fields: tuple = ()
    metrics: bool = False


PROVIDERS = {
    "linkedin": Provider("LinkedIn"),
    "medium": Provider("Medium", (("token", "Existing integration token", True),)),
    "hashnode": Provider("Hashnode", (("token", "Personal access token", True), ("publication", "Publication ID", False))),
    "devto": Provider("Dev.to", (("token", "API key", True),), metrics=True),
    "wordpress": Provider("WordPress", (("site", "Site HTTPS URL", False), ("username", "Username", False),
                                        ("token", "Application password", True))),
    "substack": Provider("Substack"),
    "ghost": Provider("Ghost", (("site", "Admin HTTPS URL", False), ("token", "Admin API key", True))),
    "x": Provider("X",metrics=True),
    "facebook": Provider("Facebook Pages",metrics=True),
    "threads": Provider("Threads",metrics=True),
    "bluesky": Provider("Bluesky", (("username", "Bluesky handle", False), ("token", "App password", True)), metrics=True),
}
SLUG_BY_NAME = {provider.name: slug for slug, provider in PROVIDERS.items()}
ACCOUNTS = Table(
    "studio_publishing_accounts", store.schema,
    Column("id", String(36), primary_key=True), Column("tenant", String(64), primary_key=True),
    Column("provider", String(32), nullable=False), Column("identity", String(320), nullable=False),
    Column("label", String(200), nullable=False), Column("status", String(32), nullable=False),
    Column("secret", LargeBinary, nullable=True), Column("expires_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
ATTEMPTS = Table(
    "studio_publishing_oauth", store.schema,
    Column("state", String(64), primary_key=True), Column("tenant", String(64), nullable=False),
    Column("provider", String(32), nullable=False), Column("browser", String(64), nullable=False),
    Column("context", LargeBinary, nullable=False), Column("expires_at", DateTime(timezone=True), nullable=False),
)
BINDINGS = Table(
    "studio_publication_accounts", store.schema,
    Column("publication_id", String(36), primary_key=True),
    Column("tenant", String(64), nullable=False), Column("account_id", String(36), nullable=False),
)


class ConnectionError(ValueError):
    pass


def cipher():
    key = os.environ.get("STUDIO_PUBLISHING_KEY", "")
    try:
        return Fernet(key.encode())
    except ValueError as exc:
        raise ConnectionError("Account connections require a valid STUDIO_PUBLISHING_KEY.") from exc


def _encrypt(value):
    return cipher().encrypt(json.dumps(value).encode())


def _decrypt(value):
    try:
        return json.loads(cipher().decrypt(value))
    except InvalidToken as exc:
        raise ConnectionError("This account must be reconnected to unlock its credentials.") from exc


def _now(value):
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _expiry(payload):
    seconds = payload.get("expires_in")
    if seconds is not None:
        return store.now()+timedelta(seconds=int(seconds))
    if (timestamp:=payload.get("expires_at")) is not None:
        value=float(timestamp)
        return datetime.fromtimestamp(value/1000 if value>10_000_000_000 else value,timezone.utc)
    return None


def _client():
    return httpx.Client(timeout=20, follow_redirects=False, trust_env=False)


def _json(response):
    response.raise_for_status()
    payload = response.json()
    if payload.get("errors"):
        raise ConnectionError("The platform rejected the request.")
    return payload


def _oauth_config(slug):
    try:
        config,secret,managed=registry.get("publish",slug,with_secret=True)
        if not config or not config.enabled or config.protocol!="oauth2" or not config.client_id or not secret:
            raise ConnectionError("The platform's OAuth client is unavailable.")
        return config,secret,managed
    except registry.RegistryError as exc:
        raise ConnectionError(str(exc)) from exc


def _origin():
    origin = (os.getenv("STUDIO_PUBLISHING_ORIGIN") or os.getenv("STUDIO_SSO_ORIGIN") or "http://127.0.0.1:3001").rstrip("/")
    parsed = urlsplit(origin)
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"} and os.getenv("STUDIO_MODE", "local") != "production"
    if (parsed.scheme != "https" and not (parsed.scheme == "http" and local)) or not parsed.hostname or (
        parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
    ):
        raise ConnectionError("Configure STUDIO_PUBLISHING_ORIGIN with the studio’s HTTPS origin.")
    return origin


def graph_version():
    value = registry.get("publish","facebook")[0].api_version
    if not re.fullmatch(r"v\d{1,2}\.\d", value):
        raise ConnectionError("Configure STUDIO_FACEBOOK_GRAPH_VERSION for your Meta app.")
    return value


def oauth_ready(slug):
    try:
        config,_,_=_oauth_config(slug)
        registry.callback_url("publish",slug,config,_origin())
        registry.materialize(config.authorization_endpoint,config)
        registry.materialize(config.token_endpoint,config)
        if slug == "linkedin":
            linkedin_version()
        if slug == "facebook":
            graph_version()
    except (ConnectionError,registry.RegistryError):
        return False
    return True


def linkedin_version():
    value = registry.get("publish","linkedin")[0].api_version
    if not re.fullmatch(r"\d{6}", value):
        raise ConnectionError("Configure STUDIO_LINKEDIN_VERSION for the LinkedIn Posts API.")
    return value


def _site(value,slug="wordpress"):
    parsed = urlsplit(value)
    config=registry.get("publish",slug)[0]
    allowed=config.approved_site_hosts.lower().split(",")
    hosts = {host.strip() for host in allowed if host.strip()}
    if (parsed.scheme != "https" or parsed.hostname not in hosts or parsed.username or parsed.password
            or parsed.port not in {None, 443} or parsed.query or parsed.fragment or any(ch in value for ch in "\r\n\t\\")):
        raise ConnectionError("Use an HTTPS site on the workspace’s approved publishing host list.")
    return value.rstrip("/")


def ghost_headers(key):
    identifier, separator, secret = key.partition(":")
    if not separator or not re.fullmatch(r"[a-f0-9]{24}", identifier) or not re.fullmatch(r"[a-f0-9]{64}", secret):
        raise ConnectionError("Enter a Ghost Admin API key in ID:secret format.")
    def b64(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=")
    now = int(store.now().timestamp())
    header = b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": identifier}).encode())
    claims = b64(json.dumps({"iat": now, "exp": now+240, "aud": "/admin/"}).encode())
    signing_input = header + b"." + claims
    signature = b64(hmac.digest(bytes.fromhex(secret), signing_input, "sha256"))
    return {"Authorization": "Ghost "+(signing_input+b"."+signature).decode()}


def _account_summary(row):
    status = row["status"]
    if status == "connected" and row["expires_at"] and _now(row["expires_at"]) <= store.now():
        status = "expired"
    slug=row["provider"]
    oauth = slug in {"linkedin","x","facebook","threads"} or (
        slug=="wordpress" and row["identity"].isdigit()) or (slug=="medium" and row["identity"].startswith("oauth:"))
    return {"id": row["id"], "label": row["label"], "status": status, "expires_at": row["expires_at"],
            "method":"oauth" if oauth else "manual"}


def list_connections(tenant):
    try:
        cipher()
        encrypted = True
    except ConnectionError:
        encrypted = False
    with store.engine.connect() as conn:
        rows = conn.execute(select(ACCOUNTS).where(ACCOUNTS.c.tenant == tenant, ACCOUNTS.c.status != "disconnected")).mappings()
        grouped = {}
        for row in rows:
            grouped.setdefault(row["provider"], []).append(_account_summary(row))
    available=encrypted and registry.flag("account_connections")
    return [{"slug": slug, "platform": provider.name, "label":config.name, "enabled":config.enabled,
             "oauth": available and oauth_ready(slug),
             "manual": available and config.enabled and bool(provider.fields),
             "fields": [{"name": name, "label": label, "secret": secret} for name, label, secret in provider.fields],
             "oauth_fields": [{"name":"blog","label":"WordPress.com site hostname or ID","secret":False}] if slug=="wordpress" else
                             [{"name":"page","label":"Page ID","secret":False}] if slug=="facebook" else [],
             "accounts": sorted(grouped.get(slug, []), key=lambda row: row["label"].casefold()),
             "encryption_configured": encrypted, "export_only": slug == "substack", "metrics": provider.metrics and config.analytics_allowed}
            for slug,provider in PROVIDERS.items() if (config:=registry.get("publish",slug)[0])]


def get(tenant, account_id, platform=None):
    query = select(ACCOUNTS).where(ACCOUNTS.c.tenant == tenant, ACCOUNTS.c.id == account_id)
    if platform:
        query = query.where(ACCOUNTS.c.provider == SLUG_BY_NAME.get(platform))
    with store.engine.connect() as conn:
        return conn.execute(query).mappings().first()


def disconnect(tenant, account_id):
    with store.engine.begin() as conn:
        return bool(conn.execute(update(ACCOUNTS).where(ACCOUNTS.c.tenant == tenant, ACCOUNTS.c.id == account_id,
            ACCOUNTS.c.status != "disconnected").values(status="disconnected", secret=None, expires_at=None, updated_at=store.now())).rowcount)


def _save(tenant, slug, identity, label, secret, expires=None, reauthorize=None):
    fields = {"secret": _encrypt(secret), "status": "connected", "label": str(label)[:200],
              "expires_at": expires, "updated_at": store.now()}
    with store.engine.begin() as conn:
        if reauthorize:
            query = update(ACCOUNTS).where(ACCOUNTS.c.tenant == tenant, ACCOUNTS.c.id == reauthorize,
                ACCOUNTS.c.provider == slug, ACCOUNTS.c.identity == identity, ACCOUNTS.c.status != "disconnected")
            if not conn.execute(query.values(**fields)).rowcount:
                raise ConnectionError("Reauthorize the same publishing account.")
            return reauthorize
        identifier = str(uuid4())
        conn.execute(insert(ACCOUNTS).values(id=identifier, tenant=tenant, provider=slug, identity=identity, **fields))
        return identifier


def connect(tenant, slug, supplied, reauthorize=None):
    cipher()
    provider = PROVIDERS[slug]
    if not registry.flag("account_connections") or not registry.get("publish",slug)[0].enabled or not provider.fields:
        raise ConnectionError("Choose the connection method shown for this platform.")
    credentials = {key: supplied.get(key, "").strip() for key, _, _ in provider.fields}
    if not all(credentials.values()):
        raise ConnectionError("Complete every account field.")
    token = credentials["token"]
    with _client() as client:
        if slug == "devto":
            record = _json(client.get("https://dev.to/api/users/me", headers={"api-key": token}))
            identity, label = record["id"], record["username"]
        elif slug == "medium":
            record = _json(client.get("https://api.medium.com/v1/me", headers={"Authorization":"Bearer "+token}))["data"]
            identity = credentials["author"] = record["id"]
            label = record.get("name") or record["username"]
        elif slug == "hashnode":
            record = _json(client.post("https://gql.hashnode.com", headers={"Authorization":"Bearer "+token}, json={
                "query":"query($id: ObjectId!) { me { id username } publication(id: $id) { id title } }",
                "variables":{"id":credentials["publication"]},
            }))["data"]
            if not record.get("me") or not record.get("publication"):
                raise ConnectionError("Check the token and publication ID.")
            identity = str(record["me"]["id"])+":"+credentials["publication"]
            label = record["publication"]["title"]
        elif slug == "wordpress":
            credentials["site"] = _site(credentials["site"],slug)
            record = _network(client,registry.get("publish",slug)[2],"GET",credentials["site"]+"/wp-json/wp/v2/users/me",
                              auth=(credentials["username"],token),params={"context":"edit"})
            identity, label = credentials["site"]+":"+str(record["id"]), record["name"]
        elif slug == "ghost":
            credentials["site"] = _site(credentials["site"],slug)
            _network(client,registry.get("publish",slug)[2],"GET",credentials["site"]+"/ghost/api/admin/posts/",
                     headers=ghost_headers(token),params={"limit":1})
            identity = label = credentials["site"]
        else:
            record = _json(client.post("https://bsky.social/xrpc/com.atproto.server.createSession",
                                      json={"identifier":credentials["username"], "password":token}))
            identity = credentials["did"] = record["did"]
            label = record["handle"]
            credentials.pop("token")
            credentials.update(access=record["accessJwt"], refresh=record["refreshJwt"])
    expiry = store.now()+timedelta(minutes=90) if slug == "bluesky" else None
    return _save(tenant, slug, str(identity), label, credentials, expiry, reauthorize)


def begin(tenant, slug, browser, submitted, reauthorize=None):
    if not registry.flag("account_connections") or not oauth_ready(slug) or len(browser) < 32:
        raise ConnectionError("OAuth is unavailable. Check the app credentials and callback origin.")
    if reauthorize and not get(tenant, reauthorize, PROVIDERS[slug].name):
        raise ConnectionError("Account not found.")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    config,_,_=_oauth_config(slug)
    callback = registry.callback_url("publish",slug,config,_origin())
    scopes=" ".join(filter(None,(config.scopes,config.publish_scopes if config.publish_allowed else "",
                                 config.analytics_scopes if config.analytics_allowed else "")))
    separator="," if slug in {"medium","facebook","threads"} else " "
    scope=separator.join(dict.fromkeys(re.findall(r"[^,\s]+",scopes)))
    params = {"client_id":config.client_id, "redirect_uri":callback, "response_type":"code", "scope":scope, "state":state}
    if config.pkce:
        params.update(code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="),
                      code_challenge_method="S256")
    page = submitted.get("page", "")
    if slug == "facebook" and not re.fullmatch(r"\d{1,25}", page):
        raise ConnectionError("Enter the Facebook Page ID you want to connect.")
    blog = submitted.get("blog","").strip().lower()
    if slug == "wordpress":
        if not re.fullmatch(r"\d{1,20}|(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",blog):
            raise ConnectionError("Enter a WordPress.com site hostname or numeric site ID.")
        params["blog"] = blog
    with store.engine.begin() as conn:
        conn.execute(delete(ATTEMPTS).where(ATTEMPTS.c.expires_at <= store.now()))
        conn.execute(insert(ATTEMPTS).values(state=_digest(state), tenant=tenant, provider=slug, browser=_digest(browser),
            context=_encrypt({"verifier":verifier,"callback":callback,"page":page,"blog":blog,"account":reauthorize,
                              "binding":_binding(config)}),
            expires_at=store.now()+timedelta(minutes=10)))
    authorization=registry.materialize(config.authorization_endpoint,config)
    return authorization+("&" if "?" in authorization else "?")+urlencode(params)


def _binding(config):
    return registry.fingerprint(config,("client_id","authorization_endpoint","token_endpoint","userinfo_endpoint"))


def _network(client,managed,method,url,**options):
    if managed:
        payload=registry.request_json(method,url,**options)
        if payload.get("errors") or payload.get("error"):
            raise ConnectionError("The platform rejected the OAuth request.")
        return payload
    return _json(client.request(method,url,**options))


def _exchange(client, slug, payload, oauth=None):
    config,secret,managed=oauth or _oauth_config(slug)
    endpoint=registry.materialize(config.token_endpoint,config)
    if slug == "x":
        return _network(client,managed,"POST",endpoint,auth=(config.client_id,secret),data=payload)
    payload = {**payload,"client_id":config.client_id,"client_secret":secret}
    if slug == "facebook":
        return _network(client,managed,"GET",endpoint,params=payload)
    return _network(client,managed,"POST",endpoint,data=payload)


def finish(tenant, slug, state, browser, code):
    if not registry.flag("account_connections") or not state or not browser:
        raise ConnectionError("This authorization session has expired.")
    with store.engine.begin() as conn:
        saved = conn.execute(delete(ATTEMPTS).where(ATTEMPTS.c.state == _digest(state), ATTEMPTS.c.tenant == tenant,
            ATTEMPTS.c.provider == slug, ATTEMPTS.c.browser == _digest(browser), ATTEMPTS.c.expires_at > store.now())
            .returning(ATTEMPTS.c.context)).scalar_one_or_none()
    if not saved or not code:
        raise ConnectionError("This authorization session is invalid or was cancelled.")
    context = _decrypt(saved)
    oauth=_oauth_config(slug)
    config,app_secret,managed=oauth
    if context.get("binding")!=_binding(config):
        raise ConnectionError("The provider changed. Start authorization again.")
    params = {"grant_type":"authorization_code", "code":code, "redirect_uri":context["callback"]}
    if config.pkce:
        params["code_verifier"] = context["verifier"]
    with _client() as client:
        token = _exchange(client, slug, params,oauth)
        bearer = {"Authorization":"Bearer "+token["access_token"]}
        userinfo=registry.materialize(config.userinfo_endpoint,config)
        if slug == "linkedin":
            record = _network(client,managed,"GET",userinfo,headers=bearer)
            identity, label = "urn:li:person:"+record["sub"], record.get("name","LinkedIn member")
        elif slug == "x":
            record = _network(client,managed,"GET",userinfo,headers=bearer)["data"]
            identity, label = record["id"], "@"+record["username"]
        elif slug == "threads":
            token = _json(client.get("https://graph.threads.net/access_token", params={
                "grant_type":"th_exchange_token","client_secret":app_secret,"access_token":token["access_token"]}))
            bearer["Authorization"] = "Bearer "+token["access_token"]
            record = _network(client,managed,"GET",userinfo,headers=bearer,params={"fields":"id,username"})
            identity, label = record["id"], "@"+record["username"]
        elif slug == "wordpress":
            identity = str(token["blog_id"])
            if not re.fullmatch(r"\d{1,20}",identity):
                raise ConnectionError("WordPress did not return an authorized site.")
            requested = context.get("blog","")
            if requested.isdigit() and str(int(requested)) != identity:
                raise ConnectionError("Authorize the selected WordPress site.")
            label = token.get("blog_url") or f"WordPress site {identity}"
            if userinfo:
                _network(client,managed,"GET",userinfo,headers=bearer)
        elif slug=="medium":
            record=_network(client,managed,"GET",userinfo,headers=bearer)["data"]
            identity="oauth:"+str(record["id"])
            label=record.get("name") or record.get("username") or "Medium author"
        else:
            page = context["page"]
            long_token = _json(client.get(f"https://graph.facebook.com/{graph_version()}/oauth/access_token", params={
                "grant_type":"fb_exchange_token","client_id":config.client_id,"client_secret":app_secret,"fb_exchange_token":token["access_token"]}))
            default=f"https://graph.facebook.com/{graph_version()}/{page}"
            record = _network(client,managed,"GET",userinfo or default,
                headers={"Authorization":"Bearer "+long_token["access_token"]},params={"fields":"id,name,access_token"})
            if str(record["id"])!=page:
                raise ConnectionError("Authorize the selected Facebook Page.")
            identity, label = record["id"], record["name"]
            token = {"access_token":record["access_token"]}
    credentials = {"token":token["access_token"],"refresh":token.get("refresh_token"),"identity":str(identity),
                   "oauth_binding":_binding(config)}
    if slug=="wordpress":
        credentials["blog_id"] = identity
    if slug=="medium":
        credentials["author"]=str(record["id"])
    return _save(tenant,slug,str(identity),label,credentials,_expiry(token),context["account"])


def credentials_for(tenant, identifier, platform):
    row = get(tenant, identifier, platform)
    if not row or row["status"] != "connected" or row["secret"] is None:
        raise ConnectionError("Reconnect the account selected for this publication.")
    credentials = _decrypt(row["secret"])
    slug = row["provider"]
    config,_,managed=registry.get("publish",slug)
    if not config or not config.enabled:
        raise ConnectionError("This publishing provider is disabled.")
    saved_binding=credentials.get("oauth_binding")
    if saved_binding and saved_binding!=_binding(config):
        raise ConnectionError("Provider settings changed. Reauthorize this account.")
    if not saved_binding and credentials.get("refresh") and managed and config.token_endpoint!=registry.PUBLISH_PRESETS[slug].token_endpoint:
        raise ConnectionError("Reauthorize before using the changed token endpoint.")
    expires = _now(row["expires_at"])
    if expires and expires <= store.now()+timedelta(minutes=2):
        return refresh(row,credentials,_binding(config))
    return credentials


def refresh(row, credentials, binding):
    slug = row["provider"]
    with store.engine.begin() as conn:
        query = select(ACCOUNTS).where(ACCOUNTS.c.id == row["id"], ACCOUNTS.c.tenant == row["tenant"])
        if store.engine.dialect.name == "postgresql":
            query = query.with_for_update()
        else:
            conn.execute(update(ACCOUNTS).where(ACCOUNTS.c.id == row["id"], ACCOUNTS.c.tenant == row["tenant"])
                         .values(updated_at=ACCOUNTS.c.updated_at))
        latest = conn.execute(query).mappings().one()
        if latest["status"] != "connected" or latest["secret"] is None:
            raise ConnectionError("Reconnect the account selected for this publication.")
        if latest["secret"] != row["secret"]:
            return _decrypt(latest["secret"])
        try:
            with _client() as client:
                if slug == "bluesky":
                    payload = _json(client.post("https://bsky.social/xrpc/com.atproto.server.refreshSession",
                                               headers={"Authorization":"Bearer "+credentials["refresh"]}))
                    credentials.update(access=payload["accessJwt"], refresh=payload["refreshJwt"])
                    expiry = store.now()+timedelta(minutes=90)
                elif slug == "threads":
                    payload = _json(client.get("https://graph.threads.net/refresh_access_token",
                        params={"grant_type":"th_refresh_token","access_token":credentials["token"]}))
                    credentials["token"], expiry = payload["access_token"], _expiry(payload)
                elif credentials.get("refresh"):
                    oauth=_oauth_config(slug)
                    if _binding(oauth[0])!=binding:
                        raise ConnectionError("Provider settings changed. Reauthorize this account.")
                    payload = _exchange(client,slug,{"grant_type":"refresh_token","refresh_token":credentials["refresh"]},oauth)
                    credentials.update(token=payload["access_token"],refresh=payload.get("refresh_token") or credentials["refresh"])
                    expiry = _expiry(payload)
                else:
                    if _now(latest["expires_at"]) > store.now():
                        return credentials
                    raise ConnectionError("The authorization has expired. Reauthorize this account.")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (400, 401, 403):
                raise
            conn.execute(update(ACCOUNTS).where(ACCOUNTS.c.id == row["id"], ACCOUNTS.c.tenant == row["tenant"])
                         .values(status="reauthorize", updated_at=store.now()))
        else:
            conn.execute(update(ACCOUNTS).where(ACCOUNTS.c.id == row["id"], ACCOUNTS.c.tenant == row["tenant"])
                         .values(secret=_encrypt(credentials), expires_at=expiry, updated_at=store.now()))
            return credentials
    raise ConnectionError("The platform declined the token refresh. Reauthorize this account.")


def mark_expired(tenant, identifier):
    with store.engine.begin() as conn:
        conn.execute(update(ACCOUNTS).where(ACCOUNTS.c.id == identifier, ACCOUNTS.c.tenant == tenant,
            ACCOUNTS.c.status == "connected").values(status="reauthorize", updated_at=store.now()))
