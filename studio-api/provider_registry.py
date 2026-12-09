import hashlib
import ipaddress
import json
import os
import re
import socket
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import Boolean, Column, DateTime, JSON, LargeBinary, String, Table, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import store


REGISTRY = Table("studio_provider_registry", store.schema,
    Column("purpose",String(12),primary_key=True), Column("slug",String(16),primary_key=True),
    Column("config",JSON,nullable=False), Column("secret",LargeBinary), Column("managed",Boolean,nullable=False),
    Column("updated_at",DateTime(timezone=True),nullable=False))
FLAGS = Table("studio_provider_flags",store.schema,
    Column("name",String(32),primary_key=True), Column("enabled",Boolean,nullable=False))
AUDIT = Table("studio_provider_audit",store.schema,
    Column("id",String(36),primary_key=True), Column("actor",String(36),nullable=False),
    Column("action",String(75),nullable=False), Column("created_at",DateTime(timezone=True),nullable=False))

FLAG_DEFAULTS = {"require_sso":False,"account_connections":True,"direct_publishing":True,"scheduling":True,"platform_analytics":True,"world_class_content":False}
SLUG = re.compile(r"[a-z][a-z0-9-]{0,15}\Z")


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class Definition:
    name: str
    protocol: str
    enabled: bool = True
    client_id: str = ""
    redirect_url: str = ""
    scopes: str = ""
    authorization_endpoint: str = ""
    token_endpoint: str = ""
    userinfo_endpoint: str = ""
    issuer: str = ""
    jwks_endpoint: str = ""
    subject_claim: str = "sub"
    tenant_id: str = ""
    pkce: bool = False
    publish_allowed: bool = True
    analytics_allowed: bool = True
    publish_scopes: str = ""
    analytics_scopes: str = ""
    api_version: str = ""
    approved_site_hosts: str = ""


AUTH_PRESETS = {
    "entra":Definition("Microsoft Entra ID","oidc",False,scopes="openid profile",
        authorization_endpoint="https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize",
        token_endpoint="https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        issuer="https://login.microsoftonline.com/{tenant}/v2.0",
        jwks_endpoint="https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys",subject_claim="oid",pkce=True),
    "google":Definition("Google","oidc",False,scopes="openid profile",
        authorization_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
        token_endpoint="https://oauth2.googleapis.com/token",issuer="https://accounts.google.com",
        jwks_endpoint="https://www.googleapis.com/oauth2/v3/certs",pkce=True),
    "github":Definition("GitHub","oauth2",False,scopes="read:user",
        authorization_endpoint="https://github.com/login/oauth/authorize",
        token_endpoint="https://github.com/login/oauth/access_token",
        userinfo_endpoint="https://api.github.com/user",subject_claim="id",pkce=True),
}
PUBLISH_PRESETS = {
    "linkedin":Definition("LinkedIn","oauth2",scopes="openid profile",publish_scopes="w_member_social",
        authorization_endpoint="https://www.linkedin.com/oauth/v2/authorization",
        token_endpoint="https://www.linkedin.com/oauth/v2/accessToken",userinfo_endpoint="https://api.linkedin.com/v2/userinfo"),
    "wordpress":Definition("WordPress","oauth2",publish_scopes="posts media",
        authorization_endpoint="https://public-api.wordpress.com/oauth2/authorize",
        token_endpoint="https://public-api.wordpress.com/oauth2/token"),
    "medium":Definition("Medium","oauth2",scopes="basicProfile",publish_scopes="publishPost",
        authorization_endpoint="https://medium.com/m/oauth/authorize",
        token_endpoint="https://api.medium.com/v1/tokens",userinfo_endpoint="https://api.medium.com/v1/me"),
    "x":Definition("X","oauth2",scopes="tweet.read users.read offline.access",publish_scopes="tweet.write",pkce=True,
        authorization_endpoint="https://x.com/i/oauth2/authorize",token_endpoint="https://api.x.com/2/oauth2/token",
        userinfo_endpoint="https://api.x.com/2/users/me"),
    "facebook":Definition("Facebook Pages","oauth2",scopes="pages_show_list,pages_read_engagement",publish_scopes="pages_manage_posts",
        authorization_endpoint="https://www.facebook.com/{version}/dialog/oauth",
        token_endpoint="https://graph.facebook.com/{version}/oauth/access_token"),
    "threads":Definition("Threads","oauth2",scopes="threads_basic",publish_scopes="threads_content_publish",
        analytics_scopes="threads_manage_insights",authorization_endpoint="https://threads.net/oauth/authorize",
        token_endpoint="https://graph.threads.net/oauth/access_token",userinfo_endpoint="https://graph.threads.net/me"),
    **{key:Definition(name,"manual") for key,name in (
        ("devto","Dev.to"),("hashnode","Hashnode"),("ghost","Ghost"),("bluesky","Bluesky"))},
    "substack":Definition("Substack","export",publish_allowed=False,analytics_allowed=False),
}
PRESETS = {"auth":AUTH_PRESETS,"publish":PUBLISH_PRESETS}


def _cipher():
    key = os.getenv("STUDIO_PROVIDER_KEY") or os.getenv("STUDIO_PUBLISHING_KEY","")
    try:
        return Fernet(key.encode())
    except ValueError as exc:
        raise RegistryError("The server needs a provider encryption key before saving client secrets.") from exc


def _encrypt(value):
    return _cipher().encrypt(value.encode())


def _decrypt(value):
    if not value:
        return ""
    try:
        return _cipher().decrypt(value).decode()
    except InvalidToken as exc:
        raise RegistryError("The provider secret cannot be unlocked with the current server key.") from exc


def _insert(table):
    return (pg_insert if store.engine.dialect.name=="postgresql" else sqlite_insert)(table)


def seed():
    with store.engine.begin() as conn:
        rows = [{"purpose":purpose,"slug":slug,"config":asdict(item),"managed":False,"updated_at":store.now()}
                for purpose,defines in PRESETS.items() for slug,item in defines.items()]
        conn.execute(_insert(REGISTRY).values(rows).on_conflict_do_nothing())


def _legacy(purpose,slug):
    preset=PRESETS.get(purpose,{}).get(slug)
    if not preset:
        return None,""
    prefix=f"STUDIO_SSO_{slug.upper()}" if purpose=="auth" else f"STUDIO_{slug.upper()}_OAUTH"
    secret=os.getenv(prefix+"_CLIENT_SECRET","")
    config=asdict(preset)
    config["client_id"]=os.getenv(prefix+"_CLIENT_ID","")
    if purpose=="auth":
        config["enabled"]=bool(config["client_id"] and secret)
    if slug=="entra":
        config["tenant_id"]=os.getenv("STUDIO_SSO_ENTRA_TENANT_ID","")
    if slug in {"linkedin","facebook"}:
        key="STUDIO_LINKEDIN_VERSION" if slug=="linkedin" else "STUDIO_FACEBOOK_GRAPH_VERSION"
        config["api_version"]=os.getenv(key,"")
    if slug in {"wordpress","ghost"}:
        config["approved_site_hosts"]=os.getenv("STUDIO_PUBLISHING_SITE_HOSTS","")
    return Definition(**config),secret


def get(purpose,slug,*,with_secret=False):
    with store.engine.connect() as conn:
        row=conn.execute(select(REGISTRY).where(REGISTRY.c.purpose==purpose,REGISTRY.c.slug==slug)).mappings().first()
    if row and row["managed"]:
        return Definition(**row["config"]), _decrypt(row["secret"]) if with_secret else "", True
    config,secret=_legacy(purpose,slug)
    return config, secret if with_secret else "", False


def list_definitions():
    with store.engine.connect() as conn:
        rows=conn.execute(select(REGISTRY).order_by(REGISTRY.c.purpose,REGISTRY.c.slug)).mappings().all()
    output=[]
    for row in rows:
        purpose,slug=row["purpose"],row["slug"]
        if row["managed"]:
            config=row["config"]
            has_secret=bool(row["secret"])
        else:
            preset,secret=_legacy(purpose,slug)
            config=asdict(preset)
            has_secret=bool(secret)
        output.append({"purpose":purpose,"slug":slug,**config,"has_secret":has_secret,"managed":row["managed"],
                       "preset":slug in PRESETS[purpose]})
    return output


def slug_list(purpose):
    with store.engine.connect() as conn:
        return list(conn.execute(select(REGISTRY.c.slug).where(REGISTRY.c.purpose==purpose).order_by(REGISTRY.c.slug)).scalars())


def active_flags():
    with store.engine.connect() as conn:
        return {**FLAG_DEFAULTS,**dict(conn.execute(select(FLAGS.c.name,FLAGS.c.enabled)).all())}


def flag(name):
    return active_flags()[name]


def policy(platform_slug, operation):
    config,_,_=get("publish",platform_slug)
    return bool(config and config.enabled and (config.publish_allowed if operation=="publish" else config.analytics_allowed))


def _record(conn,actor,action):
    conn.execute(insert(AUDIT).values(id=str(uuid4()),actor=actor,action=action,created_at=store.now()))


def set_flags(values,actor):
    if not values or set(values)-set(FLAG_DEFAULTS):
        raise RegistryError("Choose supported feature flags.")
    with store.engine.begin() as conn:
        for name,enabled in values.items():
            stmt=_insert(FLAGS).values(name=name,enabled=enabled)
            conn.execute(stmt.on_conflict_do_update(index_elements=[FLAGS.c.name],set_={"enabled":enabled}))
        _record(conn,actor,"flags:update")
    return active_flags()


def endpoint_parts(value):
    try:
        parsed=urlsplit(value)
        port=parsed.port
    except ValueError as exc:
        raise RegistryError("Enter a valid HTTPS provider endpoint.") from exc
    host=parsed.hostname or ""
    if (parsed.scheme!="https" or "." not in host or parsed.username or parsed.password or parsed.fragment or
        port not in {None,443} or any(ch.isspace() or ch=="\\" for ch in value) or
        host.rstrip(".").endswith((".local",".internal",".localhost",".home.arpa"))):
        raise RegistryError("Provider endpoints must be public HTTPS URLs.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise RegistryError("Use a provider hostname in endpoint URLs.")
    return parsed


def materialize(value,config):
    if "{tenant}" in value:
        try:
            tenant=str(UUID(config.tenant_id))
        except ValueError as exc:
            raise RegistryError("Enter the Entra directory tenant ID.") from exc
        value=value.replace("{tenant}",tenant)
    if "{version}" in value:
        if not re.fullmatch(r"v\d{1,2}\.\d",config.api_version):
            raise RegistryError("Enter the Facebook Graph API version.")
        value=value.replace("{version}",config.api_version)
    if "{" in value or "}" in value:
        raise RegistryError("Unrecognized provider endpoint placeholder.")
    return value


def callback_url(purpose,slug,config,origin):
    expected=origin+("/api/studio/auth/" if purpose=="auth" else "/api/studio/connections/")+slug+"/callback"
    if config.redirect_url and config.redirect_url!=expected:
        raise RegistryError("The redirect URL must exactly match "+expected)
    return expected


def validate(purpose,slug,config,origin):
    if not SLUG.fullmatch(slug) or slug in {"users","session","logout"} or not config.name.strip():
        raise RegistryError("Enter a provider name and a URL-safe slug of up to 16 characters.")
    if config.protocol not in {"oidc","oauth2"} and purpose=="auth":
        raise RegistryError("Sign-in providers must use OAuth2 or OIDC.")
    for value in (config.authorization_endpoint,config.token_endpoint,config.userinfo_endpoint,config.jwks_endpoint,config.issuer):
        if value:
            if (not config.enabled or not config.client_id) and (
                (slug=="entra" and "{tenant}" in value and not config.tenant_id) or
                (slug=="facebook" and "{version}" in value and not config.api_version)
            ):
                continue
            endpoint_parts(materialize(value,config))
    if config.protocol in {"oidc","oauth2"} and config.enabled and (purpose=="auth" or config.client_id):
        if not config.client_id or not config.authorization_endpoint or not config.token_endpoint:
            raise RegistryError("Configure the client ID and both OAuth endpoints.")
        if purpose=="auth" and config.protocol=="oidc" and not (
            config.issuer and config.jwks_endpoint and "openid" in config.scopes.split()
        ):
            raise RegistryError("OIDC needs an issuer, a JWKS endpoint, and the openid scope.")
        if purpose=="auth" and config.protocol=="oauth2" and not config.userinfo_endpoint:
            raise RegistryError("OAuth2 sign-in needs a user info endpoint.")
    callback_url(purpose,slug,config,origin)
    if slug=="linkedin" and config.client_id and not re.fullmatch(r"\d{6}",config.api_version):
        raise RegistryError("Enter a six-digit LinkedIn API version.")
    if config.approved_site_hosts:
        for hostname in config.approved_site_hosts.split(","):
            host=hostname.strip().lower()
            if not re.fullmatch(r"[a-z0-9.-]+",host):
                raise RegistryError("Enter comma-separated site hostnames.")
            endpoint_parts("https://"+host)


def save(purpose,slug,config,secret,clear,actor,origin):
    if purpose not in PRESETS or (purpose=="publish" and slug not in PUBLISH_PRESETS):
        raise RegistryError("Select a supported publishing adapter or add a sign-in provider.")
    preset=PRESETS[purpose].get(slug)
    if preset and config.protocol!=preset.protocol:
        raise RegistryError("Keep the protocol used by this provider's adapter.")
    validate(purpose,slug,config,origin)
    with store.engine.begin() as conn:
        row=conn.execute(select(REGISTRY.c.secret,REGISTRY.c.managed).where(
            REGISTRY.c.purpose==purpose,REGISTRY.c.slug==slug)).first()
        prior=row.secret if row and row.managed else None
        if secret:
            encrypted=_encrypt(secret)
        elif clear:
            encrypted=None
        elif row and not row.managed:
            _, legacy=_legacy(purpose,slug)
            encrypted=_encrypt(legacy) if legacy else None
        else:
            encrypted=prior
        if config.enabled and config.protocol in {"oidc","oauth2"} and (purpose=="auth" or config.client_id) and not encrypted:
            raise RegistryError("Enter the client secret before enabling this OAuth client.")
        fields={"config":asdict(config),"secret":encrypted,"managed":True,"updated_at":store.now()}
        stmt=_insert(REGISTRY).values(purpose=purpose,slug=slug,**fields)
        conn.execute(stmt.on_conflict_do_update(index_elements=[REGISTRY.c.purpose,REGISTRY.c.slug],set_=fields))
        _record(conn,actor,f"provider:{purpose}:{slug}")


def fingerprint(config,fields):
    return hashlib.sha256(json.dumps([getattr(config,name) for name in fields]).encode()).hexdigest()


def resolve_public(host):
    try:
        addresses={ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)}
    except OSError as exc:
        raise RegistryError("The provider's DNS name could not be resolved.") from exc
    if not addresses or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in addresses):
        raise RegistryError("The provider resolves to a nonpublic network.")
    return str(sorted(addresses,key=lambda ip:(ip.version,int(ip)))[0])


class PinnedProviderTransport(httpx.HTTPTransport):
    def handle_request(self,request):
        parsed=endpoint_parts(str(request.url))
        host=request.url.host
        address=resolve_public(host)
        direct=httpx.Request(request.method,request.url.copy_with(host=address),headers=request.headers,
                             stream=request.stream,extensions={**request.extensions,"sni_hostname":host})
        direct.headers["Host"]=parsed.hostname
        return super().handle_request(direct)


def request_json(method,url,**options):
    endpoint_parts(url)
    with httpx.Client(transport=PinnedProviderTransport(),timeout=12,follow_redirects=False,trust_env=False) as client:
        with client.stream(method,url,**options) as response:
            response.raise_for_status()
            chunks=bytearray()
            for chunk in response.iter_bytes():
                chunks.extend(chunk)
                if len(chunks)>1024*1024:
                    raise RegistryError("The provider response is too large.")
    try:
        data=json.loads(chunks)
    except ValueError as exc:
        raise RegistryError("The provider did not return JSON.") from exc
    if not isinstance(data,dict):
        raise RegistryError("The provider did not return an object.")
    return data
